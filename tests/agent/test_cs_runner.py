"""The vial runner (spec §5): when it asks, and that only a well-formed go
starts anything."""
import pytest

from cs_kit import HOLD, Kit, go
from gc_agent.chemstation.runner import HOLD_ASK_S


@pytest.fixture
def kit(tmp_path, hub, clock, cs, phase0_done):
    return Kit(tmp_path, hub, clock, cs)


def test_asks_nothing_without_a_sequence(kit, hub):
    kit.step(3, dt=5)
    assert hub.cs_next_calls == []


def test_asks_with_restarted_and_the_status_block(kit, hub, clock):
    kit.runner.set_sequence(5)
    kit.step()
    assert len(hub.cs_next_calls) == 1
    seq, body = hub.cs_next_calls[0]
    assert seq == 5 and body == {"restarted": True, "status": kit.block()}
    clock.advance(HOLD_ASK_S)
    kit.step()
    assert hub.cs_next_calls[1][1]["restarted"] is False


def test_hold_asks_again_every_5_seconds(kit, hub, clock):
    kit.runner.set_sequence(5)
    kit.step()
    clock.advance(4.9)
    kit.step()
    assert len(hub.cs_next_calls) == 1
    clock.advance(0.1)
    kit.step()
    assert len(hub.cs_next_calls) == 2


def test_restarted_stays_true_until_a_200(kit, hub, clock):
    hub.cs_next_script = [(500, {"error": "x"}), (404, {"error": "x"})]
    kit.runner.set_sequence(5)
    kit.step()
    clock.advance(5)
    kit.step()
    clock.advance(10)
    kit.step()
    assert [b["restarted"] for _s, b in hub.cs_next_calls] == [True, True, True]
    clock.advance(HOLD_ASK_S)
    kit.step()
    assert hub.cs_next_calls[-1][1]["restarted"] is False


def test_errors_back_off_5_s_doubling_to_60(kit, hub, clock):
    hub.cs_next_default = (500, {"error": "down"})
    kit.runner.set_sequence(5)
    times = []
    for _ in range(300):
        n = len(hub.cs_next_calls)
        kit.step()
        if len(hub.cs_next_calls) > n:
            times.append(clock())
        clock.advance(1)
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert gaps[:6] == [5, 10, 20, 40, 60, 60]


def test_stop_ends_asking_until_another_sequence_or_a_wake(kit, hub, clock):
    hub.cs_next_script = [(200, {"decision": "stop", "reason": "stopped", "run": None})]
    kit.runner.set_sequence(5)
    kit.step()
    clock.advance(60)
    kit.step()
    kit.runner.set_sequence(5)
    kit.step()
    assert len(hub.cs_next_calls) == 1
    kit.runner.wake()
    kit.step()
    assert len(hub.cs_next_calls) == 2
    kit.runner.set_sequence(6)
    kit.step()
    assert hub.cs_next_calls[-1][0] == 6


def test_no_sequence_any_more_stops_asking(kit, hub, clock):
    kit.runner.set_sequence(5)
    kit.step()
    kit.runner.set_sequence(None)
    clock.advance(60)
    kit.step()
    assert len(hub.cs_next_calls) == 1


def test_the_outbox_goes_first(kit, hub, clock):
    kit.outbox.add_run_report(400, {"state": "ended"})
    hub.cs_run_script = [(503, {"error": "busy"})]
    kit.runner.set_sequence(5)
    kit.step()
    assert hub.cs_next_calls == [] and kit.outbox.pending() == 1
    clock.advance(5)
    kit.step()
    assert kit.outbox.pending() == 0 and len(hub.cs_next_calls) == 1
    assert [r.path.rsplit("/", 1)[-1] for r in hub.requests] == ["400", "400", "next"]


