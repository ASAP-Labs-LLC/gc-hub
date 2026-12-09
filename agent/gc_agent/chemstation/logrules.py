"""The log bridge's rules (v9.1, spec §24 "States and stuck rules" and
"Heartbeat block"): ChemStation's log -> the events and the heartbeat block
the hub already knows (master §5), so its run page, alerts and timeline work
unchanged. Pure: times are the PC's naive local datetimes, nothing is read
or written here (``corelog`` reads, ``logbridge`` sends).

Stuck, during a sequence only (measured on GC-2, 988 runs, 2026-06..12):
RUN over 25 min, POSTRUN over 10, NOTREADY over 15, PRERUN over
``stuck_minutes`` (the hub's setting, default 10). The time counts from the
later of entering the state and the sequence starting. With no sequence on,
PRERUN is Ready and NOTREADY is idle and not ready: never stuck. ERROR for
over 1 minute is an ``error`` (the brief ERROR blips around state changes are
not). A run aborted by an instrument error (``ACQ_RUNREPLY_SEVEREERROR``,
``HandleSeqRunDone RC_ERROR``) is an ``error`` ("A run was stopped by an
instrument error (vial 37); the sequence stopped"), and so is a run a person
stopped at the PC, worded so ("A run was stopped at the PC"; the hub sends
no alert for that one). One event per occurrence. This replaces the DDE poller's
``not_ready()`` rule, which would raise a false "stuck" after every sequence.

ChemStation closing raises ``cs-closed`` once per session: from the process
list (ChemMain.exe gone: "ChemStation crashed" when Windows recorded a crash
report, else "was closed" after the log's normal shutdown lines, else
"closed unexpectedly"), from the log's normal close when there is no
process list (a replay), or, when neither saw it, from the next start line
("closed unexpectedly", with the last line before it). A replay has no process list,
so a crash mid-sequence shows as a closure, never as stuck: deadlines are
checked at each line's time, and a start line ends the old session first.

Events are ``{"at", "kind", "from", "to", "method", "data_file", "detail"}``
with ``at`` a naive local datetime; kinds ``state``, ``method-loaded``,
``stuck``, ``error``, ``cs-closed``."""
from __future__ import annotations

import time
from datetime import datetime

from . import corelog, ops
from .bridge import BLOCK_KEYS

LIMIT_MINUTES = {"RUN": 25, "POSTRUN": 10, "NOTREADY": 15}       # PRERUN: stuck_minutes
STUCK_DEFAULT = 10
STUCK_RANGE = (2, 120)                                           # cs_settings' own bounds
ERROR_SECONDS = 60
RUNNING_STATES = ("RUN", "POSTRUN", "INJECTING")
WAITING_STATES = ("PRERUN", "NOTREADY")
# v9.5: the GC Hub macro's state (v9.4's command-line keys are gone)
LOG_BLOCK_KEYS = BLOCK_KEYS + ("detail", "macro", "macro_detail", "macro_version",
                                # v9.5.2: what ChemStation is doing now (corelog)
                                "stage", "run_time_min", "run_time_at", "expected_run_min",
                                "vial", "seq_line",
                                # v10.2 / v10.3.2: PC-started runs and observed run history
                                "pc_run", "pc_data_file", "seq_runs",
                                # v10.4: active .S sequence table, injector/ALS info & method timings
                                "seq_table", "als_info", "method_timings")
MAX_TEXT = 200
CLOSED_NORMAL = "ChemStation was closed"
CLOSED_UNEXPECTED = "ChemStation closed unexpectedly"
CRASHED = "ChemStation crashed"
NO_LOG = "ChemStation's log isn't there"
NOT_RUNNING = "ChemStation is not running"
ABORT_INSTRUMENT = "A run was stopped by an instrument error"
ABORT_PERSON = "A run was stopped at the PC"
# v10.2: a sequence that came on this soon after a RunSequence the agent typed may be the
# agent's own late start (the runner gives up after 120 s): whose it is isn't known
LATE_START_S = 600.0
TYPED_SLACK_S = 5.0          # the log's line can't come before the agent typed RunSequence


def local_epoch(dt):
    """A naive local datetime as seconds, daylight saving decided by the
    system (``time.mktime`` with isdst=-1): elapsed times across a DST
    change come out right in a replay."""
    return time.mktime(dt.timetuple()) + dt.microsecond / 1e6


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S") if dt is not None else None


