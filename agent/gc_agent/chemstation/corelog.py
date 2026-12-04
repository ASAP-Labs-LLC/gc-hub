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
