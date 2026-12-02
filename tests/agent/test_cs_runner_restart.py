"""Spec §5 Restart: a run in flight when the agent started is reported
unknown with the status now, and the next ask says restarted."""
import pytest

from cs_kit import Kit, go


@pytest.fixture
def first(tmp_path, hub, clock, cs, phase0_done):
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    return k


def test_a_run_in_flight_is_reported_unknown(first, tmp_path, hub, clock, cs):
    hub.cs_next_script = [(200, go())]
    first.step()
    assert first.run_until(lambda: first.runs.in_flight()["phase"] == "running")
    second = Kit(tmp_path, hub, clock, cs)              # the agent restarted
    second.runner.set_sequence(5)
    second.step()
    assert second.runs.in_flight() is None
    assert second.runner.owns_run()                    # still its run until ChemStation is idle
    second.step()
    assert second.reports()[-1] == (417, "unknown")
    body = hub.cs_run_reports[-1][1]
    assert body["error"] == "the agent restarted while this run was running"
    assert body["status_after"]["acq_status"] == "RUN"
    assert hub.cs_next_calls[-1][1]["restarted"] is True
    assert second.run_until(lambda: not second.runner.owns_run())
    assert len(cs.runs) == 1


def test_a_held_go_is_reported_unknown_too(first, tmp_path, hub, clock, cs):
    cs.force = ("NOTREADY", 0)
    hub.cs_next_script = [(200, go())]
    first.step()
    second = Kit(tmp_path, hub, clock, cs)
    second.step()
    assert second.runs.in_flight() is None and not second.runner.owns_run()
    assert second.outbox.items()[-1][2]["error"] == "the agent restarted while this run was go"
    cs.force = None
    second.runner.set_sequence(5)
    second.step()
    assert cs.executed == []


def test_nothing_in_flight_nothing_reported(first, tmp_path, hub, clock, cs):
    second = Kit(tmp_path, hub, clock, cs)
    second.step()
    assert second.outbox.pending() == 0
