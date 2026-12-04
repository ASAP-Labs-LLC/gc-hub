"""ChemStation's own log, read and never written (v9.1, spec §24).

ChemStation writes every state change, as it happens, to
``<_INSTPATH$>TEMP\\HPCORELOG-ONLINE.TXT`` (UTF-16 LE with a BOM, CRLF). Each
line is ``Instr <n>[YYYY-MM-DD HH:MM:SS.mmm]: <MODULE>: <text>`` in the PC's
local time; some continuation lines have no prefix, and now and then two
lines run together on one. Reading it sends nothing to ChemStation: no DDE,
no window messages, no macros (DDE stays locked, ``rules.BRIDGE_LOCKED``).

* ``parse_physical`` / ``facts``: one physical line -> ``Line`` records ->
  the facts spec §24's table names.
* ``LogState``: the facts folded into the GC's current state.
* ``LogTail`` (below): the reader (open per read with share-delete on
  Windows, at most 2 MB a poll, even offsets, whole lines only, the start-up
  tail scan, rotation); ``log_path`` finds the file from ChemStation.ini;
  ``chemstation_running`` lists processes for ChemMain.exe.
* ``python -m gc_agent.chemstation.corelog --replay <file>...`` /
  ``--now``: a read-only check (``main``).

The stuck rules and the heartbeat block are ``logrules``. Stdlib only,
Python 3.9; Windows-only parts are imported lazily."""
from __future__ import annotations

import collections
import re
from datetime import datetime

Line = collections.namedtuple("Line", "instr at module text")

PREFIX_RE = re.compile(r"Instr (\d{1,3})\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d{1,6})?)\]: ?")
MODULE_RE = re.compile(r"([A-Z]{2,4}): (.*)\Z", re.S)
_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S")
BOM = "\ufeff"


def decode(data):
    """Bytes of the log (UTF-16 LE, BOM optional) as text, BOM dropped."""
    text = data.decode("utf-16-le", "replace")
    return text[1:] if text.startswith(BOM) else text


def _time(s):
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def parse_physical(raw):
    """One physical line -> ``[Line]``: ``Line(instr, at, module, text)`` per
    prefixed record (``module`` None when the text has none); text before the
    first prefix, or a record with a time that can't be read, is a
    continuation ``Line(None, None, None, text)``. Empty -> ``[]``."""
    s = raw.rstrip("\r\n")
    if s.startswith(BOM):
        s = s[1:]
    if not s.strip():
        return []
    out = []
    starts = list(PREFIX_RE.finditer(s))
    head = s[:starts[0].start()] if starts else s
    if head.strip():
        out.append(Line(None, None, None, head))
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(s)
        body = s[m.end():end]
        at = _time(m.group(2))
        if at is None:
            out.append(Line(None, None, None, s[m.start():end]))
            continue
        mm = MODULE_RE.match(body)
        module, text = (mm.group(1), mm.group(2)) if mm else (None, body)
        out.append(Line(int(m.group(1)), at, module, text))
    return out


# ── facts (spec §24 "What it reads") ────────────────────────────────────────

ACQ_RE = re.compile(r"AcqSetNewAcqCpStatus: ([A-Z_]+)\s*\Z")
SEQON_RE = re.compile(r"Get _SEQUENCEON==(\d+(?:\.\d+)?)\s*\Z")
INJNUM_RE = re.compile(r"AcqSendIniInjMsg: CurrInj=.*InjNum=(\d+)")
VIAL_RE = re.compile(r"szVial for LBK entry = (?:Vial )?(\d{1,4})\b")
DATA_RE = re.compile(r"StartStateMachine, load Data .* file (?:.*\\)?([^\\]+\.D)\\[^\\]+\.M\\?\s*\Z",
                     re.I)
METHOD_RE = re.compile(r"WM_Method(?:Stored|Loaded) success: (.+\.M)\s*\Z")
INNER_METHODS = ("RUN.M", "DA.M", "ACQ.M")          # the copies inside a run's .D folder
SEQ_END_RE = re.compile(r"HandleEndPostSequence, bStopped=(\d)")


