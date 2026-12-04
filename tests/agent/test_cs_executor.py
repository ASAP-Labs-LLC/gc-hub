"""Control requests (spec §15, master §5): accepted first (and only a 200
runs it), consent, phase 0, abort and its post-check."""
import os

import pytest

from cs_kit import Kit, go
from gc_agent.chemstation import ops
from gc_agent.chemstation.executor import Executor
from gc_agent.chemstation.poller import read_status

RID = "csr_0123456789abcdef"


def req(op, args=None, rid=RID, by="Ryan"):
    return {"id": rid, "op": op, "args": {} if args is None else args, "issued_by": by,
            "issued_at": "2026-12-01T10:00:00Z", "expires_at": "2026-12-01T10:02:00Z"}


@pytest.fixture
def kit(tmp_path, hub, clock, cs):
    return Kit(tmp_path, hub, clock, cs)


@pytest.fixture
def ex(kit):
    kit.heartbeats_asked = 0

    def ask():
        kit.heartbeats_asked += 1
    kit.poll()
    return Executor(kit.outbox, kit.runner, client_fn=lambda: kit.client,
                    transport_fn=lambda: kit.cs, consent_fn=lambda: kit.consent,
                    block_fn=kit.block, clock=kit.clock, request_heartbeat=ask)


def states(kit, hub):
    kit.outbox.deliver(kit.client)
    return [(rid, b["state"]) for rid, b in hub.cs_control_reports]


def test_wake_accepts_wakes_and_asks_for_a_heartbeat(kit, ex, hub):
    kit.runner.stopped_seq = 5
    kit.consent = False                                   # wake needs no consent
    assert ex.handle(req("wake")) == "done"
    assert kit.runner.stopped_seq is None and kit.heartbeats_asked == 1
    assert states(kit, hub) == [(RID, "accepted"), (RID, "done")]


def test_a_409_on_accepted_runs_nothing(kit, ex, hub, cs):
    hub.cs_control_script = {RID: [(409, {"error": "expired", "state": "expired"})]}
    kit.runner.stopped_seq = 5
    assert ex.handle(req("wake")) == "not-accepted"
    assert kit.runner.stopped_seq == 5 and kit.outbox.pending() == 0


def test_no_answer_to_accepted_runs_nothing(kit, ex, hub, cs):
    hub.go_down("refused")
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "not-accepted"
    assert cs.executed == [] and kit.outbox.pending() == 0


def test_load_method(kit, ex, hub, cs):
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "done"
    assert cs.executed_commands() == ['LoadMethod _MethPath$, "GASOLINE.M"']
    assert states(kit, hub) == [(RID, "accepted"), (RID, "done")]
    assert hub.cs_control_reports[-1][1]["detail"] == "loaded GASOLINE.M"


@pytest.mark.parametrize("args", [{}, {"method": "x"}, {"method": "A.M", "more": 1},
                                  {"method": 'A.M"; Print "x'}, ["A.M"]])
def test_load_method_bad_arguments(kit, ex, hub, cs, args):
    assert ex.handle(req("load-method", args)) == "refused"
    assert cs.executed == []
    assert states(kit, hub) == [(RID, "refused")]
    assert hub.cs_control_reports[-1][1]["error"] == "bad arguments"


def test_consent_off_refuses_without_accepting(kit, ex, hub, cs):
    kit.consent = False
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "refused"
    assert states(kit, hub) == [(RID, "refused")] and cs.executed == []
    assert hub.cs_control_reports[-1][1]["error"] == ops.CONSENT_OFF


def test_load_method_refused_while_a_run_is_held(kit, ex, hub, cs, phase0_done):
    cs.force = ("NOTREADY", 0)
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "refused"
    assert cs.executed == []


def test_load_method_failure(kit, ex, hub, cs):
    os.mkdir(os.path.join(cs.meth_path, "NOPE.M"))      # on disk, but ChemStation can't load it
    assert ex.handle(req("load-method", {"method": "NOPE.M"})) == "failed"
    assert states(kit, hub) == [(RID, "accepted"), (RID, "failed")]


def test_chemstation_not_connected(kit, hub, cs):
    ex = Executor(kit.outbox, kit.runner, client_fn=lambda: kit.client,
                  transport_fn=lambda: None, consent_fn=lambda: True, block_fn=kit.block,
                  clock=kit.clock)
    assert ex.handle(req("load-method", {"method": "GASOLINE.M"})) == "refused"


def test_abort_in_phase0_is_refused(kit, ex, hub, cs):
    assert ex.handle(req("abort")) == "refused"
    assert states(kit, hub) == [(RID, "refused")] and cs.executed == []
    assert hub.cs_control_reports[-1][1]["error"] == ops.PHASE0


