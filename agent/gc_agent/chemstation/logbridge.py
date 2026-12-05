"""The log bridge (v9.1, spec §24): the agent's own thread that reads
ChemStation's log and never sends ChemStation anything.

Every ``POLL_S`` (2 s) it reads what ChemStation added to its log
(``corelog.LogTail``: open, read at most 2 MB, close), every
``PROCESS_EVERY_S`` (30 s) it lists processes for ChemMain.exe (when it is
gone, WER's report folders are listed for an ``AppCrash_ChemMain.exe_*``
newer than its last sighting: "ChemStation crashed"), and
``logrules.Rules`` turns both into the events (queued in the outbox and sent
to the hub's ``/events``, like the DDE bridge's) and the heartbeat block
(``snapshot``). The first read is the start-up tail: it sets the state and
raises nothing. A missing log is retried every poll (``no-chemstation``,
"ChemStation's log isn't there"; GC-1 may not write one).

v9.3 (spec §26): it also sends the hub the method list, which only the
locked DDE bridge did before: ``poller.list_methods`` (a read-only folder
listing) of ``corelog.methods_path`` (ChemStation.ini's ``_METHPATH$``, else
``<_INSTPATH$>METHODS``), at start and every ``INVENTORY_EVERY_S`` (10 min),
again after ``INVENTORY_RETRY_S`` (30 s) when the folder can't be read
(ChemStation.ini still read at most once a minute), and queued only when the
list changed. It doesn't need the log.

It has the DDE bridge's surface that ``core`` uses (``snapshot``,
``set_sequence``, ``set_stuck_minutes``, ``configure``, ``busy``,
``hold_starts``, ``start``, ``stop``, ``close``).

v9.4 (spec §27): it also carries ChemStation's command line. Every
``PROCESS_EVERY_S`` it looks for the box (``cmdline.CmdLine.status``: the
window list only, nothing sent) and the block says ``cmdline`` ("ok" or
"not-found") with ``cmdline_detail`` (why); ``abort_supported`` is the box
being found (abort is StopMethod), ``vial_supported`` stays false (no
run-vial without DDE). The table runner (``seqrunner.SeqRunner``) runs on
this thread: ``set_sequence`` passes the hub's sequence and state,
``submit`` the control requests (an abort first), and the block names the
row in progress. The four phase-0 steps (``phase0``: read-table,
write-test-table, run-test, abort-test, restore-table) arrive the same way, from
the hub's Setup page. A command reaches ChemStation only with the tray's
Allow remote control on AND the box found (``cmd_consent``), asked again
right before each command. DDE stays locked."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

import queue

from . import cmdline, corelog, logrules, phase0, poller
from .bridge import INVENTORY_EVERY_S, INVENTORY_RETRY_S
from .outbox import Outbox
from .seqrunner import SeqRunner

log = logging.getLogger("gc_agent.chemstation.logbridge")

POLL_S = 2.0
PROCESS_EVERY_S = 30.0
INI_EVERY_S = 60.0           # ChemStation.ini read at most this often while the log is missing
CRASH_SLACK_S = 60.0         # a WER report this much older than the last sighting still counts


def _epoch(dt):
    """A naive local datetime as clock seconds (the outbox dates events)."""
    return time.mktime(dt.timetuple()) + dt.microsecond / 1e6


class LogBridge:
    def __init__(self, ledger, client_fn, cs_cfg, clock=time.time, path=None, ini_path=None,
                 running_fn=None, consent_fn=None, wer_roots=None, cmd_factory=None,
                 answers_dir=None, request_heartbeat=None):
        self.client_fn = client_fn
        self.clock = clock
        self.ini_path = ini_path
        self.running_fn = running_fn or corelog.chemstation_running
        self.consent_fn = consent_fn or (lambda: False)
        self.wer_roots = wer_roots          # None: %ProgramData%'s WER folders
        self.outbox = Outbox(ledger, clock=clock)
        self._lock = threading.Lock()
        self._pending_stuck = None
        self._pending_cfg = None
        self._pending_seq = None
        self._requests = queue.PriorityQueue()
        self._req_n = 0
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        # v9.4: the command line (found every PROCESS_EVERY_S) and the table runner
        self.cmdline_state, self.cmdline_why = None, None
        self.cmd = (cmd_factory(clock, self.cmd_consent) if cmd_factory else
                    cmdline.CmdLine(clock=clock, consent_fn=self.cmd_consent,
                                    answers_dir=str(answers_dir) if answers_dir else None))
        self._setup(cs_cfg, path)
        self.runner = SeqRunner(self.outbox, ledger, client_fn=client_fn, cmd=self.cmd,
                                consent_fn=self.cmd_consent, block_fn=lambda: self._block,
                                inst_name_fn=lambda: self.inst_name, clock=clock,
                                request_heartbeat=request_heartbeat)
        self.outbox.on_try = self.runner.note_try
        # v9.4: the four phase-0 steps, as control requests from the hub's Setup page
        self.phase0 = phase0.Phase0(self.cmd, self.outbox, client_fn=client_fn,
                                    consent_fn=self.cmd_consent, block_fn=lambda: self._block,
                                    busy_fn=lambda: (self.runner.busy()
                                                     or self.runner.seq_id is not None),
                                    inst_name_fn=lambda: self.inst_name, clock=clock)

    def cmd_ok(self):
        return self.cmdline_state == "ok"

    def cmd_consent(self):
        """A command may reach ChemStation: the tray's Allow remote control and the box found."""
        return bool(self.consent_fn()) and self.cmd_ok()

    def _setup(self, cs_cfg, path):
        self.cfg = dict(cs_cfg)
        instrument = self.cfg.get("instrument", 1)
        self._path_given = bool(path)
        self.path = path or corelog.log_path(instrument, self.ini_path)
        self.tail = corelog.LogTail(self.path)
        self._next_ini = 0.0
        self.rules = logrules.Rules()
        self.inst_name = None
        self.started = False
        self.found = None
        self.polled_at = None
        self._next_process = 0.0
        self._seen_running_at = None
        self._next_inventory = 0.0          # the method list: at start, then every 10 min
        self._inventory = None
        self._methods_path = None           # from ChemStation.ini, read at most every INI_EVERY_S
        self._methods_path_at = 0.0
        self._methods_unread = None
        self._block = self.rules.block(log_found=False, inst_name=None,
                                       control_enabled=False, polled_at=None)
        self._block.update(cmdline=None, cmdline_detail=None)

    # ── from other threads ────────────────────────────────────────────────
    def snapshot(self):
        with self._lock:
            return dict(self._block)

    def set_stuck_minutes(self, minutes):
        with self._lock:
            self._pending_stuck = minutes

    def set_sequence(self, seq_id, state=None):
        """The hub's active sequence and its state, for the table runner."""
        with self._lock:
            self._pending_seq = (seq_id, state)
        self._wake.set()

    def submit(self, req):
        """A control request from the control thread (an abort jumps ahead)."""
        pri = 0 if isinstance(req, dict) and req.get("op") == "abort" else 1
        with self._lock:
            self._req_n += 1
            n = self._req_n
        self._requests.put((pri, n, req))
        self._wake.set()

    def configure(self, cs_cfg, path=None):
        """New settings (applied by the next step); another instrument
        number reads another log."""
        with self._lock:
            self._pending_cfg = (dict(cs_cfg), path)

    def busy(self):
        """ChemStation runs the hub's table or a phase-0 step (the self-update waits)."""
        return self.runner.busy() or self.phase0.busy()

    def hold_starts(self, on):
        self.runner.hold_starts(on)

    # ── one pass ──────────────────────────────────────────────────────────
    def step(self):
        with self._lock:
            stuck, self._pending_stuck = self._pending_stuck, None
            cfg, self._pending_cfg = self._pending_cfg, None
        if cfg is not None:
            cs_cfg, path = cfg
            if cs_cfg.get("instrument") != self.cfg.get("instrument") or path is not None:
                keep = self.rules.stuck_minutes
                self._setup(cs_cfg, path)
                self.rules.set_stuck_minutes(keep)
                log.info("ChemStation log: now %s", self.path)
            else:
                self.cfg = cs_cfg
        if stuck is not None:
            self.rules.set_stuck_minutes(stuck)
        now = self.clock()
        local = datetime.fromtimestamp(now)
        events = []
        if not self.started:
            if now >= self._next_ini:
                # ChemStation.ini at most once a minute while the log isn't there
                # (GC-1 may never have one); a path it names later is picked up
                self._next_ini = now + INI_EVERY_S
                instrument = self.cfg.get("instrument", 1)
                self.inst_name = corelog.inst_name(instrument, self.ini_path)
                if not self._path_given:
                    path = corelog.log_path(instrument, self.ini_path)
                    if path != self.path:
                        log.info("ChemStation's log: now %s", path)
                        self.path, self.tail = path, corelog.LogTail(path)
            try:
                self.rules.warm(self.tail.start(), now=local, t=now)
                self.started = True
                log.info("reading ChemStation's log %s", self.path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                log.warning("cannot read ChemStation's log %s: %s", self.path, exc)
        else:
            try:
                events.extend(self.rules.feed(self.tail.poll(), t=now))
            except OSError as exc:
                log.warning("cannot read ChemStation's log %s: %s", self.path, exc)
        if self.found is not self.tail.found:
            if self.tail.found is False:
                log.warning("ChemStation's log isn't there: %s", self.path)
            self.found = self.tail.found
        if now >= self._next_process:
            self._next_process = now + PROCESS_EVERY_S
            state, why = self.cmd.status()                 # the window list only: nothing sent
            if state != self.cmdline_state:
                log.info("ChemStation's command line: %s%s", state, (" (%s)" % why) if why else "")
            self.cmdline_state, self.cmdline_why = state, why
            running = self.running_fn()
            crashed = None
            if running is False and self._seen_running_at is not None:
                crashed = corelog.chemstation_crashed(self._seen_running_at - CRASH_SLACK_S,
                                                      roots=self.wer_roots)
                self._seen_running_at = None
            elif running:
                self._seen_running_at = now
            events.extend(self.rules.process(running, local, crashed=crashed))
        events.extend(self.rules.tick(local, t=now))
        if events:
            for e in events:
                e["at"] = _epoch(e["at"])
            self.outbox.add_events(events)
        self._run_table(events)
        if now >= self._next_inventory:
            self._send_inventory(now)
        client = self.client_fn()
        if client is not None and self.outbox.pending():
            self.outbox.deliver(client)
        self.polled_at = local
        b = self.rules.block(log_found=bool(self.tail.found), inst_name=self.inst_name,
                             control_enabled=self.consent_fn(), polled_at=local)
        b["cmdline"], b["cmdline_detail"] = self.cmdline_state, self.cmdline_why
        b["table_note"] = self.phase0.note                 # the lab's table not put back: why
        b["abort_supported"] = self.cmd_ok()               # abort is StopMethod (v9.4)
        b["run"] = self.runner.run_block()
        with self._lock:
            self._block = b

    def _run_table(self, events):
        """v9.4: the hub's sequence and control requests, then one pass of the
        table runner on the log's state."""
        with self._lock:
            seq, self._pending_seq = self._pending_seq, None
        if seq is not None:
            self.runner.set_sequence(*seq)
        while True:
            try:
                _pri, _n, req = self._requests.get_nowait()
            except queue.Empty:
                break
            try:
                if isinstance(req, dict) and req.get("op") in phase0.OPS:
                    self.phase0.handle(req, self.rules.state)
                else:
                    self.runner.handle_request(req)
            except Exception:
                log.exception("a control request failed")
        if self.started:
            self.runner.step(self.rules.state, events)
            self.phase0.step(self.rules.state)

    def _send_inventory(self, now):
        """The method folders in ChemStation's method folder (the DDE bridge's
        ``_send_inventory``, its folder from ChemStation.ini): queued for the
        hub's ``/inventory`` when the list changed."""
        path, why = self._methods_path, ""
        try:
            if path is None or now >= self._methods_path_at + INI_EVERY_S:
                path = corelog.methods_path(self.cfg.get("instrument", 1), self.ini_path)
                self._methods_path, self._methods_path_at = path, now
            names = poller.list_methods(path)
        except OSError as exc:
            names, why = None, " (%s)" % exc
        if names is None:
            if path != self._methods_unread:           # said once per folder, retried quietly
                log.warning("ChemStation's method folder can't be read: %s%s", path, why)
                self._methods_unread = path
            self._next_inventory = now + INVENTORY_RETRY_S
            return
        self._methods_unread = None
        self._next_inventory = now + INVENTORY_EVERY_S
        if names != self._inventory:
            self.outbox.add_inventory(names)
            self._inventory = names
            log.info("ChemStation's methods (%s): %d", path, len(names))

    def close(self):
        """Nothing is held open between reads."""

    # ── the thread ────────────────────────────────────────────────────────
    def start(self):
        self._thread = threading.Thread(target=self._run, name="gc-agent-chemstation-log",
                                        daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout=15.0):
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        log.info("ChemStation log bridge started (instrument %s)", self.cfg.get("instrument"))
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("unexpected error in the ChemStation log bridge")
            self._wake.wait(POLL_S)
        log.info("ChemStation log bridge stopped")
