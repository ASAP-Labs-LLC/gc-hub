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


# ── review fix 7: "sending" is written before the run command ─────────────
class Crash(BaseException):
    """The agent process dies (not an error any code path catches)."""


class CrashAfterRun:
    """The fake ChemStation, but the agent dies right after RunMethod."""

    def __init__(self, inner):
        self.inner = inner

    def request(self, topic, item):
        return self.inner.request(topic, item)

    def execute(self, topic, command, wait, timeout_s):
        self.inner.execute(topic, command, wait, timeout_s)
        if command.startswith("RunMethod"):
            raise Crash()

    def close(self):
        pass


def test_a_crash_right_after_the_run_command_is_unknown_and_no_external_run(
        first, tmp_path, hub, clock, cs):
    from gc_agent.chemstation.poller import Watcher, read_status
    hub.cs_next_script = [(200, go())]
    first.cs = CrashAfterRun(cs)
    with pytest.raises(Crash):
        first.step()
    assert first.runs.in_flight()["phase"] == "sending"
    assert len(cs.runs) == 1                           # ChemStation is running it
    second = Kit(tmp_path, hub, clock, cs)              # the agent restarted
    second.step()
    assert second.outbox.items()[-1][2]["state"] == "unknown"
    assert second.outbox.items()[-1][2]["error"] == \
        "the agent restarted while this run was sending"
    assert second.runner.owns_run()
    w = Watcher(clock)
    w.observe(dict(read_status(cs), acq_status="STANDBY", method_on=0))
    clock.advance(5)
    events = w.observe(read_status(cs), owns_run=second.runner.owns_run(),
                       holds_go=second.runner.holds_go())
    assert "external-run" not in [e["kind"] for e in events]
