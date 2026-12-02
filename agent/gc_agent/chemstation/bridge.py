"""The bridge (spec §4 Threads): one thread owns the DDE transport (a DDEML
instance belongs to the thread that made it) and runs the poller, the
runner and the executor's ops. The control thread hands it requests
through a priority queue (an abort first). snapshot() is the heartbeat's
chemstation block (master §5). Tests drive step(); start() runs it on its
own thread, every STEP_S or at once when a request arrives."""
from __future__ import annotations

import itertools
import logging
import queue
import threading
import time

from .. import util
from . import ops, probe
from .executor import Executor
from .outbox import Outbox, RunStore
from .poller import PROBLEM_KINDS, HookLog, Watcher, list_methods, read_status
from .runner import Runner
from .transport import DdeError, DdeNoServer

log = logging.getLogger("gc_agent.chemstation.bridge")

BLOCK_KEYS = ("bridge", "service", "cp_status", "acq_status", "acq_status_since", "method_on",
              "sequence_on", "method", "data_file", "sample", "inst_name", "control_enabled",
              "run", "abort_supported", "vial_supported", "polled_at")
STATUS_KEYS = ("cp_status", "acq_status", "method_on", "sequence_on", "method", "data_file",
               "sample", "inst_name")
STEP_S = 0.5
IN_FLIGHT_POLL_S = 2.0
INVENTORY_EVERY_S = 600
INVENTORY_RETRY_S = 30
RECONNECT_START_S = 5
RECONNECT_MAX_S = 60
CP_BUSY_STUCK_S = 60
PRUNE_EVERY_S = 86400          # finished runs over 30 days old are forgotten once a day
MAX_TEXT = 200
_UNSET = object()


def disabled_block(control_enabled):
    """The block a v9 agent sends while chemstation.enabled is off."""
    b = dict.fromkeys(BLOCK_KEYS)
    b["bridge"] = "disabled"
    b["control_enabled"] = bool(control_enabled)
    b["abort_supported"] = ops.supported("abort")
    b["vial_supported"] = ops.supported("run-vial")
    return b


def _dde_factory(service):
    from .dde import DdeTransport
    return DdeTransport(service)


