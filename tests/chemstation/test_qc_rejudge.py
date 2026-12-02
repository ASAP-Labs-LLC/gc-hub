"""Spec §9 no verdict: re-judged in place when fresh limits return (only for
runs of an active sequence); a re-judged fail starts QC only like any fail."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import cshub, lem_payload, make_sequence, qc_row, utcnow  # noqa: F401

import cs_status
import cs_store
import qc_check
import sequences
import store


@pytest.fixture()
def no_lem(monkeypatch):
    def down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", down)


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert", lambda iid, event, facts, **k: seen.append(event))
    return seen


def _no_verdict(cshub, **row):
    cshub.ready()
    cshub.seed_limits(at=utcnow() - timedelta(hours=30))           # too old to judge
    seq_id, (qc, _s) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1185", "kind": "sample", "vial": 13}])
    sid = cshub.final_sample("gc2", "AF26", "2026-12-01 10:00:00", qc_row(**row))
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000555", sample_id=sid,
                         ended_at=store.now_iso(), db=cshub.db)
    assert qc_check.on_final(sid, db=cshub.db)["outcome"] == "no-verdict"
    return seq_id, sid


def test_rejudged_when_limits_return(cshub, no_lem, alerts_seen):
    seq_id, sid = _no_verdict(cshub)
    first = cs_store.verdicts.first_for_sample(sid, db=cshub.db)
    assert qc_check.rejudge_pending(db=cshub.db) == 0                # still too old
    cshub.seed_limits()
    qc_check.reset_cache()
    assert qc_check.rejudge_pending(db=cshub.db) == 1
    again = cs_store.verdicts.first_for_sample(sid, db=cshub.db)
    assert again["id"] == first["id"] and again["outcome"] == "pass" and again["updated_at"]
    assert sequences.view(seq_id, db=cshub.db)["gate"]["reason"] == "go"
    assert qc_check.rejudge_pending(db=cshub.db) == 0


def test_a_rejudged_fail_is_a_fail(cshub, no_lem, alerts_seen):
    seq_id, sid = _no_verdict(cshub, fail="IBP")
    cshub.seed_limits()
    qc_check.reset_cache()
    assert qc_check.rejudge_pending(db=cshub.db) == 1
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"] is not None
    assert cs_store.sequences.get(seq_id, db=cshub.db)["pause_reason"] == "qc-failed"
    assert "qc-failed" in alerts_seen


def test_only_active_sequences(cshub, no_lem):
    seq_id, sid = _no_verdict(cshub)
    cs_store.sequences.update(seq_id, state="cancelled", db=cshub.db)
    cshub.seed_limits()
    qc_check.reset_cache()
    assert qc_check.rejudge_pending(db=cshub.db) == 0


def test_a_judgement_that_failed_midway_is_retried(cshub, no_lem, monkeypatch):
    """Lane H review: on_final failed inside its transaction (rolled back,
    nothing recorded); the ticker's re-judge pass judges the linked QC again."""
    cshub.ready()
    seq_id, (qc, _s) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1185", "kind": "sample", "vial": 13}])
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000777",
                         ended_at=store.now_iso(), db=cshub.db)
    seen = []
    monkeypatch.setattr(cs_status, "alert", lambda iid, event, facts, **k: seen.append(event))

    def boom(*a, **k):
        raise RuntimeError("mid-way")
    real = qc_check.samples_before_fail
    monkeypatch.setattr(qc_check, "samples_before_fail", boom)
    sid = cshub.final_sample("gc2", "AF26", "2026-12-01 10:00:00", qc_row(fail="90% Recovery"))
    cs_store.runs.update(qc, sample_id=sid, db=cshub.db)
    with pytest.raises(RuntimeError):
        qc_check.on_final(sid, db=cshub.db)
    assert cs_store.verdicts.first_for_sample(sid, db=cshub.db) is None and seen == []
    monkeypatch.setattr(qc_check, "samples_before_fail", real)
    assert qc_check.rejudge_pending(db=cshub.db) == 1
    assert cs_store.verdicts.first_for_sample(sid, db=cshub.db)["outcome"] == "fail"
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"] is not None
    assert cs_store.sequences.get(seq_id, db=cshub.db)["pause_reason"] == "qc-failed"
    assert "qc-failed" in seen
    assert qc_check.rejudge_pending(db=cshub.db) == 0                 # judged once


def test_the_worker_never_fetches_lem(cshub, monkeypatch):
    """Lane H review: the Worker's QC hook judges with the stored limits only
    (never a LEM fetch on the Worker); the ticker's pass refreshes LEM's
    limits and re-judges what the Worker could not."""
    import hub
    calls = []

    def fetch(url):
        calls.append(url)
        return lem_payload()
    monkeypatch.setattr(qc_check, "_default_fetch", fetch)
    cshub.ready()                                      # stored limits, fresh
    qc_check.reset_cache()
    sid = cshub.final_sample("gc2", "AF26", "2026-12-01 10:00:00", qc_row())
    hub.judge_qc(sid, cshub.db)
    assert calls == [] and cs_store.verdicts.first_for_sample(sid, db=cshub.db)["outcome"] == "pass"
    seq_id, (qc, _s) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1185", "kind": "sample", "vial": 13}])
    cshub.seed_limits(at=utcnow() - timedelta(hours=30))          # too old to judge
    qc_check.reset_cache()
    late = cshub.final_sample("gc2", "AF26", "2026-12-01 11:00:00", qc_row())
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000556", sample_id=late,
                         ended_at=store.now_iso(), db=cshub.db)
    hub.judge_qc(late, cshub.db)
    assert calls == [] and cs_store.verdicts.first_for_sample(late, db=cshub.db)["outcome"] == "no-verdict"
    assert qc_check.rejudge_pending(db=cshub.db) == 1               # the ticker fetches
    assert calls and cs_store.verdicts.first_for_sample(late, db=cshub.db)["outcome"] == "pass"
