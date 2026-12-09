"""v9.5 stage 2 (spec §28): the log bridge carries the GC Hub macro instead
of v9.4's command line. Its block says the macro's state (``macro``: ok /
not-installed / installed-not-running / stopped / offline / stale / closed,
``macro_detail``, ``macro_version``) and names the table row in progress;
the table runner and phase 0 work on its thread over ``MacroLink``; a
command needs the tray's Allow remote control AND the macro running, and a
refusal names the real cause. The hub can ask the GC PC to check and install
the macro (only with Allow remote control on: a person is there). The
tray's Allow remote control is available while the log bridge runs. DDE
stays locked, and nothing is typed into ChemStation's windows."""
from __future__ import annotations

import os
import json

import pytest

from fakes.macro_pc import BOX, MacroPC
from seqkit import BLANK, QC, go
from gc_agent import config, tray
from gc_agent.chemstation import logbridge, macroinstall as mi, macrostate
from gc_agent.client import HubClient
from gc_agent.core import Agent
from gc_agent.ledger import Ledger
from test_cs_macroinstall import GC2, GC2_USER_MAC

CFG = {"enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10,
       "log_enabled": True}


class Parts:
    def __init__(self, tmp_path, clock, start=True):
        self.log_path = tmp_path / "HPCORELOG-ONLINE.TXT"
        self.pc = MacroPC(tmp_path, clock, log_path=self.log_path, start=start)
        self.cs = self.pc.cs
        ini = tmp_path / "ChemStation.ini"
        ini.write_bytes(("[PCS,1]\r\nInstName=D7096\r\n_METHPATH$=%s\r\n"
                         % (tmp_path / "METHODS")).encode("utf-16"))
        self.ini = str(ini)
        (tmp_path / "pc").mkdir()
        self.gc2 = GC2(tmp_path / "pc")
        self.found = None

    def cmd(self, clock, consent_fn):
        return self.pc.link(consent_fn)

    def locate(self):
        return self.found


@pytest.fixture
def parts(tmp_path, clock):
    return Parts(tmp_path, clock)


class PersonAtThePC:
    """The tray's Yes/No box for a hub-sent install: what the person answers
    (yes, no, timeout: no answer in 5 minutes, no-session: nobody signed in),
    or None to leave it open; ``asked`` keeps what the box said."""

    def __init__(self, answer="yes"):
        self.answer, self.asked, self.done = answer, [], None

    def __call__(self, text, timeout_s, done):
        self.asked.append((text, timeout_s))
        self.done = done
        if self.answer is not None:
            done(self.answer)


def _bridge(tmp_path, hub, clock, parts, consent=True, cfg=CFG, person=None):
    client = HubClient(hub.url, hub.token)
    state = {"consent": consent}
    lb = logbridge.LogBridge(Ledger(tmp_path / "ledger.db"), lambda: client, cfg, clock=clock,
                             path=str(parts.log_path), ini_path=parts.ini,
                             running_fn=lambda: True, consent_fn=lambda: state["consent"],
                             cmd_factory=parts.cmd, locate_fn=parts.locate,
                             mailbox=str(parts.pc.box), version_fn=lambda: "9.5.0",
                             cs_mailbox=BOX, confirm_fn=person or PersonAtThePC())
    lb.test_consent = state
    return lb


def _steps(lb, parts, n=1, dt=2.0):
    for _ in range(n):
        parts.pc.advance(dt, step=1.0)
        lb.step()


