"""Spec D17: while the hub is unreachable the GC runs its lease up to and
including the next QC, then waits; any hub answer ends the lease."""
import json
import time

import pytest

from cs_kit import HOLD, Kit, go, run
from fakehub import FakeHub
from fakes.fake_chemstation import Timing

# v9.0.1: these run the bridge, so the lock is lifted (conftest bridge_unlocked)
pytestmark = pytest.mark.usefixtures("bridge_unlocked")

L1 = run(418, vial=14, name="S1")
L2 = run(419, vial=15, name="S2")
QC = run(420, vial=2, name="AF26", kind="qc")
AFTER = run(421, vial=16, name="S4")


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def started(cs):
    return [c.split('"')[1] for c in cs.executed_commands() if c.startswith("RunMethod")]


@pytest.fixture
def kit(tmp_path, hub, clock, cs, phase0_done):
    cs.timing = Timing(prerun=5.0, injecting=5.0, run=30.0, postrun=5.0, cooldown=20.0)
    k = Kit(tmp_path, hub, clock, cs)
    k.runner.set_sequence(5)
    return k


def _go_with_lease(kit, lease, expires_in=3600):
    kit.hub.cs_next_script = [(200, go(lease=lease, expires=iso(kit.clock() + expires_in)))]
    kit.step()
    assert started(kit.cs) == ["GC2_R000417"]


def test_the_lease_runs_through_its_qc_then_stops(kit, hub, clock, cs):
    _go_with_lease(kit, [L1, L2, QC, AFTER])
    stored = json.loads(kit.ledger.get_kv("cs_lease"))
    assert [r["id"] for r in stored["runs"]] == [418, 419, 420]
    hub.go_down("refused")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    t_end = clock()
    assert kit.run_until(lambda: len(started(cs)) == 2, limit=60)
    assert clock() - t_end >= 120
    assert kit.run_until(lambda: len(started(cs)) == 4, limit=400)
    kit.step(720, dt=5)                                   # an hour more: nothing after the QC
    assert started(cs) == ["GC2_R000417", "GC2_R000418", "GC2_R000419", "GC2_R000420"]
    assert kit.runs.in_flight() is None and kit.runner.lease == []
    n_next = len(hub.cs_next_calls)
    hub.come_back()
    assert kit.run_until(lambda: len(hub.cs_next_calls) > n_next, limit=200)
    got = [(rid, b["state"], b["offline"]) for rid, b in hub.cs_run_reports]
    want = [(417, s, False) for s in ("started", "running", "ended")]
    for rid in (418, 419, 420):
        want += [(rid, s, True) for s in ("started", "running", "ended")]
    assert got == want
    paths = [r.path for r in hub.requests]
    assert max(i for i, p in enumerate(paths) if "/runs/" in p) < \
        max(i for i, p in enumerate(paths) if p.endswith("/next"))


def test_a_502_from_cloudflare_counts_as_unreachable(kit, hub, cs):
    _go_with_lease(kit, [L1, QC])
    hub.go_down("502")
    assert kit.run_until(lambda: len(started(cs)) == 2, limit=200)


@pytest.mark.parametrize("answer", [
    (200, HOLD), (200, {"decision": "stop", "reason": "stopped", "run": None}),
    (401, {"error": "sign in"}), (404, {"error": "no such sequence"}),
    (200, b"<html>not json</html>")])
def test_any_hub_answer_voids_the_lease(kit, hub, cs, answer):
    _go_with_lease(kit, [L1, QC])
    hub.cs_next_script = [answer]
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()                                           # deliver, ask: the answer
    assert kit.runner.lease == [] and kit.ledger.get_kv("cs_lease") == ""
    hub.go_down("refused")
    kit.step(120, dt=5)
    assert started(cs) == ["GC2_R000417"]


def test_a_4xx_on_a_report_voids_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, QC])
    hub.cs_run_script = [(401, {"error": "sign in"})]
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()
    assert kit.runner.lease == []


