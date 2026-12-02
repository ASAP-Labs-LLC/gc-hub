"""On go (spec §5): interlocks (wait vs refuse), load the method when it
differs, run-vial, then started / running / ended through the outbox."""
import pytest

from cs_kit import Kit, go
from gc_agent.chemstation import ops

LOAD_GAS = 'LoadMethod _MethPath$, "GASOLINE.M"'
RUN3 = ['_SAMPLE$ = "40329"', "TESTVIAL = 13", 'RunMethod _DataPath$,, "GC2_R000417"']


@pytest.fixture
def kit(tmp_path, hub, clock, cs, phase0_done):
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    return k


def test_a_whole_run(kit, hub, clock, cs):
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert cs.executed_commands() == RUN3
    assert kit.runs.in_flight()["phase"] == "sent"
    assert kit.run_until(lambda: kit.runner.run_block() == {"id": 417, "state": "running"})
    assert kit.runner.owns_run()
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()                                        # delivers, then asks for the next vial
    assert kit.reports() == [(417, "started"), (417, "running"), (417, "ended")]
    ended = hub.cs_run_reports[-1][1]
    assert ended["data_file"] == "GC2_R000417" and ended["error"] is None
    assert ended["offline"] is False and ended["status_after"]["bridge"] == "ok"
    assert len(hub.cs_next_calls) == 2
    assert kit.status["acq_status"] == "NOTREADY"     # ended during the cooldown (contract note 5)


def test_loads_the_method_first_when_it_differs(kit, hub, cs):
    hub.cs_next_script = [(200, go(method="GASOLINE.M"))]
    kit.step()
    assert cs.executed_commands() == [LOAD_GAS] + RUN3


def test_waits_through_the_cooldown_then_starts(kit, hub, clock, cs):
    cs.force = ("NOTREADY", 0)
    hub.cs_next_script = [(200, go())]
    kit.step(12, dt=25)                                # 5 minutes of cooldown
    assert cs.executed == [] and kit.runner.holds_go()
    cs.force = None
    kit.step()
    assert cs.executed_commands() == RUN3


def test_not_ready_for_stuck_minutes_refuses_and_raises_stuck(kit, hub, clock, cs):
    cs.force = ("NOTREADY", 0)
    hub.cs_next_script = [(200, go())]
    kit.step()
    clock.advance(599)
    kit.step()
    assert kit.runner.busy()
    clock.advance(1)
    kit.step()
    assert kit.runs.in_flight() is None and cs.executed == []
    kit.step()
    assert kit.reports() == [(417, "refused")]
    assert hub.cs_run_reports[0][1]["error"].startswith("not ready for 10 min")
    assert [e["kind"] for e in hub.cs_events] == ["stuck"]
    assert hub.cs_events[0]["detail"].startswith("vial 13 waited 10 min to start")


@pytest.mark.parametrize("setup,why", [
    (lambda k: setattr(k.cs, "sequence_on", 1), "sequence is running"),
    (lambda k: setattr(k.cs, "force", ("RUN", 1)), "a method is running"),
    (lambda k: setattr(k.cs, "inst_name", "GC1"), "instrument is 'GC1'"),
    (lambda k: setattr(k.cs, "force", ("ERROR", 0)), "ChemStation is in ERROR"),
    (lambda k: setattr(k, "consent", False), "remote control is off"),
])
def test_faults_refuse_and_send_nothing(kit, hub, cs, setup, why):
    setup(kit)
    hub.cs_next_script = [(200, go())]
    kit.step()
    kit.step()
    assert cs.executed == []
    assert kit.reports() == [(417, "refused")] and why in hub.cs_run_reports[0][1]["error"]


def test_instrument_name_is_compared_trimmed_and_casefolded(kit, hub, cs):
    cs.inst_name = " gc 2 "
    hub.cs_next_script = [(200, go(inst="GC 2"))]
    kit.step()
    assert cs.executed_commands() == RUN3


def test_phase0_refuses_the_go_before_anything(tmp_path, hub, clock, cs):
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    hub.cs_next_script = [(200, go(method="GASOLINE.M"))]
    k.step()
    k.step()
    assert cs.executed == []
    assert k.reports() == [(417, "refused")] and hub.cs_run_reports[0][1]["error"] == ops.PHASE0


def test_cancel_pending_while_held(kit, hub, cs):
    cs.force = ("NOTREADY", 0)
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert kit.runner.cancel_pending("Ryan") is True
    assert kit.runner.cancel_pending("Ryan") is False
    kit.step()
    assert cs.executed == [] and kit.reports() == [(417, "refused")]
    assert hub.cs_run_reports[0][1]["error"] == "aborted before it started (Ryan)"


# ── review fix 1: consent is checked right before every command ───────────
def test_consent_turned_off_during_the_method_load_sends_nothing_more(kit, hub, cs):
    hub.cs_next_script = [(200, go(method="GASOLINE.M"))]
    orig = cs._load

    def load(method, timeout_s):
        kit.consent = False          # the person unticks Allow remote control during the CPWAIT
        return orig(method, timeout_s)

    cs._load = load
    kit.step()
    kit.step()
    assert cs.executed_commands() == [LOAD_GAS]
    assert kit.reports() == [(417, "refused")]
    assert hub.cs_run_reports[-1][1]["error"] == "remote control was turned off at the PC"
    assert kit.runs.in_flight() is None


# ── review fix 6: a sample name ChemStation did not take refuses the run ──
def test_a_sample_name_chemstation_did_not_take_refuses_the_run(kit, hub, cs):
    cs.ignore_sets = {"sample"}
    hub.cs_next_script = [(200, go())]
    kit.step()
    kit.step()
    assert not any(c.startswith("RunMethod") for c in cs.executed_commands())
    assert kit.reports() == [(417, "refused")]
    assert hub.cs_run_reports[-1][1]["error"].startswith("ChemStation did not take the sample name")
