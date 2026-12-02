"""Contract §5 run reports: states map onto the run, repeats are idempotent, a
stale attempt is 409, a problem pauses and alerts, the last run ending
finishes; a leased waiting run's offline reports are accepted (offline = 1)
and the next /next sends one offline-runs alert."""
from __future__ import annotations

from datetime import datetime

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "26-1183", "kind": "sample", "vial": 3},
        {"name": "AF26", "kind": "qc", "vial": 2}]


@pytest.fixture()
def alerts_seen(monkeypatch):
    """Records each alert and still queues it (the outbox's dedupe and the
    offline-runs anchor are real)."""
    import alerts
    seen = []
    real = cs_status.alert
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)

    def record(iid, event, facts, **k):
        seen.append((event, facts, k.get("dedupe_key")))
        return real(iid, event, facts, **k)
    monkeypatch.setattr(cs_status, "alert", record)
    return seen


def _go(cshub, seq_id):
    return sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)[1]


def _report(cshub, run_id, state, data_file, **extra):
    body = dict({"state": state, "at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                 "data_file": data_file, "error": None, "status_after": None}, **extra)
    return sequences.report_run("gc2", run_id, body, db=cshub.db)


def test_the_states_and_repeats(cshub):
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    assert _report(cshub, blank, "started", df) == (200, {"ok": True, "run_state": "starting"})
    assert _report(cshub, blank, "running", df) == (200, {"ok": True, "run_state": "running"})
    assert _report(cshub, blank, "ended", df, status_after=OK_BLOCK, at="2026-12-01T10:00:00") == \
        (200, {"ok": True, "run_state": "ended"})
    assert _report(cshub, blank, "ended", df) == (200, {"ok": True, "run_state": "ended"})
    assert _report(cshub, blank, "running", df) == (200, {"ok": True, "run_state": "ended"})
    run = cs_store.runs.get(blank, db=cshub.db)
    assert run["state"] == "ended" and run["ended_at"] == cs_status.iso(
        cs_status.agent_local_to_utc("2026-12-01T10:00:00"))
    # lane H review: a late problem report for a run that already ended is
    # answered 200 with the run's state (a 409 would be retried for ever)
    for late in ("failed", "unknown", "refused"):
        assert _report(cshub, blank, late, df) == (200, {"ok": True, "run_state": "ended"})
    assert cs_store.runs.get(blank, db=cshub.db)["state"] == "ended"
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running"


def test_a_stale_attempt_is_409(cshub):
    cshub.ready()
    seq_id, (blank, s1, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    assert _report(cshub, blank, "started", df + "_2")[0] == 409
    assert _report(cshub, s1, "started", "GC2_R999999") == (409, {"error": "stale attempt"})


@pytest.mark.parametrize("body", [{"state": "exploded", "data_file": "GC2_R000001"},
                                  {"state": "ended", "data_file": "../x"}, {"state": "ended"}, "x"])
def test_bad_reports_are_400(cshub, body):
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    assert sequences.report_run("gc2", blank, body, db=cshub.db)[0] == 400


def test_unknown_or_foreign_run_is_404(cshub):
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    assert sequences.report_run("gc1", blank, {"state": "started", "data_file": df},
                                db=cshub.db)[0] == 404
    assert sequences.report_run("gc2", 999999, {"state": "started", "data_file": df},
                                db=cshub.db)[0] == 404


@pytest.mark.parametrize("state", ["failed", "refused", "unknown"])
def test_a_problem_pauses_and_alerts(cshub, alerts_seen, state):
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    assert _report(cshub, blank, state, df, error="did not start")[1]["run_state"] == state
    run = cs_store.runs.get(blank, db=cshub.db)
    assert run["state_detail"] == "did not start"
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == state
    assert alerts_seen[-1][0] == "sequence-paused" and alerts_seen[-1][1]["reason_code"] == state


def test_the_last_run_ending_finishes(cshub, alerts_seen):
    cshub.ready()
    seq_id, (blank,) = make_sequence(cshub.db, ROWS[:1])
    df = _go(cshub, seq_id)["run"]["data_file"]
    _report(cshub, blank, "ended", df)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "finished"
    assert alerts_seen[-1][0] == "sequence-finished"


def test_offline_reports_for_leased_runs(cshub, alerts_seen):
    cshub.ready()
    seq_id, (blank, s1, qc) = make_sequence(cshub.db, ROWS)
    body = _go(cshub, seq_id)
    lease = {r["id"]: r["data_file"] for r in body["lease"]}
    assert set(lease) == {s1, qc}
    _report(cshub, blank, "ended", body["run"]["data_file"], offline=True)
    for rid in (s1, qc):
        for state in ("started", "running", "ended"):
            assert _report(cshub, rid, state, lease[rid], offline=True)[0] == 200
    assert {cs_store.runs.get(i, db=cshub.db)["offline"] for i in (s1, qc)} == {1}
    nxt = _go(cshub, seq_id)
    assert (nxt["decision"], nxt["reason"]) == ("hold", "waiting-qc")
    offline = [a for a in alerts_seen if a[0] == "offline-runs"]
    assert len(offline) == 1 and offline[0][1]["runs"] == 3
    assert offline[0][2] == f"offline-runs:{seq_id}:{blank}"     # the period's first run
    _go(cshub, seq_id)
    assert len([a for a in alerts_seen if a[0] == "offline-runs"]) == 1


def test_a_report_after_the_hub_voided_the_lease_is_kept_and_pauses(cshub, alerts_seen):
    """Lane H review: the hub voided the lease (a hold) but the agent never got
    that answer and ran the run from its lease: the report for the run's
    current data file is kept (never a 409 the agent would retry for ever),
    the sequence pauses for a person, and the run counts as run offline."""
    cshub.ready()
    seq_id, (blank, s1, qc) = make_sequence(cshub.db, ROWS)
    body = _go(cshub, seq_id)
    lease = {r["id"]: r["data_file"] for r in body["lease"]}
    _report(cshub, blank, "ended", body["run"]["data_file"])
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    held = _go(cshub, seq_id)                              # the hold voids the lease (lost on the wire)
    assert held["reason"] == "control-off" and cs_store.runs.get(s1, db=cshub.db)["leased_at"] is None
    assert _report(cshub, s1, "started", lease[s1], offline=True) == \
        (200, {"ok": True, "run_state": "starting"})
    run = cs_store.runs.get(s1, db=cshub.db)
    assert run["offline"] == 1 and run["state_detail"] == "ran while the hub had held it"
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "ran-while-held"
    assert [a[0] for a in alerts_seen].count("sequence-paused") == 1
    assert _report(cshub, s1, "ended", lease[s1], offline=True)[0] == 200
    cs_store.cs_instrument.set_control("gc2", True, db=cshub.db)
    _go(cshub, seq_id)
    offline = [a for a in alerts_seen if a[0] == "offline-runs"]
    assert len(offline) == 1 and offline[0][1]["runs"] == 1


def test_a_stale_attempt_of_a_waiting_run_is_still_409(cshub):
    cshub.ready()
    seq_id, (blank, s1, qc) = make_sequence(cshub.db, ROWS)
    _go(cshub, seq_id)
    _go(cshub, seq_id)                                     # a hold: the lease is void
    data_file = cs_store.runs.get(s1, db=cshub.db)["data_file"]
    assert _report(cshub, s1, "started", data_file + "_2", offline=True) == \
        (409, {"error": "stale attempt"})
    assert _report(cshub, qc, "started", "GC2_R999999", offline=True) == \
        (409, {"error": "stale attempt"})


def test_offline_runs_that_finish_the_sequence_still_alert(cshub, alerts_seen):
    """Lane H review: the offline runs ended the sequence, so the agent may
    never ask /next again: the report that finishes it sends offline-runs."""
    cshub.ready()
    seq_id, (blank, t1, t2) = make_sequence(cshub.db, [
        {"name": "Blank", "kind": "blank", "vial": 1}, {"name": "T1", "kind": "test", "vial": 5},
        {"name": "T2", "kind": "test", "vial": 6}])
    body = _go(cshub, seq_id)
    lease = {r["id"]: r["data_file"] for r in body["lease"]}
    assert set(lease) == {t1, t2}
    _report(cshub, blank, "ended", body["run"]["data_file"], offline=True)
    for rid in (t1, t2):
        for state in ("started", "ended"):
            assert _report(cshub, rid, state, lease[rid], offline=True)[0] == 200
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "finished"
    offline = [a for a in alerts_seen if a[0] == "offline-runs"]
    assert len(offline) == 1 and offline[0][1]["runs"] == 3
    assert _go(cshub, seq_id)["decision"] == "stop"
    assert len([a for a in alerts_seen if a[0] == "offline-runs"]) == 1


def test_one_problem_one_alert(cshub, alerts_seen):
    """Integration review: the agent's no-injection event pauses the sequence
    and alerts; the failed run report that follows (outbox order) adds no
    second alert for the same problem."""
    cshub.ready()
    seq_id, (blank, _s, _qc) = make_sequence(cshub.db, ROWS)
    df = _go(cshub, seq_id)["run"]["data_file"]
    cs_status.add_events("gc2", [{"seq": 10, "at": "2026-12-01T10:00:00", "kind": "no-injection",
                                  "from": None, "to": "STANDBY", "method": "SIMDISTB.M",
                                  "data_file": df, "detail": "vial 1"}], db=cshub.db)
    assert _report(cshub, blank, "failed", df, error="no injection")[0] == 200
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    assert [a[0] for a in alerts_seen].count("sequence-paused") == 1