def facts(line):
    """The facts one ``Line`` states, as ``[(kind, value)]``:

    ``acq`` (ACQSTATUS, e.g. PRERUN), ``seq_on`` (0/1 from ``_SEQUENCEON``),
    ``injection`` (InjNum or None), ``vial``, ``data_file`` (the run's
    ``.D`` folder name), ``method`` (not the copies inside a ``.D``),
    ``seq_start`` (HandleGMStart: sequence valid), ``seq_ending``
    (WMU_SEQ_ENDSEQUENCE), ``seq_end`` (HandleEndPostSequence; True when
    ``bStopped=1``), ``stop_requested`` (a person pressed Stop or Abort:
    HandleGMStop / GM_ABORT; a ``bStopReq=1`` alone is also a normal end),
    ``cs_start`` (entering the message loop), ``cs_closing`` (WM_TOP_BYE)
    and ``cs_closed`` (DISP_MessageAll() left / end of PHOENIX Toplevel)."""
    if line.at is None:
        return []
    t, mod = line.text, line.module
    if mod == "ACQ":
        m = ACQ_RE.search(t)
        if m:
            return [("acq", m.group(1))]
        m = SEQON_RE.search(t)
        if m:
            return [("seq_on", 1 if float(m.group(1)) >= 0.5 else 0)]
        m = INJNUM_RE.search(t)
        if m:
            return [("injection", int(m.group(1)))]
        if t.endswith(":ACQ_STA_INJECTOR"):
            return [("injection", None)]
        return []
    if mod == "TOP":
        m = VIAL_RE.search(t)
        if m:
            return [("vial", int(m.group(1)))]
        if t.startswith("entering application's message loop"):
            return [("cs_start", None)]
        if t.strip() == "in WM_TOP_BYE":
            return [("cs_closing", None)]
        if t.strip() in ("end of PHOENIX Toplevel", "DISP_MessageAll() left"):
            return [("cs_closed", None)]
        return []
    if mod == "MTH":
        m = DATA_RE.search(t)
        if m:
            return [("data_file", m.group(1))]
        m = METHOD_RE.search(t)
        if m and m.group(1).upper() not in INNER_METHODS:
            return [("method", m.group(1))]
        return []
    if mod == "SEQ":
        if t.startswith("HandleGMStart: sequence valid"):
            return [("seq_start", None)]
        if t.strip() == "SeqEngWndProc: WMU_SEQ_ENDSEQUENCE":
            return [("seq_ending", None)]
        m = SEQ_END_RE.match(t)
        if m:
            return [("seq_end", m.group(1) == "1")]
        if t.startswith("HandleGMStop, bStopReq=1") or t.startswith("SeqEngWndProc: GM_ABORT"):
            return [("stop_requested", None)]
    return []


# ── the state (spec §24) ────────────────────────────────────────────────────

class LogState:
    """The log's facts folded into the GC's state. ``feed(line)`` returns the
    changes it made, oldest first, as dicts:

    * ``{"kind": "state", "from", "to", "at"}``: ACQSTATUS changed;
    * ``{"kind": "seq", "on", "at"}``: a sequence started or ended;
    * ``{"kind": "method", "method", "at"}``: another method;
    * ``{"kind": "start", "at", "had_session", "prev_closing", "prev_last"}``:
      ChemStation started (``prev_closing``: the session before it shut down
      normally; ``prev_last``: that session's last line);
    * ``{"kind": "closed", "at"}``: a normal close finished (once a session).

    A sequence is on from ``HandleGMStart: sequence valid`` (or a
    ``_SEQUENCEON==1`` read while no sequence end was seen) until
    ``HandleEndPostSequence`` or ``_SEQUENCEON==0``. After an end, a
    ``_SEQUENCEON==1`` is ChemStation's stale read (GC-2 logs one right after
    the end) and is ignored until the next sequence starts; a ChemStation
    start ends any sequence the same way."""

    def __init__(self):
        self.acq_status = None
        self.acq_since = None
        self.sequence_on = None
        self.seq_since = None
        self._seq_latched = False
        self.seq_ending_at = None
        self.stop_requested = False
        self.seq_end_stopped = False
        self.vial = None
        self.data_file = None
        self.method = None
        self.last_injection = None
        self.inj_num = None
        self.started_at = None
        self.closing = False
        self.closed = False
        self.last_line_at = None

    def _seq(self, on, at, out):
        was = self.sequence_on == 1
        self.sequence_on = 1 if on else 0
        if on and not was:
            self.seq_since = at
            out.append({"kind": "seq", "on": True, "at": at})
        elif not on:
            self.seq_since = None
            if was:
                out.append({"kind": "seq", "on": False, "at": at})

    def feed(self, line):
        if line.at is None:
            return []
        at = line.at
        prev_last, self.last_line_at = self.last_line_at, at
        out = []
        for kind, value in facts(line):
            if kind == "acq":
                if value != self.acq_status:
                    out.append({"kind": "state", "from": self.acq_status, "to": value, "at": at})
                    self.acq_status, self.acq_since = value, at
            elif kind == "seq_on":
                if value == 0:
                    self._seq(False, at, out)
                elif not self._seq_latched:
                    self._seq(True, at, out)
            elif kind == "seq_start":
                self._seq_latched = False
                self.stop_requested = self.seq_end_stopped = False
                self.seq_ending_at = None
                if self.sequence_on == 1:          # a new sequence: its own start time
                    self.seq_since = at
                self._seq(True, at, out)
            elif kind == "seq_ending":
                self.seq_ending_at = at
            elif kind == "seq_end":
                self.seq_end_stopped = bool(value) or self.stop_requested
                self._seq_latched = True
                self._seq(False, at, out)
            elif kind == "stop_requested":
                self.stop_requested = True
            elif kind == "injection":
                self.last_injection = at
                if value is not None:
                    self.inj_num = value
            elif kind == "vial":
                self.vial = value
            elif kind == "data_file":
                self.data_file = value
            elif kind == "method":
                if value != self.method:
                    out.append({"kind": "method", "method": value, "at": at})
                self.method = value
            elif kind == "cs_start":
                out.append({"kind": "start", "at": at, "had_session": prev_last is not None,
                            "prev_closing": self.closing, "prev_last": prev_last})
                self._seq(False, at, [])
                self._seq_latched = True
                self.acq_status = self.acq_since = None
                self.vial = self.data_file = self.method = None
                self.stop_requested = self.seq_end_stopped = False
                self.seq_ending_at = None
                self.started_at = at
                self.closing = self.closed = False
            elif kind == "cs_closing":
                self.closing = True
            elif kind == "cs_closed":
                if not self.closed:
                    out.append({"kind": "closed", "at": at})
                self.closed = True
        return out
