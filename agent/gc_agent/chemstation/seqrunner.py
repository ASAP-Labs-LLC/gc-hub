"""The table runner (v9.4, spec §27 "How the hub's sequences run"): the hub's
sequence runs as ChemStation's own sequence, driven through the command line
(``cmdline``) and watched through ChemStation's log (``logrules``). No DDE.

* **Start.** With an active hub sequence and no table of its own in
  ChemStation, it asks ``/next`` (``table: true``). Only a well-formed go
  starts anything: its run plus the hub's ``table`` (the runs after it the
  hub approved) are written into ``_SEQUENCE[1]`` "SeqTable1" and read back
  (``seqtable``; any difference: the go run is refused, nothing runs), then
  ``RunSequence``. Refused first: consent off at the PC, ChemStation's name
  not the hub's, a sequence or run already going in ChemStation, no box.
* **Rows.** Each injection in the log is the table's next row (its vial must
  match, else the row is ``unknown`` and ChemStation is paused): ``running``,
  then ``ended`` when the log leaves RUN/POSTRUN; an abort in the log is
  ``failed``. Reports go through the outbox.
* **QC hold.** When a QC row's run starts and rows follow it,
  ``PauseSequence`` (ChemStation stops after that run; no hub needed). Once
  it ended and ChemStation has sat ready for ``SETTLE_S`` with no next run
  (paused: the log has no line of its own for it), the runner asks ``/next``: a go for exactly the next row with the
  same rest is ``ResumeSequence``; another go ends the paused sequence
  (``StopMethod``) and writes the new table; hold stays paused (a failed QC:
  QC only); stop is ``StopMethod``.
* **The hub's pause** (the heartbeat's ``cs_sequence`` state paused, or no
  sequence) is ``PauseSequence`` at once; then as after a QC.
* **Abort** (a control request) is ``StopMethod``; the row in progress is
  then ``failed``. ``wake`` asks at once; ``load-method`` is refused (each
  row carries its method).
* **ChemStation's sequence ending early** (stopped at the PC) refuses the
  next row and stops asking: the runner never restarts it by itself.
* **Restart.** The table is kept in the ledger; a restarted agent reports
  the row in progress ``unknown``, pauses ChemStation's sequence and asks
  with ``restarted`` (the hub pauses for a person)."""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime

from .. import util
from ..client import NetworkError, unreachable
from . import cmdbuild as cb
from . import logrules, seqtable
from .cmdline import CONSENT_LOST, CmdError
from .runner import check_run, parse_next

log = logging.getLogger("gc_agent.chemstation.seqrunner")

KV = "cs_table"
HOLD_ASK_S = 5
BACKOFF_START = 5
BACKOFF_MAX = 60
NEXT_TIMEOUT = 10
START_WAIT_S = 120
SETTLE_S = 30            # ready this long after the held run, with no next run: paused
READY = ("PRERUN", "STANDBY")
RUNNING = ("RUN", "POSTRUN", "INJECTING")
CONSENT_OFF = "remote control is off at this PC (tray: Allow remote control)"
STOPPED_AT_PC = "ChemStation's sequence was stopped at the PC before this run"
OPS = ("wake", "abort", "load-method")
RID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")


def parse_table(j, go_run):
    """The hub's ``table`` after ``go_run``: a list of well-formed runs with
    no repeated id or data file ([] when absent), else None (start nothing)."""
    raw = j.get("table") if isinstance(j, dict) else None
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > cb.MAX_ROWS - 1:
        return None
    ids, files, out = {go_run["id"]}, {go_run["data_file"].casefold()}, []
    for r in raw:
        if check_run(r) or r["id"] in ids or r["data_file"].casefold() in files:
            return None
        ids.add(r["id"])
        files.add(r["data_file"].casefold())
        out.append(dict(r))
    return out


