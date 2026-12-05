"""v9.4 (spec §27): the log bridge carries the command line. Its block says
whether the box was found (``cmdline``: ok / not-found, with the reason),
names the table row in progress, and the table runner works on its thread:
the hub's ``cs_sequence`` (id and state) reaches it, control requests
(wake, abort) reach it, and the self-update waits for a table. Remote
control at the PC (the tray) is available once the box is found; DDE stays
locked."""
from __future__ import annotations

import json

import pytest

from fakes import fake_cmdline as fk
from seqkit import BLANK, QC, go
from gc_agent import config, tray
from gc_agent.chemstation import cmdline, logbridge
from gc_agent.client import HubClient
from gc_agent.core import Agent
from gc_agent.ledger import Ledger

CFG = {"enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10,
       "log_enabled": True}


class Parts:
    def __init__(self, tmp_path, clock):
        self.log_path = tmp_path / "HPCORELOG-ONLINE.TXT"
        self.answers = tmp_path / "answers"
        self.cs = fk.FakeCmdChemStation(clock, log_path=self.log_path,
                                        answers=(fk.CS_ANSWERS, str(self.answers)))
        self.win = fk.FakeWin32(self.cs)
        ini = tmp_path / "ChemStation.ini"
        ini.write_bytes(("[PCS,1]\r\nInstName=D7096\r\n_METHPATH$=%s\r\n"
                         % (tmp_path / "METHODS")).encode("utf-16"))
        self.ini = str(ini)

    def cmd(self, clock, consent_fn):
        return cmdline.CmdLine(self.win, answers_dir=str(self.answers), clock=clock,
                               sleep=lambda s: None, consent_fn=consent_fn,
                               cs_answers_dir=fk.CS_ANSWERS)


@pytest.fixture
def parts(tmp_path, clock):
    return Parts(tmp_path, clock)


def _bridge(tmp_path, hub, clock, parts, consent=True):
    client = HubClient(hub.url, hub.token)
    return logbridge.LogBridge(Ledger(tmp_path / "ledger.db"), lambda: client, CFG, clock=clock,
                               path=str(parts.log_path), ini_path=parts.ini,
                               running_fn=lambda: True, consent_fn=lambda: consent,
                               cmd_factory=parts.cmd)


def test_the_block_says_the_box_was_found(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    b = lb.snapshot()
    assert (b["cmdline"], b["cmdline_detail"]) == ("ok", None)
    assert b["abort_supported"] is True and b["vial_supported"] is False
    assert lb.cmd_ok() is True
    parts.win.windows.pop(fk.TOP)
    clock.advance(31)
    lb.step()
    b = lb.snapshot()
    assert b["cmdline"] == "not-found" and "isn't open" in b["cmdline_detail"]
    assert b["abort_supported"] is False and lb.cmd_ok() is False


def test_finding_the_box_sends_nothing(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    for _ in range(20):
        clock.advance(2)
        lb.step()
    assert parts.win.messages == [] and parts.cs.typed == []


def test_commands_need_the_tray_and_the_box(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts, consent=False)
    lb.step()
    assert lb.cmd_consent() is False
    lb2 = _bridge(tmp_path, hub, clock, parts, consent=True)
    lb2.step()
    assert lb2.cmd_consent() is True


def test_the_hubs_sequence_runs_through_the_bridge(tmp_path, hub, clock, parts):
    hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.set_sequence(7, "running")
    for _ in range(3):
        clock.advance(2)
        parts.cs.tick()
        lb.step()
    assert "RunSequence" in parts.cs.typed
    assert lb.busy() is True
    for _ in range(300):
        clock.advance(5)
        parts.cs.tick()
        lb.step()
    assert (1, "running") in [(r, b["state"]) for r, b in hub.cs_run_reports]
    assert lb.snapshot()["run"] in ({"id": 1, "state": "running"}, None,
                                    {"id": 2, "state": "running"})


def test_control_requests_reach_the_runner(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.runner.t = {"seq": 7, "rows": [], "injected": 0, "in_run": False, "seq_seen": True, "since": 0, "pause_sent": False, "stopping": False, "last_inj": None, "expect": None, "aborted_by": None, "broken": False, "drain": False}
    lb.submit({"id": "csr_9", "op": "abort", "args": {}, "issued_by": "Ryan"})
    lb.step()
    # (round 3, B2: once the sequence is off the agent reads its table back: readback only)
    assert [t for t in parts.cs.typed if not t.startswith(("Open ", "Print #", "Close #"))][-1] \
        == "StopMethod"
    assert hub.cs_control_reports[-1][1]["state"] == "done"


def test_old_hubs_without_a_state_count_as_running(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.set_sequence(7)
    lb.step()
    assert lb.runner.seq_id == 7 and lb.runner.seq_state is None


# ── core ────────────────────────────────────────────────────────────────────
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
                                 cmd_factory=parts.cmd)
        made.append(lb)
        return lb
    return Agent(str(root), running_dir=str(root / "dev"), clock=clock, cs_threads=False,
                 cs_log_factory=factory)


def _control(root):
    return json.loads((root / "agent.json").read_text(encoding="utf-8"))["chemstation"][
        "control_enabled"]


def test_the_tray_unlocks_once_the_box_is_found(tmp_path, hub, clock, parts):
    root = _root(tmp_path, hub)
    hub.cs_config = CFG
    made = []
    a = _agent(root, clock, parts, made)
    a.tick()
    a.logbridge.step()
    snap = a.snapshot()
    assert snap["remote_control_locked"] is False
    assert tray.remote_control_visible(snap) and tray.remote_control_enabled(snap)
    a.request("allow-remote-control")
    a.tick()
    assert _control(root) is True
    assert a.logbridge.cmd_consent() is True
    assert a.bridge is None                                   # DDE stays locked
    parts.win.windows.pop(fk.TOP)
    clock.advance(31)
    a.logbridge.step()
    assert a.snapshot()["remote_control_locked"] is True
    assert a.logbridge.cmd_consent() is False


def test_the_tray_stays_locked_without_the_box(tmp_path, hub, clock, parts):
    parts.win.windows.pop(fk.TOP)
    root = _root(tmp_path, hub)
    hub.cs_config = CFG
    a = _agent(root, clock, parts, [])
    a.tick()
    a.logbridge.step()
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
    """Round 3 (third review): the GC PC's note reaches the hub in its block."""
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    assert lb.snapshot()["table_note"] is None
    lb.phase0.note = "the lab's table wasn't put back: ChemStation's table has changed"
    clock.advance(2)
    lb.step()
    assert lb.snapshot()["table_note"].startswith("the lab's table wasn't put back")
