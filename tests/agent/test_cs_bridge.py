"""The bridge (spec §4 Threads), stepped by hand: polling, the heartbeat
block (master §5), events, inventory, reconnects, control requests."""
import pytest

from cs_kit import go, run
from gc_agent import util
from gc_agent.chemstation import bridge as bridge_mod
from gc_agent.chemstation.bridge import BLOCK_KEYS, Bridge, disabled_block
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger

CFG = {"enabled": True, "instrument": 1, "dde_service": "HPCORE", "control_enabled": True,
       "poll_seconds": 5}


class Factory:
    def __init__(self, cs):
        self.cs = cs
        self.services = []

    def __call__(self, service):
        self.services.append(service)
        return self.cs


@pytest.fixture
def make(tmp_path, hub, clock, cs):
    made = {}

    def _make(**cfg):
        consent = {"on": True}
        f = Factory(cs)
        b = Bridge(Ledger(tmp_path / "ledger.db"), client_fn=lambda: HubClient(hub.url, hub.token,
                                                                                timeout=5),
                   cs_cfg=dict(CFG, **cfg), consent_fn=lambda: consent["on"],
                   transport_factory=f, clock=clock, hook_log_path=tmp_path / "cs_events.log",
                   next_timeout=2, win_ini=str(tmp_path / "win.ini"))
        made.update(bridge=b, consent=consent, factory=f)
        return b
    yield _make
    if made:
        made["bridge"].close()


def test_block_keys_are_master_section_5():
    assert BLOCK_KEYS == ("bridge", "service", "cp_status", "acq_status", "acq_status_since",
                          "method_on", "sequence_on", "method", "data_file", "sample",
                          "inst_name", "control_enabled", "run", "abort_supported",
                          "vial_supported", "polled_at")


def test_disabled_block():
    b = disabled_block(True)
    assert set(b) == set(BLOCK_KEYS) and b["bridge"] == "disabled"
    assert b["control_enabled"] is True and b["acq_status"] is None and b["run"] is None
    assert b["vial_supported"] is False and b["abort_supported"] is False


def test_the_block_after_a_poll(make, clock):
    b = make()
    b.step()
    s = b.snapshot()
    assert set(s) == set(BLOCK_KEYS)
    assert {k: s[k] for k in ("bridge", "service", "cp_status", "acq_status", "method_on",
                              "sequence_on", "method", "data_file", "sample", "inst_name",
                              "control_enabled", "run", "abort_supported", "vial_supported")} \
        == {"bridge": "ok", "service": "HPCORE", "cp_status": "READY", "acq_status": "STANDBY",
            "method_on": 0, "sequence_on": 0, "method": "DIESEL.M", "data_file": None,
            "sample": None, "inst_name": "GC2", "control_enabled": True, "run": None,
            "abort_supported": False, "vial_supported": False}
    assert s["acq_status_since"] == util.local_iso(clock())
    assert s["polled_at"] == util.local_iso(clock())


def test_supported_flags_follow_phase0(make, phase0_done):
    b = make()
    b.step()
    assert b.snapshot()["vial_supported"] is True and b.snapshot()["abort_supported"] is True


def test_service_from_win_ini(make, tmp_path):
    (tmp_path / "win.ini").write_text("[PCS,1]\n_DDEOnline=HPCORE1\n", encoding="cp1252")
    b = make(dde_service=None)
    b.step()
    assert b.snapshot()["service"] == "HPCORE1" and b.snapshot()["bridge"] == "ok"


def test_no_service_name_is_no_chemstation(make):
    b = make(dde_service=None)
    b.step()
    assert b.snapshot()["bridge"] == "no-chemstation"
    assert b.detail == "no _DDEOnline for [PCS,1] in win.ini"


def test_chemstation_closed_then_back(make, hub, clock, cs):
    b = make()
    b.step()
    cs.quit()
    clock.advance(5)
    b.step()
    assert b.snapshot()["bridge"] == "no-chemstation" and b.snapshot()["acq_status"] is None
    assert [e["kind"] for e in hub.cs_events] == ["cs-closed"]
    cs.launch()
    clock.advance(5)
    b.step()
    assert b.snapshot()["bridge"] == "ok"


def test_dde_error_drops_the_transport(make, clock, cs):
    b = make()
    b.step()
    cs.dde_fault = "error"
    clock.advance(5)
    b.step()
    assert b.snapshot()["bridge"] == "dde-error" and cs.closes == 1
    cs.dde_fault = None
    clock.advance(5)
    b.step()
    assert b.snapshot()["bridge"] == "ok"


def test_cp_busy_for_over_a_minute(make, clock, cs):
    b = make()
    cs.set_cp_busy(600)
    b.step()
    clock.advance(61)
    b.step()
    assert b.snapshot()["bridge"] == "cp-busy-stuck"


