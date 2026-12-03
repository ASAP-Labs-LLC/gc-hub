"""Lane W (spec D19, §23): a result made final while vetting is on for its GC
is held, inside the transaction that makes it final (``vetting.hold_on_final``
from ``pipeline.Worker._write_final``), so it can never be exported first. A
reprocess keeps the hold and the approval."""
from __future__ import annotations

from pipeline_helpers import hub  # noqa: F401  (the fixture)

import pipeline
import store
import vetting


def _run(hub) -> int:
    return hub.worker().run_until_idle()


def _rows(hub, sample_id=None, instrument="gc1"):
    rows = store.export_rows.rows_after(instrument, 0, db=hub.db)
    return [r for r in rows if sample_id is None or r["sample_id"] == sample_id]


def _on(hub, iid="gc1"):
    assert vetting.turn_on(iid, by="Ryan C (10.0.0.5)", reason="LEM module stopped", db=hub.db)


def _final(hub, name="40304") -> int:
    sid = hub.submit(hub.cdf(name=name)).sample_id
    _run(hub)
    assert hub.sample(sid)["status"] == "final"
    return sid


def _reprocess(hub, sid) -> None:
    pipeline.request_reprocess(sid, by="ryan", db=hub.db)
    _run(hub)


def test_a_result_made_final_while_vetting_is_on_is_held(hub):
    hub.gc1()
    _on(hub)
    sid = _final(hub)
    s = hub.sample(sid)
    assert s["vetting_hold"] == 1 and s["vetted_at"] is None
    assert _rows(hub) == []
    assert store.samples.is_gated(sid, db=hub.db) is False


def test_vetting_off_holds_nothing(hub):
    hub.gc1()
    sid = _final(hub)
    assert hub.sample(sid)["vetting_hold"] == 0
    assert len(_rows(hub, sid)) == 1


def test_another_gcs_vetting_holds_nothing_here(hub):
    hub.gc1()
    hub.gc2()
    _on(hub, "gc2")
    sid = _final(hub)
    assert hub.sample(sid)["vetting_hold"] == 0 and len(_rows(hub, sid)) == 1


def test_the_hold_is_set_inside_the_final_transaction(hub, monkeypatch):
    hub.gc1()
    _on(hub)
    seen = []
    real = vetting.hold_on_final

    def spy(conn, sample):
        assert conn.in_transaction
        # the revision and status are written in this same transaction, the export row not yet
        row = conn.execute("SELECT status, current_revision FROM samples WHERE id=?",
                           (sample["id"],)).fetchone()
        assert tuple(row) == ("final", 1)
        assert conn.execute("SELECT COUNT(*) FROM export_rows").fetchone()[0] == 0
        seen.append(sample["id"])
        return real(conn, sample)

    monkeypatch.setattr(vetting, "hold_on_final", spy)
    sid = _final(hub)
    assert seen == [sid] and hub.sample(sid)["vetting_hold"] == 1 and _rows(hub) == []


def test_a_failing_hold_rolls_the_final_back(hub, monkeypatch):
    hub.gc1()
    _on(hub)

    def boom(conn, sample):
        raise RuntimeError("hold failed")

    monkeypatch.setattr(vetting, "hold_on_final", boom)
    sid = hub.submit(hub.cdf()).sample_id
    _run(hub)
    s = hub.sample(sid)
    assert s["status"] != "final" and s["current_revision"] is None     # nothing went final
    assert _rows(hub) == []


def test_reprocess_keeps_the_hold_after_vetting_is_off(hub):
    hub.gc1()
    _on(hub)
    sid = _final(hub)
    vetting.turn_off("gc1", by="Ryan C", db=hub.db)
    _reprocess(hub, sid)
    s = hub.sample(sid)
    assert s["current_revision"] == 2 and s["vetting_hold"] == 1 and s["vetted_at"] is None
    assert _rows(hub) == []


def _approved(hub, sid) -> int:
    import cs_store
    with store.connection(hub.db) as conn:
        with store.write_txn(conn):
            aid = cs_store.vetting.add_approval(iid="gc1", at=store.now_iso(), by="Ryan C",
                                                comment="checked", sample_ids=[sid], qc_sample_id=None,
                                                qc_outcome=None, qc_overridden=True, db=conn)
            cs_store.vetting.mark_vetted([sid], at=store.now_iso(), by="Ryan C", approval_id=aid,
                                         db=conn)
    return aid


def test_a_new_revision_while_vetting_is_on_is_held_again(hub):
    """Review ruling 3: its values changed, so a person looks again. The
    approval record stays as history."""
    import cs_store
    hub.gc1()
    _on(hub)
    sid = _final(hub)
    aid = _approved(hub, sid)
    _reprocess(hub, sid)
    s = hub.sample(sid)
    assert s["current_revision"] == 2 and s["vetting_hold"] == 1
    assert (s["vetted_at"], s["vetted_by"], s["vetting_approval_id"]) == (None, None, None)
    assert store.samples.is_gated(sid, db=hub.db) is False and _rows(hub) == []
    assert cs_store.vetting.approval(aid, db=hub.db)["sample_ids"] == [sid]


def test_with_vetting_off_an_approved_sample_s_new_revision_goes_out(hub):
    hub.gc1()
    _on(hub)
    sid = _final(hub)
    _approved(hub, sid)
    vetting.turn_off("gc1", by="Ryan C", db=hub.db)
    _reprocess(hub, sid)
    s = hub.sample(sid)
    assert s["vetting_hold"] == 1 and s["vetted_by"] == "Ryan C"
    assert [(r["sample_id"], r["revision"]) for r in _rows(hub)] == [(sid, 2)]


def test_a_sent_result_reprocessed_while_vetting_is_on_is_held(hub):
    hub.gc1()
    sid = _final(hub)
    assert len(_rows(hub, sid)) == 1                   # went out before vetting
    _on(hub)
    _reprocess(hub, sid)
    assert hub.sample(sid)["vetting_hold"] == 1
    assert [r["revision"] for r in _rows(hub, sid)] == [1]     # the new result waits


def test_a_held_blank_is_held_too(hub):
    hub.gc1()
    _on(hub)
    sid = hub.submit(hub.cdf("blank")).sample_id
    _run(hub)
    assert hub.sample(sid)["status"] == "final" and hub.sample(sid)["vetting_hold"] == 1
