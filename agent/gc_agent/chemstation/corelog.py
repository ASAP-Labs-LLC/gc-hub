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
import glob as _glob
import logging as _logging
import os as _os
import re
import sys as _sys
from datetime import datetime

log = _logging.getLogger("gc_agent.chemstation.corelog")

Line = collections.namedtuple("Line", "instr at module text")

PREFIX_RE = re.compile(r"Instr (\d{1,3})\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d{1,6})?)\]: ?")
MODULE_RE = re.compile(r"([A-Z]{2,4}): (.*)\Z", re.S)
_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S")
BOM = "\ufeff"
ABORT_WINDOW_S = 60          # the lines of one aborted run come within a minute
VIAL_SLACK_S = 10            # a szVial this close before its run's start line is that run's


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
# v9.5.2: "TOP: RT=6.3" about once a second during a run: the minutes in the state (RUN,
# then POSTRUN again from 0); the first line at RUN still holds the last run's value
RT_RE = re.compile(r"RT=(\d{1,4}(?:\.\d{1,3})?)\s*\Z")
RT_FRESH_S = 2.0             # a reading this soon after the state changed is the last run's
STAGE_WORDS = {"NOTREADY": "Getting ready (GC not ready yet)", "RUN": "Data capture",
               "POSTRUN": "Post-run (processing the run)", "INJECTING": "Injecting",
               "INITIALIZING": "Starting up", "POWEROFF": "Powered off"}
RUN_LENGTHS_KEPT = 5
MAX_SEQ_RUNS = 50            # v10.3.2: runs observed in the current sequence/run (newest kept)
SEQON_RE = re.compile(r"Get _SEQUENCEON==(\d+(?:\.\d+)?)\s*\Z")
VIAL_RE = re.compile(r"szVial for LBK entry = (?:Vial )?(\d{1,4})\b")
DATA_RE = re.compile(r"StartStateMachine, load Data .* file (?:.*\\)?([^\\]+\.D)\\[^\\]+\.M\\?\s*\Z",
                     re.I)
DATA_DIR_RE = re.compile(
    r"StartStateMachine, load Data .* file (.+?)[\\/][^\\/]+\.D[\\/][^\\/]+\.M[\\/]?\s*\Z",
    re.I)
SEQ_METHOD_DIR_RE = re.compile(
    r"StartStateMachine, load Data .* file (.+?)[\\/][^\\/]+\.M[\\/]?\s*\Z",
    re.I)
RECENT_LINES_KEPT = 20
_FAULT_MISSING_VIAL_RE = re.compile(
    r"\b(?:missing\s+vial|vial\s+not\s+found|no\s+vial|vial\s+missing)\b", re.I)
_FAULT_ALS_RE = re.compile(
    r"\b(?:sampler\s+module|turret|syringe|injector\s+fault|als\s+error)\b", re.I)
_FAULT_DETECTOR_RE = re.compile(
    r"\b(?:flameout|flame\s+out|fid|detector)\b", re.I)
_FAULT_OVEN_FLOW_RE = re.compile(
    r"(?<![\\/])\b(?:oven|pressure|flow|temp(?:erature)?)\b(?![\\/])", re.I)


def classify_fault(recent_texts, cause, vial):
    """Classify an instrument abort's likely hardware cause from recent log line
    texts into a plain-English phrase, or None when no known fault matches."""
    if cause != "instrument" or not recent_texts:
        return None
    blob = "\n".join(str(t) for t in recent_texts if t)
    if not blob:
        return None
    if _FAULT_MISSING_VIAL_RE.search(blob):
        if vial is not None:
            return "Vial %d missing in autosampler tray" % vial
        return "Vial missing in autosampler tray"
    if _FAULT_ALS_RE.search(blob):
        return "Autosampler or syringe error"
    if _FAULT_DETECTOR_RE.search(blob):
        return "FID flameout or detector fault"
    if _FAULT_OVEN_FLOW_RE.search(blob):
        return "GC oven or carrier flow fault"
    return None
METHOD_RE = re.compile(r"WM_Method(?:Stored|Loaded) success: (.+\.M)\s*\Z")
INNER_METHODS = ("RUN.M", "DA.M", "ACQ.M")          # the copies inside a run's .D folder
SEQ_END_RE = re.compile(r"HandleEndPostSequence, bStopped=(\d)")
RUN_ERROR_RE = re.compile(r"HandleSeqRunDone RC_ERROR, bStopReq=(\d)")
DONEXT_RE = re.compile(r"HandleSeqDoNext, iSelectRunVial=(\d+)")
PAUSING_TEXT = "HandleGMPause PAUSESTATE1"       # v9.4: PauseSequence took (eSTAT_SequencePausing)
EDIT_COLLISION_TEXT = "there was an edit collision"  # v9.4: the table edited while it runs
RUN_DONE_PAUSED_RE = re.compile(r"HandleSeqRunDone, bStopReq=\d wOverStop=\d wPaused=1\b")
# GC-2 logs "ResumeSequence, bStopped=0 wPaused=0 wPauseState=2" at every sequence start:
# only wPaused=1 is the resume of a paused sequence
RESUME_RE = re.compile(r"ResumeSequence,\s+bStopped=\d wPaused=1 wPauseState=\d")
SEVERE = "ACQ_RUNREPLY_SEVEREERROR"