def test_abort_a_running_vial(kit, ex, hub, clock, cs, phase0_done):
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    kit.step(10, dt=5)
    assert ex.handle(req("abort")) == "sent"
    assert cs.executed_commands()[-1] == "TESTABORT"
    ex.step(read_status(cs))
    kit.step()
    assert states(kit, hub)[-1] == (RID, "done")
    assert [s for _r, s in kit.reports()][-1] == "failed"
    assert hub.cs_run_reports[-1][1]["error"] == "aborted (Ryan)"


def test_abort_with_nothing_running(kit, ex, hub, cs, phase0_done):
    assert ex.handle(req("abort")) == "done"
    assert cs.executed == []
    assert states(kit, hub) == [(RID, "accepted"), (RID, "done")]
    assert hub.cs_control_reports[-1][1]["detail"] == "nothing was running"


def test_abort_cancels_a_held_go(kit, ex, hub, cs, phase0_done):
    cs.force = ("NOTREADY", 0)
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert ex.handle(req("abort")) == "done"
    assert cs.executed == []
    assert kit.runs.in_flight() is None
    assert states(kit, hub)[-1] == (RID, "done")
    assert hub.cs_control_reports[-1][1]["detail"] == "cancelled the vial waiting to start"


def test_abort_post_check_times_out(kit, ex, hub, clock, cs, phase0_done):
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    kit.step(10, dt=5)
    ex.handle(req("abort"))
    cs.force = ("RUN", 1)                                  # ChemStation ignores the abort
    clock.advance(119)
    ex.step(read_status(cs))
    assert ex.pending_abort is not None
    clock.advance(1)
    ex.step(read_status(cs))
    assert states(kit, hub)[-1] == (RID, "failed")
    assert "still RUN 120 s after the abort" in hub.cs_control_reports[-1][1]["error"]


@pytest.mark.parametrize("bad", [None, "x", {"id": "../x", "op": "wake"}, {"op": "wake"},
                                 {"id": "a" * 65, "op": "wake"}])
def test_malformed_requests_are_ignored(kit, ex, hub, bad):
    assert ex.handle(bad) == "ignored"
    assert hub.requests == [] and kit.outbox.pending() == 0


@pytest.mark.parametrize("op", ["run-macro", "load-sequence", "", None, 5])
def test_unknown_ops_are_refused(kit, ex, hub, cs, op):
    assert ex.handle(dict(req("wake"), op=op)) == "refused"
    assert states(kit, hub) == [(RID, "refused")] and cs.executed == []


# ── review fix 4: an abort cancels a held go before anything can refuse it ─
def _held_go(kit, hub, cs):
    cs.force = ("NOTREADY", 0)
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert kit.runner.holds_go()


def test_abort_in_phase0_still_cancels_a_held_go(kit, ex, hub, cs, monkeypatch):
    monkeypatch.setattr(ops, "VIAL_VARIABLE", "TESTVIAL")
    monkeypatch.setattr(ops, "ABORT_COMMAND", None)
    _held_go(kit, hub, cs)
    assert ex.handle(req("abort")) == "refused"
    states(kit, hub)
    report = hub.cs_control_reports[-1][1]
    assert report["error"] == ops.PHASE0
    assert report["detail"] == "cancelled the vial waiting to start"
    assert kit.runs.in_flight() is None
    assert hub.cs_run_reports[-1][1]["error"] == "aborted before it started (Ryan)"
    cs.force = None
    kit.step(3, dt=5)
    assert [c for c in cs.executed_commands() if c.startswith("RunMethod")] == []


def test_abort_with_consent_off_still_cancels_a_held_go(kit, ex, hub, cs, phase0_done):
    _held_go(kit, hub, cs)
    kit.consent = False
    assert ex.handle(req("abort")) == "refused"
    assert kit.runs.in_flight() is None and cs.executed == []


# ── review fix 5: an abort in the "sent" window aborts the agent's own run ─
def test_abort_while_the_run_command_is_queued_sends_the_abort(kit, ex, hub, cs, phase0_done):
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(200, go())]
    kit.step()
    assert kit.runs.in_flight()["phase"] == "sent"
    cs.force = ("STANDBY", 0)        # the RunMethod is queued; ChemStation has not left STANDBY
    assert ex.handle(req("abort")) == "sent"
    assert cs.executed_commands()[-1] == "TESTABORT"
    ex.step(read_status(cs))
    kit.step()
    assert states(kit, hub)[-1] == (RID, "done")
    assert hub.cs_run_reports[-1][1]["state"] == "failed"
    assert hub.cs_run_reports[-1][1]["error"] == "aborted (Ryan)"