def pc_run(st, ours, typed_at=None, seq_t=None):
    """v10.2 / v10.3.2: what ChemStation runs that was started at the GC, not by the hub:
    "sequence" (a sequence on that the agent is not following), "run" (a single run in
    RUN/POSTRUN/INJECTING with no sequence on that the agent is not following), or None
    (idle; the hub's own: ``ours`` True; or not known: ``ours`` None, or the sequence came
    on within LATE_START_S of a RunSequence the agent typed, ``typed_at``, ``seq_t``: the
    agent's clock). The agent's own state decides, never a data-file name."""
    if ours is not False:
        return None
    if st.sequence_on == 1 and st.seq_since is not None:
        if typed_at is not None and seq_t is not None and \
                -TYPED_SLACK_S <= seq_t - typed_at <= LATE_START_S:
            return None
        return "sequence"
    if st.sequence_on != 1 and st.acq_status in RUNNING_STATES:
        return "run"
    return None


def pc_data_file(st):
    """The run in progress's own data file (no ".D"), once ChemStation's log names it: at or
    after the run's injection (and, for a sequence, an injection after the sequence started);
    else None (GC-2 names a run's file near its end, so until then the name in the log is
    the run before's)."""
    at, inj, since = st.data_file_at, st.last_injection, st.seq_since
    name = st.data_file
    if not name or at is None or inj is None or at < inj:
        return None
    if st.sequence_on == 1:
        if since is None or inj < since:
            return None
    elif st.acq_status not in RUNNING_STATES:
        return None
    return name[:-2] if name.upper().endswith(".D") else name


def event(at, kind, frm=None, to=None, method=None, data_file=None, detail=None):
    return {"at": at, "kind": kind, "from": frm, "to": to, "method": method,
            "data_file": data_file, "detail": detail}


