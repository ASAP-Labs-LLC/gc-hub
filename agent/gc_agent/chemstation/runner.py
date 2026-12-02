"""The vial runner (spec §5, D17): asks the hub for the next vial and starts
exactly the run a well-formed go names, one at a time. It keeps no queue:
only the run it is starting or watching (cs_runs, so a restart knows it)
and, for when the hub is unreachable, the newest lease.

Only an HTTP 200 go whose run passes check_run starts a vial (parse_next);
every other answer starts nothing."""
from __future__ import annotations

import calendar
import json
import logging
import os
import re
import threading
import time

from .. import util
from ..client import NetworkError, unreachable
from . import ops, rules
from .poller import ERROR_STATES, PROBLEM_KINDS, event, is_idle
from .transport import DdeError

log = logging.getLogger("gc_agent.chemstation.runner")

RUN_KEYS = frozenset(("id", "vial", "name", "kind", "method", "data_file", "instrument_name"))
RUN_KINDS = ("sample", "test", "qc", "blank", "cal")
DECISIONS = ("go", "hold", "stop")
HOLD_ASK_S = 5
BACKOFF_START = 5
BACKOFF_MAX = 60
STUCK_MINUTES = 10
NEXT_TIMEOUT = 10
LEASE_MAX = 50
LEASE_HOURS = 12
LEASE_WAIT_S = 120
LEASE_KEY = "cs_lease"
OWNS = ("sending", "sent", "started", "running")
HOLDS = ("go", "loading")
_UTC_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(Z|[+-]00:?00)?")


def check_run(run):
    """None when *run* is a well-formed run (master §5), else why not."""
    if not isinstance(run, dict):
        return "not an object"
    if set(run) != RUN_KEYS:
        return "keys %s" % ",".join(sorted(str(k) for k in run))[:200]
    rid = run["id"]
    if not isinstance(rid, int) or isinstance(rid, bool) or rid <= 0:
        return "bad id"
    if not rules.valid_vial(run["vial"], rules.TRAY_MAX):
        return "bad vial"
    if not rules.valid_sample_name(run["name"]):
        return "bad name"
    if not isinstance(run["kind"], str) or run["kind"] not in RUN_KINDS:
        return "bad kind"
    if not rules.valid_method(run["method"]):
        return "bad method"
    if not rules.valid_data_file(run["data_file"]):
        return "bad data file"
    inst = run["instrument_name"]
    if (not isinstance(inst, str) or not inst.strip() or len(inst) > 200
            or any(ord(c) < 32 for c in inst)):
        return "bad instrument name"
    return None


def parse_next(resp):
    """(decision, run, why). ('go', run, None) only for an HTTP 200 go whose
    run passes check_run; ('hold' | 'stop', None, reason) for a 200 hold or
    stop; ('bad', None, why) for everything else."""
    if resp.status != 200:
        return "bad", None, "HTTP %d" % resp.status
    j = resp.json
    if not isinstance(j, dict):
        return "bad", None, "not a JSON object"
    d = j.get("decision")
    if not isinstance(d, str) or d not in DECISIONS:
        return "bad", None, ("decision %r" % (d,))[:100]
    if d != "go":
        reason = j.get("reason")
        return d, None, reason[:100] if isinstance(reason, str) else d
    why = check_run(j.get("run"))
    if why:
        return "bad", None, "go with a bad run: %s" % why
    return "go", dict(j["run"]), None


def parse_utc(s):
    """Epoch seconds of a UTC ISO time ('Z', '+00:00', '+0000' or no zone), else None."""
    if not isinstance(s, str):
        return None
    m = _UTC_RE.fullmatch(s.strip())
    if not m:
        return None
    try:
        return float(calendar.timegm(tuple(int(m.group(i)) for i in range(1, 7)) + (0, 0, 0)))
    except (ValueError, OverflowError):
        return None


