"""Lane W (spec D19, §23): every user of the export gate follows the vetting
hold. A held result writes no export row, Export to LIMS refuses it, and a
sample that is both backfill and held needs both a release and an approval;
whichever comes second writes the one row."""
from __future__ import annotations

from datetime import datetime

from pipeline_helpers import hub  # noqa: F401  (the fixture)

import instrument_admin
import pipeline
import pytest
import store


def _run(hub) -> int:
    return hub.worker().run_until_idle()


def _rows(hub, instrument="gc1"):
    return store.export_rows.rows_after(instrument, 0, db=hub.db)


def _final(hub, name="40304") -> int:
    sid = hub.submit(hub.cdf(name=name)).sample_id
    _run(hub)
    assert hub.sample(sid)["status"] == "final"
    return sid


def _hold(hub, sid) -> None:
    store.samples.update(sid, vetting_hold=1, db=hub.db)


def _approve(hub, sid) -> None:
    store.samples.update(sid, vetted_at=store.now_iso(), vetted_by="Ryan C", db=hub.db)


def test_export_to_lims_refuses_a_held_result_and_says_why(hub):
    hub.gc1()
    sid = _final(hub)
    before = len(_rows(hub))
    _hold(hub, sid)
    assert store.samples.is_gated(sid, db=hub.db) is False
    with pytest.raises(pipeline.NotExportable, match="waiting for approval"):
        pipeline.export_to_lims(sid, by="ryan", db=hub.db, data_dir=hub.data)
    assert len(_rows(hub)) == before
    assert store.list_revisions(sid, db=hub.db)[-1]["revision"] == 1      # nothing written
    _approve(hub, sid)
    pipeline.export_to_lims(sid, by="ryan", db=hub.db, data_dir=hub.data)
    assert len(_rows(hub)) == before + 1


def test_a_backfill_result_that_is_also_held_needs_both_release_first(hub):
    hub.gc1(live_since=datetime(2026, 10, 1))
    sid = _final(hub)                                  # backfill, unreleased
    _hold(hub, sid)
    assert pipeline.release_backfill(sid, by="ryan", db=hub.db, data_dir=hub.data) is None
    s = hub.sample(sid)
    assert s["released_at"] and s["released_by"] == "ryan"         # the release is kept
    assert _rows(hub) == []                                         # but nothing goes out
    assert store.samples.is_gated(sid, db=hub.db) is False
    with pytest.raises(pipeline.NotExportable, match="already released"):
        pipeline.release_backfill(sid, by="ryan", db=hub.db, data_dir=hub.data)
    assert _rows(hub) == []


def test_instrument_release_reports_a_held_result_as_waiting(hub):
    hub.gc1(live_since=datetime(2026, 10, 1))
    held = _final(hub, "40304")
    plain = _final(hub, "40305")
    _hold(hub, held)
    out = instrument_admin.release("gc1", [held, plain], by="ryan", db=hub.db, data_dir=hub.data)
    assert out[0] == {"sample_id": held, "ok": True, "seq": None, "waiting_for_approval": True}
    assert out[1]["ok"] is True and isinstance(out[1]["seq"], int)
    assert [r["sample_id"] for r in _rows(hub)] == [plain]


def test_the_worker_writes_no_row_for_a_held_reprocess(hub):
    hub.gc1()
    sid = _final(hub)
    rows = len(_rows(hub))
    _hold(hub, sid)
    pipeline.request_reprocess(sid, by="ryan", db=hub.db)
    _run(hub)
    assert hub.sample(sid)["current_revision"] == 2
    assert len(_rows(hub)) == rows                     # the held revision 2 waits