def _polls(cs):
    return sum(1 for _t, item in cs.requests if item == "ACQSTATUS$")


def test_polls_every_5_s_idle_and_every_2_s_in_flight(make, hub, clock, cs, phase0_done):
    b = make()
    for _ in range(20):
        b.step()
        clock.advance(1)
    assert _polls(cs) == 4
    hub.cs_next_script = [(200, go())]
    b.set_sequence(5)
    for _ in range(60):
        b.step()
        clock.advance(1)
    assert b.snapshot()["run"] == {"id": 417, "state": "running"}
    cs.requests.clear()
    for _ in range(20):
        b.step()
        clock.advance(1)
    assert _polls(cs) == 10


def test_state_events_are_numbered_and_delivered(make, hub, clock, cs):
    b = make()
    b.step()
    cs.start_external_run("MANUAL01", "walk-in")
    clock.advance(5)
    b.step()
    assert [(e["seq"], e["kind"]) for e in hub.cs_events] == [(1, "state"), (2, "external-run")]


def test_a_problem_event_voids_the_lease(make, clock, cs):
    b = make()
    b.step()
    b.runner.lease, b.runner.lease_seq = [run(418)], 5
    cs.start_external_run("MANUAL01", "walk-in")
    clock.advance(5)
    b.step()
    assert b.runner.lease == []


def test_inventory_sent_at_start_and_on_change(make, hub, clock, cs, tmp_path):
    m = tmp_path / "methods"
    (m / "DIESEL.M").mkdir(parents=True)
    cs.meth_path = str(m)
    b = make()
    b.step()
    assert hub.cs_inventories == [["DIESEL.M"]]
    clock.advance(600)
    b.step()
    assert hub.cs_inventories == [["DIESEL.M"]]
    (m / "GASOLINE.M").mkdir()
    clock.advance(600)
    b.step()
    assert hub.cs_inventories == [["DIESEL.M"], ["DIESEL.M", "GASOLINE.M"]]


def test_abort_is_handled_before_other_requests(make, hub, cs, phase0_done):
    b = make()
    b.submit({"id": "csr_load", "op": "load-method", "args": {"method": "GASOLINE.M"}})
    b.submit({"id": "csr_abort", "op": "abort", "args": {}})
    b.step()
    assert [rid for rid, body in hub.cs_control_reports if body["state"] == "accepted"] == \
        ["csr_abort", "csr_load"]


def test_configure_reconnects_on_a_new_service(make, clock, cs):
    b = make()
    b.step()
    b.configure(dict(CFG, dde_service="OTHER"))
    clock.advance(1)
    b.step()
    f = b.transport_factory
    assert f.services == ["HPCORE", "OTHER"] and cs.closes == 1


def test_sequence_and_stuck_minutes_apply_at_the_next_step(make, hub):
    b = make()
    b.set_sequence(5)
    b.set_stuck_minutes(15)
    assert b.runner.seq_id is None
    b.step()
    assert b.runner.seq_id == 5 and b.runner.stuck_minutes == 15
    assert hub.cs_next_calls and hub.cs_next_calls[0][0] == 5


def test_hook_log_events_and_no_duplicates(make, hub, clock, cs, tmp_path):
    log_path = tmp_path / "cs_events.log"
    log_path.write_bytes(b"")
    b = make()
    b.step()
    cs.method = "GASOLINE.M"
    with open(str(log_path), "ab") as fh:
        fh.write(b"2026-12-01 09:00:00\tLoadMethod\tGASOLINE.M\t\r\n")
    clock.advance(5)
    b.step()
    assert [e["kind"] for e in hub.cs_events] == ["method-loaded"]
    assert hub.cs_events[0]["detail"] == "ChemStation hook"


def test_busy_and_snapshot_is_a_copy(make, hub, cs, phase0_done):
    b = make()
    b.step()
    s = b.snapshot()
    s["bridge"] = "x"
    assert b.snapshot()["bridge"] == "ok" and b.busy() is False


# ── review fix 11: finished runs over 30 days old are pruned once a day ───
def test_the_bridge_prunes_old_runs_once_a_day(make, clock):
    b = make()
    b.runs.begin(run(401), seq_id=5)
    b.runs.set_phase("GC2_R000401", "ended")
    clock.advance(31 * 86400)
    b.step()
    assert b.runs.known_data_file("GC2_R000401") is False
    from gc_agent.chemstation.outbox import RunStore
    old = RunStore(b.ledger, clock=lambda: clock() - 31 * 86400)   # a run from 31 days ago
    old.begin(run(402), seq_id=5)
    old.set_phase("GC2_R000402", "ended")
    clock.advance(3600)
    b.step()                                        # pruned an hour ago: not again yet
    assert b.runs.known_data_file("GC2_R000402") is True
    clock.advance(86400)
    b.step()
    assert b.runs.known_data_file("GC2_R000402") is False
