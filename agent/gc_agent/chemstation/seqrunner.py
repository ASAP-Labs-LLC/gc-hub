"""The table runner (v9.4, spec §27; the coordinator's ruling: blocks, as
D17's lease): the hub's sequence runs as ChemStation's own sequence, one
block at a time, driven through the GC Hub macro (``macrolink``; v9.4's
command line is gone) and watched
through ChemStation's log (``logrules``). No DDE.

* **A block** is the hub's go run and the runs after it up to and including
  the next QC (``table``, cut there here too; a QC go runs alone). With no
  table of its own in ChemStation, an active hub sequence, and ChemStation's
  sequence off, the runner asks ``/next`` (``table: true``). Only a
  well-formed go writes anything: the block goes into ``_SEQUENCE[1]``
  "SeqTable1" and is read back (``seqtable``; any difference: the go run is
  refused, nothing runs), then ``RunSequence``. Refused first: consent off
  at the PC, ChemStation's name not the hub's, a sequence or run already
  going in ChemStation, no box.
* **Rows.** Each injection in the log is the block's next row (its vial must
  match, else the row is ``unknown`` and the block is stopped): ``running``,
  then ``ended`` when the log leaves RUN/POSTRUN; an abort in the log is
  ``failed``. Reports go through the outbox.
* **After the QC** ChemStation stops by itself: the table ends there, so
  nothing runs past an unjudged QC even with the agent or the hub gone. Once
  the log shows the sequence off the runner asks ``/next`` again: a go (the
  QC passed) writes the next block into the idle table; hold starts nothing.
* **The hub's pause** (or no active sequence): ``PauseSequence`` while a run
  is in progress, then ``StopMethod`` once it ended (between runs at once):
  the rest of the block is dropped from ChemStation and comes back as the
  next block when the hub resumes. **Abort** (a control request) is
  ``StopMethod``; the row in progress is then ``failed``. ``wake`` asks at
  once; ``load-method`` is refused (each row carries its method).
* **ChemStation's sequence ending early** (stopped at the PC) refuses the
  next row and stops asking: the runner never restarts it by itself.
* **Restart.** The block is kept in the ledger; a restarted agent reports
  the row in progress ``unknown``, stops ChemStation's block after the run
  in progress, and asks with ``restarted`` (the hub pauses for a person)."""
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
from .cmderrors import CONSENT_OFF as CONSENT_LOST, CmdError, NotTaken
from .phase0 import _dialog_phrase, _open_dialog
from .runner import check_run, parse_next

log = logging.getLogger("gc_agent.chemstation.seqrunner")

KV = "cs_table"
KV_LAST = "cs_table_last"      # the last block the agent wrote: its rows and column kinds
KV_LAST_META = "cs_table_last_meta"  # the last block's hub seq id and run metadata (for re-attach)
KV_ABORT = "cs_abort_watch"    # an abort being watched, so a restart can say so
KV_CLEAR = "cs_table_clear"    # the hub's rows left in ChemStation's table, to empty later
KV_TYPED = "cs_run_typed_at"   # v10.2: when the agent last typed RunSequence (its clock)
KV_CLEAN_UPDATE = "cs_clean_update_restart"  # v10.5: planned self-update between blocks (resume, don't pause)
CLEAR_RETRY_S = 60.0           # ...tried at most this often (the quick-check of b890030)
TEARDOWN_WAIT_S = 45.0         # v10.5: wait for ChemStation CP post-sequence teardown (_SequenceOn 1->0)
TEARDOWN_RETRY_S = 5.0         # v10.5: poll pending clear this often during post-sequence teardown
ABORT_RESTARTED = ("unknown: the agent restarted while it watched this abort (StopMethod was "
                   "typed): check ChemStation at the PC")
HOLD_ASK_S = 5
BACKOFF_START = 5
BACKOFF_MAX = 60
NEXT_TIMEOUT = 10
START_WAIT_S = 180             # v10.5: base wait for ChemStation to start after RunSequence
START_WAIT_BUSY_S = 600        # v10.5: extended wait when ChemStation is actively cooling/preparing (NOTREADY/PRERUN)
# GC-1 (2026-12-08, 6890 classic driver, SIMDISTB.M) runs a 2.00-min hardware POSTRUN
# (~137 s with teardown) after StopMethod: wait 5 min before retrying StopMethod.
STOP_WAIT_S = 300        # StopMethod: the log must show it stopped by then
STOP_DIALOG_CHECK_S = 15.0  # check for a blocking ChemStation modal prompt this soon after StopMethod
STOP_TRIES = 3           # round 3, B6: then a person is asked and nothing more is typed
ALS_WAIT_S = 60.0           # v9.5.2: an abort waits this long after the injection (phase0's)
ABORT_WAIT_S = STOP_WAIT_S * STOP_TRIES + 30     # an abort's report waits for every try
STOP_STUCK = ("StopMethod was typed %d times and ChemStation's log still shows its sequence on: "
              "stop it at the PC; the agent types nothing more for this block")
STOP_DIALOG_STUCK = ("ChemStation has a prompt open at the PC (%s): answer it so the stop can "
                     "finish; the agent types nothing more for this block")
PAUSE_RECHECK_S = 30     # PauseSequence not seen taken: tried again after this
UNSURE = ("the GC Hub macro took it but didn't answer in time, so ChemStation may or may not "
          "have taken %s")
RUNNING = ("RUN", "POSTRUN", "INJECTING")
CONSENT_OFF = CONSENT_LOST                # one wording: cmderrors.CONSENT_OFF
STOPPED_AT_PC = "ChemStation's sequence was stopped at the PC before this run"
ABORTED_GAP = ("aborted from the hub (%s) between the block's runs: ChemStation's sequence "
               "stopped before this run; nothing more ran")
EDITED = ("someone edited ChemStation's sequence table while the hub's block ran (its log: "
          "an edit collision): the block was stopped after the run in progress; nothing more ran")
NOT_HUBS = ("ChemStation isn't running the hub's sequence: a run started at the PC is stopped "
            "at the PC, never from the hub; nothing was sent")
# v9.5.2 (Ryan read the old words as an error): the rule, said as the rule
SOMEONES = ("ChemStation's sequence table still holds a sequence the hub didn't write: the hub "
            "never writes over it. Empty it from the hub (a copy is kept) or at the PC, then "
            "resume; nothing was written")
# v10.2 (Ryan: "it says paused but a local sequence is running"): the refusal of a go while
# a sequence started at the GC runs, said as that (the agent's own state says whose it is)
PC_SEQUENCE = ("ChemStation is running a sequence started at the GC (%s): the hub writes "
               "nothing while it runs; retry it once that sequence has ended; nothing was "
               "written")
PC_RUN = ("ChemStation is running a run started at the GC (%s): the hub writes "
          "nothing while it runs; retry it once that run has ended; nothing was "
          "written")
HUBS_LEFT = ("the hub's own unfinished rows are still in ChemStation's table (left when %s%s): "
             "the agent empties them once nothing is open at the PC and no sequence is on; "
             "nothing was written")


def _pc_now(st):
    """"vial 39, Data capture": what the log says of the sequence started at the GC."""
    parts = []
    if st.vial is not None:
        parts.append("vial %d" % st.vial)
    stage = st.stage_words()
    if stage:
        parts.append(stage)
    return ", ".join(parts) or "its log shows it on"


def _was(why):
    """A pending clear's reason, said as when the rows were left: "the Sequence Table
    window was open" (never as if it still were), else the reason as it is."""
    m = re.match(r"(.+?) is open at the PC: close it first\Z", why or "")
    return "%s was open" % m.group(1) if m else (why or "an earlier block")