def _same_rows(a, b):
    keys = ("id", "vial", "name", "kind", "method", "data_file")
    return len(a) == len(b) and all(all(x[k] == y[k] for k in keys) for x, y in zip(a, b))


def _iso(dt):
    return dt.isoformat() if isinstance(dt, datetime) else None


class SeqRunner:
    def __init__(self, outbox, ledger, client_fn, cmd, consent_fn, block_fn, inst_name_fn,
                 clock=time.time, next_timeout=NEXT_TIMEOUT, request_heartbeat=None):
        self.outbox, self.ledger = outbox, ledger
        self.client_fn, self.cmd = client_fn, cmd
        self.consent_fn, self.block_fn, self.inst_name_fn = consent_fn, block_fn, inst_name_fn
        self.clock, self.next_timeout = clock, next_timeout
        self.request_heartbeat = request_heartbeat
        self.seq_id = None
        self.seq_state = None
        self.stopped_seq = None
        self.restarted = True
        self.next_ask = 0.0
        self.backoff = 0
        self.hub_unreachable = False
        self.starts_held = False
        self.pending = None              # a go waiting for ChemStation's paused sequence to end
        self.last_answer = None
        self._recovered = False
        raw = ledger.get_kv(KV)
        self.t = json.loads(raw) if raw else None

    # ── from the heartbeat and the bridge ────────────────────────────────
    def set_sequence(self, seq_id, state=None):
        """The heartbeat's cs_sequence: its id (None: no active sequence) and
        state (``paused`` pauses ChemStation's table; anything else, or a hub
        that sends none, is running)."""
        if seq_id != self.seq_id:
            self.seq_id, self.next_ask, self.backoff = seq_id, 0.0, 0
            if seq_id is None:
                self.stopped_seq = None
        self.seq_state = state if seq_id is not None else None

    def note_try(self, cls):
        self.hub_unreachable = cls == "unreachable"

    def busy(self):
        return self.t is not None

    def hold_starts(self, on):
        self.starts_held = bool(on)

    def run_block(self):
        t = self.t
        if t is None:
            return None
        if t["in_run"] and t["injected"]:
            return {"id": t["rows"][t["injected"] - 1]["id"], "state": "running"}
        if t.get("expect") is not None:
            return {"id": t["expect"], "state": "starting"}
        return None

    def _save(self):
        self.ledger.set_kv(KV, json.dumps(self.t) if self.t is not None else "")

    # ── reports ──────────────────────────────────────────────────────────
    def _report(self, run, state, error=None):
        body = {"state": state, "at": util.local_iso(self.clock()), "data_file": run["data_file"],
                "error": error, "status_after": self.block_fn(),
                "offline": bool(self.hub_unreachable)}
        self.outbox.add_run_report(run["id"], body)
        log.log(logging.INFO if state in ("started", "running", "ended") else logging.WARNING,
                "run %d (%s): %s%s", run["id"], run["data_file"], state,
                (" (%s)" % error) if error else "")

    def _type(self, cmd):
        """Type one command; False (logged) when it could not be."""
        try:
            self.cmd.send(cmd)
            return True
        except CmdError as exc:
            log.warning("could not type %s: %s", cmd.text, exc.reason)
            return False

    # ── one pass (the log bridge's thread) ───────────────────────────────
    def step(self, st, events=()):
        """One pass with the log's state (``logrules.Rules().state``) and the
        events this pass raised."""
        now = self.clock()
        if not self._recovered:
            self._recover(st)
        if self.t is None:
            if self.pending is not None:
                self._start_pending(st, now)
            else:
                self._maybe_ask(st, now)
            return
        self._watch(st, events, now)

    def _recover(self, st):
        self._recovered = True
        t, self.t = self.t, None
        self._save()
        if t is None:
            return
        if t["in_run"] and t["injected"]:
            self._report(t["rows"][t["injected"] - 1], "unknown",
                         "the agent restarted while this run was in progress")
        elif t.get("expect") is not None:
            row = next((r for r in t["rows"] if r["id"] == t["expect"]), None)
            if row is not None:
                self._report(row, "unknown", "the agent restarted before this run started")
        if st.sequence_on == 1:
            log.warning("the agent restarted while ChemStation ran the hub's table: pausing it")
            self._type(cb.pause_sequence())

    # ── asking the hub ───────────────────────────────────────────────────
    def _back_off(self, now, why):
        self.backoff = BACKOFF_START if not self.backoff else min(self.backoff * 2, BACKOFF_MAX)
        self.next_ask = now + self.backoff
        log.info("asking the hub again in %d s (%s)", self.backoff, why)

    def _ask(self, seq, now):
        """POST /next: ``(decision, run, table)`` or None (unreachable, bad, not now)."""
        client = self.client_fn()
        if client is None or now < self.next_ask:
            return None
        if self.outbox.deliver(client) > 0:
            return None
        body = {"restarted": self.restarted, "status": self.block_fn(), "table": True}
        try:
            resp = client.cs_next(seq, body, timeout=self.next_timeout)
        except NetworkError as exc:
            self.hub_unreachable = True
            self._back_off(now, "network error: %s" % exc)
            return None
        if unreachable(resp):
            self.hub_unreachable = True
            self._back_off(now, "HTTP %d, the hub is unreachable" % resp.status)
            return None
        self.hub_unreachable = False
        if resp.status == 200:
            self.restarted = False
        decision, run, why = parse_next(resp)
        self.last_answer = (decision, why)
        table = parse_table(resp.json, run) if decision == "go" else []
        if decision == "go" and table is None:
            decision, why = "bad", "go with a bad table"
        if decision == "bad":
            log.warning("sequence %s: starting nothing (%s)", seq, why)
            self._back_off(now, why)
            return None
        self.backoff = 0
        self.next_ask = now + HOLD_ASK_S
        return decision, run, table

    def _maybe_ask(self, st, now):
        seq = self.seq_id
        if seq is None or seq == self.stopped_seq or self.starts_held:
            return
        got = self._ask(seq, now)
        if got is None:
            return
        decision, run, table = got
        if decision == "go":
            self._start(st, seq, run, table, now)
        elif decision == "stop":
            self.stopped_seq = seq
            log.info("the hub said stop for sequence %s", seq)

    # ── starting a table ─────────────────────────────────────────────────
    def _refusal(self, st, run):
        if not self.consent_fn():
            return CONSENT_OFF
        inst = self.inst_name_fn()
        if not isinstance(inst, str) or inst.strip().casefold() != \
                run["instrument_name"].strip().casefold():
            return ("ChemStation's instrument is %r, the hub sent %r"
                    % (inst, run["instrument_name"]))
        if st.sequence_on == 1 or st.acq_status in RUNNING:
            return ("ChemStation is already running something (a run, or a sequence that is "
                    "on or paused); stop it at the PC or with Abort first")
        state, why = self.cmd.status()
        return None if state == "ok" else why

    def _start(self, st, seq, run, table, now):
        why = self._refusal(st, run)
        if why:
            return self._report(run, "refused", why)
        try:
            seqtable.write_and_check(self.cmd, [run] + table)
        except seqtable.TableError as exc:
            return self._report(run, "refused", exc.reason)
        if not self.consent_fn():
            return self._report(run, "refused", CONSENT_LOST)
        try:
            self.cmd.send(cb.run_sequence())
        except CmdError as exc:
            return self._report(run, "refused", "RunSequence was not taken: %s" % exc.reason)
        self.t = {"seq": seq, "rows": [run] + table, "injected": 0, "in_run": False,
                  "seq_seen": False, "since": now, "pause_sent": False, "stopping": False,
                  "last_inj": _iso(st.last_injection), "expect": run["id"], "aborted_by": None,
                  "broken": False}
        self._save()
        self._report(run, "started")
        log.info("sequence %s: ChemStation runs the hub's table of %d row(s)", seq,
                 len(self.t["rows"]))

    def _start_pending(self, st, now):
        seq, run, table, since = self.pending
        if st.sequence_on == 1 and now - since < START_WAIT_S:
            return                                   # the paused sequence is still ending
        self.pending = None
        self._start(st, seq, run, table, now)

    # ── watching ChemStation run the table ───────────────────────────────
    def _row(self, i):
        return self.t["rows"][i]

    def _pause(self, why):
        t = self.t
        if t["pause_sent"]:
            return
        if self._type(cb.pause_sequence()):
            t["pause_sent"] = True
            self._save()
            log.info("sequence %s: ChemStation pauses after this run (%s)", t["seq"], why)

    def _end_row(self, state, error=None):
        t = self.t
        if not (t["in_run"] and t["injected"]):
            return
        t["in_run"] = False
        self._save()
        self._report(self._row(t["injected"] - 1), state, error)

    def _watch(self, st, events, now):
        t = self.t
        if not t["seq_seen"]:
            if st.sequence_on == 1:
                t["seq_seen"] = True
                self._save()
            elif now - t["since"] > START_WAIT_S:
                self._report(self._row(0), "failed", "ChemStation did not start the sequence "
                                                     "within %d s" % START_WAIT_S)
                self.t = None
                return self._save()
            else:
                return
        for e in events:
            if e.get("kind") == "error" and t["in_run"] and str(e.get("detail") or "").startswith(
                    (logrules.ABORT_INSTRUMENT, logrules.ABORT_PERSON)):
                why = e["detail"]
                if t.get("aborted_by"):
                    why = "aborted (%s)" % t["aborted_by"]
                self._end_row("failed", why)
            elif e.get("kind") == "cs-closed":
                if t["in_run"]:
                    self._end_row("unknown", "ChemStation closed during the run")
                self.t = None
                return self._save()
        inj = _iso(st.last_injection)
        if inj is not None and inj != t["last_inj"] and (t["last_inj"] is None
                                                          or inj > t["last_inj"]):
            t["last_inj"] = inj
            self._injected(st)
        if t["in_run"] and st.acq_status not in RUNNING and st.acq_since is not None \
                and _iso(st.acq_since) >= t["last_inj"]:
            self._end_row("ended")
        if (self.seq_id != t["seq"] or self.seq_state == "paused") and not t["stopping"]:
            self._pause("the hub paused the sequence" if self.seq_state == "paused"
                        else "the hub's sequence is no longer active")
        if st.sequence_on != 1:
            return self._ended(st)
        if t["pause_sent"] and not t["in_run"] and 0 < t["injected"] < len(t["rows"]) \
                and not t["stopping"] and self._settled(st, now):
            self._paused(st, now)

    @staticmethod
    def _settled(st, now):
        """Ready for SETTLE_S with no next run: ChemStation took the pause (the
        log has no line of its own for a paused sequence)."""
        if st.acq_status not in READY or st.acq_since is None:
            return False
        return (datetime.fromtimestamp(now) - st.acq_since).total_seconds() >= SETTLE_S

    def _injected(self, st):
        t = self.t
        if t["in_run"]:
            self._end_row("ended")                      # its end was missed between polls
        k = t["injected"]
        if k >= len(t["rows"]) or t["broken"]:
            log.warning("ChemStation started a run the hub's table does not have")
            return self._pause("a run the table does not have")
        row = self._row(k)
        t["injected"], t["in_run"], t["expect"] = k + 1, True, None
        self._save()
        if st.vial is not None and st.vial != row["vial"]:
            t["broken"], t["in_run"] = True, False
            self._save()
            self._report(row, "unknown", "ChemStation injected vial %d; this row is vial %d"
                         % (st.vial, row["vial"]))
            return self._pause("the vial was not the table's")
        self._report(row, "running")
        if row["kind"] == "qc" and k + 1 < len(t["rows"]):
            self._pause("a QC run started; the hub judges it before the next run")

    def _ended(self, st):
        """ChemStation's sequence is off: done, stopped by us, or stopped at the PC."""
        t = self.t
        if t["in_run"]:
            if t.get("aborted_by"):
                self._end_row("failed", "aborted (%s)" % t["aborted_by"])
            elif st.acq_status == "RUN":
                self._end_row("failed", "ChemStation's sequence stopped during the run")
            else:
                self._end_row("ended")
        if t["injected"] < len(t["rows"]) and not t["stopping"] and not t["broken"]:
            self._report(self._row(t["injected"]), "refused", STOPPED_AT_PC)
            self.stopped_seq = t["seq"]
        log.info("sequence %s: ChemStation's sequence is off", t["seq"])
        self.t = None
        self._save()
        self.next_ask = 0.0

    def _paused(self, st, now):
        """ChemStation stopped after a QC (or the hub's pause): ask the hub."""
        t = self.t
        if self.starts_held:
            return
        got = self._ask(t["seq"], now)
        if got is None:
            return
        decision, run, table = got
        if decision == "hold":
            return
        rest = t["rows"][t["injected"]:]
        if decision == "go" and _same_rows([run] + table, rest):
            if not self.consent_fn():
                return self._report(run, "refused", CONSENT_OFF)
            if self._type(cb.resume_sequence()):
                t["pause_sent"], t["expect"] = False, run["id"]
                self._save()
                log.info("sequence %s: the hub said go; ChemStation resumes", t["seq"])
            return
        if decision == "go":
            self.pending = (t["seq"], run, table, now)
        else:
            self.stopped_seq = t["seq"]
        if self._type(cb.stop_method()):
            t["stopping"] = True
            self._save()

    # ── control requests (the control long-poll) ─────────────────────────
    def handle_request(self, req):
        """wake, abort or load-method: ignored, not-accepted, refused, done or sent."""
        if not isinstance(req, dict) or not isinstance(req.get("id"), str) \
                or not RID_RE.fullmatch(req["id"]):
            return "ignored"
        rid, op, args = req["id"], req.get("op"), req.get("args")
        by = req.get("issued_by")
        by = by[:100] if isinstance(by, str) and by.strip() else "the hub"
        if op not in OPS or (args not in (None, {}) and op != "load-method"):
            return self._final(rid, "refused", error="unknown op or bad arguments")
        if op == "load-method":
            return self._final(rid, "refused", error="each row of ChemStation's sequence table "
                                                     "carries its own method")
        if op == "wake":
            if not self._accept(rid):
                return "not-accepted"
            self.stopped_seq, self.next_ask, self.backoff = None, 0.0, 0
            if self.request_heartbeat is not None:
                self.request_heartbeat()
            return self._final(rid, "done", detail="asking the hub for the next run")
        self.pending = None
        if not self.consent_fn():
            return self._final(rid, "refused", error=CONSENT_OFF)
        if not self._accept(rid):
            return "not-accepted"
        if self.t is not None:
            self.t["aborted_by"], self.t["stopping"] = by, True
            self._save()
        try:
            self.cmd.send(cb.stop_method())
        except CmdError as exc:
            return self._final(rid, "failed", error="StopMethod was not taken: %s" % exc.reason)
        self._final(rid, "done", detail="StopMethod typed in ChemStation's command line")
        return "sent"

    def _accept(self, rid):
        client = self.client_fn()
        if client is None:
            return False
        try:
            r = client.cs_control_report(rid, {"state": "accepted", "detail": None,
                                               "error": None, "status_after": None})
        except NetworkError as exc:
            log.warning("request %s: the hub did not confirm it (%s); not running it", rid, exc)
            return False
        return r.status == 200

    def _final(self, rid, state, detail=None, error=None):
        self.outbox.add_control_report(rid, {"state": state, "detail": detail, "error": error,
                                             "status_after": self.block_fn()})
        return state
