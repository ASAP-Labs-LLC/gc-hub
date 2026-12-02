"""Spec D17 / §10 "The lease": a go carries the runs after it up to and
including the next QC, each with its data file already assigned (kept while it
stays leased and unstarted), and lease_expires_at (12 h); any other answer
voids it; lease_view names it while the agent is silent."""
from __future__ import annotations

from datetime import timedelta

from lane_h_helpers import cshub, make_sequence, utcnow  # noqa: F401

import cs_store
import sequences
import store

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "26-1183", "kind": "sample", "vial": 3},
        {"name": "26-1184", "kind": "sample", "vial": 4}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1185", "kind": "sample", "vial": 5}]


def _ask(cshub, seq_id, now):
    return sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db,
                                    now=now)[1]


def _silence(cshub, minutes=10):
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
                     (store._ts(utcnow() - timedelta(minutes=minutes)),))


def test_a_go_carries_the_lease_up_to_the_qc(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc, s3) = make_sequence(cshub.db, ROWS)
    now = utcnow()
    body = _ask(cshub, seq_id, now)
    assert body["run"]["id"] == blank
    assert [r["id"] for r in body["lease"]] == [s1, s2, qc]
    assert [r["data_file"] for r in body["lease"]] == [f"GC2_R{i:06d}" for i in (s1, s2, qc)]
    assert body["lease"][2]["kind"] == "qc" and body["lease"][0]["instrument_name"] == "GC-2"
    assert body["lease_expires_at"] == store._ts(now + timedelta(hours=12))
    for rid in (s1, s2, qc):
        r = cs_store.runs.get(rid, db=cshub.db)
        assert r["state"] == "waiting" and r["attempt"] == 1 and r["leased_at"]
    assert cs_store.runs.get(s3, db=cshub.db)["leased_at"] is None
    assert cs_store.sequences.get(seq_id, db=cshub.db)["lease_expires_at"] == body["lease_expires_at"]


def test_a_run_kept_in_the_next_lease_keeps_its_name(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc, _s3) = make_sequence(cshub.db, ROWS)
    first = _ask(cshub, seq_id, utcnow())
    cs_store.runs.update(blank, state="ended", ended_at=store.now_iso(), db=cshub.db)
    second = _ask(cshub, seq_id, utcnow())
    assert second["run"]["id"] == s1 and second["run"]["data_file"] == first["lease"][0]["data_file"]
    assert cs_store.runs.get(s1, db=cshub.db)["attempt"] == 1
    assert [r["data_file"] for r in second["lease"]] == [r["data_file"] for r in first["lease"][1:]]


def test_a_go_for_a_qc_has_no_lease(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                         {"name": "26-1183", "kind": "sample", "vial": 3}])
    body = _ask(cshub, seq_id, utcnow())
    assert body["decision"] == "go" and body["lease"] == [] and body["lease_expires_at"] is None


def test_any_other_answer_voids_the_lease(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc, _s3) = make_sequence(cshub.db, ROWS)
    _ask(cshub, seq_id, utcnow())
    held = _ask(cshub, seq_id, utcnow())                       # run-in-progress
    assert held["decision"] == "hold" and held["lease"] == []
    assert all(cs_store.runs.get(i, db=cshub.db)["leased_at"] is None for i in (s1, s2, qc))
    assert cs_store.sequences.get(seq_id, db=cshub.db)["lease_expires_at"] is None


def test_lease_view_while_the_agent_is_silent(cshub):
    cshub.ready()
    seq_id, (blank, s1, s2, qc, _s3) = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id, utcnow())
    assert sequences.view(seq_id, db=cshub.db)["lease"] is None          # the agent is live
    _silence(cshub)
    v = sequences.view(seq_id, db=cshub.db)
    assert v["agent_live"] is False
    assert v["lease"] == {"through_run_id": qc, "through_vial": 2, "run_ids": [s1, s2, qc],
                          "expires_at": body["lease_expires_at"]}
    later = utcnow() + timedelta(hours=13)
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    rows = cs_store.runs.list_for(seq_id, db=cshub.db)
    assert sequences.lease_view(seq, rows, agent_live=False, now=later) is None


def test_qc_only_stops_the_lease_before_a_sample(cshub):
    cshub.ready()
    cs_store.cs_instrument.start_qc_only("gc2", by="t", reason="test", at=store.now_iso(), db=cshub.db)
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1},
                                         {"name": "26-1183", "kind": "sample", "vial": 3}])
    body = _ask(cshub, seq_id, utcnow())
    assert body["decision"] == "go" and body["lease"] == []