class Bridge:
    def __init__(self, ledger, client_fn, cs_cfg, consent_fn, transport_factory=None,
                 clock=time.time, hook_log_path=None, request_heartbeat=None,
                 next_timeout=None, win_ini=None):
        self.ledger = ledger
        self.client_fn = client_fn
        self.consent_fn = consent_fn
        self.transport_factory = transport_factory or _dde_factory
        self.clock = clock
        self.win_ini = win_ini
        self.cfg = dict(cs_cfg)
        self.transport = None
        self.service = None
        self.state = "no-chemstation"
        self.detail = None
        self.status = None
        self.polled_at = None
        self._next_poll = 0.0
        self._reconnect = 0
        self._next_inventory = 0.0
        self._inventory = None
        self._next_prune = 0.0
        self._lock = threading.Lock()
        self._pending_cfg = None
        self._pending_seq = _UNSET
        self._pending_stuck = _UNSET
        self._queue = queue.PriorityQueue()
        self._counter = itertools.count()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self.outbox = Outbox(ledger, clock=clock)
        self.runs = RunStore(ledger, clock=clock)
        self.watcher = Watcher(clock)
        self.hook = HookLog(hook_log_path, ledger, clock=clock) if hook_log_path else None
        kw = {"next_timeout": next_timeout} if next_timeout else {}
        self.runner = Runner(self.outbox, self.runs, client_fn=client_fn,
                             transport_fn=lambda: self.transport, consent_fn=consent_fn,
                             block_fn=self.block, busy_for_fn=self.watcher.busy_for,
                             clock=clock, **kw)
        self.outbox.on_try = self.runner.note_try
        self.executor = Executor(self.outbox, self.runner, client_fn=client_fn,
                                 transport_fn=lambda: self.transport, consent_fn=consent_fn,
                                 block_fn=self.block, clock=clock,
                                 request_heartbeat=request_heartbeat)
        self._block = self.block()

    # ── from other threads ────────────────────────────────────────────────
    def submit(self, req):
        """A control request from the control thread (an abort jumps ahead)."""
        pri = 0 if isinstance(req, dict) and req.get("op") == "abort" else 1
        self._queue.put((pri, next(self._counter), req))
        self._wake.set()

    def set_sequence(self, seq_id):
        with self._lock:
            self._pending_seq = seq_id
        self._wake.set()

    def set_stuck_minutes(self, minutes):
        with self._lock:
            self._pending_stuck = minutes

    def configure(self, cs_cfg):
        with self._lock:
            self._pending_cfg = dict(cs_cfg)

    def snapshot(self):
        """The heartbeat's chemstation block (a copy; any thread)."""
        with self._lock:
            return dict(self._block)

    def busy(self):
        """A run is held or in flight (self-update waits; any thread)."""
        return self.runs.in_flight() is not None

    def hold_starts(self, on):
        """No new run starts while on (the self-update check; any thread)."""
        self.runner.hold_starts(on)

    # ── the block ─────────────────────────────────────────────────────────
    def block(self):
        st = self.status or {}
        b = dict.fromkeys(BLOCK_KEYS)
        b["bridge"] = self.state
        b["service"] = self.service
        for k in STATUS_KEYS:
            b[k] = st.get(k)
        since = self.watcher.acq_since
        b["acq_status_since"] = util.local_iso(since) if since is not None and self.status else None
        b["control_enabled"] = bool(self.consent_fn())
        b["run"] = self.runner.run_block()
        b["abort_supported"] = ops.supported("abort")
        b["vial_supported"] = ops.supported("run-vial")
        b["polled_at"] = util.local_iso(self.polled_at) if self.polled_at is not None else None
        for k, v in b.items():
            if isinstance(v, str):
                b[k] = v[:MAX_TEXT]
        return b

    # ── one pass (the bridge thread) ──────────────────────────────────────
    def step(self):
        now = self.clock()
        self._apply_pending()
        if self.transport is None and now >= self._next_poll:
            self._connect()                  # so a request in the queue can run at once
        self._drain_requests()
        if now >= self._next_poll:
            self._poll(now)
        self.executor.step(self.status)
        self.runner.step(self.status)
        if now >= self._next_inventory:
            self._send_inventory(now)
        if now >= self._next_prune:
            self._prune(now)
        client = self.client_fn()
        if client is not None and self.outbox.pending():
            self.outbox.deliver(client)
        b = self.block()
        with self._lock:
            self._block = b

    def _apply_pending(self):
        with self._lock:
            cfg, self._pending_cfg = self._pending_cfg, None
            seq, self._pending_seq = self._pending_seq, _UNSET
            stuck, self._pending_stuck = self._pending_stuck, _UNSET
        if cfg is not None:
            before = (self.cfg.get("instrument"), self.cfg.get("dde_service"))
            self.cfg = cfg
            if (cfg.get("instrument"), cfg.get("dde_service")) != before:
                log.info("ChemStation settings changed; reconnecting")
                self._drop_transport()
                self._next_poll = 0.0
        if seq is not _UNSET:
            self.runner.set_sequence(seq)
        if stuck is not _UNSET:
            self.runner.set_stuck_minutes(stuck)

    def _drain_requests(self):
        while True:
            try:
                _pri, _n, req = self._queue.get_nowait()
            except queue.Empty:
                return
            try:
                self.executor.handle(req)
            except Exception:
                log.exception("a control request failed")

    def _poll(self, now):
        in_flight = self.runs.in_flight() is not None
        self._next_poll = now + (IN_FLIGHT_POLL_S if in_flight
                                 else float(self.cfg.get("poll_seconds") or 5))
        events = []
        t = self._connect()
        if t is None:
            events = self._lost(now, None)
        else:
            try:
                st = read_status(t)
            except DdeNoServer as exc:
                events = self._lost(now, "no-chemstation", exc)
            except DdeError as exc:
                events = self._lost(now, "dde-error", exc)
            else:
                events = self._observe(now, st)
        hook_live = self.hook is not None and self.hook.exists()
        if hook_live:
            events = events + self.hook.read_new()
        if events:
            self.outbox.add_events(events)
            problems = sorted({e["kind"] for e in events if e["kind"] in PROBLEM_KINDS})
            if problems:
                self.runner.void_lease("run problem: %s" % ", ".join(problems))
        if hook_live:
            self.hook.commit()

    def _observe(self, now, st):
        self.status = st
        self.polled_at = now
        self._reconnect = 0
        self.watcher.emit_method_and_close = not (self.hook is not None and self.hook.exists())
        events = self.watcher.observe(st, owns_run=self.runner.owns_run(),
                                      holds_go=self.runner.holds_go(),
                                      stuck_minutes=self.runner.stuck_minutes)
        state = "cp-busy-stuck" if self.watcher.busy_for() > CP_BUSY_STUCK_S else "ok"
        if state != self.state:
            log.info("ChemStation bridge: %s", state)
        self.state = state
        self.detail = None
        return events

    def _lost(self, now, state, exc=None):
        if state is not None:
            if state != self.state:
                log.warning("ChemStation bridge: %s (%s)", state, exc)
            self.state = state
            self.detail = str(exc)[:MAX_TEXT] if exc is not None else None
            self._drop_transport()
        self.status = None
        self._reconnect = (RECONNECT_START_S if not self._reconnect
                           else min(self._reconnect * 2, RECONNECT_MAX_S))
        self._next_poll = now + self._reconnect
        self.watcher.emit_method_and_close = not (self.hook is not None and self.hook.exists())
        return self.watcher.observe(None)

    def _connect(self):
        if self.transport is not None:
            return self.transport
        service = self.cfg.get("dde_service") or probe.dde_service_from_win_ini(
            self.cfg.get("instrument", 1), path=self.win_ini)
        self.service = service
        if not service:
            self.state = "no-chemstation"
            self.detail = "no _DDEOnline for [PCS,%s] in win.ini" % self.cfg.get("instrument")
            return None
        try:
            self.transport = self.transport_factory(service)
        except DdeError as exc:
            self.state = "dde-error"
            self.detail = str(exc)[:MAX_TEXT]
            return None
        return self.transport

    def _drop_transport(self):
        t, self.transport = self.transport, None
        if t is not None:
            try:
                t.close()
            except Exception:
                log.exception("closing the DDE transport failed")

    def _send_inventory(self, now):
        names = list_methods((self.status or {}).get("meth_path"))
        if names is None:
            self._next_inventory = now + INVENTORY_RETRY_S
            return
        self._next_inventory = now + INVENTORY_EVERY_S
        if names != self._inventory:
            self.outbox.add_inventory(names)
            self._inventory = names

    def _prune(self, now):
        self._next_prune = now + PRUNE_EVERY_S
        n = self.runs.prune()
        if n:
            log.info("forgot %d finished run(s) over 30 days old", n)

    def close(self):
        """Release the transport (step-driven use; the thread does it itself)."""
        self._drop_transport()

    # ── the thread ────────────────────────────────────────────────────────
    def start(self):
        self._thread = threading.Thread(target=self._run, name="gc-agent-chemstation",
                                        daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout=15.0):
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        log.info("ChemStation bridge started (instrument %s)", self.cfg.get("instrument"))
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("unexpected error in the ChemStation bridge")
            self._wake.wait(STEP_S)
            self._wake.clear()
        self._drop_transport()
        log.info("ChemStation bridge stopped")
