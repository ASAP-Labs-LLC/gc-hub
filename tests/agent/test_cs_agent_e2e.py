"""The whole agent against the fake hub and the fake ChemStation: the hub
turns the bridge on (cs_config), names a sequence, says go; the vial runs;
the reports and events arrive in order; the CDF carries X-GC-Run; the
heartbeat block follows the run."""
import os

import pytest

from cs_kit import agent_root, cycle, go, make_agent, run_commands

# v9.0.1: these run the bridge, so the lock is lifted (conftest bridge_unlocked)
pytestmark = pytest.mark.usefixtures("bridge_unlocked")


def test_one_vial_end_to_end(tmp_path, hub, clock, cs, phase0_done):
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": "HPCORE"}
    hub.cs_sequence = {"id": 5}
    hub.cs_next_script = [(200, go())]
    root = agent_root(tmp_path, hub, {"control_enabled": True})
    a = make_agent(root, clock, cs)
    cycle(a, clock, 1)
    assert a.bridge is not None
    cycle(a, clock, 30)
    assert {"id": 417, "state": "running"} in [h["chemstation"]["run"] for h in hub.heartbeats]
    for _ in range(400):
        if not a.bridge.busy():
            break
        cycle(a, clock, 1)
    cycle(a, clock, 3)
    assert [(rid, b["state"]) for rid, b in hub.cs_run_reports] == \
        [(417, "started"), (417, "running"), (417, "ended")]
    assert hub.cs_next_calls[0][0] == 5 and hub.cs_next_calls[0][1]["restarted"] is True
    assert len(hub.cs_next_calls) >= 2                     # asked again after the vial
    assert run_commands(cs) == ["GC2_R000417"]
    assert "state" in {e["kind"] for e in hub.cs_events}
    assert [e["seq"] for e in hub.cs_events] == list(range(1, len(hub.cs_events) + 1))
    cdf = root / "watch" / "GC2_R000417.CDF"
    cdf.write_bytes(b"CDF run 417")
    os.utime(str(cdf), (1000, 1000))
    cycle(a, clock, 2)
    ingest = hub.by_path("/api/ingest")
    assert ingest and ingest[-1].header("X-GC-Run") == "417"
    cycle(a, clock, 7)                                     # the next heartbeat (30 s)
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "ok"
    assert hub.heartbeats[-1]["chemstation"]["run"] is None
