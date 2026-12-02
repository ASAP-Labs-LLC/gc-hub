"""Spec §9: which samples are judged, the verdict recorded (first revision
counts), no-verdict alerts, and a fail committing verdict + QC only + pause +
review notes in ONE transaction, with the alert only after the commit."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import UID2, cshub, make_sequence, qc_row, utcnow  # noqa: F401

import cs_status
import cs_store
import qc_check
import store


@pytest.fixture()
def no_lem(monkeypatch):
    def down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", down)


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
    return seen


def _kinds(db):
    return [e["kind"] for e in store.instrument_events.list("gc2", db=db)]


def _af26(cshub, dt="2026-12-01 10:00:00", **kw):
    return cshub.final_sample("gc2", "AF26", dt, qc_row(**kw))


def _qc_run(cshub, sid=None):
    seq_id, (qc, nxt) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                 {"name": "26-1185", "kind": "sample", "vial": 13}])
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000777",
                         ended_at=store.now_iso(), db=cshub.db)
    if sid is not None:
        cs_store.runs.update(qc, sample_id=sid, db=cshub.db)
    return seq_id, qc, nxt


def test_an_unlinked_af26_is_judged(cshub, no_lem, alerts_seen):
    cshub.seed_limits()
    sid = _af26(cshub)
    out = qc_check.on_final(sid, db=cshub.db)
    assert out["outcome"] == "pass" and out["first"] is True
    v = cs_store.verdicts.first_for_sample(sid, db=cshub.db)
    assert v["qc_name"] == "AF26" and v["run_id"] is None and len(v["cuts"]) == 5
    assert v["limits"]["uid"] == UID2 and v["limits"]["fetched_at"]
    assert "qc_verdict" in _kinds(cshub.db) and alerts_seen == []


def test_a_linked_qc_run_is_judged_with_its_run(cshub, no_lem):
    cshub.seed_limits()
    sid = _af26(cshub)
    _seq, qc, _n = _qc_run(cshub, sid)
    qc_check.on_final(sid, db=cshub.db)
    assert cs_store.verdicts.first_for_run(qc, db=cshub.db)["outcome"] == "pass"


def test_a_sample_run_is_never_judged(cshub, no_lem):
    cshub.seed_limits()
    sid = _af26(cshub)
    _seq, (run,) = make_sequence(cshub.db, [{"name": "AF26", "kind": "sample", "vial": 3}])
    cs_store.runs.update(run, sample_id=sid, db=cshub.db)
    assert qc_check.on_final(sid, db=cshub.db) is None


def test_other_lab_ids_are_not_qcs(cshub, no_lem):
    cshub.seed_limits()
    sid = cshub.final_sample("gc2", "26-1183", "2026-12-01 10:00:00", qc_row())
    assert qc_check.on_final(sid, db=cshub.db) is None
    assert cs_store.verdicts.for_sample(sid, db=cshub.db) == []


def test_each_revision_is_judged_once_and_only_the_first_counts(cshub, no_lem):
    cshub.seed_limits()
    sid = _af26(cshub)
    qc_check.on_final(sid, db=cshub.db)
    assert qc_check.on_final(sid, db=cshub.db) is None
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            store.add_revision(conn, sid, qc_row(fail="FBP"), reason="reprocess")
    out = qc_check.on_final(sid, db=cshub.db)
    assert out["outcome"] == "fail" and out["first"] is False
    assert cs_store.verdicts.first_for_sample(sid, db=cshub.db)["outcome"] == "pass"
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"] is None


@pytest.mark.parametrize("stored_hours_ago", [None, 30])
def test_missing_or_old_limits_are_no_verdict_and_alert(cshub, no_lem, alerts_seen, stored_hours_ago):
    if stored_hours_ago is not None:
        cshub.seed_limits(at=utcnow() - timedelta(hours=stored_hours_ago))
    sid = _af26(cshub)
    _qc_run(cshub, sid)
    assert qc_check.on_final(sid, db=cshub.db)["outcome"] == "no-verdict"
    assert alerts_seen == [("qc-no-limits", {"instrument": "GC-2"}, f"qc-no-limits:{sid}")]


def _fail_setup(cshub):
    cshub.ready()
    before = cshub.final_sample("gc2", "26-1183", "2026-12-01 09:30:00")
    blank = cshub.final_sample("gc2", "Blank", "2026-12-01 09:40:00", is_blank=1)
    cal = cshub.final_sample("gc2", "CAL D2887", "2026-12-01 09:45:00")
    old = cshub.final_sample("gc2", "26-1100", "2026-11-29 09:00:00")
    store.samples.update(before, review_note="late blank (x)", db=cshub.db)
    sid = _af26(cshub, fail="90% Recovery")
    seq_id, qc, nxt = _qc_run(cshub, sid)
    return {"before": before, "blank": blank, "cal": cal, "old": old, "sid": sid, "seq": seq_id}


def test_a_fail_commits_everything_together(cshub, no_lem, alerts_seen):
    s = _fail_setup(cshub)
    out = qc_check.on_final(s["sid"], db=cshub.db)
    assert out["outcome"] == "fail" and out["noted"] == [s["before"]]
    inst = cs_store.cs_instrument.get("gc2", db=cshub.db)
    assert inst["qc_only"]["by"] == "QC check"
    seq = cs_store.sequences.get(s["seq"], db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "qc-failed"
    assert store.samples.get(s["before"], db=cshub.db)["review_note"].startswith(
        "late blank (x); ran before a failed QC (2026-12-01 10:00)")
    for key in ("blank", "cal", "old"):
        assert store.samples.get(s[key], db=cshub.db)["review_note"] is None
    assert {"qc_verdict", "qc_failed", "qc_only_started", "sequence_paused"} <= set(_kinds(cshub.db))
    event, facts, key = alerts_seen[0]
    assert event == "qc-failed" and facts["cut"] == "90%" and facts["vial"] == 13
    assert facts["value"] < facts["low"] and key == f"qc-failed:{s['sid']}"


def test_a_failure_inside_the_fail_transaction_commits_nothing(cshub, no_lem, alerts_seen,
                                                               monkeypatch):
    s = _fail_setup(cshub)

    def boom(*a, **k):
        raise RuntimeError("after the verdict insert")
    monkeypatch.setattr(cs_store.cs_instrument, "start_qc_only", boom)
    with pytest.raises(RuntimeError):
        qc_check.on_final(s["sid"], db=cshub.db)
    assert cs_store.verdicts.for_sample(s["sid"], db=cshub.db) == []
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"] is None
    assert cs_store.sequences.get(s["seq"], db=cshub.db)["state"] == "running"
    assert store.samples.get(s["before"], db=cshub.db)["review_note"] == "late blank (x)"
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0] == 0
    assert alerts_seen == []


def test_the_alert_goes_after_the_commit(cshub, no_lem, monkeypatch):
    s = _fail_setup(cshub)
    seen = []

    def check_committed(iid, event, facts, **k):
        with store.connection(cshub.db) as conn:        # a new connection sees commits only
            seen.append((event,
                         conn.execute("SELECT COUNT(*) FROM qc_verdicts").fetchone()[0],
                         conn.execute("SELECT state FROM sequences WHERE id=?",
                                      (s["seq"],)).fetchone()[0]))
    monkeypatch.setattr(cs_status, "alert", check_committed)
    qc_check.on_final(s["sid"], db=cshub.db)
    assert seen == [("qc-failed", 1, "paused")]


def test_samples_before_fail_start_after_the_last_pass(cshub, no_lem):
    cshub.ready()
    early = cshub.final_sample("gc2", "26-1001", "2026-12-01 08:30:00")
    passed = _af26(cshub, dt="2026-12-01 09:00:00")
    qc_check.on_final(passed, db=cshub.db)
    late = cshub.final_sample("gc2", "26-1002", "2026-12-01 09:30:00")
    out = qc_check.samples_before_fail("gc2", {"injection_dt": "2026-12-01 10:00:00"}, db=cshub.db)
    assert [x["sample_id"] for x in out] == [late] and early not in [x["sample_id"] for x in out]
