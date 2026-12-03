"""core.py and the bridge: the heartbeat block, cs_config, cs_sequence, the
self-update wait, tray actions (spec §4)."""
import json
import os

import pytest

from cs_kit import go
from gc_agent import config
from gc_agent.chemstation.outbox import RunStore
from gc_agent.core import Agent

# v9.0.1: these run the bridge, so the lock is lifted (conftest bridge_unlocked)
pytestmark = pytest.mark.usefixtures("bridge_unlocked")


def _root(tmp_path, hub, **cs):
    root = tmp_path / "root"
    (root / "watch").mkdir(parents=True)
    cfg = {"hub_url": hub.url, "token": hub.token, "watch_dir": str(root / "watch"),
           "stable_seconds": 0, "poll_seconds": 1}
    if cs:
        cfg["chemstation"] = cs
    config.save(root / "agent.json", cfg)
    return root


def _agent(root, clock, cs, running_dir=None, threads=False):
    return Agent(str(root), running_dir=str(running_dir or root / "dev"), clock=clock,
                 cs_transport_factory=lambda service: cs, cs_threads=threads)


def _raw(root):
    return json.loads((root / "agent.json").read_text(encoding="utf-8"))


def test_cs_config_from_the_hub_turns_the_bridge_on_but_never_consent(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub)
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": "HPCORE",
                     "control_enabled": True}
    a = _agent(root, clock, cs)
    a.tick()
    assert _raw(root)["chemstation"]["enabled"] is True
    assert _raw(root)["chemstation"]["control_enabled"] is False
    assert a.bridge is not None and a.snapshot()["chemstation_enabled"] is True
    a.bridge.step()
    clock.advance(31)
    a.tick()
    block = hub.heartbeats[-1]["chemstation"]
    assert block["bridge"] == "ok" and block["acq_status"] == "STANDBY"
    assert block["control_enabled"] is False
    hub.cs_config = {"enabled": False, "instrument": 1, "dde_service": "HPCORE"}
    clock.advance(31)
    a.tick()
    assert a.bridge is None and hub.heartbeats[-1]["chemstation"]["bridge"] == "ok"
    clock.advance(31)
    a.tick()
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"


def test_cs_sequence_and_stuck_minutes_reach_the_runner(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    hub.cs_sequence = {"id": 5}
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": "HPCORE",
                     "stuck_minutes": 15}
    a = _agent(root, clock, cs)
    a.tick()
    a.bridge.step()
    assert hub.cs_next_calls and hub.cs_next_calls[0][0] == 5
    assert a.bridge.runner.stuck_minutes == 15
    hub.cs_sequence = None
    clock.advance(31)
    a.tick()
    a.bridge.step()
    assert a.bridge.runner.seq_id is None


@pytest.mark.parametrize("seq", [{"id": True}, {"id": "5"}, {"id": 0}, [5], 5])
def test_a_malformed_cs_sequence_is_none(tmp_path, hub, clock, cs, seq):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    hub.cs_sequence = seq
    a = _agent(root, clock, cs)
    a.tick()
    a.bridge.step()
    assert hub.cs_next_calls == []


def test_a_bad_chemstation_block_keeps_uploads_going(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, instrument=9)
    (root / "watch" / "a.CDF").write_bytes(b"CDF")
    os.utime(str(root / "watch" / "a.CDF"), (1000, 1000))
    a = _agent(root, clock, cs)
    a.tick()
    assert a.state() == "idle" and a.bridge is None
    assert a.ledger.counts()["sent"] == 1
    assert "chemstation.instrument" in a.last_error()
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"


