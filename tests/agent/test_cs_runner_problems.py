"""Spec §5 events and §18: every run problem of the agent's own run."""
import pytest

from cs_kit import Kit, go, status


@pytest.fixture
def kit(tmp_path, hub, clock, cs, phase0_done):
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    return k


def _done(kit):
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()                                       # deliver everything


def _last(hub):
    return hub.cs_run_reports[-1][1]


def test_did_not_start(kit, hub, clock, cs):
    cs.fault = "no-start"
    kit.step()
    t0 = clock()
    _done(kit)
    assert kit.reports() == [(417, "started"), (417, "failed")]
    assert _last(hub)["error"].startswith("did not start: ChemStation still in STANDBY 60 s")
    assert hub.cs_events == []


def test_no_injection(kit, hub, cs):
    cs.fault = "no-injection"
    kit.step()
    _done(kit)
    assert kit.reports() == [(417, "started"), (417, "failed")]
    assert _last(hub)["error"] == "no injection: back in STANDBY without reaching RUN"
    assert [e["kind"] for e in hub.cs_events] == ["no-injection"]
    assert hub.cs_events[0]["detail"].startswith("vial 13:")


def test_error_during_the_run(kit, hub, cs):
    cs.fault = "error"
    kit.step()
    _done(kit)
    assert kit.reports()[-1] == (417, "failed")
    assert _last(hub)["error"] == "ChemStation went to ERROR during the run"


def test_stuck_in_prerun_raises_stuck_once_and_keeps_watching(kit, hub, clock, cs):
    cs.fault = "stuck-prerun"
    kit.step()
    kit.step(240, dt=5)                              # 20 minutes in PRERUN
    assert kit.runner.busy()
    stuck = [e for _k, _p, e in kit.outbox.items() if e.get("kind") == "stuck"]
    assert len(stuck) == 1 and stuck[0]["detail"] == "vial 13: PRERUN for 10 min"


def test_chemstation_silent_for_stuck_minutes_is_unknown(kit, hub, clock, cs):
    kit.step()
    kit.step(10, dt=5)
    cs.quit()
    kit.step(119, dt=5)
    assert kit.runner.busy()
    kit.step(2, dt=5)
    assert not kit.runner.busy()
    kit.step()
    assert kit.reports()[-1] == (417, "unknown")
    assert "stopped answering for 10 min" in _last(hub)["error"]


def test_a_short_silence_is_forgiven(kit, hub, clock, cs):
    kit.step()
    kit.step(10, dt=5)
    cs.quit()
    kit.step(20, dt=5)
    cs.launch()
    _done(kit)
    assert kit.reports()[-1] == (417, "ended")


def test_an_aborted_run_is_failed(kit, hub, clock, cs):
    kit.step()
    kit.step(10, dt=5)
    kit.runner.note_abort("Ryan")
    cs.execute("CPNOWAIT", "TESTABORT", False, 10)   # what the executor sends
    _done(kit)
    assert kit.reports()[-1] == (417, "failed") and _last(hub)["error"] == "aborted (Ryan)"


@pytest.mark.parametrize("seen,ok", [("GC2_R000417", True), ("gc2_r000417.D", True),
                                     ("C:\\Chem32\\1\\DATA\\GC2_R000417.D", True),
                                     ("C:/DATA/GC2_R000417", True), ("GC2_R000416", False),
                                     ("", False), (None, False)])
def test_data_written(kit, seen, ok):
    r = {"data_file": "GC2_R000417"}
    assert kit.runner._data_written(r, status(data_file=seen)) is ok


def test_data_written_from_the_folder(kit, tmp_path):
    (tmp_path / "GC2_R000417.D").mkdir()
    r = {"data_file": "GC2_R000417"}
    assert kit.runner._data_written(r, status(data_file="OTHER", data_path=str(tmp_path)))
