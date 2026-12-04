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

It has the DDE bridge's surface that ``core`` uses (``snapshot``,
``set_sequence``, ``set_stuck_minutes``, ``configure``, ``busy``,
``hold_starts``, ``start``, ``stop``, ``close``) but runs no vial and takes
no control request: remote control stays locked."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from . import corelog, logrules
from .outbox import Outbox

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
                 running_fn=None, consent_fn=None, wer_roots=None):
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
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._setup(cs_cfg, path)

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
        self._block = self.rules.block(log_found=False, inst_name=None,
                                       control_enabled=False, polled_at=None)

    # ── from other threads ────────────────────────────────────────────────
    def snapshot(self):
        with self._lock:
            return dict(self._block)

    def set_stuck_minutes(self, minutes):
        with self._lock:
            self._pending_stuck = minutes

    def set_sequence(self, seq_id):
        """The hub's sequences are not run from the log: nothing to do."""

    def configure(self, cs_cfg, path=None):
        """New settings (applied by the next step); another instrument
        number reads another log."""
        with self._lock:
            self._pending_cfg = (dict(cs_cfg), path)

    def busy(self):
        return False

    def hold_starts(self, on):
        """No run is ever started from here."""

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
        client = self.client_fn()
        if client is not None and self.outbox.pending():
            self.outbox.deliver(client)
        self.polled_at = local
        b = self.rules.block(log_found=bool(self.tail.found), inst_name=self.inst_name,
                             control_enabled=self.consent_fn(), polled_at=local)
        with self._lock:
            self._block = b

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