def test_self_update_waits_for_a_run_in_flight(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    vd = root / "versions" / "v1"
    vd.mkdir(parents=True)
    (vd / "PACKAGE_SHA256").write_text("a" * 64)
    (vd / "VERSION").write_text("v1\n")
    (root / "current.txt").write_text("v1\n")
    hub.package_version, hub.package_zip = "v2", b"not a zip"
    a = _agent(root, clock, cs, running_dir=vd)
    rs = RunStore(a.ledger, clock=clock)
    rs.begin(go()["run"], seq_id=5)
    rs.set_phase("GC2_R000417", "running")
    a.tick()
    assert hub.by_path("/api/agent/package") == []
    rs.set_phase("GC2_R000417", "ended")
    clock.advance(1)
    a.tick()
    assert len(hub.by_path("/api/agent/package")) == 1


def test_request_heartbeat_sends_one_now(tmp_path, hub, clock, cs):
    a = _agent(_root(tmp_path, hub), clock, cs)
    a.tick()
    n = len(hub.heartbeats)
    a.request_heartbeat()
    a.tick()
    assert len(hub.heartbeats) == n + 1


def test_tray_allows_and_denies_remote_control_and_the_hub_cannot(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    a = _agent(root, clock, cs)
    a.tick()
    a.request("allow-remote-control")
    a.tick()
    assert _raw(root)["chemstation"]["control_enabled"] is True
    assert a.snapshot()["control_enabled"] is True
    a.request("deny-remote-control")
    a.tick()
    assert _raw(root)["chemstation"]["control_enabled"] is False
    hub.commands = ["allow-remote-control"]
    clock.advance(31)
    a.tick()
    assert _raw(root)["chemstation"]["control_enabled"] is False


def test_quit_stops_the_threads(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE")
    a = _agent(root, clock, cs, threads=True)
    a.tick()
    th = a.bridge._thread
    assert th.is_alive()
    a.request("quit")
    assert a.run() == 0
    assert a.bridge is None and not th.is_alive()


# ── review fix 1: consent is chemstation.enabled AND control_enabled, live ─
def test_consent_needs_enabled_and_control_enabled(tmp_path, hub, clock, cs):
    root = _root(tmp_path, hub, enabled=False, dde_service="HPCORE", control_enabled=True)
    a = _agent(root, clock, cs)
    assert a._consent() is False
    config.set_chemstation_key(root / "agent.json", "enabled", True)
    assert a._consent() is True


def test_enabled_turned_off_during_the_method_load_sends_nothing_more(tmp_path, hub, clock, cs,
                                                                     phase0_done):
    from cs_kit import cycle, make_agent, run_commands
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE", control_enabled=True)
    hub.cs_sequence = {"id": 5}
    hub.cs_next_script = [(200, go(method="GASOLINE.M"))]
    a = make_agent(root, clock, cs)
    orig = cs._load

    def load(method, timeout_s):
        config.set_chemstation_key(root / "agent.json", "enabled", False)
        return orig(method, timeout_s)

    cs._load = load
    cycle(a, clock, 3)
    assert [c for c in cs.executed_commands() if not c.startswith("LoadMethod")] == []
    assert run_commands(cs) == []
    assert [(rid, b["state"]) for rid, b in hub.cs_run_reports] == [(417, "refused")]


# ── review fix 3: the self-update stops new starts before it looks ────────
def test_the_self_update_holds_new_starts_while_it_checks(tmp_path, hub, clock, cs, phase0_done,
                                                         monkeypatch):
    from cs_kit import cycle
    from gc_agent import core
    root = _root(tmp_path, hub, enabled=True, dde_service="HPCORE", control_enabled=True)
    vd = root / "versions" / "v1"
    vd.mkdir(parents=True)
    (vd / "PACKAGE_SHA256").write_text("a" * 64)
    (vd / "VERSION").write_text("v1\n")
    (root / "current.txt").write_text("v1\n")
    a = _agent(root, clock, cs, running_dir=vd)
    seen = []

    class Updater:
        def __init__(self, *args):
            pass

        def check(self):
            seen.append(a.bridge.runner.starts_held)
            hub.cs_sequence = {"id": 5}
            hub.cs_next_script = [(200, go())]
            a.bridge.set_sequence(5)
            a.bridge.step()                   # the bridge thread runs meanwhile: a go arrives
            seen.append(a.bridge.runs.in_flight())
            return "no-update"

    monkeypatch.setattr(core.updater, "Updater", Updater)
    a.tick()
    assert seen[:2] == [True, None]
    assert a.bridge.runner.starts_held is False
    cycle(a, clock, 3)
    assert a.bridge.runs.in_flight() is not None
