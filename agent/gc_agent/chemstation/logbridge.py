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

v9.5 (spec §28): it carries the GC Hub macro (``macrolink.MacroLink``),
which runs inside ChemStation and talks to the agent only through files in
its mailbox: nothing is typed into ChemStation's windows (v9.4's
command-line box is gone). Every step it reads the macro's state
(``macrostate``: the heartbeat, stopped.txt, whether it is installed in
CORE, ChemMain.exe running) and the block says it (``macro``: ok /
not-installed / installed-not-running / stopped / offline / stale / closed,
``macro_detail``, ``macro_version``); ``abort_supported`` is the macro
running (abort is StopMethod), ``vial_supported`` stays false (no run-vial
without DDE). The table runner (``seqrunner.SeqRunner``) runs on this
thread: ``set_sequence`` passes the hub's sequence and state, ``submit`` the
control requests (an abort first), and the block names the row in
progress. The four phase-0 steps (``phase0``) and the hub's macro requests
(``macrosetup``: check, install) arrive the same way, from the hub's Setup
page. A command reaches ChemStation only with the tray's Allow remote
control on AND the macro running (``cmd_consent``), asked again right
before each command; a refusal names the real cause (``consent_why``). The
mode and the dialog guard are the hub's settings (``macro_mode``,
``macro_cp_guard``), which phase 0 decides; until then the safe defaults
(ChemStation's own processor, the guard on). DDE stays locked."""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime

import queue

from . import (corelog, logrules, macroinstall, macrolink, macrosetup, macrostate, phase0,
               poller, seqfile)
from .cmderrors import CONSENT_OFF
from .bridge import INVENTORY_EVERY_S, INVENTORY_RETRY_S
from .outbox import Outbox
from .seqrunner import SeqRunner

log = logging.getLogger("gc_agent.chemstation.logbridge")

POLL_S = 2.0
PROCESS_EVERY_S = 30.0
INI_EVERY_S = 60.0           # ChemStation.ini read at most this often while the log is missing
LOCATE_EVERY_S = 60.0        # v9.5: whether the macro is installed in CORE, read this often
SEQ_TABLE_EVERY_S = 10.0     # active .S sequence table refresh interval while running
ALS_INFO_EVERY_S = 600.0     # injector method metadata refresh interval (10 min)
MACRO_MODE, MACRO_CP_GUARD = "cp", True   # the safe defaults until phase 0 decides (spec §28)
MACRO_CMD_ENCODING = "utf-16-le"         # GC-2 writes UTF-16 LE; phase 0 says if ANSI reads too
CRASH_SLACK_S = 60.0         # a WER report this much older than the last sighting still counts


def _epoch(dt):
    """A naive local datetime as clock seconds (the outbox dates events)."""
    return time.mktime(dt.timetuple()) + dt.microsecond / 1e6


class LogBridge:
    def __init__(self, ledger, client_fn, cs_cfg, clock=time.time, path=None, ini_path=None,
                 running_fn=None, consent_fn=None, wer_roots=None, cmd_factory=None,
                 answers_dir=None, request_heartbeat=None, locate_fn=None, mailbox=None,
                 version_fn=None, cs_mailbox=None, confirm_fn=None):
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
        # v9.5: the GC Hub macro. MacroLink asks the tray itself (it checks the macro
        # first, so its refusal names the real cause); the logic asks cmd_consent.
        self.mailbox = str(mailbox) if mailbox else macrolink.default_mailbox()
        self.cs_mailbox = cs_mailbox or self.mailbox      # ChemStation's name for it (the same)
        self.locate_fn = locate_fn or (lambda: macroinstall.locate(ini_path=self.ini_path))
        self.version_fn = version_fn or (lambda: "dev")
        self.macro = macrostate.State("not-installed")
        self._running = None
        self._found = None
        self._next_locate = 0.0
        self.cmd = (cmd_factory(clock, self.consent_fn) if cmd_factory else
                    macrolink.MacroLink(self.mailbox, consent_fn=self.consent_fn, clock=clock))
        self._setup(cs_cfg, path)
        self._apply_macro_settings(self.cfg)
        self.runner = SeqRunner(self.outbox, ledger, client_fn=client_fn, cmd=self.cmd,
                                consent_fn=self.cmd_consent, block_fn=lambda: self._block,
                                inst_name_fn=lambda: self.inst_name, clock=clock,
                                request_heartbeat=request_heartbeat,
                                consent_why_fn=self.consent_why, pc_fn=self.pc_run)
        self.outbox.on_try = self.runner.note_try
        # the four phase-0 steps, as control requests from the hub's Setup page
        self.phase0 = phase0.Phase0(self.cmd, self.outbox, client_fn=client_fn,
                                    consent_fn=self.cmd_consent, block_fn=lambda: self._block,
                                    busy_fn=lambda: (self.runner.busy()
                                                     or self.runner.seq_id is not None),
                                    inst_name_fn=lambda: self.inst_name, clock=clock,
                                    consent_why_fn=self.consent_why,
                                    table_busy_fn=lambda: self.runner.busy())
        self.runner.others_busy_fn = self.phase0.busy      # v10.5: no write-table during one
        self._apply_abort_wait(self.cfg)
        # v9.5: the hub's macro requests (check, install): the tray's consent only
        # (stage-2 review: an install also needs this GC's switch in the hub and a person
        # who says Yes on the PC's screen)
        self.macro_setup = macrosetup.MacroSetup(
            self.outbox, client_fn, consent_fn=self.consent_fn, block_fn=lambda: self._block,
            locate_fn=self.locate_fn, mailbox=self.cs_mailbox, version_fn=self.version_fn,
            after=self.refresh_install, local_mailbox=self.mailbox, confirm_fn=confirm_fn,
            allowed_fn=lambda: self.cfg.get("macro_install_allowed") is True, clock=clock)

    def cmd_ok(self):
        return self.macro.state == "ok"

    def cmd_consent(self):
        """A command may reach ChemStation: the tray's Allow remote control and the macro
        running."""
        return bool(self.consent_fn()) and self.cmd_ok()

    def consent_why(self):
        """Why a command may not reach ChemStation now, the real cause first (the macro,
        then the tray), or None."""
        if not self.cmd_ok():
            return macrolink.NOT_RUNNING % (self.macro.detail or macrostate.WORDS[self.macro.state])
        if not self.consent_fn():
            return CONSENT_OFF
        return None

    def refresh_install(self):
        """Read again at the next step whether the macro is installed (after an install)."""
        self._next_locate = 0.0

    def _apply_abort_wait(self, cfg):
        """v9.5.2: the hub's abort_wait_s (20-600 s), else the agent's 60 s."""
        w = cfg.get("abort_wait_s")
        ok = isinstance(w, (int, float)) and not isinstance(w, bool) and 20 <= w <= 600
        self.runner.abort_wait_s = self.phase0.abort_wait_s = (
            float(w) if ok else phase0.ALS_WAIT_S)

    def _apply_macro_settings(self, cfg):
        """The hub's settings phase 0 decides, else the safe defaults."""
        mode = cfg.get("macro_mode", MACRO_MODE)
        guard = cfg.get("macro_cp_guard", MACRO_CP_GUARD)
        enc = cfg.get("macro_cmd_encoding", MACRO_CMD_ENCODING)
        if hasattr(self.cmd, "mode"):
            self.cmd.mode = mode if mode in macrolink.MODES else MACRO_MODE
        if hasattr(self.cmd, "cp_guard"):
            self.cmd.cp_guard = guard if isinstance(guard, bool) else MACRO_CP_GUARD
        if hasattr(self.cmd, "cmd_encoding"):
            self.cmd.cmd_encoding = (enc if enc in macrolink.CMD_ENCODINGS
                                     else MACRO_CMD_ENCODING)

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
        self._data_path = None              # from ChemStation.ini, read at most every INI_EVERY_S
        self._data_path_at = 0.0
        self._seq_table = None
        self._next_seq_table = 0.0
        self._als_info = None
        self._method_timings = None
        self._als_method = None
        self._next_als_info = 0.0
        self._block = self.rules.block(log_found=False, inst_name=None,
                                       control_enabled=False, polled_at=None)
        self._block.update(macro=None, macro_detail=None, macro_version=None)

    # ── from other threads ────────────────────────────────────────────────
    def snapshot(self):
        with self._lock:
            return dict(self._block)

    def set_stuck_minutes(self, minutes):
        with self._lock:
            self._pending_stuck = minutes

    def set_sequence(self, seq_id, state=None, rev=None):
        """The hub's active sequence, its state, and optional revision, for the table runner."""
        with self._lock:
            self._pending_seq = (seq_id, state, rev)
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

    def _ours(self):
        """Whether the agent is following a sequence of its own (a hub block in the
        table runner, including one stuck stopping, or a phase-0 test)."""
        return self.runner.t is not None or self.phase0.busy()

    def _typed_at(self):
        """When the agent last typed RunSequence (runner or phase 0), its clock."""
        times = [t for t in (self.runner.run_typed_at, self.phase0.run_typed_at)
                 if t is not None]
        return max(times) if times else None

    def pc_run(self):
        """v10.2: "sequence" while ChemStation runs a sequence started at the GC, else None."""
        if not self.started or not self.tail.found or self.rules.cs_running is False:
            return None
        return logrules.pc_run(self.rules.state, ours=self._ours(),
                               typed_at=self._typed_at(),
                               seq_t=self.rules.seq_started_t())

    def hold_starts(self, on):
        self.runner.hold_starts(on)

    def mark_clean_update_restart(self):
        """v10.5: planned self-update between blocks; updated process continues cleanly."""
        self.runner.mark_clean_update_restart()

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
            self._apply_macro_settings(self.cfg)
            self._apply_abort_wait(self.cfg)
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
            self._running = running
            crashed = None
            if running is False and self._seen_running_at is not None:
                crashed = corelog.chemstation_crashed(self._seen_running_at - CRASH_SLACK_S,
                                                      roots=self.wer_roots)
                self._seen_running_at = None
            elif running:
                self._seen_running_at = now
            events.extend(self.rules.process(running, local, crashed=crashed))
        events.extend(self.rules.tick(local, t=now))
        self._read_macro(now)
        if events:
            for e in events:
                e["at"] = _epoch(e["at"])
            self.outbox.add_events(events)
        self._refresh_seq_table(now)
        self._refresh_als_info(now)
        self._run_table(events)
        if now >= self._next_inventory:
            self._send_inventory(now)
        client = self.client_fn()
        if client is not None and self.outbox.pending():
            self.outbox.deliver(client)
        self.polled_at = local
        b = self.rules.block(log_found=bool(self.tail.found), inst_name=self.inst_name,
                             control_enabled=self.consent_fn(), polled_at=local,
                             ours=self._ours(), typed_at=self._typed_at(),
                             seq_table=self._seq_table, als_info=self._als_info,
                             method_timings=self._method_timings)
        b.update(self.macro.block())                       # v9.5: the GC Hub macro's state
        b["table_note"] = self.phase0.note                 # the lab's table not put back: why
        b["abort_supported"] = self.cmd_ok()               # abort is StopMethod
        b["run"] = self.runner.run_block()
        with self._lock:
            self._block = b

    def _read_macro(self, now):
        """The macro's state (files only: nothing sent to ChemStation); whether it is
        installed is read every LOCATE_EVERY_S, and right after an install."""
        if now >= self._next_locate:
            self._next_locate = now + LOCATE_EVERY_S
            try:
                self._found = self.locate_fn()
            except (OSError, ValueError) as exc:
                log.warning("could not look for the GC Hub macro in ChemStation: %s", exc)
                self._found = None
        if hasattr(self.cmd, "clear_renamed"):
            self.cmd.clear_renamed()             # also while idle (stop-close.done after a close)
        state = macrostate.read(self.cmd, running=self._running, found=self._found,
                                cs_started=self.rules.state.started_at)
        if state.state != self.macro.state:
            log.info("GC Hub macro: %s", state.words())
        self.macro = state

    def _get_data_path(self, now):
        if self._data_path is None or now >= self._data_path_at + INI_EVERY_S:
            self._data_path = corelog.data_path(self.cfg.get("instrument", 1), self.ini_path)
            self._data_path_at = now
        return self._data_path

    def _get_methods_path(self, now):
        if self._methods_path is None or now >= self._methods_path_at + INI_EVERY_S:
            self._methods_path = corelog.methods_path(self.cfg.get("instrument", 1), self.ini_path)
            self._methods_path_at = now
        return self._methods_path

    def _refresh_seq_table(self, now):
        st = self.rules.state
        active = (self.started and self.rules.cs_running is not False
                  and (st.sequence_on == 1 or st.acq_status in logrules.RUNNING_STATES))
        if not active:
            self._seq_table = None
            self._next_seq_table = 0.0
            return
        if now < self._next_seq_table:
            return
        self._next_seq_table = now + SEQ_TABLE_EVERY_S
        try:
            dp = self._get_data_path(now)
            roots = [dp] if dp else []
            self._seq_table = seqfile.find_active_sequence(
                roots, recent_data_dir=st.last_data_dir, current_vial=st.vial)
        except Exception as exc:
            log.debug("could not read active sequence table: %s", exc)

    def _refresh_als_info(self, now):
        method = self.rules.state.method
        if not method:
            self._als_info = None
            self._method_timings = None
            self._als_method = None
            return
        if method != self._als_method or now >= self._next_als_info:
            self._als_method = method
            self._next_als_info = now + ALS_INFO_EVERY_S
            try:
                mpath = self._get_methods_path(now)
                mdir = os.path.join(mpath, method)
                self._als_info = seqfile.parse_injector_method(mdir)
                self._method_timings = seqfile.parse_method_timings(mdir)
            except Exception as exc:
                log.debug("could not read injector method info for %s: %s", method, exc)
                self._als_info = None
                self._method_timings = None

    def _run_table(self, events):
        """v9.4: the hub's sequence and control requests, then one pass of the
        table runner on the log's state."""
        with self._lock:
            seq, self._pending_seq = self._pending_seq, None
        if seq is not None:
            sid, state, rev = seq
            self.runner.set_sequence(sid, state, rev=rev)
        while True:
            try:
                _pri, _n, req = self._requests.get_nowait()
            except queue.Empty:
                break
            try:
                if isinstance(req, dict) and req.get("op") in phase0.OPS:
                    self.phase0.handle(req, self.rules.state)
                elif isinstance(req, dict) and req.get("op") in macrosetup.OPS:
                    self.macro_setup.handle(req)
                else:
                    # v10.5: write-table checks the log's state (ChemStation idle)
                    self.runner.handle_request(req, st=self.rules.state if self.started
                                               else None)
            except Exception:
                log.exception("a control request failed")
        try:
            self.macro_setup.step()              # an install the person at the PC answered
        except Exception:
            log.exception("the GC Hub macro's install failed")
        if self.started:
            self.runner.step(self.rules.state, events, seq_table=self._seq_table)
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