def facts(line):
    """The facts one ``Line`` states, as ``[(kind, value)]``:

    ``acq`` (ACQSTATUS, e.g. PRERUN; entering RUN is the injection:
    ``AcqSendIniInjMsg`` and ``ACQ_STA_INJECTOR`` are logged at start-up and
    on a method load too, so they are no fact), ``seq_on`` (0/1 from
    ``_SEQUENCEON``), ``vial``, ``data_file`` (the run's
    ``.D`` folder name), ``method`` (not the copies inside a ``.D``),
    ``seq_start`` (HandleGMStart: sequence valid), ``seq_end``
    (HandleEndPostSequence; True when
    ``bStopped=1``), ``stop_requested`` (a person pressed Stop or Abort:
    HandleGMStop / GM_ABORT; a ``bStopReq=1`` alone is also a normal end),
    ``cs_start`` (entering the message loop), ``cs_closing`` (WM_TOP_BYE, or
    WM_CLOSE calling the ClosePhx macro; a bare WM_CLOSE is a click that may
    not close) and ``cs_closed`` (DISP_MessageAll() left / end of PHOENIX
    Toplevel); ``severe_error`` (a run aborted by an instrument error:
    ``ACQ_RUNREPLY_SEVEREERROR``, as ``RunResult = …`` or a ``…, bAbortMethod``
    line), ``run_error`` (``HandleSeqRunDone RC_ERROR``; True when
    ``bStopReq=1``: the sequence engine ends), ``run_start`` (a run begins:
    True for a sequence's run, ``SeqStartMethodRun … normal seq found run``;
    False for a single run, ``ChkRunMethod``) and ``seq_running``
    (``HandleSeqDoNext, iSelectRunVial=n``, n >= 1: the next vial of a
    running sequence)."""
    if line.at is None:
        return []
    t, mod = line.text, line.module
    if SEVERE in t and (mod == "ACQ" or mod is None):
        return [("severe_error", None)]
    if mod == "TOP" and t.startswith("RT="):
        m = RT_RE.match(t)
        return [("rt", float(m.group(1)))] if m else []
    if mod == "ACQ":
        m = ACQ_RE.search(t)
        if m:
            return [("acq", m.group(1))]
        m = SEQON_RE.search(t)
        if m:
            return [("seq_on", 1 if float(m.group(1)) >= 0.5 else 0)]
        return []
    if mod == "TOP":
        m = VIAL_RE.search(t)
        if m:
            return [("vial", int(m.group(1)))]
        if t.strip() == "in ChkRunMethod":
            return [("run_start", False)]
        if t.startswith("entering application's message loop"):
            return [("cs_start", None)]
        if t.strip() in ("in WM_TOP_BYE", "in WM_CLOSE, calling ClosePhx macro"):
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
        m = SEQ_METHOD_DIR_RE.search(t)
        if m:
            cand = m.group(1)
            low = cand.lower()
            if (("\\data\\" in low or "/data/" in low)
                    and not (low.endswith("\\methods") or low.endswith("/methods")
                             or "\\temp" in low or "/temp" in low)):
                return [("data_dir", cand)]
        return []
    if mod == "SEQ":
        if t.startswith("HandleGMStart: sequence valid"):
            return [("seq_start", None)]
        m = SEQ_END_RE.match(t)
        if m:
            return [("seq_end", m.group(1) == "1")]
        if t.startswith("HandleGMStop, bStopReq=1") or t.startswith("SeqEngWndProc: GM_ABORT"):
            return [("stop_requested", None)]
        m = RUN_ERROR_RE.match(t)
        if m:
            return [("run_error", m.group(1) == "1")]
        if t.startswith("seqcmd_EditSeq") and EDIT_COLLISION_TEXT in t:
            return [("seq_edit_collision", None)]
        if RUN_DONE_PAUSED_RE.match(t):
            return [("seq_paused", None)]
        if t.startswith("SeqStartMethodRun, normal seq found run"):
            return [("run_start", True)]
        m = DONEXT_RE.match(t)
        if m and int(m.group(1)) >= 1:
            return [("seq_running", None)]
        if t.startswith(PAUSING_TEXT):
            return [("seq_pausing", None)]
        if RESUME_RE.match(t):
            return [("seq_resumed", None)]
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
    * ``{"kind": "abort", "at", "vial", "cause", "seq_stopped"}``: a run was
      aborted, by an instrument error (``cause`` "instrument") or by a person
      at the PC ("person": Stop, then RC_ERROR). Its lines (a minute at most)
      are one abort: raised at the RC_ERROR, or by ``flush_abort`` a minute
      after the first severe line when no RC_ERROR came (no sequence);
    * ``{"kind": "closed", "at"}``: a normal close finished (once a session;
      only after a ``cs_closing`` line, as other PHOENIX windows closing log
      the same last lines while the online session runs on).

    A sequence is on from ``HandleGMStart: sequence valid`` (or a
    ``_SEQUENCEON==1`` read while no sequence end was seen, or a line only a
    running sequence logs: SeqStartMethodRun's "normal seq found run",
    HandleSeqDoNext with a vial) until ``HandleEndPostSequence`` or
    ``_SEQUENCEON==0``. The vial is the run in progress's: cleared at a
    sequence's start and end and at each run's start, set by its szVial line. After an end, a
    ``_SEQUENCEON==1`` is ChemStation's stale read (GC-2 logs one right after
    the end) and is ignored until the next sequence starts; a ChemStation
    start ends any sequence the same way."""

    def __init__(self):
        self.acq_status = None
        self.acq_since = None
        self.sequence_on = None
        self.seq_since = None
        self._seq_latched = False
        self.stop_requested = False
        self.vial = None
        self.data_file = None
        self.data_file_at = None         # when its line was logged: a run's comes after its
                                         # injection on GC-2, so pair by time, never by "now"
        self.last_data_dir = None        # parent directory of the most recent .D folder in log
        self._recent_lines = collections.deque(maxlen=RECENT_LINES_KEPT)
        self._last_abort_recent = None
        self.method = None
        self.last_injection = None
        self.run_time_min = None         # v9.5.2: "TOP: RT=" (minutes in the state) ...
        self.run_time_at = None          # ... and when it was logged
        self.run_lengths = []            # the last runs' lengths (RUN to its end), minutes
        self.seq_injections = 0          # injections since the sequence on started
        self.seq_runs = []               # v10.3.2: [{line, vial, started_at, ended_at, data_file, state}]
        self._seq_run_n = 0
        self.started_at = None
        self.closing = False
        self.closed = False
        self.last_line_at = None
        self.pending_abort = None        # {"at", "vial"}: severe lines, no RC_ERROR yet
        self.pausing = False             # v9.4: "HandleGMPause PAUSESTATE1" until resumed/ended
        self.paused = False              # v9.4: a run done with wPaused=1, until resumed/ended
        self.edit_collisions = 0         # v9.4: "there was an edit collision" lines seen
        self._last_abort_at = None       # the RC_ERROR of the last abort (repeats are one)
        self._vial_at = None

    def _abort(self, at, vial, cause, seq_stopped):
        return {"kind": "abort", "at": at, "vial": vial, "cause": cause,
                "seq_stopped": seq_stopped}

    def flush_abort(self, now):
        """The pending abort as a change once a minute passed with no
        RC_ERROR (a run with no sequence), else []."""
        p = self.pending_abort
        if p is None or (now - p["at"]).total_seconds() <= ABORT_WINDOW_S:
            return []
        self.pending_abort = None
        self._last_abort_recent = p.get("recent")
        return [self._abort(p["at"], p["vial"], "instrument", False)]

    def _seq(self, on, at, out):
        was = self.sequence_on == 1
        self.sequence_on = 1 if on else 0
        if on and not was:
            self.seq_since = at
            self.seq_injections = 0
            out.append({"kind": "seq", "on": True, "at": at})
        elif not on:
            self.seq_since = None
            if was:
                out.append({"kind": "seq", "on": False, "at": at})

    # ── v9.5.2: what ChemStation is doing now, in plain words ────────────────
    def stage_words(self):
        """The stage: "Data capture", "Waiting for the GC to be ready", "Ready", …"""
        a = self.acq_status
        if a == "PRERUN":
            waiting = self.sequence_on == 1 and (
                self.last_injection is None or self.seq_since is None
                or self.last_injection < self.seq_since)
            return "Waiting for the GC to be ready" if waiting else "Ready"
        return STAGE_WORDS.get(a, a)

    def run_time(self):
        """Minutes into the run (or post-run) by ChemStation's own RT; 0 just after the
        state changed (that reading is the last run's); None outside RUN/POSTRUN."""
        if self.acq_status not in ("RUN", "POSTRUN") or self.acq_since is None:
            return None
        if self.run_time_at is None or (
                self.run_time_at - self.acq_since).total_seconds() < RT_FRESH_S:
            return 0.0
        return self.run_time_min

    def _close_run(self, at, state="ended"):
        if self.seq_runs and self.seq_runs[-1]["state"] == "running":
            self.seq_runs[-1]["state"] = state
            self.seq_runs[-1]["ended_at"] = at

    def seq_runs_block(self):
        """v10.3.2: runs observed in the active sequence or single run (newest MAX_SEQ_RUNS),
        serialized for the heartbeat block, or None when idle."""
        if not self.seq_runs or (self.sequence_on != 1
                                 and self.acq_status not in ("RUN", "POSTRUN", "INJECTING")):
            return None
        fmt = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%S") if dt is not None else None
        return [{"line": r["line"], "vial": r["vial"], "started_at": fmt(r["started_at"]),
                 "ended_at": fmt(r["ended_at"]), "data_file": r["data_file"],
                 "state": r["state"]} for r in self.seq_runs]

    def expected_run_min(self):
        """The median of this GC's last runs (RUN to its end), or None."""
        xs = sorted(self.run_lengths)
        if not xs:
            return None
        mid = len(xs) // 2
        return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2.0

    def feed(self, line):
        if line.text:
            self._recent_lines.append(line.text)
        if line.at is None:
            return []
        at = line.at
        prev_last, self.last_line_at = self.last_line_at, at
        out = []
        for kind, value in facts(line):
            if kind == "rt":
                self.run_time_min, self.run_time_at = value, at
            elif kind == "acq":
                if value != self.acq_status:
                    out.append({"kind": "state", "from": self.acq_status, "to": value, "at": at})
                    if self.acq_status == "RUN" and self.acq_since is not None:
                        length = (at - self.acq_since).total_seconds() / 60.0
                        if length >= 0.5:
                            self.run_lengths = (self.run_lengths + [length])[-RUN_LENGTHS_KEPT:]
                    self.acq_status, self.acq_since = value, at
                    if value == "RUN":
                        self._close_run(at, "ended")
                        self.last_injection = at         # the run started: injected
                        if self.sequence_on == 1:
                            self.seq_injections += 1
                            self._seq_run_n += 1
                        else:
                            self.seq_runs = []
                            self._seq_run_n = 1
                        self.seq_runs.append({
                            "line": self._seq_run_n, "vial": self.vial,
                            "started_at": at, "ended_at": None,
                            "data_file": None, "state": "running",
                        })
                        if len(self.seq_runs) > MAX_SEQ_RUNS:
                            self.seq_runs = self.seq_runs[-MAX_SEQ_RUNS:]
                    elif value not in ("RUN", "POSTRUN", "INJECTING"):
                        self._close_run(at, "ended")
            elif kind == "seq_on":
                if value == 0:
                    self._seq(False, at, out)
                elif not self._seq_latched:
                    self._seq(True, at, out)
            elif kind == "seq_pausing":
                self.pausing = True
            elif kind == "seq_paused":
                self.paused = True
            elif kind == "seq_edit_collision":
                self.edit_collisions += 1
            elif kind == "seq_resumed":
                self.pausing = self.paused = False
            elif kind == "seq_start":
                self.pausing = self.paused = False
                self._seq_latched = False
                self.stop_requested = False
                self.vial = None
                self.seq_runs = []
                self._seq_run_n = 0
                if self.sequence_on == 1:          # a new sequence: its own start time
                    self.seq_since = at
                self._seq(True, at, out)
            elif kind == "seq_end":
                self._close_run(at, "failed" if self.acq_status == "RUN" else "ended")
                self.pausing = self.paused = False
                self._seq_latched = True
                self._seq(False, at, out)
                self.vial = None
            elif kind in ("run_start", "seq_running"):
                if kind == "run_start" and (self._vial_at is None
                                            or (at - self._vial_at).total_seconds() > VIAL_SLACK_S):
                    self.vial = None                 # this run's szVial line follows (a remote
                                                     # run logs it just before: kept)
                if (kind == "seq_running" or value) and self.sequence_on != 1:
                    self._seq_latched = False        # only a running sequence logs these
                    self._seq(True, at, out)
            elif kind == "stop_requested":
                self.stop_requested = True
            elif kind == "severe_error":
                out.extend(self.flush_abort(at))
                last = self._last_abort_at
                just_raised = last is not None and (at - last).total_seconds() <= ABORT_WINDOW_S
                if self.pending_abort is None and not just_raised:
                    self.pending_abort = {"at": at, "vial": self.vial,
                                          "recent": list(self._recent_lines)}
            elif kind == "run_error":
                self._close_run(at, "failed")
                out.extend(self.flush_abort(at))
                p, self.pending_abort = self.pending_abort, None
                last = self._last_abort_at
                stopped = bool(value) and self.sequence_on == 1     # a sequence was running
                if p is not None:
                    self._last_abort_recent = list(p.get("recent") or ()) + list(self._recent_lines)
                    out.append(self._abort(p["at"], p["vial"], "instrument", stopped))
                elif last is None or (at - last).total_seconds() > ABORT_WINDOW_S:
                    cause = "person" if self.stop_requested else "instrument"
                    self._last_abort_recent = list(self._recent_lines) if cause == "instrument" else None
                    out.append(self._abort(at, self.vial, cause, stopped))
                self._last_abort_at = at
            elif kind == "vial":
                self.vial, self._vial_at = value, at
                if self.seq_runs and self.seq_runs[-1]["state"] == "running" \
                        and self.seq_runs[-1]["vial"] is None:
                    self.seq_runs[-1]["vial"] = value
            elif kind == "data_file":
                self.data_file, self.data_file_at = value, at
                dm = DATA_DIR_RE.search(line.text)
                if dm:
                    self.last_data_dir = dm.group(1)
                if self.seq_runs and self.last_injection is not None and at >= self.last_injection:
                    base = value[:-2] if value.upper().endswith(".D") else value
                    self.seq_runs[-1]["data_file"] = base
            elif kind == "data_dir":
                self.last_data_dir = value
            elif kind == "method":
                if value != self.method:
                    out.append({"kind": "method", "method": value, "at": at})
                self.method = value
            elif kind == "cs_start":
                if self.pending_abort is not None:           # raised before the session ends
                    p, self.pending_abort = self.pending_abort, None
                    self._last_abort_recent = p.get("recent")
                    out.append(self._abort(p["at"], p["vial"], "instrument", False))
                out.append({"kind": "start", "at": at, "had_session": prev_last is not None,
                            "prev_closing": self.closing, "prev_last": prev_last})
                self._seq(False, at, [])
                self._seq_latched = True
                self.acq_status = self.acq_since = None
                self.vial = self.data_file = self.data_file_at = self.method = None
                self.last_data_dir = None
                self._recent_lines.clear()
                self.seq_runs = []
                self._seq_run_n = 0
                self.stop_requested = False
                self.started_at = at
                self.closing = self.closed = False
            elif kind == "cs_closing":
                self.closing = True
            elif kind == "cs_closed":
                # only after WM_TOP_BYE / ClosePhx: other PHOENIX windows log
                # these lines too while the online session runs on
                if self.closing and not self.closed:
                    out.append({"kind": "closed", "at": at})
                    self.closed = True
        return out


# ── the reader (spec §24 "Reading rules") ───────────────────────────────────

LOG_NAME = "HPCORELOG-ONLINE.TXT"
MAX_READ = 2 * 1024 * 1024            # at most 2 MB a poll
TAIL_MAX = 8 * 1024 * 1024            # the start-up scan goes back at most this far
HEAD_BYTES = 128                      # the first line's start: a rotated file differs here
CRLF = b"\r\x00\n\x00"
_GENERIC_READ = 0x80000000
_SHARE_ALL = 0x1 | 0x2 | 0x4          # FILE_SHARE_READ | WRITE | DELETE
_OPEN_EXISTING = 3
_ATTR_NORMAL = 0x80


def _open_windows(path):
    """CreateFileW with read/write/delete sharing (ChemStation may rename the
    file while it is open here), wrapped as a binary file object."""
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = k32.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    handle = create(path, _GENERIC_READ, _SHARE_ALL, None, _OPEN_EXISTING, _ATTR_NORMAL, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        err = ctypes.get_last_error()
        if err in (2, 3):                         # file / path not found
            raise FileNotFoundError(2, "No such file", path)
        raise OSError(0, ctypes.FormatError(err), path, err)
    try:
        fd = msvcrt.open_osfhandle(handle, _os.O_RDONLY | getattr(_os, "O_BINARY", 0))
    except OSError:
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.CloseHandle(handle)
        raise
    return _os.fdopen(fd, "rb")


def open_shared(path):
    """The file opened read-only for one read; close it straight away."""
    if _sys.platform == "win32":
        return _open_windows(path)
    return open(path, "rb")


def _even_crlf(data, start=0, last=False):
    """Index of the first (or last) CRLF at an even index, or -1."""
    if last:
        i = data.rfind(CRLF)
        while i >= 0 and i % 2:
            i = data.rfind(CRLF, 0, i + 3)
        return i
    i = data.find(CRLF, start)
    while i >= 0 and i % 2:
        i = data.find(CRLF, i + 1)
    return i


def _head(fh):
    fh.seek(0)
    data = fh.read(HEAD_BYTES)
    i = _even_crlf(data)
    return data[:i] if i >= 0 else data


def _same_head(a, b):
    """Two first-line starts belong to the same file (one may still be partial)."""
    return a.startswith(b) or b.startswith(a)


def _size(fh):
    return _os.fstat(fh.fileno()).st_size


def lines_of(data):
    """Whole lines of UTF-16 LE bytes (BOM dropped) as ``[Line]``."""
    out = []
    for raw in decode(data).split("\r\n"):
        out.extend(parse_physical(raw))
    return out


def _has_state_and_sequence(lines):
    kinds = {f[0] for ln in lines for f in facts(ln)}
    return "acq" in kinds and bool(kinds & {"seq_on", "seq_start", "seq_end", "cs_start"})


class LogTail:
    """Reads ChemStation's log as it grows. ``start()`` scans the tail once
    (its lines are for the state, never for events) and raises
    FileNotFoundError when the file isn't there; ``poll()`` then returns the
    lines completed since. ``found`` is False after a read found no file."""

    def __init__(self, path, max_read=MAX_READ, tail_max=TAIL_MAX):
        self.path = str(path)
        self.max_read = max(4, int(max_read) // 2 * 2)
        self.tail_max = max(self.max_read, int(tail_max))
        self.offset = None
        self.head = None
        self.found = None

    def _open(self):
        try:
            fh = open_shared(self.path)
        except FileNotFoundError:
            self.found = False
            raise
        self.found = True
        return fh

    def start(self):
        with self._open() as fh:
            size = _size(fh)
            head = _head(fh)
            end = size - size % 2
            begin = end
            data = b""
            while True:
                # extend backwards by one piece, reading only what isn't read yet
                new_begin = max(0, begin - self.max_read, end - self.tail_max)
                new_begin -= new_begin % 2
                fh.seek(new_begin)
                data = fh.read(begin - new_begin) + data
                begin = new_begin
                skip = 0
                if begin > 0:
                    i = _even_crlf(data)
                    skip = i + 4 if i >= 0 else len(data)
                stop = _even_crlf(data, last=True)
                body = data[skip:stop + 4] if stop >= skip else b""
                lines = lines_of(body)
                if begin == 0 or end - begin >= self.tail_max or _has_state_and_sequence(lines):
                    break
        self.offset = begin + (stop + 4 if stop >= skip else skip)
        self.head = head
        return lines

    def poll(self):
        if self.offset is None:
            raise RuntimeError("LogTail.start() first")
        try:
            fh = self._open()
        except FileNotFoundError:
            return []
        out = []
        with fh:
            size = _size(fh)
            head = _head(fh)
            budget = self.max_read
            if size < self.offset or not _same_head(head, self.head):
                lines, used = self._finish_bak(budget)
                out.extend(lines)
                budget = max(0, budget - used)
                log.info("ChemStation started a new log (%d line(s) finished from the old one)",
                         len(lines))
                self.offset, self.head = 0, head
            elif len(head) > len(self.head):
                self.head = head                      # the first line has been completed
            if budget:
                fh.seek(self.offset)
                data = fh.read(min(budget, max(0, size - self.offset)))
                stop = _even_crlf(data, last=True)
                if stop >= 0:
                    out.extend(lines_of(data[:stop + 4]))
                    self.offset += stop + 4
                elif len(data) >= self.max_read:
                    log.warning("ChemStation's log has a line over %d bytes; skipped", len(data))
                    self.offset += len(data)
        return out

    def _finish_bak(self, budget):
        """The newest ``<log>.bak*`` from the old offset (when it is at least
        that long and starts like the old file): ``(lines, bytes read)``."""
        baks = sorted(_glob.glob(_glob.escape(self.path) + ".bak*"))
        if not baks or not budget:
            return [], 0
        try:
            with open_shared(baks[-1]) as fh:
                size = _size(fh)
                if size < self.offset or not _same_head(_head(fh), self.head):
                    return [], 0
                fh.seek(self.offset)
                data = fh.read(min(budget, size - self.offset))
        except OSError as exc:
            log.warning("could not finish %s: %s", baks[-1], exc)
            return [], 0
        stop = _even_crlf(data, last=True)
        if size - self.offset > len(data):
            log.warning("%s: %d byte(s) left unread after the rotation", baks[-1],
                        size - self.offset - len(data))
        return (lines_of(data[:stop + 4]) if stop >= 0 else []), len(data)


# ── where the log is, and whether ChemStation runs ─────────────────────────

FALLBACK_INSTPATH = "C:\\Chem32\\%d\\"
CHEMMAIN = "chemmain.exe"


def _pcs_keys(instrument, ini_path=None, env=None):
    from . import probe
    path = ini_path or probe.chemstation_ini_path(env)
    return probe.pcs_sections(path).get(int(instrument), {})


def log_path(instrument=1, ini_path=None, env=None):
    """``<_INSTPATH$>TEMP\\HPCORELOG-ONLINE.TXT`` from ChemStation.ini's
    ``[PCS,<n>]`` (UTF-16, UTF-8 or ANSI), else ``C:\\Chem32\\<n>\\TEMP\\``."""
    import ntpath
    base = (_pcs_keys(instrument, ini_path, env).get("_instpath$") or "").strip()
    if not base:
        base = FALLBACK_INSTPATH % int(instrument)
    return ntpath.join(base, "TEMP", LOG_NAME)


def methods_path(instrument=1, ini_path=None, env=None):
    """ChemStation's method folder (v9.3, spec §26): ``_METHPATH$`` from
    ChemStation.ini's ``[PCS,<n>]``, else ``<_INSTPATH$>METHODS``, else
    ``C:\\Chem32\\<n>\\METHODS`` (the base ``log_path`` falls back to)."""
    import ntpath
    keys = _pcs_keys(instrument, ini_path, env)
    path = (keys.get("_methpath$") or "").strip()
    if path:
        return path
    base = (keys.get("_instpath$") or "").strip() or FALLBACK_INSTPATH % int(instrument)
    return ntpath.join(base, "METHODS")


def data_path(instrument=1, ini_path=None, env=None):
    """ChemStation's data folder: ``_DATAPATH$`` from ChemStation.ini's
    ``[PCS,<n>]``, else ``<_INSTPATH$>DATA``, else ``C:\\Chem32\\<n>\\DATA``."""
    import ntpath
    keys = _pcs_keys(instrument, ini_path, env)
    path = (keys.get("_datapath$") or "").strip()
    if path:
        return path
    base = (keys.get("_instpath$") or "").strip() or FALLBACK_INSTPATH % int(instrument)
    return ntpath.join(base, "DATA")


def inst_name(instrument=1, ini_path=None, env=None):
    """ChemStation's own name for the GC (``InstName``), or None."""
    name = (_pcs_keys(instrument, ini_path, env).get("instname") or "").strip()
    return name or None


def _windows_process_names():
    """Every process's exe name (lower case) from a Toolhelp32 snapshot: the
    snapshot handle only, never a handle to any process."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    snap_fn = k32.CreateToolhelp32Snapshot
    snap_fn.argtypes = (wintypes.DWORD, wintypes.DWORD)
    snap_fn.restype = wintypes.HANDLE
    first, nxt, close = k32.Process32FirstW, k32.Process32NextW, k32.CloseHandle
    first.argtypes = nxt.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    first.restype = nxt.restype = wintypes.BOOL
    close.argtypes = (wintypes.HANDLE,)
    snap = snap_fn(0x2, 0)                               # TH32CS_SNAPPROCESS
    if snap is None or snap == wintypes.HANDLE(-1).value:
        return None
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        names = set()
        ok = first(snap, ctypes.byref(entry))
        while ok:
            names.add(entry.szExeFile.lower())
            ok = nxt(snap, ctypes.byref(entry))
        return names or None
    finally:
        close(snap)


WER_DIRS = ("ReportArchive", "ReportQueue")
WER_PREFIX = "appcrash_chemmain.exe_"


def wer_roots(env=None):
    """Windows Error Reporting's two report folders under %ProgramData%."""
    import ntpath
    env = _os.environ if env is None else env
    base = env.get("ProgramData") or env.get("ALLUSERSPROFILE") or "C:\\ProgramData"
    return [ntpath.join(base, "Microsoft", "Windows", "WER", d) for d in WER_DIRS]


def chemstation_crashed(since, roots=None):
    """True when Windows recorded a ChemMain.exe crash (an
    ``AppCrash_ChemMain.exe_*`` folder in WER's ReportArchive or
    ReportQueue) modified at or after ``since`` (clock seconds); False when
    none; None when neither folder can be listed. Only the folders are
    listed: nothing in them is opened."""
    listed = False
    for root in (roots if roots is not None else wer_roots()):
        try:
            with _os.scandir(root) as it:
                listed = True
                for e in it:
                    if not e.name.lower().startswith(WER_PREFIX):
                        continue
                    try:
                        if e.is_dir() and e.stat().st_mtime >= since:
                            return True
                    except OSError:
                        continue
        except OSError:
            continue
    return False if listed else None


def process_names():
    """The running processes' exe names (lower case), or None when the list
    can't be read (and always None off Windows)."""
    if _sys.platform != "win32":
        return None
    return _windows_process_names()


def chemstation_running(names=None):
    """True/False: ChemMain.exe is in the process list; None when the list
    could not be read."""
    try:
        found = (names or process_names)()
    except (OSError, ValueError, AttributeError) as exc:
        log.warning("could not list processes: %s", exc)
        return None
    if found is None:
        return None
    return CHEMMAIN in found


# ── the read-only check (python -m gc_agent.chemstation.corelog) ───────────

def iter_lines(path, chunk=MAX_READ):
    """Every line of a log file, oldest first, read ``chunk`` bytes at a time."""
    rest = b""
    offset = 0
    while True:
        with open_shared(path) as fh:
            fh.seek(offset)
            data = fh.read(chunk)
        if not data:
            break
        offset += len(data)
        data = rest + data
        stop = _even_crlf(data, last=True)
        if stop < 0:
            rest = data
            continue
        rest = data[stop + 4:]
        for ln in lines_of(data[:stop + 4]):
            yield ln
    if rest:
        for ln in lines_of(rest):
            yield ln


def _first_time(path):
    for ln in iter_lines(path, chunk=4096):
        if ln.at is not None:
            return ln.at
    return datetime.max


def _when(text):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError("not a time: %r (use YYYY-MM-DD [HH:MM[:SS]])" % text)


def _event_line(e):
    t = e["at"].strftime("%Y-%m-%d %H:%M:%S")
    if e["kind"] == "state":
        what = "%s -> %s" % (e["from"] or "-", e["to"])
    elif e["kind"] == "method-loaded":
        what = e["method"]
    else:
        what = e["detail"] or ""
    mark = "!!" if e["kind"] in ("stuck", "error", "cs-closed") else "  "
    return "%s %s %-13s %s" % (mark, t, e["kind"], what)


def replay(paths, start=None, end=None, stuck_minutes=10, out=None, events_only=False):
    """Replay log files through the rules (oldest file first); print the
    timeline (or only the problems) between ``start`` and ``end``; return the
    problem events. Reads only."""
    from . import logrules
    out = out or _sys.stdout
    rules = logrules.Rules(stuck_minutes=stuck_minutes)
    problems, counts, n = [], collections.Counter(), 0
    for path in sorted(paths, key=_first_time):
        for ln in iter_lines(path):
            if end is not None and ln.at is not None and ln.at > end:
                break
            n += 1
            for e in rules.feed([ln]):
                if start is not None and e["at"] < start:
                    continue
                counts[e["kind"]] += 1
                if e["kind"] in ("stuck", "error", "cs-closed"):
                    problems.append(e)
                if not events_only or e["kind"] in ("stuck", "error", "cs-closed"):
                    out.write(_event_line(e) + "\n")
    if end is not None:
        for e in rules.tick(end):
            if start is None or e["at"] >= start:
                problems.append(e)
                counts[e["kind"]] += 1
                out.write(_event_line(e) + "\n")
    out.write("%d line(s); %s\n" % (n, ", ".join("%s %d" % kv for kv in sorted(counts.items()))
                                     or "no events"))
    out.write("%d problem event(s) (stuck, error, cs-closed)\n" % len(problems))
    return problems


def now_report(instrument=1, path=None, ini_path=None, out=None, stuck_minutes=10):
    """The current state from the live log, as the heartbeat would send it."""
    import json
    from . import logrules
    out = out or _sys.stdout
    path = path or log_path(instrument, ini_path)
    out.write("log: %s\n" % path)
    rules = logrules.Rules(stuck_minutes=stuck_minutes)
    found = True
    try:
        rules.warm(LogTail(path).start(), now=datetime.now())
    except FileNotFoundError:
        found = False
    rules.process(chemstation_running(), datetime.now())
    block = rules.block(log_found=found, inst_name=inst_name(instrument, ini_path),
                        control_enabled=False, polled_at=datetime.now())
    out.write(json.dumps(block, indent=2, sort_keys=True) + "\n")
    st = rules.state
    if found and st.acq_status:
        ready = (" (Ready: no sequence)" if st.acq_status == "PRERUN" and st.sequence_on != 1
                 else "")
        out.write("ChemStation %s since %s%s; sequence %s\n" % (
            st.acq_status, st.acq_since, ready,
            {1: "on", 0: "off"}.get(st.sequence_on, "not known")))
    if found:
        out.write(("ChemStation started at %s" % st.started_at.strftime("%Y-%m-%d %H:%M:%S")
                   if st.started_at else "ChemStation started: not in the log's tail")
                  + ("; last injection at %s\n" % st.last_injection.strftime("%Y-%m-%d %H:%M:%S")
                     if st.last_injection else "; no injection in the log's tail\n"))
    return 0 if found else 2


def main(argv=None, out=None):
    import argparse
    ap = argparse.ArgumentParser(
        prog="python -m gc_agent.chemstation.corelog",
        description="Read ChemStation's own log (read only: it never writes and never talks "
                    "to ChemStation).")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", nargs="+", metavar="FILE",
                      help="replay these log files (the current one and its .bak files)")
    mode.add_argument("--now", action="store_true", help="the current state from the live log")
    ap.add_argument("--from", dest="start", default=None, help="print from YYYY-MM-DD [HH:MM]")
    ap.add_argument("--to", dest="end", default=None, help="stop at YYYY-MM-DD [HH:MM]")
    ap.add_argument("--events", action="store_true", help="print only stuck/error/cs-closed")
    ap.add_argument("--stuck-minutes", type=int, default=10, help="PRERUN limit (default 10)")
    ap.add_argument("--instrument", type=int, default=1, help="ChemStation instrument (--now)")
    ap.add_argument("--path", default=None, help="the log file (--now; default from the ini)")
    ap.add_argument("--ini", default=None, help="ChemStation.ini (--now; default %%WINDIR%%)")
    a = ap.parse_args(argv)
    out = out or _sys.stdout
    try:
        start = _when(a.start) if a.start else None
        end = _when(a.end) if a.end else None
    except ValueError as exc:
        ap.error(str(exc))
    if a.now:
        return now_report(a.instrument, a.path, a.ini, out, a.stuck_minutes)
    missing = [p for p in a.replay if not _os.path.isfile(p)]
    if missing:
        out.write("not found: %s\n" % ", ".join(missing))
        return 2
    replay(a.replay, start, end, a.stuck_minutes, out, a.events)
    return 0


if __name__ == "__main__":
    _sys.exit(main())
