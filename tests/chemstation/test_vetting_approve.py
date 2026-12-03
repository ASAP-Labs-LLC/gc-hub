"""Lane W (spec D19, §23 "Batches"): approving a batch. The signed-in person
(a named account; never the break-glass session), a required comment (3–500
characters), one ``vetting_approvals`` row and the samples' approval in one
transaction, then their export rows, exactly once. A batch whose QC failed
or wasn't judged needs ``override_qc``. Approval never changes a result or a
verdict."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from lane_h_helpers import cshub, qc_row  # noqa: F401

import cs_status
import cs_store
import live
import pipeline
import qc_check
import store
import vetting

COMMENT = "Checked the chromatograms against the QC trend"


@pytest.fixture()
def no_lem(monkeypatch):
    def down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", down)


def _hold(cshub, *sids):
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            for sid in sids:
                cs_store.vetting.hold(sid, db=conn)


def _rows(cshub, sid=None):
    rows = store.export_rows.rows_after("gc2", 0, db=cshub.db)
    return [(r["sample_id"], r["revision"]) for r in rows if sid is None or r["sample_id"] == sid]


def _batch(cshub, *, fail=None, judge=True):
    """A held QC (AF26) and two held samples after it."""
    cshub.seed_limits()
    q = cshub.final_sample("gc2", "AF26", "2026-12-03 08:00:00", qc_row(fail=fail))
    if judge:
        qc_check.on_final(q, db=cshub.db)
    a = cshub.final_sample("gc2", "26-1180", "2026-12-03 08:30:00")
    b = cshub.final_sample("gc2", "26-1181", "2026-12-03 09:00:00")
    _hold(cshub, q, a, b)
    return q, a, b


def approve(cshub, ids, *, by="Ryan C", comment=COMMENT, override_qc=False):
    return vetting.approve(ids, by=by, comment=comment, override_qc=override_qc,
                           actor=f"{by} (10.0.0.5)", db=cshub.db)


def test_approving_a_passing_batch(cshub, no_lem):
    q, a, b = _batch(cshub)
    verdicts = cs_store.verdicts.for_sample(q, db=cshub.db)
    revs = {s: store.list_revisions(s, db=cshub.db) for s in (q, a, b)}
    cursor = live.BUS.cursor()
    out = approve(cshub, [b, q, a])
    assert out["approved"] == 3 and out["exported"] == 3 and out["qc_outcome"] == "pass"
    ap = cs_store.vetting.approval(out["approval_id"], db=cshub.db)
    assert ap["instrument_id"] == "gc2" and ap["approved_by"] == "Ryan C"
    assert ap["comment"] == COMMENT and ap["sample_ids"] == [q, a, b]
    assert (ap["qc_sample_id"], ap["qc_outcome"], ap["qc_overridden"]) == (q, "pass", 0)
    for sid in (q, a, b):
        s = store.samples.get(sid, db=cshub.db)
        assert s["vetted_by"] == "Ryan C" and s["vetting_approval_id"] == out["approval_id"]
        assert s["vetted_at"] == ap["approved_at"] and s["vetting_hold"] == 1
        assert store.samples.is_gated(sid, db=cshub.db)
    assert _rows(cshub) == [(q, 1), (a, 1), (b, 1)]                  # injection order, once
    # nothing about a result or a verdict changed
    assert {s: store.list_revisions(s, db=cshub.db) for s in (q, a, b)} == revs
    assert cs_store.verdicts.for_sample(q, db=cshub.db) == verdicts
    (ev,) = [e for e in store.instrument_events.list(instrument_id="gc2", db=cshub.db)
             if e["kind"] == "vetting_approved"]
    assert ev["by"] == "Ryan C (10.0.0.5)"
    assert ev["detail"] == {"approval_id": out["approval_id"], "count": 3, "qc_sample_id": q,
                            "qc_outcome": "pass", "qc_overridden": False}
    changed = live.BUS.since(cursor)
    assert {q, a, b} <= set(changed["samples"]) and "vetting" in changed["kinds"]
    assert vetting.batches("gc2", db=cshub.db) == []


def test_a_repeat_writes_nothing(cshub, no_lem):
    q, a, b = _batch(cshub)
    approve(cshub, [q, a, b])
    with pytest.raises(cs_status.Refused) as got:
        approve(cshub, [q, a, b])
    assert got.value.reason == "not-waiting"
    assert _rows(cshub) == [(q, 1), (a, 1), (b, 1)]
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM vetting_approvals").fetchone()[0] == 1


@pytest.mark.parametrize("fail,judge,outcome", [("90% Recovery", True, "fail"),
                                                (None, False, None)])
def test_a_failed_or_unjudged_qc_needs_the_override(cshub, no_lem, fail, judge, outcome):
    q, a, b = _batch(cshub, fail=fail, judge=judge)
    with pytest.raises(cs_status.Refused) as got:
        approve(cshub, [q, a, b])
    assert got.value.reason == "qc"
    assert _rows(cshub) == [] and store.samples.get(a, db=cshub.db)["vetted_at"] is None
    out = approve(cshub, [q, a, b], override_qc=True)
    ap = cs_store.vetting.approval(out["approval_id"], db=cshub.db)
    assert (ap["qc_outcome"], ap["qc_overridden"]) == (outcome, 1)
    assert len(_rows(cshub)) == 3


def test_a_batch_with_no_qc_needs_the_override(cshub):
    a = cshub.final_sample("gc2", "26-1180", "2026-12-03 08:30:00")
    _hold(cshub, a)
    with pytest.raises(cs_status.Refused, match="no QC"):
        approve(cshub, [a])
    out = approve(cshub, [a], override_qc=True)
    ap = cs_store.vetting.approval(out["approval_id"], db=cshub.db)
    assert (ap["qc_sample_id"], ap["qc_outcome"], ap["qc_overridden"]) == (None, None, 1)


def test_override_must_be_exactly_true(cshub):
    a = cshub.final_sample("gc2", "26-1180", "2026-12-03 08:30:00")
    _hold(cshub, a)
    for junk in ("true", 1, "yes"):
        with pytest.raises(cs_status.Refused):
            approve(cshub, [a], override_qc=junk)


@pytest.mark.parametrize("comment", [None, "", "  ", "ab", "  ab  ", "x" * 501, 7, ["abc"]])
def test_a_comment_is_required(cshub, no_lem, comment):
    q, a, b = _batch(cshub)
    with pytest.raises(cs_status.BadRequest):
        approve(cshub, [q, a, b], comment=comment)
    assert _rows(cshub) == []


def test_the_comment_is_trimmed(cshub, no_lem):
    q, a, b = _batch(cshub)
    out = approve(cshub, [q, a, b], comment="  ok to go  ")
    assert cs_store.vetting.approval(out["approval_id"], db=cshub.db)["comment"] == "ok to go"


@pytest.mark.parametrize("by,method", [(None, "password"), ("", "password"), ("   ", "card"),
                                       ("Admin (break-glass)", "admin"),
                                       ("Ryan C", "admin")])     # the method decides, not the name
def test_only_a_named_person_can_approve(cshub, no_lem, by, method):
    q, a, b = _batch(cshub)
    with pytest.raises(vetting.NoPerson):
        vetting.approve([q, a, b], by=by, method=method, comment=COMMENT, override_qc=False,
                        actor="x", db=cshub.db)
    assert _rows(cshub) == []


def test_a_named_person_signed_in_by_card_can_approve(cshub, no_lem):
    q, a, b = _batch(cshub)
    out = vetting.approve([q, a, b], by="Ryan C", method="card", comment=COMMENT, db=cshub.db)
    assert out["approved"] == 3


@pytest.mark.parametrize("ids", [[], None, "1", [True], [1.5], list(range(1, 503))])
def test_bad_ids(cshub, ids):
    with pytest.raises(cs_status.BadRequest):
        approve(cshub, ids)


def test_an_unknown_sample(cshub):
    with pytest.raises(cs_status.NotFound):
        approve(cshub, [999999])


def test_one_batch_at_a_time_and_single_samples(cshub, no_lem):
    q, a, b = _batch(cshub)
    q2 = cshub.final_sample("gc2", "AF26", "2026-12-03 10:00:00", qc_row())
    qc_check.on_final(q2, db=cshub.db)
    c = cshub.final_sample("gc2", "26-1182", "2026-12-03 10:30:00")
    _hold(cshub, q2, c)
    with pytest.raises(cs_status.BadRequest, match="one batch"):
        approve(cshub, [a, c])
    out = approve(cshub, [c])                         # a single sample of a passing batch
    assert out["approved"] == 1 and _rows(cshub) == [(c, 1)]


def test_samples_of_two_gcs_are_refused(cshub, no_lem):
    a = cshub.final_sample("gc2", "26-1180", "2026-12-03 08:30:00")
    other = cshub.final_sample("gc1", "26-1181", "2026-12-03 08:30:00")
    _hold(cshub, a, other)
    with pytest.raises(cs_status.BadRequest, match="one GC"):
        approve(cshub, [a, other], override_qc=True)


def test_a_result_being_processed_again_is_refused(cshub, no_lem):
    """Review ruling 3: only a final result with no job queued for it."""
    q, a, b = _batch(cshub)
    store.jobs.enqueue("process", {"sample_id": a, "reason": "reprocess"}, sample_id=a, db=cshub.db)
    with pytest.raises(cs_status.Refused) as got:
        approve(cshub, [q, a, b])
    assert got.value.reason == "not-ready"
    assert got.value.message == ("26-1180 is being processed again: approve it once its new "
                                 "result is in.")
    assert _rows(cshub) == [] and store.samples.get(q, db=cshub.db)["vetted_at"] is None


def test_a_result_that_is_not_final_is_refused(cshub, no_lem):
    q, a, b = _batch(cshub)
    store.samples.set_status(b, "error", error="boom", db=cshub.db)
    with pytest.raises(cs_status.Refused) as got:
        approve(cshub, [q, a, b])
    assert got.value.reason == "not-ready"
    assert got.value.message == "26-1181 is not final (error): approve it once it has a result."
    assert _rows(cshub) == []


def test_backfill_and_held_needs_both_approval_first(cshub, no_lem):
    q, a, b = _batch(cshub)
    store.samples.update(a, backfill=1, db=cshub.db)
    out = approve(cshub, [q, a, b])
    assert out["approved"] == 3 and out["exported"] == 2
    assert _rows(cshub, a) == []                                  # still backfill
    seq = pipeline.release_backfill(a, by="ryan", db=cshub.db, data_dir=cshub.data)
    assert isinstance(seq, int) and _rows(cshub, a) == [(a, 1)]


def test_never_a_second_row_for_a_revision_that_has_one(cshub, no_lem):
    q, a, b = _batch(cshub)
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            store.export_rows.append_pending(conn, "gc2", a, 1, "went out before the hold")
    approve(cshub, [q, a, b])
    assert _rows(cshub, a) == [(a, 1)]


def test_a_reprocess_after_approval_writes_one_row_for_the_new_revision(cshub, no_lem):
    """The pipeline side is tests/pipeline/test_vetting_hold.py; here the
    approval's row and the next revision's stay one per revision."""
    q, a, b = _batch(cshub)
    approve(cshub, [q, a, b])
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            rev = store.add_revision(conn, a, {"Lab ID": "26-1180"}, reason="reprocess")
            vetting.hold_on_final(conn, store.samples.get(a, db=conn))
            assert store.samples.is_gated(a, db=conn)                # still approved
            store.export_rows.append_pending(conn, "gc2", a, rev, "line")
    assert _rows(cshub, a) == [(a, 1), (a, 2)]


def test_a_race_lost_inside_the_transaction_writes_nothing(cshub, no_lem, monkeypatch):
    q, a, b = _batch(cshub)
    real = cs_store.vetting.add_approval

    def meanwhile(**kw):
        aid = real(**kw)
        kw["db"].execute("UPDATE samples SET vetted_at='2026-12-03T10:00:00.000000+00:00' "
                         "WHERE id=?", (b,))                    # approved by someone else
        return aid

    monkeypatch.setattr(cs_store.vetting, "add_approval", meanwhile)
    with pytest.raises(cs_status.Refused) as got:
        approve(cshub, [q, a, b])
    assert got.value.reason == "not-waiting"
    assert _rows(cshub) == []
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM vetting_approvals").fetchone()[0] == 0
    assert store.samples.get(b, db=cshub.db)["vetted_at"] is None


def test_the_approval_shows_on_each_sample(cshub, no_lem):
    q, a, b = _batch(cshub)
    out = approve(cshub, [q, a, b])
    got = vetting.for_sample(a, db=cshub.db)
    assert got == {"held": True, "waiting": False, "approval": {
        "id": out["approval_id"], "approved_by": "Ryan C",
        "approved_at": store.samples.get(a, db=cshub.db)["vetted_at"], "comment": COMMENT,
        "qc_sample_id": q, "qc_outcome": "pass", "qc_overridden": False, "count": 3}}
    plain = cshub.final_sample("gc2", "26-1190", "2026-12-03 12:00:00")
    assert vetting.for_sample(plain, db=cshub.db) == {"held": False, "waiting": False,
                                                      "approval": None}
    c = cshub.final_sample("gc2", "26-1191", "2026-12-03 12:30:00")
    _hold(cshub, c)
    assert vetting.for_sample(c, db=cshub.db) == {"held": True, "waiting": True,
                                                  "approval": None}
    assert json.loads(json.dumps(got)) == got
    assert isinstance(datetime.fromisoformat(got["approval"]["approved_at"]), datetime)


def test_the_break_glass_method_is_web_auths():
    """The check reads the session's sign-in method; it must be the one
    web_auth gives the admin break-glass session."""
    from pathlib import Path as _P
    assert vetting.BREAK_GLASS_METHOD in store.WEB_SESSION_METHODS
    src = (_P(vetting.__file__).parent / "web_auth.py").read_text(encoding="utf-8")
    assert f'_start_session(ADMIN_NAME, "{vetting.BREAK_GLASS_METHOD}"' in src