GOOD = go()
NON_GO = {
    "hold": (200, HOLD),
    "stop": (200, {"decision": "stop", "reason": "stopped", "run": None}),
    "401": (401, {"error": "sign in"}),
    "404": (404, {"error": "no such sequence"}),
    "409": (409, {"error": "x"}),
    "500": (500, {"error": "x"}),
    "timeout": (200, GOOD, 3.0),
    "malformed": (200, b"{not json"),
    "bad-vial": (200, go(vial=0)),
    "bad-name": (200, go(name='40329"; Print "x')),
    "bad-method": (200, go(method="DIESEL")),
    "bad-data-file": (200, go(data_file="GC2 R1")),
    "extra-field": (200, dict(GOOD, run=dict(GOOD["run"], extra=1))),
    "run-null": (200, dict(GOOD, run=None)),
    "bad-kind": (200, go(kind="customer")),
    "bad-instrument": (200, go(inst="")),
}


@pytest.mark.parametrize("name", sorted(NON_GO))
def test_every_non_go_answer_starts_nothing(kit, hub, clock, cs, name):
    hub.cs_next_script = [NON_GO[name]]
    kit.runner.set_sequence(5)
    kit.step()
    clock.advance(1)
    kit.step()
    assert len(hub.cs_next_calls) >= 1
    assert kit.runs.in_flight() is None and cs.executed == []


def test_a_go_records_the_run_and_asking_stops(kit, hub, clock, cs):
    cs.force = ("NOTREADY", 0)                       # hold the go: the oven is cooling
    hub.cs_next_script = [(200, go())]
    kit.runner.set_sequence(5)
    kit.step()
    r = kit.runs.in_flight()
    assert (r["run_id"], r["phase"], r["data_file"], r["offline"]) == \
        (417, "go", "GC2_R000417", False)
    assert kit.runner.busy() and kit.runner.holds_go() and not kit.runner.owns_run()
    assert kit.runner.run_block() == {"id": 417, "state": "starting"}
    for _ in range(5):
        clock.advance(5)
        kit.step()
    assert len(hub.cs_next_calls) == 1


def test_a_reused_data_file_starts_nothing(kit, hub):
    kit.runs.begin(go()["run"], seq_id=5)
    kit.runs.set_phase("GC2_R000417", "ended")
    hub.cs_next_script = [(200, go())]
    kit.runner.set_sequence(5)
    kit.step()
    assert kit.runs.in_flight() is None and kit.runner.backoff == 5


def test_stuck_minutes_from_the_hub_are_bounded(kit):
    r = kit.runner
    for value, want in ((15, 15), (1, 10), (121, 10), (True, 10), ("12", 10), (None, 10),
                        (2, 2), (120, 120)):
        r.set_stuck_minutes(value)
        assert r.stuck_minutes == want


# ── review fix 3: no new starts while the agent checks for an update ──────
def test_no_new_starts_while_held(kit, hub, cs):
    kit.runner.set_sequence(5)
    kit.runner.starts_held = True
    hub.cs_next_script = [(200, go())]
    kit.step(3, dt=5)
    assert hub.cs_next_calls == [] and kit.runs.in_flight() is None
    kit.runner.starts_held = False
    kit.step()
    assert len(hub.cs_next_calls) == 1 and kit.runs.in_flight() is not None


def test_a_go_arriving_while_starts_are_held_is_not_started_and_asked_again(kit, hub, clock, cs):
    kit.runner.set_sequence(5)
    real = kit.client.cs_next

    def cs_next(seq, body, timeout=None):
        resp = real(seq, body, timeout=timeout)
        kit.runner.hold_starts(True)          # the update check begins while /next is in flight
        return resp

    kit.client.cs_next = cs_next
    hub.cs_next_script = [(200, go()), (200, go())]
    kit.step()
    assert kit.runs.in_flight() is None and cs.executed_commands() == []
    kit.client.cs_next = real
    kit.runner.hold_starts(False)
    kit.step(3, dt=5)
    assert len(hub.cs_next_calls) == 2
    assert kit.runs.in_flight()["run_id"] == 417


# ── review fix 12: only a 200 go starts a vial (a 201/202 go does not) ────
@pytest.mark.parametrize("status", [201, 202])
def test_a_go_with_a_2xx_other_than_200_starts_nothing(kit, hub, cs, status):
    kit.runner.set_sequence(5)
    hub.cs_next_script = [(status, go())]
    kit.step()
    assert kit.runner.last_answer == ("bad", "HTTP %d" % status)
    kit.step(3, dt=5)
    assert kit.runs.in_flight() is None and cs.executed == []
