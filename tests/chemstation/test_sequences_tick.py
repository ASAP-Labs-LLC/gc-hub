"""Contract §6 tick: requests expire; starting > 2 min without a first ask goes
back to the draft (or is cancelled); QC result late and agent offline alert
once (the offline alert names the lease); ChemStation down alerts; the trial
ends by itself; a settled sequence finishes."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import METHOD, OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

import alerts
import cs_control
import cs_status
import cs_store
import sequences
import store


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)
    monkeypatch.setattr(sequences, "_notify", lambda level, msg: None)


def _outbox(db, event):
    with store.connection(db) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alert_outbox WHERE event=?", (event,))]


def _silence(cshub, minutes=10):
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
                     (store._ts(utcnow() - timedelta(minutes=minutes)),))


def test_requests_expire(cshub):
    cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db, now=utcnow() - timedelta(minutes=5))
    assert sequences.tick(db=cshub.db)["expired"] == 1


def test_a_start_with_no_answer_goes_back_to_the_draft(cshub):
    cshub.ready()
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank"}], method=METHOD,
                         by="Ryan", db=cshub.db)
    v = sequences.start("gc2", by="Ryan", db=cshub.db)
    out = sequences.tick(db=cshub.db, now=utcnow() + timedelta(minutes=3))
    assert out["reverted"] == 1
    seq = cs_store.sequences.get(v["sequence"]["id"], db=cshub.db)
    assert seq["state"] == "draft" and seq["pause_reason"] == "no-answer"


def test_with_a_draft_already_there_it_is_cancelled(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}],
                              state="starting", first_ask=False)
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank"}], method=METHOD,
                         by="Ryan", db=cshub.db)
    sequences.tick(db=cshub.db, now=utcnow() + timedelta(minutes=3))
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "cancelled"


def test_qc_late_alerts_once(cshub):
    cshub.ready()
    seq_id, (qc, _s) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1183", "kind": "sample", "vial": 3}])
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000888",
                         ended_at=store._ts(utcnow() - timedelta(minutes=25)), db=cshub.db)
    sequences.tick(db=cshub.db)
    sequences.tick(db=cshub.db)
    rows = _outbox(cshub.db, "qc-late")
    assert len(rows) == 1 and rows[0]["dedupe_key"] == f"qc-late:{qc}"


def test_agent_offline_alerts_once_and_names_the_lease(cshub, monkeypatch):
    cshub.ready()
    seq_id, (blank, s1, qc) = make_sequence(cshub.db, [
        {"name": "Blank", "kind": "blank", "vial": 1}, {"name": "26-1183", "kind": "sample", "vial": 3},
        {"name": "AF26", "kind": "qc", "vial": 2}])
    sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)
    _silence(cshub)
    seen = []
    real = cs_status.alert
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts)) or real(iid, event, facts, **k))
    sequences.tick(db=cshub.db)
    sequences.tick(db=cshub.db)
    assert len(_outbox(cshub.db, "agent-offline")) == 1
    facts = next(f for e, f in seen if e == "agent-offline")
    assert facts["vial"] == 2 and facts["runs"] == 2 and facts["reason_code"] == "agent-offline"


def test_chemstation_down_alerts(cshub):
    cshub.ready()
    make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    cshub.heartbeat(block=dict(OK_BLOCK, bridge="no-chemstation"))
    sequences.tick(db=cshub.db)
    assert len(_outbox(cshub.db, "agent-offline")) == 1


def test_the_trial_ends_by_itself(cshub):
    cs_store.cs_instrument.set_trial("gc2", store._ts(utcnow() - timedelta(minutes=1)), "Ryan",
                                     db=cshub.db)
    assert sequences.tick(db=cshub.db)["trials_ended"] == 1
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["trial_until"] is None


def test_a_settled_sequence_finishes(cshub):
    cshub.ready()
    seq_id, (blank,) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    cs_store.runs.update(blank, state="ended", db=cshub.db)
    assert sequences.tick(db=cshub.db)["finished"] == 1
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "finished"
    assert len(_outbox(cshub.db, "sequence-finished")) == 1
