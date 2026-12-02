"""Spec §11: QC-only runs go in front (in the order they were asked for), a
carrier sequence when none is active, QC batches, ending only after the
newest batch all passed, putting samples back, and the QC view."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence, qc_row  # noqa: F401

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
    monkeypatch.setattr(cs_status, "alert", lambda iid, event, facts, **k: seen.append((event, facts)))
    return seen


def _reason(fn, *a, **k):
    with pytest.raises(cs_status.Refused) as exc:
        fn(*a, **k)
    return exc.value.reason


def _waiting(v):
    return [r for r in sorted(v["runs"], key=lambda r: r["position"]) if r["state"] == "waiting"]


def test_the_actions_need_qc_only(cshub, no_lem):
    cshub.ready()
    assert _reason(qc_check.run_calibration, "gc2", blank_first=True, by="Ryan", db=cshub.db) == "not-on"
    assert _reason(qc_check.run_qc, "gc2", count=2, by="Ryan", db=cshub.db) == "not-on"
    assert _reason(qc_check.requeue, "gc2", sample_ids=None, by="Ryan", db=cshub.db) == "not-on"
    assert _reason(qc_check.end_qc_only, "gc2", by="Ryan", resume=True, db=cshub.db) == "not-on"


def test_calibration_with_no_active_sequence_makes_a_carrier(cshub, no_lem):
    cshub.ready()
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    v = qc_check.run_calibration("gc2", blank_first=True, by="Ryan", db=cshub.db)
    assert v["sequence"]["qc_only_carrier"] == 1 and v["sequence"]["state"] == "starting"
    assert [(r["name"], r["kind"], r["vial"], r["added_in_qc_only"]) for r in v["runs"]] == [
        ("Blank", "blank", 1, 1), ("CAL D2887", "cal", 100, 1)]
    assert [r["op"] for r in cs_store.requests.list_for("gc2", db=cshub.db)] == ["wake"]


def test_a_batch_goes_after_the_calibration(cshub, no_lem):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3}])
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    qc_check.run_calibration("gc2", blank_first=False, by="Ryan", db=cshub.db)
    v = qc_check.run_qc("gc2", count=3, by="Ryan", db=cshub.db)
    assert v["sequence"]["id"] == seq_id
    assert [r["name"] for r in _waiting(v)] == ["CAL D2887", "AF26", "AF26", "AF26", "26-1183"]
    batches = {r["batch_id"] for r in _waiting(v) if r["kind"] == "qc"}
    assert len(batches) == 1 and None not in batches
    for count in (0, 11, True, "2"):
        with pytest.raises(cs_status.BadRequest):
            qc_check.run_qc("gc2", count=count, by="Ryan", db=cshub.db)


def _pass_runs(cshub, runs):
    for r in runs:      # one injection time per run (a second call must not repeat one)
        sid = cshub.final_sample("gc2", "AF26", f"2026-12-01 11:{r['id'] % 60:02d}:00", qc_row())
        cs_store.runs.update(r["id"], state="ended", started_at=store.now_iso(),
                             ended_at=store.now_iso(), sample_id=sid, db=cshub.db)
        qc_check.on_final(sid, db=cshub.db)


def test_end_needs_the_newest_batch_all_passed(cshub, no_lem, alerts_seen):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3}])
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    cs_store.sequences.update(seq_id, state="paused", pause_reason="qc-failed", db=cshub.db)
    v = qc_check.run_qc("gc2", count=2, by="Ryan", db=cshub.db)
    assert _reason(qc_check.end_qc_only, "gc2", by="Ryan", resume=True, db=cshub.db) == "no-batch"
    batch = [r for r in _waiting(v) if r["kind"] == "qc"]
    _pass_runs(cshub, batch[:1])
    assert _reason(qc_check.end_qc_only, "gc2", by="Ryan",
                   resume=True, db=cshub.db) == "batch-not-passed"
    _pass_runs(cshub, batch[1:])
    out = qc_check.end_qc_only("gc2", by="Ryan (10.0.0.5)", resume=True, db=cshub.db)
    assert out["qc_only"] is None and out["qc_only_ended_at"]
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running"
    assert ("qc-only-ended", {"instrument": "GC-2", "person": "Ryan"}) in alerts_seen


def test_end_and_stay_paused(cshub, no_lem):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3}])
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    cs_store.sequences.update(seq_id, state="paused", pause_reason="qc-failed", db=cshub.db)
    v = qc_check.run_qc("gc2", count=1, by="Ryan", db=cshub.db)
    _pass_runs(cshub, [r for r in _waiting(v) if r["kind"] == "qc"])
    qc_check.end_qc_only("gc2", by="Ryan", resume=False, db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"


def test_requeue_puts_samples_back_after_the_qc_only_runs(cshub, no_lem):
    cshub.ready()
    seq_id, (s0, af26, s2) = make_sequence(cshub.db, [
        {"name": "26-1183", "kind": "sample", "vial": 3}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1185", "kind": "sample", "vial": 13}])
    before = cshub.final_sample("gc2", "26-1183", "2026-12-01 09:30:00")
    cs_store.runs.update(s0, state="ended", sample_id=before, db=cshub.db)
    failed = cshub.final_sample("gc2", "AF26", "2026-12-01 10:00:00", qc_row(fail="FBP"))
    cs_store.runs.update(af26, state="ended", sample_id=failed, db=cshub.db)
    qc_check.on_final(failed, db=cshub.db)
    qc_check.run_qc("gc2", count=1, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        qc_check.requeue("gc2", sample_ids=[999999], by="Ryan", db=cshub.db)
    v = qc_check.requeue("gc2", sample_ids=None, by="Ryan", db=cshub.db)
    names = [(r["name"], r["vial"]) for r in _waiting(v)]
    assert names == [("AF26", 2), ("26-1183", 3), ("26-1185", 13)]
    assert _waiting(v)[1]["added_in_qc_only"] == 0


def test_the_qc_view(cshub, no_lem):
    cshub.ready()
    qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db)
    out = qc_check.view("gc2", db=cshub.db)
    assert set(out) == {"instrument_id", "instrument_name", "qc_only", "qc_only_ended_at",
                        "verdicts", "failed", "samples_before_fail", "pairing", "ever_matched",
                        "limits", "batch", "cal_runs", "calibration"}
    assert out["qc_only"]["reason"] == "drift" and out["limits"]["qc_name"] == "AF26"
    assert all(out["ever_matched"].values())
    with pytest.raises(cs_status.NotFound):
        qc_check.view("nope", db=cshub.db)
