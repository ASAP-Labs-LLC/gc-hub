"""Master §8 items 7 and 8: the v9 agent against a v8.3.0 hub (no cs fields
in the heartbeat answer, 401 on the new routes) keeps working and never
starts a vial; a hub rolled back mid-sequence stops the GC after the
current run."""
import os
import time

import pytest

from cs_kit import agent_root, cycle, go, make_agent, run, run_commands

# v9.0.1: these run the bridge, so the lock is lifted (conftest bridge_unlocked)
pytestmark = pytest.mark.usefixtures("bridge_unlocked")

ON = {"enabled": True, "dde_service": "HPCORE", "control_enabled": True}


def test_a_default_v9_agent_against_a_v8_hub(tmp_path, hub, clock, cs):
    hub.legacy_v8 = True
    root = agent_root(tmp_path, hub)
    (root / "watch" / "a.CDF").write_bytes(b"CDF-1")
    os.utime(str(root / "watch" / "a.CDF"), (1000, 1000))
    a = make_agent(root, clock, cs)
    cycle(a, clock, 10, dt=31)
    assert a.ledger.counts()["sent"] == 1 and a.state() == "idle"
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"
    assert not [r for r in hub.requests if "/chemstation/" in r.path]
    assert cs.requests == [] and cs.executed == []


def test_the_bridge_on_against_a_v8_hub_starts_nothing(tmp_path, hub, clock, cs, phase0_done):
    hub.legacy_v8 = True
    a = make_agent(agent_root(tmp_path, hub, ON), clock, cs)
    cycle(a, clock, 12)
    cs.start_external_run("MANUAL01", "walk-in")
    cycle(a, clock, 120)
    assert a.bridge is not None and a.bridge.snapshot()["bridge"] == "ok"
    assert hub.cs_next_calls == [] and cs.executed == []
    assert a.bridge.outbox.pending() >= 2                 # events kept for a v9 hub, not dropped
    assert a.state() == "idle"


def test_a_hub_rolled_back_mid_sequence_stops_after_the_current_run(tmp_path, hub, clock, cs,
                                                                    phase0_done):
    hub.cs_sequence = {"id": 5}
    expires = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock() + 3600))
    hub.cs_next_script = [(200, go(lease=[run(418, vial=14), run(419, vial=2, kind="qc")],
                                   expires=expires))]
    a = make_agent(agent_root(tmp_path, hub, ON), clock, cs)
    cycle(a, clock, 20)
    assert a.bridge.runner.run_block() == {"id": 417, "state": "running"}
    hub.legacy_v8 = True                                  # rolled back to v8.3.0
    cycle(a, clock, 720)                                  # an hour
    assert run_commands(cs) == ["GC2_R000417"]
    assert a.bridge.runner.lease == [] and a.bridge.runner.busy() is False