OPS = ("wake", "abort", "load-method", "write-table")
WRITE_ARGS = frozenset(("seq_id", "rev"))      # v10.5: "Send table only"
# v10.5: the words of a "Send table only" (write-table) the agent didn't do
WRITE_BUSY = "the hub's block is running on this GC: nothing was written"
WRITE_PHASE0 = "a phase-0 step is running on this GC: nothing was written"
WRITE_NO_LOG = "ChemStation's log hasn't been read yet on this PC: nothing was written"
WRITE_OTHER_SEQ = "the hub's active sequence on this GC is %s, not %s: nothing was written"
WRITE_NOT_SENT = ("the hub has no table waiting to be sent for this sequence (it was resumed, "
                  "re-sent or edited meanwhile): nothing was written")
WRITE_CHANGED = ("the sequence's runs changed since the table was asked for: nothing was "
                 "written; send it again")
WRITE_BAD = "the hub's table wasn't well formed (%s): nothing was written"
WRITE_NO_HUB = "the hub didn't answer (%s): nothing was written"
PC_SENT_MISSED = ("ChemStation ran it from the sent table (Run pressed at the PC) before the agent "
                  "was following it: check its result")
WRITE_REFUSED = "the hub didn't send the table (%s): nothing was written"
RID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")


def parse_table(j, go_run):
    """The hub's ``table`` after ``go_run``: well-formed runs with no repeated
    id or data file, cut after the first QC ([] when absent, and for a QC
    go: a QC runs alone), else None (start nothing)."""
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
    if go_run["kind"] == "qc":
        return []
    qc = next((i for i, r in enumerate(out) if r["kind"] == "qc"), None)
    return out if qc is None else out[:qc + 1]


def _iso(dt):
    return dt.isoformat() if isinstance(dt, datetime) else None