class Rules:
    def __init__(self, stuck_minutes=STUCK_DEFAULT):
        self.state = corelog.LogState()
        self.stuck_minutes = STUCK_DEFAULT
        self.set_stuck_minutes(stuck_minutes)
        self.cs_running = None          # the process list: True, False or None (not known)
        self._process_known = False     # the last process list could be read
        self._running_next = False      # live: a start line; running from the next line
        self._done = set()              # occurrences raised (or over before the agent started)
        self._closed_reported = False   # this ChemStation session's closure was raised
        # seconds (no DST) when the current state and sequence began: live, when
        # the agent received the line; in a replay, the line's time (local_epoch)
        self._acq_t = self._seq_t = None

    def set_stuck_minutes(self, minutes):
        """The hub's ``stuck_minutes`` (a whole number 2-120); anything else is ignored."""
        if (isinstance(minutes, int) and not isinstance(minutes, bool)
                and STUCK_RANGE[0] <= minutes <= STUCK_RANGE[1]):
            self.stuck_minutes = minutes

    # ── the occurrence the clock is running for ──────────────────────────
    def _acq_start(self):
        st = self.state
        return self._acq_t if self._acq_t is not None else local_epoch(st.acq_since)

    def _seq_start(self):
        st = self.state
        return self._seq_t if self._seq_t is not None else local_epoch(st.seq_since)

    def seq_started_t(self):
        """When the sequence on came on, in the agent's seconds (live: when the line was
        received; a replay: the line's own time), or None with no sequence on."""
        return self._seq_start() if self.state.seq_since is not None else None

    def _occurrence(self):
        """``(key, deadline in seconds, event)`` for the stuck or error clock
        now running, or None. The event's ``at`` is the deadline as local time."""
        st = self.state
        acq = st.acq_status
        if acq is None or st.acq_since is None or st.closing:
            return None
        if acq == "ERROR":
            deadline = self._acq_start() + ERROR_SECONDS
            return (("error", st.acq_since), deadline,
                    event(datetime.fromtimestamp(deadline), "error", to=acq, method=st.method,
                          data_file=st.data_file, detail="ChemStation in ERROR for over 1 min"))
        if st.sequence_on != 1 or st.seq_since is None:
            return None
        minutes = self.stuck_minutes if acq == "PRERUN" else LIMIT_MINUTES.get(acq)
        if minutes is None:
            return None
        deadline = max(self._acq_start(), self._seq_start()) + minutes * 60
        detail = "%s for over %d min during a sequence" % (acq, minutes)
        if st.vial is not None:
            detail += " (vial %d)" % st.vial
        return (("stuck", acq, st.acq_since, st.seq_since, minutes), deadline,
                event(datetime.fromtimestamp(deadline), "stuck", to=acq, method=st.method,
                      data_file=st.data_file, detail=detail))

    def tick(self, now, t=None):
        """The stuck or error event whose deadline passed by ``now`` (once),
        unless ChemStation is known to be closed; and an abort with no
        RC_ERROR a minute on. ``t``: now in the agent's seconds (live);
        else ``now`` converted DST-aware (a replay)."""
        out = self._changes(self.state.flush_abort(now))
        if self.cs_running is False:
            return out
        occ = self._occurrence()
        now_t = t if t is not None else local_epoch(now)
        if occ is None or occ[0] in self._done or now_t <= occ[1]:
            return out
        self._done.add(occ[0])
        return out + [occ[2]]

    # ── lines ────────────────────────────────────────────────────────────
    def feed(self, lines, t=None):
        """Live (or replayed) lines -> events, in order. Before each line the
        clocks are checked at its time; a start line first ends the old
        session (``cs-closed`` unless already raised). ``t``: when the agent
        received them (live, its seconds); None in a replay (each line's own
        time, converted DST-aware)."""
        out = []
        st = self.state
        for ln in lines:
            if ln.at is None:
                continue
            lt = t if t is not None else local_epoch(ln.at)
            starting = any(f[0] == "cs_start" for f in corelog.facts(ln))
            if self._running_next and not starting:
                self.cs_running, self._running_next = True, False
            if not starting:
                out.extend(self.tick(ln.at, t=lt))
            acq_before, seq_before = st.acq_since, st.seq_since
            out.extend(self._changes(st.feed(ln)))
            if st.acq_since != acq_before:
                self._acq_t = lt if st.acq_since is not None else None
            if st.seq_since != seq_before:
                self._seq_t = lt if st.seq_since is not None else None
        return out

    def _changes(self, changes):
        st = self.state
        out = []
        for c in changes:
            kind = c["kind"]
            if kind == "state":
                out.append(event(c["at"], "state", frm=c["from"], to=c["to"], method=st.method,
                                 data_file=st.data_file))
            elif kind == "method":
                out.append(event(c["at"], "method-loaded", method=c["method"]))
            elif kind == "abort":
                detail = ABORT_INSTRUMENT if c["cause"] == "instrument" else ABORT_PERSON
                if c["vial"] is not None:
                    detail += " (vial %d)" % c["vial"]
                if c["seq_stopped"]:
                    detail += "; the sequence stopped"
                if c["cause"] == "instrument":
                    recent = getattr(st, "_last_abort_recent", None)
                    if recent is None:
                        recent = getattr(st, "_recent_lines", ())
                    st._last_abort_recent = None
                    fault = corelog.classify_fault(recent, c["cause"], c["vial"])
                    if fault:
                        detail += ": " + fault
                out.append(event(c["at"], "error", to=st.acq_status, method=st.method,
                                 data_file=st.data_file, detail=detail))
            elif kind == "closed":
                # with a readable process list the process check says it (it can see a
                # crash Windows recorded; GC-2 crashed during closes); a replay, or a PC
                # whose list can't be read, has the log's word
                if not self._process_known:
                    out.extend(self._closed(c["at"], normal=True))
            elif kind == "start":
                if c["had_session"] and not self._closed_reported:
                    # timed at the old session's last line, not at the start
                    last, at = c["prev_last"], c["at"]
                    fmt = "%H:%M:%S" if last.date() == at.date() else "%Y-%m-%d %H:%M:%S"
                    detail = CLOSED_NORMAL if c["prev_closing"] else (
                        "%s (seen when it started again at %s)" % (CLOSED_UNEXPECTED,
                                                                   at.strftime(fmt)))
                    out.append(event(last, "cs-closed", detail=detail))
                self._closed_reported = False
                self._running_next = self._process_known    # a replay never marks it
        return out

    def _closed(self, at, normal, crashed=False):
        if self._closed_reported:
            return []
        self._closed_reported = True
        detail = CRASHED if crashed else CLOSED_NORMAL if normal else CLOSED_UNEXPECTED
        return [event(at, "cs-closed", detail=detail)]

    def warm(self, lines, now, t=None):
        """The start-up tail: learn the state, raise nothing, and count a
        clock already past its deadline at ``now`` (or a session already
        closed) as raised. The tail's times are converted DST-aware."""
        for ln in lines:
            self.state.feed(ln)
        self.state.pending_abort = None          # an abort before the start raises nothing
        self.state._last_abort_recent = None
        st = self.state
        self._acq_t = local_epoch(st.acq_since) if st.acq_since is not None else None
        self._seq_t = local_epoch(st.seq_since) if st.seq_since is not None else None
        occ = self._occurrence()
        if occ is not None and (t if t is not None else local_epoch(now)) > occ[1]:
            self._done.add(occ[0])
        self._closed_reported = self.state.closed

    # ── the process list ─────────────────────────────────────────────────
    def process(self, running, now, crashed=None):
        """The process list's answer (True/False, None when it could not be
        read). ChemMain.exe gone after it was seen running raises
        ``cs-closed`` (once a session): "ChemStation crashed" when Windows
        recorded a crash (``crashed``), else "was closed" after the log's
        normal shutdown lines, else "closed unexpectedly"."""
        if running is None:
            self._process_known = False
            return []
        self._process_known = True
        was, self.cs_running = self.cs_running, running
        if running is False and was is None:
            # closed before this agent watched (an agent restart): the agent
            # before it, or nobody, saw it close; the next start line is no news
            self._closed_reported = True
        if running or was is not True:
            return []
        return self._closed(now, normal=self.state.closing, crashed=bool(crashed))

    # ── the heartbeat block (master §5 + detail) ─────────────────────────
    def block(self, log_found, inst_name, control_enabled, polled_at, ours=None,
              typed_at=None, seq_table=None, als_info=None, method_timings=None):
        """The heartbeat block. v10.2: ``ours`` (the agent follows the sequence on: True; not:
        False; None: not said, so nothing is claimed) and ``typed_at`` (the agent's last
        RunSequence, its clock) give ``pc_run`` / ``pc_data_file``."""
        st = self.state
        b = dict.fromkeys(LOG_BLOCK_KEYS)
        b["service"] = "log"
        b["inst_name"] = inst_name
        b["control_enabled"] = bool(control_enabled)
        b["abort_supported"] = ops.supported("abort")
        b["vial_supported"] = ops.supported("run-vial")
        b["polled_at"] = _iso(polled_at)
        if not log_found:
            b["bridge"], b["detail"] = "no-chemstation", NO_LOG
        elif self.cs_running is False:
            b["bridge"], b["detail"] = "no-chemstation", NOT_RUNNING
        else:
            acq = st.acq_status
            b["bridge"] = "ok"
            b["acq_status"] = acq
            b["acq_status_since"] = _iso(st.acq_since)
            b["sequence_on"] = st.sequence_on
            if acq is not None:
                b["method_on"] = 1 if (acq in RUNNING_STATES or (acq in WAITING_STATES
                                                                 and st.sequence_on == 1)) else 0
            b["method"] = st.method
            b["data_file"] = st.data_file
            # v9.5.2: the stage in plain words, ChemStation's run time and when it was read,
            # the run it is likely to be (the median of the last ones), the vial, the line
            b["stage"] = st.stage_words()
            b["run_time_min"] = st.run_time()
            b["run_time_at"] = _iso(st.run_time_at) if b["run_time_min"] else None
            exp = (method_timings.get("run_min")
                   if isinstance(method_timings, dict) and method_timings.get("run_min")
                   else st.expected_run_min())
            b["expected_run_min"] = round(exp, 2) if exp is not None else None
            b["vial"] = st.vial
            b["seq_line"] = st.seq_injections if st.sequence_on == 1 and st.seq_injections else None
            # v10.2 / v10.3.2: PC-started runs and runs observed in the active sequence/run
            b["pc_run"] = pc_run(st, ours, typed_at=typed_at, seq_t=self.seq_started_t())
            b["pc_data_file"] = pc_data_file(st) if b["pc_run"] else None
            b["seq_runs"] = st.seq_runs_block()
            b["seq_table"] = seq_table
            b["als_info"] = als_info
            b["method_timings"] = method_timings
        for k, v in b.items():
            if isinstance(v, str):
                b[k] = v[:MAX_TEXT]
        return b