def test_an_answer_on_the_lan_address_voids_the_lease(tmp_path, hub, clock, cs, phase0_done):
    lan = FakeHub().start()
    try:
        k = Kit(tmp_path, hub, clock, cs, lan_url=lan.url)
        k.runner.set_sequence(5)
        _go_with_lease(k, [L1, QC])
        hub.go_down("502")
        assert k.run_until(lambda: k.runs.in_flight() is None)
        k.step(60, dt=5)
        assert k.runner.lease == [] and started(cs) == ["GC2_R000417"]
        assert lan.cs_next_calls
    finally:
        lan.stop()


def test_a_restart_ends_the_lease(kit, tmp_path, hub, clock, cs):
    _go_with_lease(kit, [L1, QC])
    hub.go_down("refused")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    again = Kit(tmp_path, hub, clock, cs)
    again.runner.set_sequence(5)
    assert again.ledger.get_kv("cs_lease") == ""
    again.step(120, dt=5)
    assert started(cs) == ["GC2_R000417"]


def test_consent_off_ends_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, QC])
    hub.go_down("refused")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.consent = False
    kit.step()
    kit.consent = True
    kit.step(120, dt=5)
    assert kit.runner.lease == [] and started(cs) == ["GC2_R000417"]


def test_a_run_problem_ends_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, L2, QC])
    hub.go_down("refused")
    cs.fault = "no-injection"                            # L1 will not inject
    assert kit.run_until(lambda: len(started(cs)) == 2, limit=200)
    kit.step(200, dt=5)
    assert started(cs) == ["GC2_R000417", "GC2_R000418"]
    assert kit.runner.lease == []


def test_a_refused_start_ends_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, L2, QC])
    hub.go_down("refused")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    cs.inst_name = "GC1"
    kit.step(200, dt=5)
    assert started(cs) == ["GC2_R000417"] and kit.runner.lease == []


def test_the_lease_expires(kit, hub, cs):
    _go_with_lease(kit, [L1, QC], expires_in=60)
    hub.go_down("refused")
    kit.step(120, dt=5)
    assert started(cs) == ["GC2_R000417"] and kit.runner.lease == []


def test_another_or_no_sequence_ends_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, QC])
    kit.runner.set_sequence(None)
    assert kit.runner.lease == []


def test_a_qc_go_carries_no_lease(kit, hub):
    hub.cs_next_script = [(200, go(kind="qc", lease=[L1],
                                   expires=iso(kit.clock() + 3600)))]
    kit.step()
    assert kit.runner.lease == []


def test_a_go_replaces_the_lease(kit, hub, cs):
    _go_with_lease(kit, [L1, L2, QC])
    hub.cs_next_script = [(200, go(run_id=430, lease=[run(431, vial=20, kind="qc")],
                                   expires=iso(kit.clock() + 3600)))]
    assert kit.run_until(lambda: len(started(cs)) == 2)
    assert [r["id"] for r in kit.runner.lease] == [431]


# ── review fix 2: a lease run starts only after fresh unreachable /next tries ─
NEXT_PATH = "/api/agent/chemstation/sequences/5/next"
ON = {"enabled": True, "dde_service": "HPCORE", "control_enabled": True}


def test_the_hub_back_while_the_outbox_waits_voids_the_lease_at_the_kit(kit, hub, clock, cs):
    _go_with_lease(kit, [L1, QC])
    hub.go_down("502")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    kit.step()                                   # the reports fail: the latest try was unreachable
    assert kit.runner.hub_unreachable and kit.outbox.pending()
    kit.outbox.backoff = 300                     # as after many failed tries during a long run
    kit.outbox.backoff_until = clock() + 300
    hub.come_back()
    hub.cs_next_default = (200, dict(HOLD, reason="paused"))
    kit.step(60, dt=5)
    assert started(cs) == ["GC2_R000417"] and kit.runner.lease == []


