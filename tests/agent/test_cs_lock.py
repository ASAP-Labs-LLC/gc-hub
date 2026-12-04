"""v9.0.1: the agent's bridge lock (``chemstation.rules.BRIDGE_LOCKED``).
Reading ChemStation over DDE crashed it on GC-2 during phase 0 (2026-12-03).
While locked the agent never creates a Bridge or a ControlPoller (even with
agent.json chemstation.enabled on, or a hub that still sends enabled: True),
never gives consent, keeps sending the v9.0.0 ``disabled_block`` (contract
unchanged) and ``DdeTransport`` refuses before it loads user32.

The agent conftest lifts the lock for the other tests (they cover the bridge
for when it is unlocked); every test here puts it back."""
import json

import pytest

from gc_agent import config, core, tray
from gc_agent.chemstation import dde, rules
from gc_agent.chemstation.bridge import disabled_block
from gc_agent.chemstation.transport import DdeError
from gc_agent.core import Agent

ON = {"enabled": True, "instrument": 1, "dde_service": "HPCORE", "control_enabled": True}


@pytest.fixture()
def locked(monkeypatch):
    monkeypatch.setattr(rules, "BRIDGE_LOCKED", True)


@pytest.fixture()
def no_bridge(monkeypatch):
    """Creating a Bridge or a ControlPoller fails the test."""
    def refuse(*_a, **_k):
        raise AssertionError("the bridge was created while locked")
    monkeypatch.setattr(core, "Bridge", refuse)
    monkeypatch.setattr(core, "ControlPoller", refuse)


def _root(tmp_path, hub, cs):
    root = tmp_path / "root"
    (root / "watch").mkdir(parents=True)
    config.save(root / "agent.json", {
        "hub_url": hub.url, "token": hub.token, "watch_dir": str(root / "watch"),
        "stable_seconds": 0, "poll_seconds": 1, "chemstation": dict(cs)})
    return root


def _agent(root, clock, cs):
    return Agent(str(root), running_dir=str(root / "dev"), clock=clock,
                 cs_transport_factory=lambda service: cs, cs_threads=False)


def test_the_lock_ships_on_with_its_reason():
    assert rules.BRIDGE_LOCKED is True
    assert "crashed" in rules.BRIDGE_LOCKED_TEXT and "GC-2" in rules.BRIDGE_LOCKED_TEXT


def test_agent_json_on_and_a_hub_saying_on_still_start_nothing(tmp_path, hub, clock, cs, locked,
                                                               no_bridge):
    root = _root(tmp_path, hub, ON)
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": "HPCORE"}   # an old hub
    a = _agent(root, clock, cs)
    for _ in range(3):
        a.tick()
        clock.advance(31)
    assert a.bridge is None and a.control is None
    # config.apply may write what the hub sent, but the lock writes agent.json off again
    raw = json.loads((root / "agent.json").read_text(encoding="utf-8"))
    assert raw["chemstation"]["enabled"] is False and raw["chemstation"]["dde_service"] is None
    assert hub.heartbeats and all(h["chemstation"] == disabled_block(True)
                                  for h in hub.heartbeats)
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"
    snap = a.snapshot()
    assert snap["chemstation_enabled"] is False and snap["chemstation"]["bridge"] == "disabled"
    assert cs.executed == []


def test_no_consent_while_locked(tmp_path, hub, clock, cs, locked):
    a = _agent(_root(tmp_path, hub, ON), clock, cs)
    assert a._consent() is False


def test_unlocked_the_same_agent_starts_its_bridge(tmp_path, hub, clock, cs, monkeypatch):
    monkeypatch.setattr(rules, "BRIDGE_LOCKED", False)
    a = _agent(_root(tmp_path, hub, ON), clock, cs)
    a.tick()
    assert a.bridge is not None and a._consent() is True
    a._stop_bridge()


def test_dde_transport_refuses_before_loading_user32(locked, monkeypatch):
    def never():
        raise AssertionError("user32 was loaded while locked")
    monkeypatch.setattr(dde, "_load_api", never)
    with pytest.raises(DdeError) as exc:
        dde.DdeTransport("HPCORE")
    assert str(exc.value) == rules.BRIDGE_LOCKED_TEXT


