"""v9.1 (spec §24): core starts the log bridge when the hub's cs_config says
log_enabled, never the DDE Bridge (v9.0.1's lock holds), and the heartbeat
and the tray carry its block. v9.4: a ControlPoller runs beside the log
bridge, feeding its table runner (wake, abort)."""
from __future__ import annotations

import json

import pytest

from gc_agent import config, tray
from gc_agent.chemstation import logbridge
from gc_agent.core import Agent

LOG_ON = {"enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10,
          "log_enabled": True}


def _root(tmp_path, hub, **cs):
    root = tmp_path / "root"
    (root / "watch").mkdir(parents=True)
    cfg = {"hub_url": hub.url, "token": hub.token, "watch_dir": str(root / "watch"),
           "stable_seconds": 0, "poll_seconds": 1}
    if cs:
        cfg["chemstation"] = cs
    config.save(root / "agent.json", cfg)
    return root


@pytest.fixture
def logfile(tmp_path):
    p = tmp_path / "HPCORELOG-ONLINE.TXT"
    p.write_bytes(b"\xff\xfe" + "Instr 1[2026-12-03 10:42:22.249]: ACQ: AcqSetNewAcqCpStatus: "
                  "PRERUN\r\n".encode("utf-16-le"))
    # v9.3: its ChemStation.ini names a temp method folder (tests never list C:\Chem32)
    ini = tmp_path / (p.name + ".ini")
    ini.write_bytes(("[PCS,1]\r\n_METHPATH$=%s\r\n" % (tmp_path / "METHODS")).encode("utf-16"))
    return p


def _agent(root, clock, logfile, made):
    def factory(agent, cs_cfg):
        lb = logbridge.LogBridge(agent.ledger, lambda: agent.client, cs_cfg, clock=clock,
                                 path=str(logfile), ini_path=str(logfile) + ".ini",
                                 running_fn=lambda: True, consent_fn=agent._control_enabled)
        made.append(lb)
        return lb
    return Agent(str(root), running_dir=str(root / "dev"), clock=clock, cs_threads=False,
                 cs_log_factory=factory)


def _raw(root):
    return json.loads((root / "agent.json").read_text(encoding="utf-8"))


def test_the_hub_turns_log_reading_on_and_off(tmp_path, hub, clock, logfile):
    root = _root(tmp_path, hub)
    hub.cs_config = LOG_ON
    made = []
    a = _agent(root, clock, logfile, made)
    a.tick()
    assert _raw(root)["chemstation"]["log_enabled"] is True
    assert a.logbridge is made[0] and a.bridge is None
    assert a.control is not None and a.control.submit == a.logbridge.submit   # v9.4: the table runner
    a.logbridge.step()
    clock.advance(31)
    a.tick()
    block = hub.heartbeats[-1]["chemstation"]
    assert (block["bridge"], block["service"], block["acq_status"]) == ("ok", "log", "PRERUN")
    assert block["cp_status"] is None and block["control_enabled"] is False
    snap = a.snapshot()
    assert snap["log_enabled"] is True and snap["chemstation_enabled"] is False
    assert tray.cs_status_line(snap) == "ChemStation log: ok, PRERUN (ready)"
    hub.cs_config = dict(LOG_ON, log_enabled=False)
    clock.advance(31)
    a.tick()
    assert a.logbridge is None
    clock.advance(31)
    a.tick()
    assert hub.heartbeats[-1]["chemstation"]["bridge"] == "disabled"
    assert tray.cs_status_line(a.snapshot()) is None


def test_the_dde_lock_holds_beside_the_log(tmp_path, hub, clock, logfile):
    root = _root(tmp_path, hub)
    hub.cs_config = dict(LOG_ON, enabled=True, dde_service="HPCORE")     # a hub without the lock
    a = _agent(root, clock, logfile, [])
    a.tick()
    a.tick()
    cs = _raw(root)["chemstation"]
    assert (cs["enabled"], cs["dde_service"], cs["log_enabled"]) == (False, None, True)
    assert a.bridge is None and a.logbridge is not None
    assert a.control.submit == a.logbridge.submit        # v9.4: only the log bridge's long-poll


def test_stuck_minutes_reach_the_log_rules(tmp_path, hub, clock, logfile):
    root = _root(tmp_path, hub)
    hub.cs_config = dict(LOG_ON, stuck_minutes=25)
    a = _agent(root, clock, logfile, [])
    a.tick()
    a.logbridge.step()
    assert a.logbridge.rules.stuck_minutes == 25


def test_log_enabled_from_agent_json_alone(tmp_path, hub, clock, logfile):
    root = _root(tmp_path, hub, log_enabled=True)
    a = _agent(root, clock, logfile, [])
    a.tick()
    assert a.logbridge is not None


def test_a_bad_chemstation_block_keeps_it_off(tmp_path, hub, clock, logfile):
    root = _root(tmp_path, hub, log_enabled="yes")
    a = _agent(root, clock, logfile, [])
    a.tick()
    assert a.logbridge is None and "chemstation.log_enabled" in (a.cs_error or "")


def test_the_loop_stops_the_log_bridge_on_exit(tmp_path, hub, clock, logfile):
    root = _root(tmp_path, hub, log_enabled=True)
    stopped = []
    a = _agent(root, clock, logfile, [])
    a.tick()
    a.logbridge.stop = lambda timeout=15.0: stopped.append(True)
    a.request("quit")
    assert a.run() == 0 and stopped == [True] and a.logbridge is None


def test_the_default_factory_reads_the_ini_path(tmp_path, hub, clock):
    root = _root(tmp_path, hub)
    a = Agent(str(root), running_dir=str(root / "dev"), clock=clock, cs_threads=False)
    lb = a._make_logbridge(dict(config.CS_DEFAULTS, log_enabled=True))
    assert lb.path.endswith("HPCORELOG-ONLINE.TXT") and isinstance(lb, logbridge.LogBridge)
