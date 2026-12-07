from gc_agent import tray

BASE = {"version": "v9.0.0", "state": "idle", "queued": 0, "rejected": 0, "last_sent": None,
        "mirror_seq": 0, "last_error": None, "hub_url": "http://h", "log": "/x/agent.log",
        "paused": False}


def snap(**kw):
    s = dict(BASE)
    s.update(kw)
    return s


def test_no_chemstation_line_while_the_bridge_is_off():
    assert tray.cs_status_line(snap(chemstation_enabled=False)) is None
    assert not any(line.startswith("ChemStation") for line in tray.status_lines(snap()))


def test_chemstation_line():
    s = snap(chemstation_enabled=True, control_enabled=False,
             chemstation={"bridge": "ok", "acq_status": "STANDBY", "run": None})
    assert tray.cs_status_line(s) == "ChemStation: ok, STANDBY, remote control off"
    s["chemstation"] = {"bridge": "ok", "acq_status": "RUN", "run": {"id": 417, "state": "running"}}
    s["control_enabled"] = True
    assert tray.cs_status_line(s) == "ChemStation: ok, RUN, run 417 running, remote control on"
    s["last_error"] = "boom"
    lines = tray.status_lines(s)
    assert lines[-2].startswith("ChemStation:") and lines[-1] == "Error: boom"
    assert len(lines) <= tray.STATUS_LINES == 8          # v9.5: + the macro's line


def test_remote_control_toggle(bridge_unlocked):
    """Unlocked (v9.3: while locked the item is greyed out, test_agent_tray)."""
    assert tray.remote_control_checked(snap(control_enabled=True)) is True
    assert tray.remote_control_action(snap(control_enabled=True)) == "deny-remote-control"
    assert tray.remote_control_action(snap(control_enabled=False)) == "allow-remote-control"
    assert tray.remote_control_action(snap()) == "allow-remote-control"
