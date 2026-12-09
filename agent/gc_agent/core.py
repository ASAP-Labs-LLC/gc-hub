"""The agent's main loop: scan → send → heartbeat (+ commands) → results
mirror → self-update, plus the state the tray and the hub see.

``tick()`` does whatever is due and returns an exit code when the agent
should stop (0 quit, 3 restart) or None. ``run()`` loops over it. The tray
talks to the loop only through ``request()`` and ``snapshot()``.

When agent.json chemstation.enabled is on, a bridge thread and a control
thread run beside the loop (spec §4); the self-update waits while a run is
held or in flight. v9.0.1: never while ``chemstation.rules.BRIDGE_LOCKED``
(reading ChemStation over DDE crashed it on GC-2): no Bridge, no
ControlPoller, no consent; the heartbeat sends ``disabled_block``, and
agent.json is written with chemstation.enabled false and no DDE service.
v9.3: ``snapshot()["remote_control_locked"]`` tells the tray (its remote
control item shows greyed out), and a tray allow-remote-control is ignored.

v9.1 (spec §24): when agent.json chemstation.log_enabled is on (the hub's
cs_config.log_enabled), a log bridge thread reads ChemStation's own log
(``chemstation.logbridge``) and the heartbeat carries its block. It needs
no DDE, so the lock leaves it be.

v9.4 (spec §27): the log bridge also carries ChemStation's command line and
the table runner; a control long-poll runs beside it (wake, abort), the
heartbeat answer's ``cs_sequence`` (id and state) reaches it, and the
self-update waits while ChemStation runs the hub's table. The tray's Allow
remote control is available once the command-line box is found (the
snapshot's ``remote_control_locked`` is false then); DDE stays locked.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import socket
import sqlite3
import threading
import time
from pathlib import Path

from . import config, mirror, updater, util
from .client import CLOUDFLARE_BLOCKED, HubClient, NetworkError
from .ledger import Ledger
from .mirror import Mirror, MirrorError, MirrorFetchError
from .scanner import Scanner
from .sender import Sender
from .chemstation import rules as cs_rules
from .chemstation.bridge import Bridge, disabled_block
from .chemstation.control import ControlPoller
from .chemstation.logbridge import LogBridge
from .chemstation.outbox import RunStore

log = logging.getLogger("gc_agent.core")

EXIT_QUIT = 0
EXIT_RESTART = 3
UPDATE_EVERY = 3600
UPDATE_MISMATCH_MIN_GAP = 300
SEND_BATCH = 50
COMMANDS = ("restart", "pause", "resume", "retry-rejected", "adopt-mirror")


def heartbeat_seconds(env=None):
    env = os.environ if env is None else env
    try:
        v = float(env.get("GC_AGENT_HEARTBEAT_SECONDS", "30"))
        return v if v > 0 else 30.0
    except ValueError:
        return 30.0


def effective_poll(cfg, env=None):
    """poll_seconds, floored at 1 s unless GC_AGENT_FAST_POLL=1 (tests only)."""
    env = os.environ if env is None else env
    v = float(cfg["poll_seconds"])
    return v if env.get("GC_AGENT_FAST_POLL") == "1" else max(v, 1.0)


def read_version(directory):
    try:
        line = (Path(directory) / "VERSION").read_text(encoding="utf-8").splitlines()[0].strip()
        return line or "dev"
    except (OSError, IndexError):
        return "dev"


class Agent:
    def __init__(self, root, running_dir, clock=time.time, hostname=None,
                 cs_transport_factory=None, cs_threads=True, cs_log_factory=None):
        self.root = Path(root)
        self.running_dir = Path(running_dir)
        self.clock = clock
        self.host = hostname or socket.gethostname()
        self.cfg_path = self.root / "agent.json"
        self.log_path = self.root / "agent.log"
        self.version = read_version(self.running_dir)
        self.package_sha = updater.package_sha_of(self.running_dir)
        try:
            self.updates_enabled = (self.running_dir.resolve().parent
                                    == (self.root / "versions").resolve())
        except OSError:
            self.updates_enabled = False

        self.ledger = Ledger(self.root / "ledger.db")
        self.scanner = Scanner(self.ledger, clock=clock)
        self.cfg = None
        self.cfg_error = None
        self.watch_error = None
        self.mirror_error = None
        self.scan_error = None
        self.client = None
        self.sender = Sender(self.ledger, None, clock=clock)
        self.mirror = None
        self.hb_problem = None          # None | "auth-error" | "hub-unreachable"
        self.hb_error = None
        self._cfg_sig = None
        self._actions = queue.Queue()
        self._lock = threading.Lock()
        self._last_reported_state = None
        self._revert_note = None
        self._revert_pending = False
        self.exit_code = None
        now = clock()
        self._next_scan = now
        self._next_hb = now
        self._next_update = now          # checked at start
        self._last_update_check = None
        # the ChemStation bridge (spec §4): on when agent.json chemstation.enabled
        self.cs_transport_factory = cs_transport_factory
        self.cs_threads = cs_threads
        self.cs_log_factory = cs_log_factory
        self.bridge = None
        self.logbridge = None            # v9.1: reads ChemStation's own log
        self.control = None
        self._control_stop = None
        self._bridge_cfg = None
        self.cs_error = None
        self._cs_lock_noted = False      # v9.0.1: "not started: locked" logged once
        self._hb_now = threading.Event()
        self.sender.run_for = RunStore(self.ledger, clock=clock).run_for_cdf
        self._load_config(initial=True)
        self._read_revert_note()

    # ── config ───────────────────────────────────────────────────────────
    def _sig(self):
        try:
            st = os.stat(str(self.cfg_path))
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _load_config(self, initial=False):
        self._cfg_sig = self._sig()
        try:
            cfg = config.load(self.cfg_path)
        except config.ConfigError as exc:
            self.cfg_error = str(exc)
            log.error("%s", exc)
            return
        self.cfg = cfg
        self.cfg_error = None
        self.client = HubClient(cfg["hub_url"], cfg["token"], version=self.version,
                                lan_url=cfg.get("lan_url") or "")
        self.sender.config_changed(self.client)
        self.hb_problem = None
        mp = cfg.get("results_mirror_path") or ""
        self.mirror = Mirror(mp, self.ledger) if mp else None
        self.mirror_error = None
        self._next_scan = self.clock()
        if not initial:
            log.info("agent.json reloaded")
            self._next_hb = self.clock()

    def _maybe_reload(self):
        if self._sig() != self._cfg_sig:
            self._load_config()

    def _set_paused(self, paused):
        if self.cfg is None:
            return
        try:
            config.set_key(self.cfg_path, "paused", bool(paused))
        except (config.ConfigError, OSError) as exc:
            log.error("cannot save paused=%s: %s", paused, exc)
        self.cfg["paused"] = bool(paused)
        self._cfg_sig = self._sig()
        log.info("paused" if paused else "resumed")

    def _read_revert_note(self):
        p = self.root / "revert.json"
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self._revert_note = ("launcher reverted from %s to %s at %s after 3 quick crashes"
                             % (d.get("from"), d.get("to"), d.get("at")))
        self._revert_pending = True

    # ── state ────────────────────────────────────────────────────────────
    @property
    def paused(self):
        return bool(self.cfg and self.cfg.get("paused"))

    def state(self):
        if self.cfg is None or self.cfg_error or self.watch_error:
            return "config-error"
        if self.paused:
            return "paused"
        s = self.sender.status()
        if self._cloudflare_blocked():
            return "hub-unreachable"
        if s == "auth-error" or self.hb_problem == "auth-error":
            return "auth-error"
        if s == "hub-unreachable" or self.hb_problem == "hub-unreachable":
            return "hub-unreachable"
        if self.ledger.counts()["queued"]:
            return "sending"
        return "idle"

    def _cloudflare_blocked(self):
        return bool(self.client is not None and getattr(self.client, "cloudflare_blocked", False))

    def last_error(self):
        cf = CLOUDFLARE_BLOCKED if self._cloudflare_blocked() else None
        for e in (self._revert_note, self.cfg_error, self.watch_error, cf, self.scan_error,
                  self.scanner.behind, self.sender.last_error,
                  self.hb_error, ("mirror: " + self.mirror_error) if self.mirror_error else None,
                  self.cs_error):
            if e:
                return e
        return None

    def last_file(self):
        if self.sender.last_sent:
            return self.sender.last_sent
        e = self.ledger.last_sent()
        return os.path.basename(e.path) if e else None

    def snapshot(self):
        c = self.ledger.counts()
        consent = self._control_enabled()
        return {"version": self.version, "state": self.state(), "queued": c["queued"],
                "rejected": c["rejected"], "last_sent": self.last_file(),
                "mirror_seq": self.ledger.results_seq(), "last_error": self.last_error(),
                "hub_url": self.cfg["hub_url"] if self.cfg else "",
                "log": str(self.log_path), "paused": self.paused,
                "chemstation_enabled": self.bridge is not None, "control_enabled": consent,
                "log_enabled": self.logbridge is not None,
                "remote_control_locked": self._remote_locked(),     # v9.3/v9.4: the tray
                # stage-2 review: the tray offers Install/Remove only where the hub allows it
                "macro_install_allowed": bool(((self.cfg or {}).get("chemstation") or {})
                                              .get("macro_install_allowed")),
                "chemstation": self._cs_block(consent)}

    # ── actions from the tray / commands from the hub ────────────────────
    def request(self, action):
        self._actions.put(action)

    def _do(self, action, source):
        log.info("%s: %s", source, action)
        if action == "quit":
            self.exit_code = EXIT_QUIT
        elif action == "restart":
            self.exit_code = EXIT_RESTART
        elif action == "pause":
            self._set_paused(True)
        elif action == "resume":
            self._set_paused(False)
        elif action == "retry-rejected":
            n = self.ledger.requeue_rejected()
            log.info("requeued %d rejected file(s)", n)
        elif action == "adopt-mirror":
            if self.mirror is None:
                log.warning("adopt-mirror: no results_mirror_path set")
            else:
                try:
                    mirror.adopt(self.mirror.path, self.ledger.results_seq())
                    self.mirror_error = None
                except (MirrorError, OSError) as exc:
                    self.mirror_error = str(exc)
        elif action == "allow-remote-control" and self._remote_locked():
            log.warning("remote control stays off: it is locked until the agent reads "
                        "ChemStation's log (%s)", cs_rules.BRIDGE_LOCKED_TEXT)
            return
        elif action == "macro-refresh":                   # v9.5: after the tray's install
            if self.logbridge is not None:
                self.logbridge.refresh_install()
        elif action in ("allow-remote-control", "deny-remote-control"):     # tray only
            on = action == "allow-remote-control"
            try:
                config.set_chemstation_key(self.cfg_path, "control_enabled", on)
                self._cfg_sig = self._sig()
                if self.cfg is not None and isinstance(self.cfg.get("chemstation"), dict):
                    self.cfg["chemstation"] = dict(self.cfg["chemstation"], control_enabled=on)
                log.warning("remote control %s at this PC", "allowed" if on else "turned off")
            except (config.ConfigError, OSError) as exc:
                log.error("cannot save chemstation.control_enabled: %s", exc)
        else:
            log.warning("ignoring unknown %s %r", source, action)
            return
        self._next_hb = self.clock()      # the next heartbeat reflects it

    # ── work ─────────────────────────────────────────────────────────────
    def _scan_and_send(self, now):
        if self.cfg is None or self.cfg_error or self.paused:
            return
        if now >= self._next_scan:
            self._next_scan = now + effective_poll(self.cfg)
            wd = self.cfg["watch_dir"]
            try:
                if not wd:
                    raise FileNotFoundError("")
                self.scanner.scan(wd, self.cfg["include_subdirs"], self.cfg["stable_seconds"])
                self.watch_error = None
                self.scan_error = None
            except sqlite3.Error as exc:
                # The ledger could not record this pass; nothing was marked
                # known, so the next poll retries. Keep heartbeating.
                self.watch_error = None
                if str(exc) not in (self.scan_error or ""):
                    log.error("ledger error while scanning: %s", exc)
                self.scan_error = "ledger error while scanning: %s" % exc
            except FileNotFoundError:
                self.watch_error = "watch folder not found: %s" % (wd or "(not set)")
            except OSError as exc:
                self.watch_error = "cannot read watch folder %s: %s" % (wd, exc)
        if self.watch_error:
            return
        for _ in range(SEND_BATCH):
            if not self._actions.empty():
                break
            try:
                outcome = self.sender.send_next()
            except sqlite3.Error as exc:
                log.error("ledger error while sending: %s", exc)
                self.scan_error = "ledger error while sending: %s" % exc
                break
            if outcome not in ("sent", "rejected", "dropped"):
                break

    def _heartbeat(self, now):
        if self.client is None:
            return
        self._next_hb = now + heartbeat_seconds()
        state = self.state()
        c = self.ledger.counts()
        payload = {"version": self.version, "package_sha256": self.package_sha, "state": state,
                   "queue_size": c["queued"], "rejected_count": c["rejected"],
                   "last_file": self.last_file(), "last_error": self.last_error(),
                   "host": self.host, "agent_time": util.local_iso(),
                   "results_seq": self.ledger.results_seq(),
                   "chemstation": self._cs_block()}
        self._last_reported_state = state
        try:
            r = self.client.heartbeat(payload)
        except NetworkError as exc:
            self.hb_problem, self.hb_error = "hub-unreachable", "heartbeat: %s" % exc
            return
        if r.status != 200 or not isinstance(r.json, dict) or r.cloudflare_blocked:
            self.hb_error = "heartbeat: HTTP %d %s" % (r.status, r.error_text())
            self.hb_problem = "hub-unreachable" if (r.status == 429 or r.status >= 500
                                                    or r.status == 200
                                                    or r.cloudflare_blocked) else "auth-error"
            return
        self.hb_problem = self.hb_error = None
        if self._revert_pending:
            self._revert_pending = False
            self._revert_note = None
            try:
                os.unlink(str(self.root / "revert.json"))
            except OSError:
                pass
        cmd = r.json.get("command")
        if cmd in COMMANDS:
            self._do(cmd, "hub command")
        elif cmd is not None:
            log.warning("ignoring unknown hub command %r", cmd)
        self._handle_cs_answer(r.json)
        hub_sha = r.json.get("agent_package_sha256")
        if (isinstance(hub_sha, str) and hub_sha and hub_sha.lower() != self.package_sha.lower()
                and self.updates_enabled):
            last = self._last_update_check
            if last is None or now - last >= UPDATE_MISMATCH_MIN_GAP:
                self._next_update = now
        if self.exit_code is None:
            self._sync_mirror()

    def _sync_mirror(self):
        if self.mirror is None:
            return
        try:
            self.mirror.sync(self.client)
            self.mirror_error = None
        except MirrorFetchError as exc:
            log.warning("%s", exc)
        except (MirrorError, OSError) as exc:
            if str(exc) != self.mirror_error:
                log.error("mirror: %s", exc)
            self.mirror_error = str(exc)

    # ── the ChemStation bridge ────────────────────────────────────────────
    def _consent(self):
        """May the bridge send ChemStation a command now: chemstation.enabled
        and chemstation.control_enabled (the tray's Allow remote control),
        both read fresh from agent.json. ops asks it again right before
        every command. Anything unreadable is False, and so is everything
        while the bridge is locked (v9.0.1)."""
        if cs_rules.BRIDGE_LOCKED:
            return False
        try:
            cs = config.chemstation(config.read_raw(self.cfg_path))
        except (config.ConfigError, OSError):
            return False
        return bool(cs["enabled"]) and bool(cs["control_enabled"])

    def _remote_locked(self):
        """v9.5: the tray's Allow remote control is available while the log
        bridge runs (a person turns it on to install the GC Hub macro from the
        hub; commands also need the macro running: ``cmd_consent``). DDE stays
        locked."""
        return bool(cs_rules.BRIDGE_LOCKED) and self.logbridge is None

    def _control_enabled(self):
        """The tray's Allow remote control as written (shown, not a gate)."""
        try:
            return bool(config.chemstation(config.read_raw(self.cfg_path))["control_enabled"])
        except (config.ConfigError, OSError):
            return False

    def _cs_cfg(self):
        if self.cfg is None:
            return None
        try:
            cs = config.chemstation(self.cfg)
        except config.ConfigError as exc:
            msg = "%s (the ChemStation bridge is off)" % exc
            if msg != self.cs_error:
                log.error("%s", msg)
            self.cs_error = msg
            return None
        self.cs_error = None
        return cs

    def _sync_bridge(self):
        cs = self._cs_cfg()
        self._sync_logbridge(cs)
        want = bool(cs and cs["enabled"])
        if cs_rules.BRIDGE_LOCKED and cs and (cs["enabled"] or cs["dde_service"] is not None):
            if not self._cs_lock_noted:
                log.warning("ChemStation bridge not started: %s", cs_rules.BRIDGE_LOCKED_TEXT)
                self._cs_lock_noted = True
            self._lock_agent_json()
            want = False
        if want and self.bridge is None:
            self._start_bridge(cs)
        elif not want and self.bridge is not None:
            self._stop_bridge()
        elif want and cs != self._bridge_cfg:
            self.bridge.configure(cs)
            self._bridge_cfg = cs

    def _lock_agent_json(self):
        """v9.0.1: write chemstation.enabled false and dde_service null to
        agent.json, so a launcher revert to an agent without the lock starts
        with the bridge off. The loop's own copy follows; no reload."""
        try:
            if config.lock_chemstation(self.cfg_path):
                log.warning("agent.json: chemstation.enabled false, dde_service null (bridge lock)")
            self._cfg_sig = self._sig()
            if self.cfg is not None and isinstance(self.cfg.get("chemstation"), dict):
                self.cfg["chemstation"] = dict(self.cfg["chemstation"], enabled=False,
                                               dde_service=None)
        except (config.ConfigError, OSError) as exc:
            log.error("cannot write the bridge lock to agent.json: %s", exc)

    def _start_bridge(self, cs):
        self.bridge = Bridge(self.ledger, client_fn=lambda: self.client, cs_cfg=cs,
                             consent_fn=self._consent, transport_factory=self.cs_transport_factory,
                             clock=self.clock, hook_log_path=self.root / "cs_events.log",
                             request_heartbeat=self.request_heartbeat)
        self._bridge_cfg = cs
        self.control = ControlPoller(lambda: self.client, self.bridge.submit)
        if self.cs_threads:
            self.bridge.start()
            self._control_stop = threading.Event()
            self.control.start(self._control_stop)
        log.info("ChemStation bridge on (instrument %d)", cs["instrument"])

    def _stop_bridge(self):
        if self.bridge is None:
            return
        if self._control_stop is not None:
            self._control_stop.set()
        if self.cs_threads:
            self.bridge.stop()
        else:
            self.bridge.close()
        self.bridge = None
        self.control = None
        self._control_stop = None
        self._bridge_cfg = None
        log.info("ChemStation bridge off")

    def _make_logbridge(self, cs):
        if self.cs_log_factory is not None:
            return self.cs_log_factory(self, cs)
        return LogBridge(self.ledger, client_fn=lambda: self.client, cs_cfg=cs, clock=self.clock,
                         consent_fn=self._control_enabled, request_heartbeat=self.request_heartbeat,
                         mailbox=str(self.root / "cs-mailbox"), version_fn=lambda: self.version)

    def _sync_logbridge(self, cs):
        want = bool(cs and cs.get("log_enabled"))
        if want and self.logbridge is None:
            self.logbridge = self._make_logbridge(cs)
            if self.cs_threads:
                self.logbridge.start()
            log.info("reading ChemStation's log (instrument %d)", cs["instrument"])
            if self.bridge is None and self.control is None:
                # v9.4: wake and abort reach the table runner
                self.control = ControlPoller(lambda: self.client, self.logbridge.submit)
                if self.cs_threads:
                    self._control_stop = threading.Event()
                    self.control.start(self._control_stop)
        elif not want and self.logbridge is not None:
            self._stop_logbridge()
        elif want:
            self.logbridge.configure(cs)

    def _stop_logbridge(self):
        lb, self.logbridge = self.logbridge, None
        if lb is None:
            return
        if self.bridge is None and self.control is not None:
            if self._control_stop is not None:
                self._control_stop.set()
            self.control, self._control_stop = None, None
        lb.stop()                    # safe without a thread (step-driven tests)
        log.info("stopped reading ChemStation's log")

    def _cs_block(self, consent=None):
        if self.bridge is not None:
            return self.bridge.snapshot()
        if self.logbridge is not None:
            return self.logbridge.snapshot()
        return disabled_block(self._control_enabled() if consent is None else consent)

    def request_heartbeat(self):
        """Heartbeat at the next tick (a wake: learn cs_sequence now). Any thread."""
        self._hb_now.set()

    def _handle_cs_answer(self, j):
        cs_config = j.get("cs_config")
        if isinstance(cs_config, dict) and self.cfg is not None:
            try:
                if config.apply_cs_config(self.cfg_path, cs_config):
                    self.cfg["chemstation"] = config.chemstation(config.read_raw(self.cfg_path))
                    self._cfg_sig = self._sig()
                    log.info("ChemStation settings from the hub: enabled=%s instrument=%s"
                             " service=%s", cs_config.get("enabled"), cs_config.get("instrument"),
                             cs_config.get("dde_service"))
            except (config.ConfigError, OSError) as exc:
                log.warning("ignoring cs_config from the hub: %s", exc)
        seq = j.get("cs_sequence")
        sid = seq.get("id") if isinstance(seq, dict) else None
        if not (isinstance(sid, int) and not isinstance(sid, bool) and sid > 0):
            sid = None
        state = seq.get("state") if isinstance(seq, dict) and sid is not None else None
        state = state if state in ("starting", "running", "paused") else None
        stuck = cs_config.get("stuck_minutes") if isinstance(cs_config, dict) else None
        self._sync_bridge()
        if self.bridge is not None:
            self.bridge.set_sequence(sid)
            self.bridge.set_stuck_minutes(stuck)
        if self.logbridge is not None:
            rev = seq.get("rev") if isinstance(seq, dict) and sid is not None else None
            self.logbridge.set_stuck_minutes(stuck)
            self.logbridge.set_sequence(sid, state, rev=rev)

    def _try_update(self, now):
        """The hourly or sha-mismatch self-update, never while a ChemStation
        run is held or in flight: the bridge stops starting new runs first,
        then the busy check and the download run; starts are allowed again
        unless the agent is switching (spec §18)."""
        bridge = self.bridge or self.logbridge          # v9.4: ChemStation runs the hub's table
        if bridge is not None:
            bridge.hold_starts(True)
        try:
            if bridge is not None and bridge.busy():
                return
            self._update(now)
            if (self.exit_code == EXIT_RESTART and bridge is not None
                    and hasattr(bridge, "mark_clean_update_restart")):
                bridge.mark_clean_update_restart()
        finally:
            if bridge is not None and self.exit_code is None:
                bridge.hold_starts(False)

    def _update(self, now):
        self._next_update = now + UPDATE_EVERY
        if not self.updates_enabled or self.client is None:
            return
        self._last_update_check = now
        res = updater.Updater(self.root, self.client, self.package_sha,
                              self.cfg.get("python", "") if self.cfg else "").check()
        if res == "switched":
            self.exit_code = EXIT_RESTART

    def tick(self):
        now = self.clock()
        while True:
            try:
                self._do(self._actions.get_nowait(), "tray")
            except queue.Empty:
                break
        if self.exit_code is not None:
            return self.exit_code
        self._maybe_reload()
        self._sync_bridge()
        if now >= self._next_update:
            self._try_update(now)
            if self.exit_code is not None:
                return self.exit_code
        self._scan_and_send(now)
        if (now >= self._next_hb or self.state() != self._last_reported_state
                or self._hb_now.is_set()):
            self._hb_now.clear()
            self._heartbeat(now)
        if self.exit_code is None and now >= self._next_update:
            self._try_update(now)
        return self.exit_code

    def run(self, stop_event=None):
        """Loop until an exit code is set (or *stop_event*). Returns it."""
        stop_event = stop_event or threading.Event()
        log.info("agent %s starting (root %s, updates %s)", self.version, self.root,
                 "on" if self.updates_enabled else "off")
        while not stop_event.is_set():
            try:
                code = self.tick()
            except Exception:
                log.exception("unexpected error in the agent loop")
                code = None
            if code is not None:
                log.info("agent exiting with code %d", code)
                self._stop_bridge()
                self._stop_logbridge()
                return code
            wait = 1.0
            if self.cfg:
                wait = min(1.0, effective_poll(self.cfg))
            stop_event.wait(wait)
        self._stop_bridge()
        self._stop_logbridge()
        return self.exit_code if self.exit_code is not None else EXIT_QUIT