class SeqRunner:
    clear_why = None             # why the last _clear left the table (a window open), else None
    _clear_next = 0.0            # the next try of a pending clear (the runner's clock)
    _clear_warned = False        # its "not emptying" warning was said once already
    others_busy_fn = None        # v10.5: a phase-0 step in hand (logbridge): no write-table
    _st = None                   # v10.5: the log's state at the last pass (write-table's checks)

    def __init__(self, outbox, ledger, client_fn, cmd, consent_fn, block_fn, inst_name_fn,
                 clock=time.time, next_timeout=NEXT_TIMEOUT, request_heartbeat=None,
                 consent_why_fn=None, dialog_fn=None, pc_fn=None):
        self.outbox, self.ledger = outbox, ledger
        self.abort_wait_s = ALS_WAIT_S          # the hub's abort_wait_s (logbridge)
        self.client_fn, self.cmd = client_fn, cmd
        self.consent_fn, self.block_fn, self.inst_name_fn = consent_fn, block_fn, inst_name_fn
        self.clock, self.next_timeout = clock, next_timeout
        self.request_heartbeat = request_heartbeat
        self.consent_why_fn = consent_why_fn     # v9.5: the real cause (the macro, then the tray)
        self.dialog_fn = dialog_fn or _open_dialog
        self.pc_fn = pc_fn                       # v10.2: "sequence" while one started at the GC runs
        self.seq_id = None
        self.seq_state = None
        self.seq_rev = None
        self.stopped_seq = None
        self.restarted = True
        self.next_ask = 0.0
        self.backoff = 0
        self.hub_unreachable = False
        self.starts_held = False
        self.last_answer = None
        self._recovered = False
        self._busy_io = False           # v10.5: table write or clear in flight (updater waits)
        self._teardown_until = 0.0      # v10.5: hold next /next ask during CP post-sequence teardown
        self._abort_watch = None          # an abort waiting for the log to show it stopped
        raw = ledger.get_kv(KV)
        self.t = json.loads(raw) if raw else None
        typed = ledger.get_kv(KV_TYPED)
        try:
            self._typed_at = float(typed) if typed else None
        except ValueError:
            self._typed_at = None

    @property
    def run_typed_at(self):
        """v10.2: when the agent last typed RunSequence (its clock; kept across a restart), so
        a late start of its own block is never called a sequence started at the GC."""
        return self._typed_at

    @run_typed_at.setter
    def run_typed_at(self, at):
        self._typed_at = at
        self.ledger.set_kv(KV_TYPED, repr(float(at)) if at is not None else "")

    @property
    def abort_watch(self):
        return self._abort_watch

    @abort_watch.setter
    def abort_watch(self, w):                  # round 3, B5: kept in the ledger
        self._abort_watch = w
        self.ledger.set_kv(KV_ABORT, json.dumps(w) if w is not None else "")

    # ── from the heartbeat and the bridge ────────────────────────────────
    def set_sequence(self, seq_id, state=None, rev=None):
        """The heartbeat's cs_sequence: its id (None: no active sequence),
        state (``paused`` pauses ChemStation's table; anything else, or a hub
        that sends none, is running), and optional ``rev`` (a change mid-block
        drains the current block after the run in progress)."""
        if seq_id != self.seq_id:
            self.seq_id, self.next_ask, self.backoff = seq_id, 0.0, 0
            if seq_id is None:
                self.stopped_seq = None
        self.seq_state = state if seq_id is not None else None
        self.seq_rev = rev if seq_id is not None else None

    def note_try(self, cls):
        self.hub_unreachable = cls == "unreachable"

    def busy(self):
        """ChemStation runs the hub's block or table I/O (write/clear) is in flight
        (round 3, B6: not once it has given up on a stop: that waits for a person, never
        for the self-update)."""
        return (self.t is not None and not self.t.get("stop_stuck")) or self._busy_io

    def mark_clean_update_restart(self):
        """v10.5: record that the agent is exiting for a planned self-update between
        blocks (nothing in flight), so the updated process continues without pausing."""
        if self.t is None:
            self.ledger.set_kv(KV_CLEAN_UPDATE, json.dumps({"at": self.clock()}))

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
    def _report(self, run, state, error=None, table=None):
        body = {"state": state, "at": util.local_iso(self.clock()), "data_file": run["data_file"],
                "error": error, "status_after": self.block_fn(),
                "offline": bool(self.hub_unreachable)}
        if table is not None:
            body["table"] = table           # v9.5.2: what someone's table holds, for the hub
        self.outbox.add_run_report(run["id"], body)
        log.log(logging.INFO if state in ("started", "running", "ended") else logging.WARNING,
                "run %d (%s): %s%s", run["id"], run["data_file"], state,
                (" (%s)" % error) if error else "")

    def _type(self, cmd):
        """Send one command: "taken", "unsure" (review fix 6: NotTaken, the macro
        took it but didn't answer; it may have run, the log decides) or None (nothing was
        typed; logged)."""
        try:
            self.cmd.send(cmd)
            return "taken"
        except NotTaken as exc:
            log.warning("%s: %s; ChemStation's log decides", cmd.text, exc.reason)
            return "unsure"
        except CmdError as exc:
            log.warning("could not type %s: %s", cmd.text, exc.reason)
            return None

    # ── one pass (the log bridge's thread) ───────────────────────────────
    def step(self, st, events=(), seq_table=None):
        """One pass with the log's state (``logrules.Rules().state``), the
        events this pass raised, and the optional active ``.S`` ``seq_table``."""
        now = self.clock()
        self._st = st
        if not self._recovered:
            self._recover(st, now)
        if (self.t is None and st.sequence_on == 1 and self.seq_id is not None
                and self.seq_state in ("running", "paused")):
            # v10.5: paused only for a "Send table only" block started at the PC (below)
            self._maybe_reattach(st, now, seq_table=seq_table)
        if self.t is not None:
            self._abort_queue(st, now)           # v9.5.2: a queued abort, once its time comes
            q = (self.t or {}).get("abort_queued")
            self._watch(st, events, now)
            if q and self.t is None:
                self._final(q["rid"], "done", detail="ChemStation's sequence ended before the "
                                                     "abort was due: nothing more runs")
            self._abort_check(st, now)
            return
        self._abort_check(st, now)
        if self.t is None:
            self._retry_clear(st)
            self._maybe_ask(st, now)

    def _recover(self, st, now):
        """Spec §5 Restart: the row in progress is unknown; a block still on in
        ChemStation is stopped after the run in progress (a drain)."""
        self._recovered = True
        self._recover_abort()
        raw_clean = self.ledger.get_kv(KV_CLEAN_UPDATE)
        if raw_clean:
            self.ledger.set_kv(KV_CLEAN_UPDATE, "")
        t, self.t = self.t, None
        self._save()
        if t is None:
            if raw_clean and st.sequence_on != 1 and st.acq_status not in RUNNING:
                self.restarted = False
                log.info("clean self-update restart: continuing sequence without pausing")
            return
        if t.get("in_run") and t.get("injected"):
            self._report(t["rows"][t["injected"] - 1], "unknown",
                         "the agent restarted while this run was in progress")
        elif t.get("expect") is not None:
            row = next((r for r in t["rows"] if r["id"] == t["expect"]), None)
            if row is not None:
                self._report(row, "unknown", "the agent restarted before this run started")
        later = _iso(st.last_injection)
        if later is not None and (t.get("last_inj") is None or later > t["last_inj"]):
            # ChemStation injected while the agent was down: the block's later rows may have run
            for row in t["rows"][t.get("injected", 0):]:
                if row["id"] != t.get("expect"):
                    self._report(row, "unknown", "ChemStation may have run it while the agent "
                                                 "was down")
        if st.sequence_on == 1:
            log.warning("the agent restarted while ChemStation ran the hub's block: stopping it "
                        "after the run in progress")
            self.t = {"seq": t.get("seq"), "rows": [], "injected": 0, "in_run": False,
                      "seq_seen": True, "since": now, "pause_sent": False, "stopping": False,
                      "last_inj": _iso(st.last_injection), "expect": None, "aborted_by": None,
                      "broken": False, "drain": True,
                      "collisions": getattr(st, "edit_collisions", 0)}
            if t.get("stop_stuck"):
                # a stop already given up on: still nothing typed (B6), a person decides
                self.t.update(stop_stuck=True, stopping=True, pause_sent=True,
                              stop_tries=t.get("stop_tries") or STOP_TRIES)
            if t.get("abort_queued"):
                # the review of 32cb3c6: an abort waiting for the autosampler still goes, at
                # its time (or at once once the run is over)
                self.t["abort_queued"] = t["abort_queued"]
            self._save()
        elif t.get("abort_queued"):
            self._final(t["abort_queued"]["rid"], "done", detail=(
                "ChemStation's sequence had ended when the agent restarted: nothing more runs"))

    def _recover_abort(self):
        """An abort watched when the agent stopped: reported unknown (once, before
        any new request can set a watch)."""
        if getattr(self, "_abort_recovered", False):
            return
        self._abort_recovered = True
        raw = self.ledger.get_kv(KV_ABORT)
        if not raw:
            return
        try:
            w = json.loads(raw)
        except ValueError:
            w = None
        self.abort_watch = None
        if isinstance(w, dict) and isinstance(w.get("rid"), str):
            log.warning("the agent restarted while it watched abort %s", w["rid"])
            self._final(w["rid"], "failed", error=ABORT_RESTARTED)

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
        next_rev = resp.json.get("rev") if isinstance(resp.json, dict) else None
        self._ask_rev = next_rev if isinstance(next_rev, str) and next_rev else None
        if self._ask_rev is not None:
            self.seq_rev = self._ask_rev
        self.backoff = 0
        self.next_ask = now + HOLD_ASK_S
        return decision, run, table

    def _maybe_ask(self, st, now):
        seq = self.seq_id
        if seq is None or seq == self.stopped_seq or self.starts_held:
            return
        if now < self._teardown_until and self._pending() is not None:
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
    def _consent_words(self, default=CONSENT_LOST):
        """v9.5: the real cause (the macro, then the tray), else ``default``."""
        why = self.consent_why_fn() if self.consent_why_fn is not None else None
        return why or default

    def _refusal(self, st, run):
        if not self.consent_fn():
            return self._consent_words(CONSENT_OFF)
        inst = self.inst_name_fn()
        if not isinstance(inst, str) or inst.strip().casefold() != \
                run["instrument_name"].strip().casefold():
            return ("ChemStation's instrument is %r, the hub sent %r"
                    % (inst, run["instrument_name"]))
        if not seqtable.idle(st):
            pc = self.pc_fn() if self.pc_fn is not None else None
            if pc == "sequence":
                return PC_SEQUENCE % _pc_now(st)
            if pc == "run":
                return PC_RUN % _pc_now(st)
            return ("ChemStation isn't idle by its log (%s%s): a run or a sequence may be "
                    "going; nothing was written" % (st.acq_status or "no state yet",
                                                    ", sequence on" if st.sequence_on == 1
                                                    else ""))
        state, why = self.cmd.status()
        return None if state == "ok" else why

    def _start(self, st, seq, run, table, now):
        self._busy_io = True
        try:
            self._start_inner(st, seq, run, table, now)
        finally:
            self._busy_io = False

    def _start_inner(self, st, seq, run, table, now):
        block_rev = getattr(self, "_ask_rev", None)
        self._ask_rev = None
        why = self._refusal(st, run)
        if why:
            return self._report(run, "refused", why)
        written = False
        poster = self._poster(run)            # v9.5.1: writing the block, said as it goes
        if hasattr(self.cmd, "progress"):
            self.cmd.progress = poster
        try:
            with self.cmd.same_window():
                seqtable.check_ready(self.cmd, run["instrument_name"])  # nothing read before
                why = self._not_ours()               # round 3, B3: never over someone's table
                if why:
                    return self._report(run, "refused", why,
                                        table=self._someones() if why == SOMEONES else None)
                rows, kinds = seqtable.write_block(self.cmd, [run] + table)
                written = True
                self._drop_pending()    # the table holds this block now, not rows left before
                self._set_last(rows, kinds, seq=seq, hub_rows=[run] + table)
                seqtable.check_second_table(self.cmd)
                seqtable.check_ready(self.cmd, run["instrument_name"])   # again, right before
        except (seqtable.TableError, CmdError) as exc:
            why = exc.reason
            if written or getattr(exc, "wrote", False):
                self._drop_pending()    # whatever was left before was written over
            if (written or getattr(exc, "wrote", False)) and \
                    not self._clear("the block was not started"):   # nothing half-written left
                # the review of 25a9af7: a window open at the PC: the hub's rows stay, for
                # the person there; nothing runs. The re-review of a07ae33: and they are
                # emptied later, once they can be
                block = (rows, kinds) if written else getattr(exc, "block", None)
                if block is not None:
                    # written and read back whole: only an exact match is still the hub's;
                    # stopped part-way: its leading rows as written so far
                    self._set_pending(block[0], block[1], self.clear_why or "the block was "
                                      "not started", whole=written)
                if self.clear_why:
                    why += ("; the hub's rows were left in ChemStation's table (%s)"
                            % self.clear_why)
            return self._report(run, "refused", why)
        finally:
            self._busy_io = False
            if hasattr(self.cmd, "progress"):
                self.cmd.progress = None
            poster.close()
        if not self.consent_fn():
            return self._report(run, "refused", self._consent_words())
        unsure = False
        self.run_typed_at = self.clock()         # v10.2: before the send (a late start is ours)
        try:
            self.cmd.send(cb.run_sequence())
        except NotTaken as exc:
            unsure = True                       # it may have run: the log decides
            log.warning("RunSequence: %s; following ChemStation's log", exc.reason)
        except CmdError as exc:
            return self._report(run, "refused", "RunSequence was not typed: %s" % exc.reason)
        # v10.3.2: measure START_WAIT_S from when RunSequence actually returned, never from
        # before write_block() (writing + reading back a large table could exceed 120 s and
        # falsely fail row 0 while ChemStation is starting/running the block)
        started_at = self.clock()
        if block_rev is None:
            block_rev = self.seq_rev
        self.t = {"seq": seq, "rows": [run] + table, "injected": 0, "in_run": False,
                  "seq_seen": False, "since": started_at, "pause_sent": False, "stopping": False,
                  "last_inj": _iso(st.last_injection), "expect": run["id"], "aborted_by": None,
                  "broken": False, "drain": False, "start_unsure": unsure,
                  "pause_unsure_at": None, "stop_at": None, "edited": False,
                  "collisions_before": getattr(st, "edit_collisions", 0),
                  "collisions": None,           # the baseline: when the sequence shows on
                  "rev": block_rev}
        self._save()
        if not unsure:
            self._report(run, "started")
        log.info("sequence %s: ChemStation runs the hub's block of %d row(s)", seq,
                 len(self.t["rows"]))

    # ── ChemStation's table: only the hub's own (round 3, B2/B3) ─────────
    def _last(self):
        raw = self.ledger.get_kv(KV_LAST)
        try:
            last = json.loads(raw) if raw else None
        except ValueError:
            return None
        return last if isinstance(last, dict) and isinstance(last.get("rows"), list) else None

    def _last_meta(self):
        raw = self.ledger.get_kv(KV_LAST_META)
        try:
            meta = json.loads(raw) if raw else None
        except ValueError:
            return None
        return meta if isinstance(meta, dict) and isinstance(meta.get("rows"), list) else None

    def _set_last(self, rows, kinds, seq=None, hub_rows=None, sent_only=False, rev=None):
        """The last block written. ``sent_only`` (v10.5): written by a "Send table only",
        nothing started; a person may press Run at the PC and the hub follows it (adopted
        once by ``_maybe_reattach`` while the hub's sequence is paused); ``rev``: the
        hub's revision it was written for."""
        self.ledger.set_kv(KV_LAST, json.dumps({"rows": rows, "kinds": kinds}))
        if seq is not None and hub_rows is not None:
            meta_rows = [
                {k: r[k] for k in ("id", "vial", "data_file", "name", "kind") if k in r}
                for r in hub_rows
            ]
            meta = {"seq": seq, "rows": meta_rows}
            if sent_only:
                meta.update(sent_only=True, rev=rev)
            self.ledger.set_kv(KV_LAST_META, json.dumps(meta))

    def _maybe_reattach(self, st, now, seq_table=None):
        """Re-attach ``self.t`` when ChemStation is running our last-written block
        for ``self.seq_id`` (exact case-insensitive ``data_file`` match only, so an
        unrelated PC sequence is never adopted). v10.5: while the hub's sequence is
        paused, only a block the hub sent with "Send table only" (KV_LAST_META's
        ``sent_only``, its revision still the hub's), started with Run at the PC: the
        hub follows it as its own (``t["sent_only"]``: no pause drain until a
        heartbeat shows the hub's sequence running)."""
        meta = self._last_meta()
        if meta is None or meta.get("seq") != self.seq_id:
            return False
        sent_only = meta.get("sent_only") is True
        if self.seq_state != "running":
            if self.seq_state != "paused" or not sent_only:
                return False
            if (isinstance(meta.get("rev"), str) and self.seq_rev is not None
                    and self.seq_rev != meta["rev"]):
                return False         # the runs were edited since it was sent: not the hub's now
        curr_df = (seq_table or {}).get("curr_data_file") if isinstance(seq_table, dict) else None
        if not curr_df:
            df_at = getattr(st, "data_file_at", None)
            seq_since = getattr(st, "seq_since", None)
            if df_at is None or seq_since is None or df_at >= seq_since:
                curr_df = getattr(st, "data_file", None)
        if not curr_df:
            return False
        base = str(curr_df).strip()
        if base.upper().endswith(".D"):
            base = base[:-2].strip()
        if not base:
            return False
        target = base.casefold()
        rows = meta["rows"]
        idx = next((i for i, r in enumerate(rows)
                    if isinstance(r, dict) and isinstance(r.get("data_file"), str)
                    and r["data_file"].strip().casefold() == target), None)
        if idx is None:
            return False
        in_run = st.acq_status in RUNNING
        already_injected = in_run or (
            st.last_injection is not None and st.seq_since is not None
            and st.last_injection >= st.seq_since
        )
        self.t = {
            "seq": meta["seq"],
            "rows": rows,
            "injected": idx + 1 if already_injected else idx,
            "in_run": in_run,
            "seq_seen": True,
            "since": now,
            "pause_sent": False,
            "stopping": False,
            "last_inj": _iso(st.last_injection),
            "expect": None if already_injected else rows[idx]["id"],
            "aborted_by": None,
            "broken": False,
            "drain": False,
            "start_unsure": False,
            "pause_unsure_at": None,
            "stop_at": None,
            "edited": False,
            "collisions_before": getattr(st, "edit_collisions", 0),
            "collisions": getattr(st, "edit_collisions", 0),
            "rev": self.seq_rev,
        }
        if sent_only:
            if isinstance(meta.get("rev"), str):
                self.t["rev"] = meta["rev"]          # pinned to the block as it was sent
            if self.seq_state == "paused":
                self.t["sent_only"] = True
            # adopted once: a later Run at the PC of the same rows is a person's
            self.ledger.set_kv(KV_LAST_META, json.dumps(
                {k: v for k, v in meta.items() if k not in ("sent_only", "rev")}))
        self._save()
        log.info("sequence %s: re-attached to ChemStation block at row %d/%d (%s)%s",
                 self.seq_id, idx + 1, len(rows), base,
                 "; the sent table, started at the PC" if sent_only else "")
        if sent_only:
            # the hub never started this block: it hears of each row from here (GC-2 logs
            # the data file after the injection, so row 0 is often in its run already)
            for row in rows[:idx]:
                self._report(row, "unknown", PC_SENT_MISSED)
            if in_run and already_injected:
                self._report(rows[idx], "running")
            elif already_injected:
                self._report(rows[idx], "unknown", PC_SENT_MISSED)
        return True

    def _is_last(self):
        last = self._last()
        return last is not None and seqtable.holds(self.cmd, last["rows"], last["kinds"])

    def _not_ours(self):
        """None when ChemStation's table is empty or reads back as the last block
        the agent wrote; else why it isn't written over (CmdError/TableError:
        it couldn't be read). The hub's own rows left to empty later are named so,
        never "someone's" (the re-review of a07ae33)."""
        if seqtable.row_count(self.cmd) == 0 or self._is_last():
            return None
        p = self._pending()
        if p is not None and self._still_hubs(p):
            # the final check of 600ff3a: readiness has just passed, so the hub's own rows
            # are emptied right here (_clear checks everything again itself)
            if self._clear("the hub's own unfinished rows, left when %s" % _was(p["why"])):
                self._drop_pending()
                return None
            return HUBS_LEFT % (_was(p["why"]), "; not emptied just now: %s" % self.clear_why
                                if self.clear_why else "")
        log.warning("ChemStation's table holds someone's sequence: not writing over it")
        return SOMEONES

    def _someones(self):
        """v9.5.2: what someone's table holds ({count, first, seq_on}), for the hub's
        words and its "Empty ChemStation's table" confirmation; None if unreadable."""
        from . import labtable
        try:
            return labtable.summary(self.cmd)
        except (CmdError, seqtable.TableError) as exc:
            log.warning("couldn't read what ChemStation's table holds: %s", exc.reason)
            return None

    # ── the hub's rows left in ChemStation's table (the re-review of a07ae33) ──
    def _pending(self):
        raw = self.ledger.get_kv(KV_CLEAR)
        try:
            p = json.loads(raw) if raw else None
        except ValueError:
            return None
        return p if isinstance(p, dict) and isinstance(p.get("rows"), list) else None

    def _set_pending(self, rows, kinds, why, whole):
        self.ledger.set_kv(KV_CLEAR, json.dumps({"rows": rows, "kinds": kinds, "why": why,
                                                 "whole": bool(whole)}))
        self._clear_next, self._clear_warned = 0.0, False
        log.warning("the hub's rows stay in ChemStation's table for now (%s): emptied once "
                    "nothing is open at the PC and no sequence is on", why)

    def _poster(self, run):
        """v9.5.1: the block's progress (writing it, reading it back), posted to the hub
        on the run's own report ("progress": no state changes); never relied on."""
        from . import progress

        def post(text):
            client = self.client_fn()
            if client is not None:
                client.cs_run_report(run["id"], {"state": "progress",
                                                 "data_file": run["data_file"],
                                                 "progress": text})
        return progress.Poster(post)

    def _drop_pending(self):
        self.ledger.set_kv(KV_CLEAR, "")

    def _still_hubs(self, p):
        """The table is still the hub's left rows: exactly the block when it was written
        and read back whole (the quick-check of b890030: a person's edit back to row 0's
        value is theirs), else its leading rows as written so far (``holds_part``)."""
        if p.get("whole", True):
            return seqtable.holds(self.cmd, p["rows"], p["kinds"])
        return seqtable.holds_part(self.cmd, p["rows"], p["kinds"])

    def _retry_clear(self, st):
        """Each pass with no block running: the hub's rows left in ChemStation's table
        are emptied once the log shows the sequence off, no window is open at the PC,
        and the table is still the hub's (that block, whole or its leading rows as
        written so far); a table someone changed meanwhile is theirs, left as it is."""
        p = self._pending()
        # the quick-check of b890030: only while the log shows ChemStation idle, and at most
        # once a minute (no reading the table every pass while a person works there)
        now = self.clock()
        if p is None or not seqtable.idle(st) or now < self._clear_next:
            return
        self._clear_next = now + (TEARDOWN_RETRY_S if now < self._teardown_until else CLEAR_RETRY_S)
        window_why = getattr(self.cmd, "window_why", None)
        if window_why is not None and window_why(recheck=False):
            return                                    # still open: the next try
        try:
            with self.cmd.same_window():
                ours = self._still_hubs(p)
        except (CmdError, seqtable.TableError) as exc:
            log.warning("could not read ChemStation's table to empty the hub's rows: %s",
                        exc.reason)
            return
        if not ours:
            log.warning("ChemStation's table changed since the hub's rows were left (%s): "
                        "someone's now, left as it is", p["why"])
            self.ledger.set_kv(KV_CLEAR, "")
            self._teardown_until = 0.0
            return
        if self._clear("the hub's rows left earlier (%s)" % p["why"], quiet=self._clear_warned):
            self.ledger.set_kv(KV_CLEAR, "")
            if self._teardown_until:
                self._teardown_until = 0.0
                self.next_ask = 0.0
        else:
            self._clear_warned = True                 # said once; the next tries quietly

    def _clear(self, why, quiet=False):
        """DelTabRow -1, read back as 0 rows: True when the table is empty. Right
        before it, ChemStation's own answers must still say no sequence is on
        and one may start (the third review: Run pressed at the PC in the
        seconds since the log said off). ``quiet``: its warnings at debug level (a pending
        clear tried again, already said once)."""
        warn = log.debug if quiet else log.warning
        self.clear_why = None
        # v10.2.1: bring ChemStation to the front (restoring if minimized) before
        # window_why checks it, without stealing focus if a modal dialog is open
        ensure_focus = getattr(self.cmd, "ensure_focus", None)
        if ensure_focus is not None:
            ensure_focus()
        # the review of 25a9af7: never DelTabRow under a window open at the PC (an OK in a
        # Sequence Table window would write its own table over the emptied one)
        window_why = getattr(self.cmd, "window_why", None)
        self.clear_why = window_why() if window_why is not None else None
        if self.clear_why:
            warn("not emptying ChemStation's table (%s): %s", why, self.clear_why)
            return False
        try:
            with self.cmd.same_window():
                allowed, seq_on = (x.strip() for x in self.cmd.ask(
                    [cb.var("StartSequenceAllowed()"), cb.var("_SequenceOn")]))
                if seqtable._num_or_none(allowed) != 1 or seqtable._num_or_none(seq_on) != 0:
                    warn("not emptying ChemStation's table (%s): a sequence is on or about "
                                "to start (_SequenceOn %s, StartSequenceAllowed() %s)",
                                why, seq_on, allowed)
                    return False
                self.cmd.send(cb.clear_rows())
                n = seqtable.row_count(self.cmd)
        except (CmdError, seqtable.TableError) as exc:
            warn("could not empty ChemStation's table (%s): %s", why, exc.reason)
            return False
        if n != 0:
            warn("ChemStation's table still has %d rows after DelTabRow (%s)", n, why)
            return False
        log.info("ChemStation's table emptied (%s)", why)
        return True

    def _clear_finished(self, st):
        """B2: the block is over; its rows leave ChemStation's table, so a person
        pressing Run can't run them (and their data-file names) again. Only a
        table that is still exactly the block (an edit at the PC is left for
        the person) and only with the sequence off."""
        if st.sequence_on != 0:
            return
        try:
            with self.cmd.same_window():
                if seqtable.row_count(self.cmd) == 0:
                    return
                if not self._is_last():
                    log.warning("ChemStation's table isn't the hub's last block any more: left "
                                "as it is")
                    return
        except (CmdError, seqtable.TableError) as exc:
            log.warning("could not read ChemStation's table after the block: %s", exc.reason)
            return
        if not self._clear("the block is over"):
            last = self._last()
            if last is not None:
                self._set_pending(last["rows"], last["kinds"], self.clear_why or "the block "
                                  "was over", whole=True)
                if not self.clear_why:
                    # v10.5 (GC-1 2026-12-09 12:44:58): log said sequence_on=0 a few seconds
                    # before ChemStation's CP finished post-sequence teardown (_SequenceOn 1);
                    # hold /next briefly and retry clearing every 5 s so the next block doesn't
                    # slam into CP busy and refuse the run.
                    now = self.clock()
                    self._teardown_until = now + TEARDOWN_WAIT_S
                    self._clear_next = now + TEARDOWN_RETRY_S

    # ── watching ChemStation run the block ───────────────────────────────
    def _row(self, i):
        return self.t["rows"][i]

    def _pause(self, why, now):
        """PauseSequence once (retried each pass until it is typed; one not seen
        taken is tried again after PAUSE_RECHECK_S)."""
        t = self.t
        if t["pause_sent"]:
            return
        got = self._type(cb.pause_sequence())
        if got:
            t["pause_sent"] = True
            # v9.5: the macro may wait up to 30 s for ChemStation's answer, so the
            # recheck counts from when the send returned, not from the pass's start
            t["pause_unsure_at"] = self.clock() if got == "unsure" else None
            self._save()
            log.info("sequence %s: ChemStation stops after the run in progress (%s)", t["seq"], why)

    def _stop(self, why, now):
        """StopMethod once: the rest of the block leaves ChemStation (tried
        again when the log doesn't show it stopped within STOP_WAIT_S)."""
        t = self.t
        if t["stopping"] or t.get("stop_stuck"):
            return
        if self._type(cb.stop_method()):
            t["stopping"], t["stop_at"] = True, self.clock()     # from the send's return
            t["stop_tries"] = t.get("stop_tries", 0) + 1
            self._save()
            log.info("sequence %s: StopMethod (%s)", t["seq"], why)

    def _stop_stuck(self, t, why=None):
        """StopMethod typed STOP_TRIES times (or a ChemStation prompt is blocking it)
        and the sequence is still on: say so on the row in progress, else the next one
        (the hub pauses and alerts), and type nothing more for this block."""
        t["stop_stuck"], t["pause_sent"] = True, True
        self._save()
        why = why or (STOP_STUCK % t.get("stop_tries", STOP_TRIES))
        log.warning("sequence %s: %s", t["seq"], why)
        if t["in_run"] and t["injected"]:
            self._end_row("unknown", why)
        elif t["injected"] < len(t["rows"]):
            self._report(self._row(t["injected"]), "unknown", why)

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
            inj0 = _iso(st.last_injection)
            new_inj = (st.acq_status in RUNNING and inj0 is not None
                       and (t["last_inj"] is None or inj0 > t["last_inj"]))
            if st.sequence_on == 1 or new_inj:
                t["seq_seen"] = True
                # round 3, B1: the edit-collision baseline is taken now, not before
                # RunSequence: GC-2 logs that line at the start of most sequences
                t["collisions"] = getattr(st, "edit_collisions", 0)
                t["start_collisions"] = t["collisions"] - t.get("collisions_before", 0)
                self._save()
                if t.get("start_unsure"):
                    self._report(self._row(0), "started")
            elif now - t["since"] > (
                    START_WAIT_BUSY_S
                    if st.acq_status in ("NOTREADY", "POSTRUN", "INJECTING", "RUN")
                    else START_WAIT_S):
                waited = (START_WAIT_BUSY_S
                          if st.acq_status in ("NOTREADY", "POSTRUN", "INJECTING", "RUN")
                          else START_WAIT_S)
                why = "ChemStation did not start the sequence within %d s" % waited
                if t.get("start_unsure"):
                    why = ((UNSURE % "RunSequence") + ", and its log shows no sequence after %d s:"
                           " nothing ran" % waited)
                self._report(self._row(0), "failed", why)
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
        self._pending_data_file(st)
        if t["in_run"] and st.acq_status not in RUNNING and st.acq_since is not None \
                and (t["last_inj"] is None or _iso(st.acq_since) >= t["last_inj"]):
            self._end_row("ended")
        if st.sequence_on != 1:
            return self._ended(st)
        if t["stopping"] and t.get("stop_at") is not None and not t.get("stop_stuck"):
            elapsed = now - t["stop_at"]
            if elapsed >= STOP_DIALOG_CHECK_S:
                dlg = self.dialog_fn()
                if dlg:
                    # A modal prompt (e.g. GC-1's "return the vial?") blocks CP anyway: don't
                    # wait 5 min or spam StopMethod; alert the operator in 15 s
                    why = STOP_DIALOG_STUCK % _dialog_phrase(dlg)
                    self._stop_stuck(t, why=why)
                    self.outbox.add_events([{"at": now, "kind": "error", "detail": why}])
                elif elapsed > STOP_WAIT_S:
                    if t.get("stop_tries", 1) >= STOP_TRIES:
                        self._stop_stuck(t)             # round 3, B6: no retry storm
                    else:
                        t["stopping"] = False           # the log never showed it stopped: again
        if t.get("pause_unsure_at") is not None:
            if getattr(st, "pausing", False):          # the log: "HandleGMPause PAUSESTATE1"
                t["pause_unsure_at"] = None
            elif now - t["pause_unsure_at"] > PAUSE_RECHECK_S:
                t["pause_sent"], t["pause_unsure_at"] = False, None
        if t.get("collisions") is not None and not t.get("edited") and \
                getattr(st, "edit_collisions", 0) > t["collisions"]:
            t["edited"] = True                  # review fix 10: a person edited the table
            self._save()
            log.warning("sequence %s: ChemStation's table was edited during the block", t["seq"])
        if (self.seq_rev is not None and t.get("rev") is not None
                and self.seq_rev != t["rev"] and self.seq_id == t["seq"]
                and not t.get("reload_block")):
            t["reload_block"] = True
            self._save()
            log.info("sequence %s: revision changed (%s -> %s); draining block after current run",
                     t["seq"], t["rev"], self.seq_rev)
        if t.get("sent_only") and self.seq_id == t["seq"] and self.seq_state == "running":
            # v10.5: the hub follows the sent table started at the PC now: a pause from here
            # on is the hub's own again
            t["sent_only"] = False
            self._save()
            log.info("sequence %s: the hub follows the table started at the PC", t["seq"])
        # v10.5: the hub's sequence still shows paused while it takes up a sent table started
        # at the PC (until its first report flips it): not a pause to act on
        hub_paused = self.seq_state == "paused" and not t.get("sent_only")
        if t.get("aborted_by") and not t["stopping"]:
            self._stop("the hub's abort, again", now)    # B6: at most STOP_TRIES in all
        elif (t.get("drain") or t.get("edited") or t.get("paused_for_hub")
                or t.get("reload_block")
                or self.seq_id != t["seq"] or hub_paused):
            if hub_paused and not t.get("paused_for_hub"):
                # v10.3.2: once a hub pause is acted on mid-block (the operator may remove or
                # reorder waiting runs and click Resume before the current run ends), finish
                # stopping this stale block after the current run so /next sends a fresh block
                t["paused_for_hub"] = True
                self._save()
            only_reload = (t.get("reload_block") and not (
                t.get("drain") or t.get("edited") or t.get("paused_for_hub")
                or self.seq_id != t["seq"] or hub_paused))
            if only_reload and (not t["seq_seen"] or t["injected"] == 0):
                # v10.4.3: never fire StopMethod mid-RunSequence startup; let row 0 inject
                # cleanly first, then PauseSequence + StopMethod after it ends
                return
            if only_reload and t["injected"] >= len(t["rows"]):
                # Already on the final row of this block: let it finish naturally
                return
            # stop after the run in progress: Pause while a run is on, then StopMethod
            if (st.acq_status in RUNNING or t["in_run"]) and not getattr(st, "paused", False):
                self._pause("the agent restarted" if t.get("drain")
                            else "the table was edited at the PC" if t.get("edited")
                            else "the hub updated the sequence" if t.get("reload_block")
                            else "the hub paused the sequence" if (hub_paused
                                                                   or t.get("paused_for_hub"))
                            else "the hub's sequence is no longer active", now)
            else:
                self._stop("the run in progress ended", now)

    def _injected(self, st):
        t = self.t
        if t["in_run"]:
            self._end_row("ended")                      # its end was missed between polls
        k = t["injected"]
        if t.get("drain"):
            return
        if k >= len(t["rows"]) or t["broken"]:
            log.warning("ChemStation started a run the hub's block does not have")
            return self._stop("a run the block does not have", self.clock())
        row = self._row(k)
        t["injected"], t["in_run"], t["expect"] = k + 1, True, None
        self._save()
        if st.vial is not None and st.vial != row["vial"]:
            t["broken"], t["in_run"] = True, False
            self._save()
            self._report(row, "unknown", "ChemStation injected vial %d; this row is vial %d"
                         % (st.vial, row["vial"]))
            return self._stop("the vial was not the block's", self.clock())
        # B8, checked once the run's own data-file line is in: GC-2 (6d0b69f, A11c) logs
        # it after the injection, so the name in the log now is the run before's
        t["df_check"] = {"row": k, "inj": t["last_inj"]}
        self._save()
        self._report(row, "running")

    def _pending_data_file(self, st):
        """B8: the run's data file is the first the log names at or after its injection."""
        t = self.t
        c = t.get("df_check") if t else None
        at = getattr(st, "data_file_at", None)
        if not c or at is None or _iso(at) < c["inj"]:
            return
        t["df_check"] = None
        self._save()
        self._check_data_file(st, self._row(c["row"]))

    @staticmethod
    def _check_data_file(st, row):
        """Round 3, B8: the log's data-file name against the row's DataFilename
        (if ChemStation ignores it, the hub links results by name and time)."""
        got = (getattr(st, "data_file", None) or "").strip()
        base = got[:-2] if got.upper().endswith(".D") else got
        if base.casefold() != row["data_file"].casefold():
            log.warning("run %d: ChemStation's log names data file %s, not %s (the row's "
                        "DataFilename)", row["id"], got or "nothing", row["data_file"])

    def _ended(self, st):
        """ChemStation's sequence is off: the block is done, stopped by us, or
        stopped at the PC."""
        t = self.t
        if t["in_run"]:
            if t.get("aborted_by"):
                self._end_row("failed", "aborted (%s)" % t["aborted_by"])
            elif st.acq_status == "RUN":
                self._end_row("failed", "ChemStation's sequence stopped during the run")
            else:
                self._end_row("ended")
        if t.get("edited") and t["injected"] < len(t["rows"]):
            self._report(self._row(t["injected"]), "refused", EDITED)
            self.stopped_seq = t["seq"]
        elif t.get("aborted_by") and t.get("abort_gap") == t["injected"] \
                and t["injected"] < len(t["rows"]) and not t.get("drain"):
            # round 3, B4: an abort between rows (no run on, none since): the next row
            # says so, so the hub pauses the sequence and says why
            self._report(self._row(t["injected"]), "refused", ABORTED_GAP % t["aborted_by"])
            self.stopped_seq = t["seq"]
        elif (t["injected"] < len(t["rows"]) and not t["stopping"] and not t["broken"]
                and not t.get("drain")):
            self._report(self._row(t["injected"]), "refused", STOPPED_AT_PC)
            self.stopped_seq = t["seq"]
        log.info("sequence %s: ChemStation's sequence is off", t["seq"])
        self._busy_io = True
        try:
            self.t = None
            self._save()
            self.next_ask = 0.0
            self._clear_finished(st)
        finally:
            self._busy_io = False

    # ── control requests (the control long-poll) ─────────────────────────
    def handle_request(self, req, st=None):
        """wake, abort, load-method or write-table (v10.5, ``st``: the log's state now):
        ignored, not-accepted, refused, done or sent."""
        self._recover_abort()
        if not isinstance(req, dict) or not isinstance(req.get("id"), str) \
                or not RID_RE.fullmatch(req["id"]):
            return "ignored"
        rid, op, args = req["id"], req.get("op"), req.get("args")
        by = req.get("issued_by")
        by = by[:100] if isinstance(by, str) and by.strip() else "the hub"
        if op == "write-table":
            return self._write_table(rid, args, st if st is not None else self._st)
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
        if not self.consent_fn():
            return self._final(rid, "refused", error=self._consent_words(CONSENT_OFF))
        if self.t is None:
            # review fix 7: never stop a run or a sequence a person started at the PC
            return self._final(rid, "refused", error=NOT_HUBS)
        if not self._accept(rid):
            return "not-accepted"
        # v9.5.2 (GC-2's step 4: the vial stayed in the turret): never inside the
        # autosampler's after-injection steps; queued until abort_wait_s after the injection
        due = self._abort_due()
        if due is not None and self.clock() < due:
            self.t["abort_queued"] = {"rid": rid, "by": by, "due": due, "vial": self._vial_now(),
                                      "inj": self.t.get("last_inj")}
            self._save()
            self._abort_say(self.clock())
            return "queued"
        return self._send_abort(rid, by)

    def _abort_due(self):
        """When an abort may stop the run in progress (its injection + abort_wait_s), or
        None: no run in progress (between runs, before an injection: at once)."""
        t = self.t
        if t is None or not t.get("in_run") or not t.get("last_inj"):
            return None
        from .phase0 import injected_at
        at = injected_at(t["last_inj"])
        return None if at is None else at + self.abort_wait_s

    def _vial_now(self):
        try:
            v = self._row(self.t["injected"] - 1).get("vial")     # the row in the injector
        except (KeyError, IndexError, TypeError, AttributeError):
            v = None
        return "vial %s" % v if v is not None else "the vial"

    def _abort_say(self, now):
        """The queued abort's words, on its request ("accepted" + progress)."""
        q = (self.t or {}).get("abort_queued")
        client = self.client_fn() if q else None
        if client is None:
            return
        from .phase0 import ALS_WAITING, left_words
        try:
            client.cs_control_report(q["rid"], {"state": "accepted", "detail": None, "error": None,
                                                "status_after": None, "progress": ALS_WAITING % (
                                                    q["vial"], left_words(q["due"] - now))})
        except Exception as exc:                    # words only: never relied on
            log.debug("the queued abort's words weren't posted: %s", exc)

    def _abort_queue(self, st, now):
        """A queued abort: StopMethod once its time comes, or at once when the run is over
        (between runs: no autosampler at work); a new injection times the wait again from
        it (the review of 32cb3c6); else its words (every 10 s)."""
        t = self.t or {}
        q = t.get("abort_queued")
        if not q:
            return
        if t.get("last_inj") and t.get("last_inj") != q.get("inj"):
            from .phase0 import injected_at
            at = injected_at(t["last_inj"])
            q["inj"] = t["last_inj"]
            if at is not None:
                q["due"] = at + self.abort_wait_s
                q["vial"] = self._vial_now() if not t.get("drain") else q.get("vial")
            self._save()
        if st.acq_status not in ("RUN", "INJECTING"):
            q["due"] = min(q["due"], now)              # the run is over: stop at once
        if now >= q["due"]:
            self.t.pop("abort_queued", None)
            self._save()
            self._send_abort(q["rid"], q["by"])
        elif now - q.get("said", 0) >= 10:
            q["said"] = now
            self._abort_say(now)

    def _send_abort(self, rid, by):
        unsure = False
        try:
            self.cmd.send(cb.stop_method())
        except NotTaken:
            unsure = True                      # it may have run: the log decides
        except CmdError as exc:
            return self._final(rid, "failed", error="StopMethod was not typed: %s" % exc.reason)
        if self.t is not None:
            self.t["aborted_by"], self.t["stopping"], self.t["stop_at"] = by, True, self.clock()
            self.t["stop_tries"] = self.t.get("stop_tries", 0) + 1
            # between rows: no run to fail, so the next row reports the abort (B4)
            self.t["abort_gap"] = None if self.t["in_run"] else self.t["injected"]
            self._save()
        self.abort_watch = {"rid": rid, "since": self.clock(), "unsure": unsure}
        return "sent"

    def _abort_check(self, st, now):
        """An abort's outcome, from ChemStation's log (review fix 6)."""
        w = self.abort_watch
        if w is None:
            return
        note = (" (" + UNSURE % "StopMethod" + "; it did)") if w["unsure"] else ""
        if st.sequence_on != 1 and st.acq_status not in RUNNING:
            self.abort_watch = None
            self._final(w["rid"], "done", detail="StopMethod: ChemStation's log shows the run and "
                                                 "the sequence stopped" + note)
            return
        dlg = self.dialog_fn()
        if dlg:
            w["dialog_why"] = dlg
            if now - w.get("said", 0) >= 10:
                w["said"] = now
                client = self.client_fn()
                if client is not None:
                    try:
                        client.cs_control_report(w["rid"], {
                            "state": "accepted", "detail": None, "error": None,
                            "status_after": None,
                            "progress": ("Stopping — %s: answer it so the stop can finish"
                                         % _dialog_phrase(dlg))})
                    except Exception as exc:
                        log.debug("the abort dialog notice wasn't posted: %s", exc)
        if now - w["since"] > ABORT_WAIT_S:
            self.abort_watch = None
            why = "ChemStation's log still shows %s %d s after StopMethod" % (
                st.acq_status or "it running", ABORT_WAIT_S)
            if dlg or w.get("dialog_why"):
                why += " (%s; answer it at the PC)" % _dialog_phrase(dlg or w["dialog_why"])
            if w["unsure"]:
                why += "; " + UNSURE % "StopMethod"
            self._final(w["rid"], "failed", error=why)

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

    def _final(self, rid, state, detail=None, error=None, result=None):
        body = {"state": state, "detail": detail, "error": error,
                "status_after": self.block_fn()}
        if result is not None:
            body["result"] = result
        self.outbox.add_control_report(rid, body)
        return state

    # ── v10.5: "Send table only" (write-table) ───────────────────────────
    def _write_table(self, rid, args, st):
        """The hub's block written into ChemStation's table exactly as a go would
        write it, read back, and nothing started: no RunSequence, no ``self.t``. A
        person may press Run at the PC (the hub follows it: ``_maybe_reattach``) or
        Resume in the hub (its go finds the table ``_is_last`` and writes + starts)."""
        if not isinstance(args, dict) or set(args) != WRITE_ARGS \
                or not isinstance(args["seq_id"], int) or isinstance(args["seq_id"], bool) \
                or args["seq_id"] <= 0 or not isinstance(args["rev"], str) \
                or not 0 < len(args["rev"]) <= 64:
            return self._final(rid, "refused", error="unknown op or bad arguments")
        seq, want_rev = args["seq_id"], args["rev"]
        if self.t is not None:
            return self._final(rid, "refused", error=WRITE_BUSY)
        if self.others_busy_fn is not None and self.others_busy_fn():
            return self._final(rid, "refused", error=WRITE_PHASE0)
        if st is None:
            return self._final(rid, "refused", error=WRITE_NO_LOG)
        if self.seq_id is not None and self.seq_id != seq:
            return self._final(rid, "refused", error=WRITE_OTHER_SEQ % (self.seq_id, seq))
        if not self.consent_fn():
            return self._final(rid, "refused", error=self._consent_words(CONSENT_OFF))
        got = self._fetch_table(seq)
        if got[0] in ("refused", "failed"):
            return self._final(rid, got[0], error=got[1])
        run, table, rev = got
        if rev is not None and rev != want_rev:
            return self._final(rid, "refused", error=WRITE_CHANGED)
        why = self._refusal(st, run)
        if why:
            return self._final(rid, "refused", error=why)
        if not self._accept(rid):
            return "not-accepted"
        log.info("sequence %s: writing the hub's block of %d row(s) into ChemStation's table "
                 "(send table only, %s)", seq, 1 + len(table), rid)
        return self._write_only(rid, seq, run, table, rev or want_rev)

    def _fetch_table(self, seq):
        """POST /sequences/<id>/table: ``(run, table, rev)``, else ``(state, why)``."""
        client = self.client_fn()
        if client is None:
            return "failed", WRITE_NO_HUB % "no hub address"
        try:
            resp = client.cs_table(seq, {"status": self.block_fn()}, timeout=self.next_timeout)
        except NetworkError as exc:
            return "failed", WRITE_NO_HUB % ("network error: %s" % exc)
        if unreachable(resp):
            return "failed", WRITE_NO_HUB % ("HTTP %d" % resp.status)
        j = resp.json if isinstance(resp.json, dict) else {}
        if resp.status == 409 and j.get("reason") == "not-sent":
            return "refused", WRITE_NOT_SENT
        if resp.status != 200:
            err = j.get("error")
            return "refused", WRITE_REFUSED % (err[:200] if isinstance(err, str) and err.strip()
                                               else "HTTP %d" % resp.status)
        decision, run, why = parse_next(resp)
        if decision != "go":
            return "refused", WRITE_BAD % (why or decision)
        if j.get("write_only") is not True:
            return "refused", WRITE_BAD % "not a table to send only"
        table = parse_table(j, run)
        if table is None:
            return "refused", WRITE_BAD % "a bad table"
        rev = j.get("rev")
        return run, table, rev if isinstance(rev, str) and rev else None

    def _write_only(self, rid, seq, run, table, rev):
        """``_start``'s write, without RunSequence: the same checks, the same refusal of
        someone's table (its summary as the result's ``table``), the same clean-up of a
        write that stopped part-way."""
        from . import progress

        def post(text):
            client = self.client_fn()
            if client is not None:
                client.cs_control_report(rid, {"state": "accepted", "detail": None,
                                               "error": None, "status_after": None,
                                               "progress": text})
        poster = progress.Poster(post)
        written = False
        self._busy_io = True
        if hasattr(self.cmd, "progress"):
            self.cmd.progress = poster
        try:
            with self.cmd.same_window():
                seqtable.check_ready(self.cmd, run["instrument_name"])  # nothing read before
                why = self._not_ours()               # never over someone's table
                if why:
                    someones = self._someones() if why == SOMEONES else None
                    return self._final(rid, "refused", error=why,
                                       result={"table": someones} if someones else None)
                rows, kinds = seqtable.write_block(self.cmd, [run] + table)
                written = True
                self._drop_pending()    # the table holds this block now, not rows left before
                self._set_last(rows, kinds, seq=seq, hub_rows=[run] + table, sent_only=True,
                               rev=rev)
                seqtable.check_second_table(self.cmd)
        except (seqtable.TableError, CmdError) as exc:
            why = exc.reason
            wrote = written or getattr(exc, "wrote", False)
            if wrote:
                self._drop_pending()    # whatever was left before was written over
                # never a half-sent table a person could run: emptied, else left to empty later
                self.ledger.set_kv(KV_LAST_META, "")
                if not self._clear("the table was not sent whole"):
                    block = (rows, kinds) if written else getattr(exc, "block", None)
                    if block is not None:
                        self._set_pending(block[0], block[1], self.clear_why or "the table "
                                          "was not sent whole", whole=written)
                    if self.clear_why:
                        why += ("; the hub's rows were left in ChemStation's table (%s)"
                                % self.clear_why)
            return self._final(rid, "refused" if isinstance(exc, seqtable.NotReady)
                               and not wrote else "failed", error=why)
        finally:
            self._busy_io = False
            if hasattr(self.cmd, "progress"):
                self.cmd.progress = None
            poster.close()
        n = len(rows)
        log.info("sequence %s: ChemStation's table holds the hub's block of %d row(s); nothing "
                 "was started", seq, n)
        return self._final(rid, "done", detail=(
            "wrote %d row%s into ChemStation's table; nothing was started: press Run at the "
            "PC or Resume in the hub" % (n, "" if n == 1 else "s")), result={"rows": n})