# ── the block ───────────────────────────────────────────────────────────────
def test_the_block_says_the_macro_runs(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    b = lb.snapshot()
    assert (b["macro"], b["macro_detail"], b["macro_version"]) == ("ok", None, "9.5.0")
    assert "cmdline" not in b and "cmdline_detail" not in b
    assert b["abort_supported"] is True and b["vial_supported"] is False
    assert lb.cmd_ok() is True
    parts.pc.stop()
    _steps(lb, parts)
    b = lb.snapshot()
    assert b["macro"] == "stopped" and "the stop file" in b["macro_detail"]
    assert b["abort_supported"] is False and lb.cmd_ok() is False


def test_a_stuck_macro_reads_stale_and_a_closed_chemstation_closed(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    parts.pc.freeze()
    _steps(lb, parts, n=10)
    assert lb.snapshot()["macro"] == "stale"
    lb.running_fn = lambda: False
    clock.advance(31)
    lb.step()
    assert lb.snapshot()["macro"] == "closed"


def test_installed_but_not_running_and_not_installed(tmp_path, hub, clock):
    parts = Parts(tmp_path, clock, start=False)
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    assert lb.snapshot()["macro"] == "not-installed"
    mi.install(parts.gc2.locate(), BOX, version="9.5.0")
    parts.found = parts.gc2.locate()
    clock.advance(5)                                       # installed after ChemStation opened,
    os.utime(parts.found.user_mac, (clock(), clock()))   # on the test's clock
    lb.refresh_install()
    lb.step()
    b = lb.snapshot()
    assert b["macro"] == "installed-not-running" and "restart ChemStation once" in b["macro_detail"]
    assert b["macro_version"] == "9.5.0"


def test_reading_the_macros_state_sends_nothing(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    _steps(lb, parts, n=20)
    assert parts.cs.typed == []
    assert not [p.name for p in parts.pc.box.iterdir() if p.name.startswith("cmd-")]


def test_no_command_line_route_is_left_in_the_agent():
    """Nothing types into ChemStation's windows any more."""
    from pathlib import Path
    import gc_agent.chemstation as pkg
    here = Path(pkg.__file__).parent
    assert not (here / "cmdline.py").exists() and not (here / "cmdwin.py").exists()
    for p in here.glob("*.py"):
        text = p.read_text(encoding="utf-8")
        for word in ("SetWindowText", "WM_SETTEXT", "PostMessage", "SendMessageTimeout",
                     "post_enter"):
            assert word not in text, (p.name, word)


# ── consent and refusals ─────────────────────────────────────────────────────
def test_commands_need_the_tray_and_the_macro_and_say_which_is_missing(tmp_path, hub, clock,
                                                                       parts):
    lb = _bridge(tmp_path, hub, clock, parts, consent=False)
    lb.step()
    assert lb.cmd_consent() is False
    assert lb.consent_why() == "Allow remote control is off at this PC (tray)"
    lb.test_consent["consent"] = True
    assert lb.cmd_consent() is True and lb.consent_why() is None
    parts.pc.stop()
    _steps(lb, parts)
    assert lb.cmd_consent() is False
    why = lb.consent_why()
    assert why.startswith("the GC Hub macro isn't running in ChemStation (") and "stop file" in why
    assert "remote control is off" not in why


def test_a_refused_phase0_step_names_the_macro_not_the_tray(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    parts.pc.stop()
    _steps(lb, parts)
    lb.submit({"id": "csr_7", "op": "read-table", "args": {}, "issued_by": "Ryan"})
    lb.step()
    final = [b for r, b in hub.cs_control_reports if r == "csr_7"][-1]
    assert final["state"] == "refused" and "GC Hub macro" in final["error"]
    assert "remote control is off" not in final["error"]


# ── the table runner and phase 0 over the macro ───────────────────────────────
def test_the_hubs_sequence_runs_through_the_bridge(tmp_path, hub, clock, parts):
    hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.set_sequence(7, "running")
    _steps(lb, parts, n=3)
    assert "RunSequence" in parts.cs.typed
    assert lb.busy() is True
    _steps(lb, parts, n=300, dt=5.0)
    assert (1, "running") in [(r, b["state"]) for r, b in hub.cs_run_reports]


def test_control_requests_reach_the_runner(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.runner.t = {"seq": 7, "rows": [], "injected": 0, "in_run": False, "seq_seen": True,
                   "since": 0, "pause_sent": False, "stopping": False, "last_inj": None,
                   "expect": None, "aborted_by": None, "broken": False, "drain": False}
    lb.submit({"id": "csr_9", "op": "abort", "args": {}, "issued_by": "Ryan"})
    lb.step()
    assert [t for t in parts.cs.typed if not t.startswith("Print #")][-1] == "StopMethod"
    assert hub.cs_control_reports[-1][1]["state"] == "done"


def test_old_hubs_without_a_state_count_as_running(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.set_sequence(7)
    lb.step()
    assert lb.runner.seq_id == 7 and lb.runner.seq_state is None


def test_phase0_requests_reach_phase0_through_the_bridge(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.submit({"id": "csr_7", "op": "read-table", "args": {}, "issued_by": "Ryan"})
    lb.step()
    final = [b for r, b in hub.cs_control_reports if r == "csr_7" and b["state"] != "accepted"]
    assert final and final[-1]["state"] == "done" and "rows" in final[-1]["result"]


def test_phase0_waits_while_the_hub_names_a_sequence(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.set_sequence(7, "paused")
    lb.submit({"id": "csr_8", "op": "write-test-table", "issued_by": "Ryan",
               "args": {"qc_name": "AF26", "method": "D2887.M", "inst_name": "D7096"}})
    lb.step()
    final = [b for r, b in hub.cs_control_reports if r == "csr_8"]
    assert final[-1]["state"] == "refused" and "hub's sequence" in final[-1]["error"]
    assert not any(t.startswith("DelTabRow") for t in parts.cs.typed)


def test_the_block_says_why_the_labs_table_was_not_put_back(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    assert lb.snapshot()["table_note"] is None
    lb.phase0.note = "the lab's table wasn't put back: ChemStation's table has changed"
    _steps(lb, parts)
    assert lb.snapshot()["table_note"].startswith("the lab's table wasn't put back")


# ── the settings phase 0 decides ─────────────────────────────────────────────
def test_the_mode_and_the_dialog_guard_come_from_the_hub_with_safe_defaults(tmp_path, hub, clock,
                                                                            parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    assert (lb.cmd.mode, lb.cmd.cp_guard) == ("cp", True)                # the safe defaults
    lb.configure(dict(CFG, macro_mode="direct", macro_cp_guard=False))
    lb.step()
    assert (lb.cmd.mode, lb.cmd.cp_guard) == ("direct", False)


# ── installing from the hub (a person at the PC) ──────────────────────────────
def _final(hub, rid):
    got = [b for r, b in hub.cs_control_reports if r == rid and b["state"] != "accepted"]
    return got[-1] if got else None


def test_the_hub_can_ask_what_installing_would_change(tmp_path, hub, clock, parts):
    parts.found = parts.gc2.locate()
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    before = parts.gc2.snapshot()
    lb.submit({"id": "csr_20", "op": "macro-check", "args": {}, "issued_by": "Ryan"})
    lb.step()
    f = _final(hub, "csr_20")
    assert f["state"] == "done" and "Would back up" in f["detail"] and "D7096" in f["detail"]
    assert f["result"]["installable"] is True and any("Would add" in x for x in f["result"]["lines"])
    assert parts.gc2.snapshot() == before


ALLOWED = dict(CFG, macro_install_allowed=True)


def _install(lb, rid):
    lb.submit({"id": rid, "op": "install-macro", "args": {}, "issued_by": "Ryan"})
    lb.step()
    lb.step()                                   # the person's answer is acted on next pass


def test_a_hub_install_needs_the_person_at_the_pc_to_say_yes(tmp_path, hub, clock, parts):
    """Stage-2 review: Allow remote control stays on in production (and carries
    over from v9.4), so it is no proof a person is there. The tray asks, with
    the dry run's words; only Yes installs."""
    parts.found = parts.gc2.locate()
    person = PersonAtThePC("yes")
    lb = _bridge(tmp_path, hub, clock, parts, cfg=ALLOWED, person=person)
    lb.step()
    _install(lb, "csr_22")
    text, timeout_s = person.asked[0]
    assert text.startswith("GC Hub wants to change ChemStation on this PC:")
    assert "Would back up" in text and "user.mac" in text and timeout_s == 300
    f = _final(hub, "csr_22")
    assert f["state"] == "done" and "Restart ChemStation once" in f["detail"]
    assert (parts.gc2.core / "user.mac").read_bytes().startswith(GC2_USER_MAC)
    assert (parts.gc2.core / "gchub.mac").exists()


@pytest.mark.parametrize("answer,words", [
    ("no", "said No"), ("timeout", "within 5 minutes"), ("no-session", "nobody is signed in")])
def test_no_yes_at_the_pc_changes_nothing(tmp_path, hub, clock, parts, answer, words):
    parts.found = parts.gc2.locate()
    lb = _bridge(tmp_path, hub, clock, parts, cfg=ALLOWED, person=PersonAtThePC(answer))
    lb.step()
    _install(lb, "csr_24")
    f = _final(hub, "csr_24")
    assert f["state"] == "refused" and words in f["error"] and "nothing was changed" in f["error"]
    assert (parts.gc2.core / "user.mac").read_bytes() == GC2_USER_MAC
    assert not (parts.gc2.core / "gchub.mac").exists()


def test_an_unanswered_box_ends_as_no_answer_after_5_minutes(tmp_path, hub, clock, parts):
    parts.found = parts.gc2.locate()
    person = PersonAtThePC(None)                  # the box stays up; nobody answers
    lb = _bridge(tmp_path, hub, clock, parts, cfg=ALLOWED, person=person)
    lb.step()
    _install(lb, "csr_25")
    assert _final(hub, "csr_25") is None          # waiting for the person
    for _ in range(4):                            # the bridge goes on meanwhile
        clock.advance(80)
        lb.step()
    f = _final(hub, "csr_25")
    assert f["state"] == "refused" and "within 5 minutes" in f["error"]
    person.done("yes")                            # a late Yes changes nothing
    lb.step()
    assert not (parts.gc2.core / "gchub.mac").exists()


def test_a_hub_install_needs_the_gcs_switch_and_allow_remote_control(tmp_path, hub, clock, parts):
    parts.found = parts.gc2.locate()
    person = PersonAtThePC("yes")
    lb = _bridge(tmp_path, hub, clock, parts, person=person)          # the switch is off
    lb.step()
    _install(lb, "csr_21")
    f = _final(hub, "csr_21")
    assert f["state"] == "refused" and "Allow installing the GC Hub macro" in f["error"]
    lb = _bridge(tmp_path, hub, clock, parts, consent=False, cfg=ALLOWED, person=person)
    lb.step()
    _install(lb, "csr_23")
    f = _final(hub, "csr_23")
    assert f["state"] == "refused" and "Allow remote control" in f["error"]
    assert person.asked == [] and (parts.gc2.core / "user.mac").read_bytes() == GC2_USER_MAC


def test_an_install_the_installer_refuses_is_reported_failed(tmp_path, hub, clock, parts):
    """Nobody is asked about a change the installer can't make."""
    (tmp_path / "pc2").mkdir()
    parts.found = GC2(tmp_path / "pc2", ini=False).locate()
    person = PersonAtThePC("yes")
    lb = _bridge(tmp_path, hub, clock, parts, cfg=ALLOWED, person=person)
    lb.step()
    _install(lb, "csr_23")
    f = _final(hub, "csr_23")
    assert f["state"] == "failed" and "wasn't found" in f["error"] and person.asked == []


# ── core and the tray ──────────────────────────────────────────────────────
def _root(tmp_path, hub, **cs):
    root = tmp_path / "root"
    (root / "watch").mkdir(parents=True)
    cfg = {"hub_url": hub.url, "token": hub.token, "watch_dir": str(root / "watch"),
           "stable_seconds": 0, "poll_seconds": 1}
    if cs:
        cfg["chemstation"] = cs
    config.save(root / "agent.json", cfg)
    return root


def _agent(root, clock, parts, made):
    def factory(agent, cs_cfg):
        lb = logbridge.LogBridge(agent.ledger, lambda: agent.client, cs_cfg, clock=clock,
                                 path=str(parts.log_path), ini_path=parts.ini,
                                 running_fn=lambda: True, consent_fn=agent._control_enabled,
                                 cmd_factory=parts.cmd, locate_fn=parts.locate,
                                 mailbox=str(parts.pc.box), version_fn=lambda: "9.5.0",
                                 cs_mailbox=BOX)
        made.append(lb)
        return lb
    return Agent(str(root), running_dir=str(root / "dev"), clock=clock, cs_threads=False,
                 cs_log_factory=factory)


def _control(root):
    return json.loads((root / "agent.json").read_text(encoding="utf-8"))["chemstation"][
        "control_enabled"]


def test_the_tray_offers_allow_remote_control_while_the_log_is_read(tmp_path, hub, clock,
                                                                     parts):
    """A person must be able to turn it on before the macro runs: the hub's
    install needs it."""
    parts.pc.stop()
    root = _root(tmp_path, hub)
    hub.cs_config = CFG
    a = _agent(root, clock, parts, [])
    a.tick()
    a.logbridge.step()
    snap = a.snapshot()
    assert snap["remote_control_locked"] is False
    assert tray.remote_control_visible(snap) and tray.remote_control_enabled(snap)
    a.request("allow-remote-control")
    a.tick()
    assert _control(root) is True
    assert a.logbridge.cmd_consent() is False                 # the macro isn't running
    assert a.bridge is None                                   # DDE stays locked
    assert tray.macro_status_line(a.snapshot()).startswith("ChemStation macro: stopped")


def test_the_tray_stays_locked_without_the_log_bridge(tmp_path, hub, clock, parts):
    root = _root(tmp_path, hub)
    hub.cs_config = dict(CFG, log_enabled=False)
    a = _agent(root, clock, parts, [])
    a.tick()
    assert a.snapshot()["remote_control_locked"] is True
    a.request("allow-remote-control")
    a.tick()
    assert _control(root) is False


def test_the_heartbeat_passes_the_sequence_and_its_state(tmp_path, hub, clock, parts):
    root = _root(tmp_path, hub)
    hub.cs_config = CFG
    hub.cs_sequence = {"id": 12, "state": "paused"}
    a = _agent(root, clock, parts, [])
    a.tick()
    clock.advance(31)
    a.tick()
    a.logbridge.step()
    assert (a.logbridge.runner.seq_id, a.logbridge.runner.seq_state) == (12, "paused")
    assert a.control is not None                              # the control long-poll runs


def test_the_self_update_waits_for_a_table(tmp_path, hub, clock, parts):
    root = _root(tmp_path, hub)
    hub.cs_config = CFG
    a = _agent(root, clock, parts, [])
    a.tick()
    a.logbridge.runner.t = {"rows": []}
    called = []
    a._update = lambda now: called.append(now)
    a._try_update(clock())
    assert called == []
    a.logbridge.runner.t = None
    a._try_update(clock())
    assert len(called) == 1


def test_self_update_marks_clean_update_restart_on_switch(tmp_path, hub, clock, parts):
    from gc_agent import core
    from gc_agent.chemstation import seqrunner as sr
    root = _root(tmp_path, hub)
    hub.cs_config = CFG
    a = _agent(root, clock, parts, [])
    a.tick()
    a.logbridge.runner.t = None

    def switched(_now):
        a.exit_code = core.EXIT_RESTART

    a._update = switched
    a._try_update(clock())
    assert a.exit_code == core.EXIT_RESTART
    assert a.logbridge.runner.ledger.get_kv(sr.KV_CLEAN_UPDATE)


@pytest.mark.parametrize("state,line", [
    ("ok", "ChemStation macro: running"),
    ("installed-not-running", "ChemStation macro: installed, restart ChemStation once"),
    ("not-installed", "ChemStation macro: not installed"),
    ("stopped", "ChemStation macro: stopped"),
])
def test_the_trays_macro_line(state, line):
    snap = {"log_enabled": True, "chemstation": {"macro": state, "macro_detail": None}}
    assert tray.macro_status_line(snap).startswith(line)
    assert line in "\n".join(tray.status_lines(dict(snap, version="9.5.0", state="idle", queued=0,
                                          rejected=0, last_sent=None, mirror_seq=0)))


def test_the_trays_help_link_names_the_reason():
    snap = {"hub_url": "https://gc.example", "chemstation": {"macro": "installed-not-running"}}
    assert tray.help_url(snap) == "https://gc.example/help#lock-not-restarted"
    assert tray.help_url({"hub_url": "", "chemstation": {}}) is None
    for state in macrostate.STATES:
        assert tray.help_url({"hub_url": "h", "chemstation": {"macro": state}}).startswith("h/help#")


def test_the_trays_install_words_name_what_changes(tmp_path):
    (tmp_path / "pc").mkdir()
    g = GC2(tmp_path / "pc")
    text = tray.install_prompt(g.locate(), "C:\\Users\\user\\AppData\\Local\\ASAPLabs\\gc-agent"
                                           "\\cs-mailbox", "9.5.0")
    assert "user.mac" in text and "Would back up" in text and "restart ChemStation" in text
    assert "Install the GC Hub macro into ChemStation?" in text


def test_the_tray_offers_install_only_where_the_hub_allows_it():
    """Stage-2 review: off until an admin allows it for this GC (cs_config)."""
    from gc_agent import tray
    assert tray.install_item_visible({"log_enabled": True, "macro_install_allowed": True})
    assert not tray.install_item_visible({"log_enabled": True, "macro_install_allowed": False})
    assert not tray.install_item_visible({"log_enabled": True})
    assert not tray.install_item_visible({"log_enabled": False, "macro_install_allowed": True})


@pytest.mark.parametrize("state", ["ok", "installed-not-running", "stopped", "offline", "stale",
                                   "closed"])
def test_the_tray_offers_remove_whenever_the_macro_is_there(state):
    """The re-review: removing is the safe direction, so Remove doesn't wait on the
    hub's switch; it shows whenever the macro is (or may be) installed."""
    from gc_agent import tray
    snap = {"log_enabled": True, "macro_install_allowed": False, "chemstation": {"macro": state}}
    assert tray.remove_item_visible(snap) and not tray.install_item_visible(snap)


def test_the_tray_hides_remove_when_there_is_nothing_to_remove():
    from gc_agent import tray
    assert not tray.remove_item_visible({"log_enabled": True,
                                         "chemstation": {"macro": "not-installed"}})
    assert not tray.remove_item_visible({"log_enabled": True, "chemstation": {}})
    assert not tray.remove_item_visible({"log_enabled": False, "chemstation": {"macro": "ok"}})


# ── the re-review: user.mac edited while the person decides ─────────────────
EDIT = b"Macro \"lab-extra.mac\", go\r\n"


def test_a_hub_install_never_loses_an_edit_made_while_the_box_is_up(tmp_path, hub, clock,
                                                                    parts):
    parts.found = parts.gc2.locate()
    person = PersonAtThePC(None)                     # the box stays up
    lb = _bridge(tmp_path, hub, clock, parts, cfg=ALLOWED, person=person)
    lb.step()
    _install(lb, "csr_26")
    with open(str(parts.gc2.core / "user.mac"), "ab") as fh:   # someone edits user.mac
        fh.write(EDIT)
    person.done("yes")
    lb.step()
    f = _final(hub, "csr_26")
    assert f["state"] == "failed" and "user.mac changed since the check: check again" in f["error"]
    assert (parts.gc2.core / "user.mac").read_bytes() == GC2_USER_MAC + EDIT
    assert not (parts.gc2.core / "gchub.mac").exists()


class _Agent:
    def __init__(self):
        self.requests = []

    def snapshot(self):
        return {"version": "9.5.0"}

    def request(self, action):
        self.requests.append(action)


@pytest.mark.parametrize("op", ["install", "remove"])
def test_the_trays_install_and_remove_never_lose_an_edit(tmp_path, parts, op):
    """The tray locates, asks, then acts: an edit made while its dialog is up wins."""
    from gc_agent import tray
    from gc_agent.chemstation import macroinstall as mi
    if op == "remove":
        mi.install(parts.gc2.locate(), BOX, version="9.5.0")
    before = (parts.gc2.core / "user.mac").read_bytes()
    told, agent = [], _Agent()

    def ask(_text):                                  # the person reads, someone edits meanwhile
        with open(str(parts.gc2.core / "user.mac"), "ab") as fh:
            fh.write(EDIT)
        return True
    kw = dict(locate=parts.gc2.locate, ask=ask, tell=told.append)
    if op == "install":
        tray._install_macro(agent, str(tmp_path / "root"), mailbox=BOX, **kw)
    else:
        tray._remove_macro(agent, **kw)
    assert "user.mac changed since the check: check again" in told[-1]
    assert (parts.gc2.core / "user.mac").read_bytes() == before + EDIT
    assert agent.requests == []


def test_the_bridge_clears_what_the_macro_renamed_even_while_idle(tmp_path, hub, clock, parts):
    """The re-review: with remote control idle nothing is sent, so stop-close.done
    (left by each ChemStation close) stayed until the next start, where the
    macro's one Delete then flashed "Deleted ...STOP-CLOSE.TXT". The bridge's
    state read clears it; a fresh .gone stays a minute for a sender that may be
    waiting on it (the phase-0 tool, in another process)."""
    import os
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    box = parts.pc.box
    for n in ("STOP-CLOSE.DONE", "STOP-PC.DONE", "STOP.DONE", "CMD-000041.DONE",
              "CMD-000042.GONE", "CMD-000043.GONE"):
        (box / n).write_bytes(b"x")
        os.utime(str(box / n), (clock(), clock()))
    old = clock() - 120
    os.utime(str(box / "CMD-000043.GONE"), (old, old))
    _steps(lb, parts)
    left = sorted(n.upper() for n in os.listdir(str(box)))
    assert not any(n.startswith("STOP") or n.endswith(".DONE") for n in left), left
    assert "CMD-000042.GONE" in left and "CMD-000043.GONE" not in left


OTHER_MAC = b"! someone else's gchub.mac\r\nName Other\r\nEndMacro\r\n"


def _backups(core):
    import os
    return sorted(n for n in os.listdir(str(core)) if n.lower().startswith("user.mac.gchub-"))


def test_a_hub_install_refuses_a_gchub_mac_changed_while_the_box_is_up(tmp_path, hub, clock,
                                                                       parts):
    """The re-review's mutant N3, the hub's Yes/No path."""
    parts.found = parts.gc2.locate()
    person = PersonAtThePC(None)
    lb = _bridge(tmp_path, hub, clock, parts, cfg=ALLOWED, person=person)
    lb.step()
    _install(lb, "csr_27")
    (parts.gc2.core / "gchub.mac").write_bytes(OTHER_MAC)        # put there meanwhile
    person.done("yes")
    lb.step()
    f = _final(hub, "csr_27")
    assert f["state"] == "failed" and "gchub.mac changed since the check: check again" in f["error"]
    assert (parts.gc2.core / "gchub.mac").read_bytes() == OTHER_MAC
    assert (parts.gc2.core / "user.mac").read_bytes() == GC2_USER_MAC
    assert _backups(parts.gc2.core) == []


@pytest.mark.parametrize("op", ["install", "remove"])
def test_the_trays_install_and_remove_refuse_a_gchub_mac_changed_meanwhile(tmp_path, parts, op):
    """The re-review's mutant N3, the tray's path."""
    from gc_agent import tray
    from gc_agent.chemstation import macroinstall as mi
    if op == "remove":
        mi.install(parts.gc2.locate(), BOX, version="9.5.0")
    user_before = (parts.gc2.core / "user.mac").read_bytes()
    backups_before = _backups(parts.gc2.core)
    told, agent = [], _Agent()

    def ask(_text):
        (parts.gc2.core / "gchub.mac").write_bytes(OTHER_MAC)
        return True
    kw = dict(locate=parts.gc2.locate, ask=ask, tell=told.append)
    if op == "install":
        tray._install_macro(agent, str(tmp_path / "root"), mailbox=BOX, **kw)
    else:
        tray._remove_macro(agent, **kw)
    assert "gchub.mac changed since the check: check again" in told[-1]
    assert (parts.gc2.core / "gchub.mac").read_bytes() == OTHER_MAC
    assert (parts.gc2.core / "user.mac").read_bytes() == user_before
    assert _backups(parts.gc2.core) == backups_before and agent.requests == []


def test_the_hubs_phase0_read_never_asks_chemstations_own_processor(tmp_path, hub, clock, parts):
    """GC-2's A10 (6d0b69f): a typed line vanished during a read. Reads run in the
    macro's processor (GCHUB) and their files carry no P line; the phase-0 step's
    guard only needs the macro running (the heartbeat), never CP's no-op: write
    steps check CP themselves right before writing (seqtable.check_ready)."""
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    asked = []
    real = parts.pc.mac._request

    def spy(cp, stmt):
        asked.append((cp.name, stmt))
        return real(cp, stmt)
    parts.pc.mac._request = spy
    lb.submit({"id": "csr_7", "op": "read-table", "args": {}, "issued_by": "Ryan"})
    lb.step()
    final = [b for r, b in hub.cs_control_reports if r == "csr_7" and b["state"] != "accepted"]
    assert final and final[-1]["state"] == "done"
    assert [a for a in asked if a[0] == "CP"] == []
