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
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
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
    code, body = _report(cshub, blank, "failed", df)
    assert code == 409 and body["run_state"] == "ended"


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
    assert offline[0][2] == f"offline-runs:{seq_id}:{body['lease_expires_at']}"
    _go(cshub, seq_id)
    assert len([a for a in alerts_seen if a[0] == "offline-runs"]) == 1


def test_a_waiting_run_that_is_not_leased_is_stale(cshub):
    cshub.ready()
    seq_id, (blank, s1, qc) = make_sequence(cshub.db, ROWS)
    _go(cshub, seq_id)
    _go(cshub, seq_id)                                     # a hold: the lease is void
    data_file = cs_store.runs.get(s1, db=cshub.db)["data_file"]
    assert _report(cshub, s1, "started", data_file, offline=True) == (409, {"error": "stale attempt"})