def parse_lease(j, go_run, now):
    """(runs, expires_ts): the runs the agent may start on its own while the
    hub is unreachable (spec D17), well formed, in order, cut after the first
    qc run. ([], None) when the go run is a qc run, or the lease is missing,
    malformed, a duplicate, over 50 runs, or without a future
    lease_expires_at. The expiry is capped at now + 12 h."""
    lease = j.get("lease") if isinstance(j, dict) else None
    if not lease:
        return [], None
    if not isinstance(lease, list) or len(lease) > LEASE_MAX:
        log.warning("ignoring a malformed lease")
        return [], None
    if go_run["kind"] == "qc":
        return [], None
    exp = parse_utc(j.get("lease_expires_at"))
    if exp is None:
        log.warning("ignoring a lease without a valid lease_expires_at")
        return [], None
    exp = min(exp, now + LEASE_HOURS * 3600)
    if exp <= now:
        return [], None
    ids = {go_run["id"]}
    files = {go_run["data_file"].casefold()}
    out = []
    for run in lease:
        why = check_run(run)
        if why is None and (run["id"] in ids or run["data_file"].casefold() in files):
            why = "a repeated run"
        if why:
            log.warning("ignoring the lease: %s", why)
            return [], None
        ids.add(run["id"])
        files.add(run["data_file"].casefold())
        out.append(dict(run))
        if run["kind"] == "qc":
            break
    return out, exp