# ── v9.0.1 hub's answer for a GC never saved: explicit off ────────────────
OFF = {"enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10}


@pytest.mark.parametrize("lock", [True, False])       # False: v9.0.0's agent (no lock)
def test_an_explicit_off_turns_any_agent_s_bridge_off(tmp_path, hub, clock, cs, monkeypatch, lock):
    monkeypatch.setattr(rules, "BRIDGE_LOCKED", lock)
    root = _root(tmp_path, hub, dict(ON, instrument=2))
    hub.cs_config = dict(OFF)
    a = _agent(root, clock, cs)
    for _ in range(2):
        a.tick()
        clock.advance(31)
    assert a.bridge is None and a.control is None
    cs_cfg = json.loads((root / "agent.json").read_text(encoding="utf-8"))["chemstation"]
    assert cs_cfg["enabled"] is False and cs_cfg["dde_service"] is None
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"


# ── the lock persists in agent.json: a launcher revert to v9.0.0 starts off ──
def test_the_lock_writes_agent_json_off_and_a_reverted_agent_starts_off(tmp_path, hub, clock, cs,
                                                                        monkeypatch, locked):
    root = _root(tmp_path, hub, dict(ON, instrument=2, poll_seconds=3))
    hub.cs_config = None                                     # a hub that says nothing
    a = _agent(root, clock, cs)
    a.tick()
    raw = json.loads((root / "agent.json").read_text(encoding="utf-8"))["chemstation"]
    assert raw == {"enabled": False, "instrument": 2, "dde_service": None,
                   "control_enabled": True, "poll_seconds": 3}          # the rest kept
    assert a.cfg["chemstation"]["enabled"] is False
    mtime = (root / "agent.json").stat().st_mtime_ns
    clock.advance(31)
    a.tick()
    assert (root / "agent.json").stat().st_mtime_ns == mtime           # written once
    # v9.0.0's agent (no lock) started on the same agent.json: the bridge stays off
    monkeypatch.setattr(rules, "BRIDGE_LOCKED", False)
    old = _agent(root, clock, cs)
    old.tick()
    assert old.bridge is None and old.snapshot()["chemstation"]["bridge"] == "disabled"


# ── v9.3 (spec §26): the tray shows remote control as locked ─────────────
def _control_enabled(root):
    return json.loads((root / "agent.json").read_text(encoding="utf-8"))["chemstation"][
        "control_enabled"]


def test_the_snapshot_says_remote_control_is_locked_read_at_call_time(tmp_path, hub, clock, cs,
                                                                      locked, monkeypatch):
    a = _agent(_root(tmp_path, hub, ON), clock, cs)
    a.tick()
    snap = a.snapshot()
    assert snap["remote_control_locked"] is True
    assert snap["control_enabled"] is True                         # agent.json still says so
    assert tray.remote_control_label(snap) == "Remote control: locked (not available yet)"
    assert tray.remote_control_visible(snap) is True and tray.remote_control_enabled(snap) is False
    assert tray.remote_control_checked(snap) is False
    monkeypatch.setattr(rules, "BRIDGE_LOCKED", False)
    snap = a.snapshot()
    assert snap["remote_control_locked"] is False
    assert tray.remote_control_label(snap) == "Allow remote control"
    assert tray.remote_control_visible(snap) is False              # the bridge isn't on (yet)


def test_a_tray_allow_is_ignored_while_locked(tmp_path, hub, clock, cs, locked):
    root = _root(tmp_path, hub, dict(ON, control_enabled=False))
    a = _agent(root, clock, cs)
    a.tick()
    a.request("allow-remote-control")
    a.tick()
    assert _control_enabled(root) is False and a.snapshot()["control_enabled"] is False


def test_turning_it_off_still_works_while_locked(tmp_path, hub, clock, cs, locked):
    root = _root(tmp_path, hub, ON)
    a = _agent(root, clock, cs)
    a.tick()
    a.request("deny-remote-control")
    a.tick()
    assert _control_enabled(root) is False