def _agent_with_lease(tmp_path, hub, clock, cs):
    from cs_kit import agent_root, cycle, make_agent
    hub.cs_sequence = {"id": 5}
    hub.cs_next_script = [(200, go(lease=[L1, QC], expires=iso(clock() + 3600)))]
    a = make_agent(agent_root(tmp_path, hub, ON), clock, cs)
    cycle(a, clock, 2)
    assert a.bridge.runner.busy() and a.bridge.runner.lease
    return a, cycle


def test_the_hub_back_when_the_run_ends_starts_no_lease_run(tmp_path, hub, clock, cs,
                                                            phase0_done):
    """The reviewer's S2b: the hub answers 502 during run 417, so the outbox's
    retry wait grows to 300 s; the hub is back (answering hold) when 417 ends."""
    a, cycle = _agent_with_lease(tmp_path, hub, clock, cs)
    hub.go_down("502")
    n = 0
    while a.bridge.runner.busy() and n < 400:
        cycle(a, clock, 1)
        n += 1
    assert not a.bridge.runner.busy()
    assert a.bridge.outbox.backoff_until - clock() > 120   # its next retry is past end + 120 s
    hub.come_back()
    hub.cs_next_default = (200, dict(HOLD, reason="paused"))
    cycle(a, clock, 60)
    assert started(cs) == ["GC2_R000417"]
    assert a.bridge.runner.lease == []


def test_the_lease_runs_through_the_agent_while_the_outbox_waits(tmp_path, hub, clock, cs,
                                                                 phase0_done):
    """The real path (agent, bridge, outbox with its retry wait): with the hub
    down the lease run starts only after two unreachable tries made at least
    120 s after the previous run ended; while reports are queued those tries
    are the reports themselves and /next is not asked."""
    a, cycle = _agent_with_lease(tmp_path, hub, clock, cs)
    hub.go_down("502")
    n = 0
    while a.bridge.runner.busy() and n < 400:
        cycle(a, clock, 1)
        n += 1
    t_end = clock()
    mark = len(hub.requests)
    for _ in range(100):
        cycle(a, clock, 1)
        if "GC2_R000418" in started(cs):
            break
    assert started(cs) == ["GC2_R000417", "GC2_R000418"]
    assert clock() - t_end >= 120
    paths = [r.path for r in hub.requests[mark:]]
    assert not [p for p in paths if p.endswith("/next")]        # reports were still queued
    assert len([p for p in paths if "/runs/" in p or p.endswith("/events")]) >= 2


def test_the_lease_path_sends_queued_reports_before_asking_next(kit, hub, clock, cs):
    """At LEASE_WAIT_S after the run ended the queued reports go at once (the
    outbox's long retry wait is skipped) and /next is asked only after them."""
    _go_with_lease(kit, [L1, QC])
    hub.go_down("502")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    t_end = clock()
    kit.step()                                   # the reports fail: unreachable
    kit.outbox.backoff = 300                     # as after many failed tries during a long run
    kit.outbox.backoff_until = clock() + 300
    hub.come_back()
    mark = len(hub.requests)
    while clock() - t_end < 130:
        kit.step(dt=5)
    paths = [r.path for r in hub.requests[mark:]]
    reports = [i for i, p in enumerate(paths) if "/runs/" in p or p.endswith("/events")]
    nexts = [i for i, p in enumerate(paths) if p.endswith("/next")]
    assert reports and nexts and max(reports) < min(nexts)
    assert kit.outbox.pending() == 0
    assert started(cs) == ["GC2_R000417"] and kit.runner.lease == []


def test_a_report_the_hub_answers_4xx_on_the_lease_path_asks_no_next(kit, hub, clock, cs):
    _go_with_lease(kit, [L1, QC])
    hub.go_down("502")
    assert kit.run_until(lambda: kit.runs.in_flight() is None)
    hub.come_back()
    hub.cs_run_script = [(429, {"error": "slow down"})] * 3
    kit.outbox.backoff = 300
    kit.outbox.backoff_until = clock() + 300
    kit.step(30, dt=5)
    assert kit.runner.lease == [] and started(cs) == ["GC2_R000417"]