class Runner:
    """Asks /next and starts the run a go names (spec §5). One per bridge;
    every method runs on the bridge thread.

    When it asks: the heartbeat named an active sequence (set_sequence) or
    a wake arrived (wake), no run is held or in flight, and every queued
    outbox item was delivered first. Again every 5 s while the answer is
    hold; after an error or a bad answer, 5 s doubling to 60 s. stop ends
    the asking until the heartbeat names another sequence or a wake comes.
    With a lease waiting (spec D17) it tries the outbox and then /next even
    while the outbox waits to retry: a lease run starts only after two
    unreachable /next tries made at least LEASE_WAIT_S after the previous run
    ended, the second right before the start."""

    def __init__(self, outbox, runs, client_fn, transport_fn, consent_fn, block_fn,
                 busy_for_fn=None, clock=time.time, next_timeout=NEXT_TIMEOUT):
        self.outbox = outbox
        self.runs = runs
        self.ledger = runs.ledger
        self.client_fn = client_fn
        self.transport_fn = transport_fn
        self.consent_fn = consent_fn
        self.block_fn = block_fn
        self.busy_for_fn = busy_for_fn or (lambda: 0.0)
        self.clock = clock
        self.next_timeout = next_timeout
        self.stuck_minutes = STUCK_MINUTES
        self.seq_id = None
        self.stopped_seq = None
        self.restarted = True
        self.next_ask = 0.0
        self.backoff = 0
        self.last_answer = None
        self.orphan = False
        self._recovered = False
        self._silent_since = None
        self._acq = None
        self._acq_since = None
        self._stuck_raised = None
        # the offline lease (spec D17); a restart always starts without one
        self.lease = []
        self.lease_seq = None
        self.lease_expires = None
        self.last_end_ts = None
        self.hub_unreachable = False
        self.next_unreachable_ts = None     # the latest unreachable try (/next, or lease reports)
        # no new starts while the agent checks for a self-update (core); the lock
        # makes hold_starts(True) and a run's start exclusive
        self.start_lock = threading.Lock()
        self.starts_held = False
        if self.ledger.get_kv(LEASE_KEY):
            log.info("dropping the lease kept before the agent restarted")
        self.ledger.set_kv(LEASE_KEY, "")

    # ── from the heartbeat, the executor and the bridge ──────────────────
    def set_sequence(self, seq_id):
        """The heartbeat answer's cs_sequence id (None: no active sequence).
        Another (or no) sequence ends the lease."""
        if seq_id == self.seq_id:
            return
        self.void_lease("the hub names sequence %s now" % (seq_id,))
        self.seq_id = seq_id
        self.next_ask = 0.0
        self.backoff = 0
        if seq_id is None:
            self.stopped_seq = None

    def set_stuck_minutes(self, minutes):
        ok = isinstance(minutes, int) and not isinstance(minutes, bool) and 2 <= minutes <= 120
        self.stuck_minutes = minutes if ok else STUCK_MINUTES

    def wake(self):
        """A wake request: ask at once (even after a stop)."""
        self.stopped_seq = None
        self.next_ask = 0.0
        self.backoff = 0

    def busy(self):
        return self.runs.in_flight() is not None

    def hold_starts(self, on):
        """Stop (or allow again) new starts: no /next is asked and a go that
        arrives meanwhile is not started (the hub sends it again). Any
        thread; once it returns, no run can begin until it is cleared."""
        with self.start_lock:
            self.starts_held = bool(on)

    def owns_run(self):
        r = self.runs.in_flight()
        return self.orphan or (r is not None and r["phase"] in OWNS)

    def has_own_run(self):
        """This agent sent the run command for the run in flight (it may not
        show in ChemStation's status yet): an abort must reach ChemStation."""
        r = self.runs.in_flight()
        return r is not None and r["phase"] in OWNS

    def holds_go(self):
        r = self.runs.in_flight()
        return r is not None and r["phase"] in HOLDS

    def run_block(self):
        r = self.runs.in_flight()
        if r is None:
            return None
        return {"id": r["run_id"], "state": "running" if r["phase"] == "running" else "starting"}

    # ── one pass ──────────────────────────────────────────────────────────
    def step(self, st):
        """One pass with the latest status read (None: ChemStation silent)."""
        now = self.clock()
        if not self._recovered:
            self._recover()
        if self.orphan and st is not None and is_idle(st):
            self.orphan = False
        self._lease_checks(now)
        r = self.runs.in_flight()
        if r is None:
            self._maybe_ask(now)
            r = self.runs.in_flight()
            if r is None:
                return
        self._watch(r, st, now)

    def _recover(self):
        """Spec §5 Restart: a run held or in flight when the agent started is
        reported unknown (with the status now). A run ChemStation may still be
        doing stays this agent's (no external-run) until ChemStation is idle."""
        self._recovered = True
        r = self.runs.in_flight()
        if r is None:
            return
        self.orphan = r["phase"] in OWNS
        self._finish(r, "unknown", "the agent restarted while this run was %s" % r["phase"])

    def _maybe_ask(self, now):
        if self.seq_id is None or self.seq_id == self.stopped_seq or self.starts_held:
            return
        if now < self.next_ask:
            return
        client = self.client_fn()
        if client is None:
            return
        if self._lease_waiting(now):
            self._lease_try(client, now)
            return
        if self.outbox.deliver(client) > 0:
            return
        self._ask(client, now)

    def _ask(self, client, now):
        """One POST /next. Returns 'unreachable' (a network error, a timeout,
        a 5xx or a Cloudflare block, on both addresses) or 'answered'."""
        seq = self.seq_id
        body = {"restarted": self.restarted, "status": self.block_fn()}
        try:
            resp = client.cs_next(seq, body, timeout=self.next_timeout)
        except NetworkError as exc:
            self._next_unreachable(now)
            self._back_off(now, "network error: %s" % exc)
            return "unreachable"
        if unreachable(resp):
            self._next_unreachable(now)
            self._back_off(now, "HTTP %d, the hub is unreachable" % resp.status)
            return "unreachable"
        self.hub_unreachable = False
        self.next_unreachable_ts = None
        if resp.status == 200:
            self.restarted = False
        decision, run, why = parse_next(resp)
        self.last_answer = (decision, why)
        if decision == "go":
            lease, expires = parse_lease(resp.json, run, now)
            self.void_lease("the hub said go")
            took = self._accept(seq, run)
            if took == "ok":
                self.backoff = 0
                self._store_lease(seq, lease, expires)
            elif took == "held":
                self.backoff = 0
                self.next_ask = now        # asked again once starts are allowed
            else:
                self._back_off(now, "the hub named a data file this PC already used")
            return "answered"
        self.void_lease("the hub answered: %s" % (why or decision))
        if decision == "hold":
            self.backoff = 0
            self.next_ask = now + HOLD_ASK_S
        elif decision == "stop":
            self.backoff = 0
            self.stopped_seq = seq
            log.info("the hub said stop for sequence %d (%s)", seq, why)
        else:
            log.warning("sequence %d: starting nothing (%s)", seq, why)
            self._back_off(now, why)
        return "answered"

    def _next_unreachable(self, now):
        self.note_try("unreachable")
        self.next_unreachable_ts = now

    def _back_off(self, now, why):
        self.backoff = BACKOFF_START if not self.backoff else min(self.backoff * 2, BACKOFF_MAX)
        self.next_ask = now + self.backoff
        log.info("asking the hub again in %d s (%s)", self.backoff, why)

    def _accept(self, seq, run, offline=False):
        """Begin *run* (phase go): 'ok', 'used' (its data file was used before)
        or 'held' (starts are held for a self-update check)."""
        with self.start_lock:
            if self.starts_held:
                log.info("run %d not started: the agent is checking for an update; asking"
                         " again after", run["id"])
                return "held"
            if self.runs.known_data_file(run["data_file"]):
                log.error("the hub named data file %s, which this PC already used; starting"
                          " nothing", run["data_file"])
                return "used"
            self.runs.begin(run, seq, offline=offline)
        log.info("%s: run %d, vial %d, %s, %s -> %s", "lease" if offline else "go", run["id"],
                 run["vial"], run["kind"], run["method"], run["data_file"])
        return "ok"

    def _watch(self, r, st, now):
        ph = r["phase"]
        if ph in HOLDS:
            return self._start(r, st, now)
        if st is None:
            if self._silent_since is None:
                self._silent_since = now
            if now - self._silent_since >= self.stuck_minutes * 60:
                return self._finish(r, "unknown", "ChemStation stopped answering for %d min during"
                                    " the run" % self.stuck_minutes)
            return None
        self._silent_since = None
        acq = st.get("acq_status")
        if acq != self._acq:
            self._acq, self._acq_since, self._stuck_raised = acq, now, None
        if acq in ERROR_STATES:
            return self._finish(r, "failed", "ChemStation went to %s during the run" % acq)
        if r["aborted_by"] and is_idle(st):
            return self._finish(r, "failed", "aborted (%s)" % r["aborted_by"])
        if ph in ("sending", "sent"):
            if acq in ("RUN", "POSTRUN"):
                return self._phase(r, "running", report="running")
            if ops.run_started(st):
                return self._phase(r, "started")
            if now - r["phase_ts"] >= ops.RUN_START_CHECK_S:
                return self._finish(r, "failed", "did not start: ChemStation still in STANDBY %d s"
                                    " after the run command" % ops.RUN_START_CHECK_S)
            return None
        if ph == "started":
            if acq in ("RUN", "POSTRUN"):
                return self._phase(r, "running", report="running")
            if is_idle(st):
                return self._no_injection(r, st, now, "back in %s without reaching RUN" % acq)
            return self._check_stuck(r, now)
        if is_idle(st):
            if self._data_written(r, st):
                return self._finish(r, "ended")
            return self._no_injection(r, st, now, "the run ended but %s was not written"
                                      % r["data_file"])
        return None

    def _check_stuck(self, r, now):
        """Spec §5 stuck: the agent's run sits in PRERUN, INJECTING or
        NOTREADY for stuck_minutes (raised once per state; the run is kept)."""
        acq = self._acq
        if acq not in ("PRERUN", "INJECTING", "NOTREADY") or self._stuck_raised == acq:
            return None
        if self._acq_since is None or now - self._acq_since < self.stuck_minutes * 60:
            return None
        self._stuck_raised = acq
        self._event(now, "stuck", to=acq, method=r["method"], data_file=r["data_file"],
                    detail="vial %d: %s for %d min" % (r["vial"], acq, self.stuck_minutes))
        return None

    def _no_injection(self, r, st, now, why):
        self._event(now, "no-injection", to=st.get("acq_status"), method=r["method"],
                    data_file=r["data_file"], detail="vial %d: %s" % (r["vial"], why))
        return self._finish(r, "failed", "no injection: " + why)

    def _data_written(self, r, st):
        """ChemStation's _DataFile$ names the run's data file (bare, with
        .D, or as a path), or <data_path>/<data_file>.D exists."""
        want = r["data_file"].casefold()
        got = (st.get("data_file") or "").replace("/", "\\").rsplit("\\", 1)[-1].casefold()
        if got and got in (want, want + ".d"):
            return True
        dp = st.get("data_path")
        return bool(dp) and os.path.isdir(os.path.join(dp, r["data_file"] + ".D"))

    # ── starting a held go ────────────────────────────────────────────────
    def _start(self, r, st, now):
        if not ops.supported("run-vial"):
            return self._finish(r, "refused", ops.PHASE0)
        waited = now - r["created_ts"]
        limit = self.stuck_minutes * 60
        if st is None:
            if waited >= limit:
                return self._give_up(r, now, None, "ChemStation did not answer")
            return None
        consent = bool(self.consent_fn())
        verdict, reason = ops.interlock(st, consent, expected_inst=r["inst_name"],
                                        busy_for_s=self.busy_for_fn())
        if verdict == ops.REFUSE:
            return self._finish(r, "refused", reason)
        if verdict == ops.WAIT:
            if waited >= limit:
                return self._give_up(r, now, st.get("acq_status"), reason)
            return None
        t = self.transport_fn()
        if t is None:
            return None
        try:
            if (st.get("method") or "").casefold() != r["method"].casefold():
                self._phase(r, "loading")
                ops.load_method(t, r["method"], self.consent_fn)
            ops.run_vial(t, r["name"], r["vial"], r["data_file"], self.consent_fn, r["inst_name"],
                         busy_for_s=self.busy_for_fn(),
                         before_run=lambda: self._phase(r, "sending"))
        except ops.NotReady:
            self._phase(r, "go")
            return None
        except (ops.Refused, ops.BadArgument) as exc:
            reason = exc.reason
            if reason == ops.CONSENT_OFF:      # it was on at the interlock above: turned off since
                reason = ops.CONSENT_LOST
            return self._finish(r, "refused", reason)
        except ops.Failed as exc:
            return self._finish(r, "failed", exc.reason)
        except DdeError as exc:
            log.warning("ChemStation did not answer while starting run %d: %s", r["run_id"], exc)
            return None
        return self._phase(r, "sent", report="started")

    def _give_up(self, r, now, acq, reason):
        mins = self.stuck_minutes
        self._event(now, "stuck", to=acq, method=r["method"], data_file=r["data_file"],
                    detail="vial %d waited %d min to start: %s" % (r["vial"], mins, reason))
        return self._finish(r, "refused", "not ready for %d min: %s" % (mins, reason))

    def cancel_pending(self, by):
        """An abort while a go is held: report it refused, send nothing."""
        r = self.runs.in_flight()
        if r is None or r["phase"] not in HOLDS:
            return False
        self._finish(r, "refused", "aborted before it started (%s)" % by)
        return True

    def note_abort(self, by):
        """An abort was sent for this agent's own run: report it failed once idle."""
        r = self.runs.in_flight()
        if r is not None and r["phase"] in OWNS:
            self.runs.mark_aborted(r["data_file"], by)

    # ── reports ───────────────────────────────────────────────────────────
    def _body(self, r, state, error):
        return {"state": state, "at": util.local_iso(self.clock()), "data_file": r["data_file"],
                "error": error, "status_after": self.block_fn(), "offline": bool(r["offline"])}

    def _event(self, now, kind, **kw):
        self.outbox.add_events([event(now, kind, **kw)])
        if kind in PROBLEM_KINDS:
            self.void_lease("run problem: %s" % kind)

    def _phase(self, r, phase, report=None):
        body = self._body(r, report, None) if report else None
        with self.ledger.txn() as db:
            self.runs.set_phase(r["data_file"], phase, db=db)
            if body is not None:
                self.outbox.add_run_report(r["run_id"], body, db=db)
        if report:
            log.info("run %d (%s): %s", r["run_id"], r["data_file"], report)
        return None

    def _finish(self, r, state, error=None):
        body = self._body(r, state, error)
        with self.ledger.txn() as db:
            self.runs.set_phase(r["data_file"], state, db=db)
            self.outbox.add_run_report(r["run_id"], body, db=db)
        log.log(logging.INFO if state == "ended" else logging.WARNING, "run %d (%s): %s%s",
                r["run_id"], r["data_file"], state, (" (%s)" % error) if error else "")
        self.next_ask = 0.0
        self.backoff = 0
        self._silent_since = None
        self._acq = self._acq_since = self._stuck_raised = None
        if state == "ended":
            self.last_end_ts = self.clock()
        else:
            self.last_end_ts = None
            self.void_lease("run %d %s" % (r["run_id"], state))
        return None

    # ── the offline lease (spec D17) ──────────────────────────────────────
    def note_try(self, cls):
        """One HTTP try's class (outbox deliveries and /next): 'unreachable',
        'delivered' or 'answered'. Any answer from the hub ends the lease."""
        self.hub_unreachable = cls == "unreachable"
        if cls == "answered":
            self.void_lease("the hub answered an outbox report")

    def void_lease(self, why):
        if not self.lease and self.lease_seq is None:
            return
        if self.lease:
            log.info("the lease of %d run(s) ended: %s", len(self.lease), why)
        self.lease = []
        self.lease_seq = None
        self.lease_expires = None
        self._save_lease()

    def _store_lease(self, seq, runs, expires):
        if not runs:
            return
        self.lease = list(runs)
        self.lease_seq = seq
        self.lease_expires = expires
        self._save_lease()
        log.info("lease: %d run(s) up to run %d, until %s", len(runs), runs[-1]["id"],
                 util.local_iso(expires))

    def _save_lease(self):
        value = ""
        if self.lease:
            value = json.dumps({"seq_id": self.lease_seq, "runs": self.lease,
                                "expires_ts": self.lease_expires})
        self.ledger.set_kv(LEASE_KEY, value)

    def _lease_checks(self, now):
        if not self.lease:
            return
        if self.lease_expires is not None and now >= self.lease_expires:
            self.void_lease("it expired")
        elif not self.consent_fn():
            self.void_lease("remote control was turned off at this PC")

    def _lease_waiting(self, now):
        """A lease run is waiting and the previous run ended LEASE_WAIT_S ago."""
        return (bool(self.lease) and self.last_end_ts is not None
                and now - self.last_end_ts >= LEASE_WAIT_S)

    def _lease_try(self, client, now):
        """Spec D17: the queued reports go first, even while the outbox waits
        to retry; /next is asked only once none is left. The try is the
        reports' when one could not be delivered (it counts as unreachable
        only for a network error, a timeout, a 5xx or a Cloudflare block),
        else /next's. The lease's next run starts only when this try is
        unreachable AND an earlier try, made at least LEASE_WAIT_S after the
        previous run ended, was unreachable too. Any answer (to a report or
        to /next) ends the lease."""
        confirmed = (self.next_unreachable_ts is not None
                     and self.next_unreachable_ts >= self.last_end_ts + LEASE_WAIT_S)
        left = self.outbox.deliver(client, force=True)
        if not self.lease:                       # the hub answered a report
            if left == 0:
                self._ask(client, now)
            return
        if left > 0:                             # a report is still queued: no /next
            if self.outbox.last_try != "unreachable":
                return
            self.next_unreachable_ts = now
            self._back_off(now, "the reports could not be delivered")
        elif self._ask(client, now) != "unreachable":
            return
        if not confirmed:
            return
        run = self.lease.pop(0)
        seq = self.lease_seq
        self._save_lease()
        took = self._accept(seq, run, offline=True)
        if took == "held":
            self.lease.insert(0, run)
            self._save_lease()
            return
        if took != "ok":
            self.void_lease("a lease run's data file was already used")
            return
        log.warning("the hub has been unreachable for %d s: run %d (vial %d) starts from the"
                    " lease", int(now - self.last_end_ts), run["id"], run["vial"])
