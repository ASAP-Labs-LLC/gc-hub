"""v9.5.2's review, SHOULD 3 and 9: a truncated run never becomes a result.

A CDF can be processed and exported before its run's stop report arrives, so every
sample is measured at processing time against a full run (80 %): a short one is held
("short_run", "Short run: not computed"), never exported or uploaded; a person can still
compute it on purpose (a reprocess with ``allow_short``). A full run is the median of
this GC's recent complete runs (its timeline, RUN to POSTRUN, at least three), falling
back to the calibration run, then 8.0 min: a GC whose calibration program differs is
not judged by it."""
from __future__ import annotations

from pipeline_helpers import SIMDIS, hub  # noqa: F401  (hub: the fixture)

import json
from datetime import datetime, timedelta

import numpy as np
import pytest

import cdf_fixtures as fx
import pipeline
import store

S_AT = datetime(2026, 12, 7, 18, 0, 0)


def _short_sample(hub, minutes=2.0, name="42100"):
    hub._n += 1
    t = np.arange(0.0, minutes, 1 / 1200.0)
    y = fx.gaussian(t, 0.30, 50000, 0.01) + fx.gaussian(t, 1.2, 1200, 0.3) + 40 + 5 * t
    return fx.write_cdf(hub.src / f"short{hub._n}.CDF", t, y, name, S_AT, method_name=SIMDIS)


def _run(hub):
    return hub.worker().run_until_idle()


def test_a_short_sample_is_held_not_computed_and_never_exported(hub):
    hub.gc1()
    sid = hub.submit(_short_sample(hub)).sample_id
    _run(hub)
    s = hub.sample(sid)
    assert s["status"] == "short_run"
    assert s["error"] == ("Short run: not computed (its run ends at 2.00 min and a full run at "
                          "8.0 min, from the calibration run)")
    assert store.get_revision(sid, db=hub.db) is None
    assert not store.samples.is_gated(sid, db=hub.db)


def test_a_person_can_compute_it_on_purpose(hub):
    hub.gc1()
    sid = hub.submit(_short_sample(hub)).sample_id
    _run(hub)
    pipeline.request_reprocess(sid, by="Ryan", allow_short=True, db=hub.db)
    _run(hub)
    assert hub.sample(sid)["status"] in ("final", "error")      # computed, not held again
    assert hub.sample(sid)["status"] != "short_run"


def test_a_full_sample_is_computed_as_before(hub):
    hub.gc1()
    sid = hub.submit(hub.cdf(injected=S_AT)).sample_id
    _run(hub)
    assert hub.sample(sid)["status"] == "final"


def _timeline_runs(hub, iid, minutes, n=3, start=datetime(2026, 12, 1, 8, 0, 0)):
    """``n`` complete runs of ``minutes`` on the GC's timeline (another program, bake-outs)."""
    import cs_store
    have = len(cs_store.timeline.list_for(iid, limit=5000, db=hub.db))
    events, seq, t = [], have, start
    for _ in range(n):
        for frm, to, at in (("PRERUN", "RUN", t), ("RUN", "POSTRUN", t + timedelta(minutes=minutes))):
            seq += 1
            events.append({"seq": seq, "at": at.isoformat(timespec="seconds"), "kind": "state",
                           "from": frm, "to": to})
        t += timedelta(minutes=minutes + 10)
    cs_store.timeline.add_many(iid, events, received_at=store.now_iso(), db=hub.db)


# ── the re-review of b9162fb: a fixed reference, never the GC's recent runs ──
def test_the_reference_is_the_gcs_setting_for_the_method_then_the_calibration(hub):
    import cs_settings
    import cs_store
    inst = hub.gc1()
    ref = pipeline.full_run_ref(inst, SIMDIS, hub.data, db=hub.db)
    assert round(ref[0], 1) == 8.0 and ref[1] == "the calibration run"
    _timeline_runs(hub, "gc1", 20.0, n=6)                       # never moves it
    assert round(pipeline.full_run_ref(inst, SIMDIS, hub.data, db=hub.db)[0], 1) == 8.0
    s = cs_settings.clean({"run_minutes": {SIMDIS: 11.6}}, base={})
    cs_store.cs_instrument.set_settings("gc1", s, db=hub.db)
    inst = store.instruments.get("gc1", db=hub.db)
    assert pipeline.full_run_ref(inst, SIMDIS, hub.data, db=hub.db) == \
        (11.6, "GC-1's run length for SIMDISB")                # v10.0.1: the method alone
    assert pipeline.full_run_ref(inst, "OTHER.M", hub.data, db=hub.db)[1] == "the calibration run"


def test_the_run_minutes_setting_is_validated():
    import cs_settings
    import pytest
    for bad in ({"X": 0}, {"X": 241}, {"X": "8"}, {"": 8}, ["X"], {"X": True}):
        with pytest.raises(cs_settings.CsSettingsError):
            cs_settings.clean({"run_minutes": bad}, base={})
    assert cs_settings.clean({"run_minutes": {"simdisb.m": 9}}, base={})["run_minutes"] == {"SIMDISB": 9}


def test_a_full_sample_is_never_held_after_runs_of_another_program(hub):
    hub.gc1()
    _timeline_runs(hub, "gc1", 20.0, n=6)                  # six runs of a 20-min program
    sid = hub.submit(hub.cdf(injected=S_AT)).sample_id    # a normal full D2887 run (8 min)
    _run(hub)
    assert hub.sample(sid)["status"] == "final"


def test_a_stored_blank_is_skipped_for_a_pick_never_demoted(hub):
    hub.gc1()
    b = hub.submit(hub.cdf("blank", injected=S_AT - timedelta(hours=1))).sample_id
    stub = hub.submit(_short_sample(hub, 0.012, name="Blank")).sample_id
    store.samples.update(stub, is_blank=1, db=hub.db)           # as v9.5.0 stored GC-2's 15420
    sid = hub.submit(hub.cdf(injected=S_AT + timedelta(minutes=30))).sample_id
    _run(hub)
    rev = store.get_revision(sid, db=hub.db)
    assert rev["blank_used"] == b
    assert hub.sample(stub)["is_blank"] == 1                    # never demoted by the length rule
    notes = json.loads(rev["notes"])
    assert notes["blank_skipped"][0]["sample_id"] == stub
    assert "a stopped run" in notes["blank_skipped"][0]["reason"]


def test_a_reprocess_keeps_the_recorded_reference(hub):
    import cs_settings
    import cs_store
    hub.gc1()
    sid = hub.submit(hub.cdf(injected=S_AT)).sample_id
    _run(hub)
    rev = store.get_revision(sid, db=hub.db)
    assert json.loads(rev["notes"])["full_run"] == {"min": pytest.approx(8.0, abs=0.01),
                                                    "source": "the calibration run"}
    s = cs_settings.clean({"run_minutes": {SIMDIS: 20.0}}, base={})
    cs_store.cs_instrument.set_settings("gc1", s, db=hub.db)
    pipeline.request_reprocess(sid, by="Ryan", db=hub.db)
    _run(hub)
    assert hub.sample(sid)["status"] == "final"                 # the recorded 8 min, not 20
    pipeline.request_reprocess(sid, by="Ryan", use_current_full_run=True, db=hub.db)
    _run(hub)
    assert hub.sample(sid)["status"] == "final"                 # a final result stays final


def test_computed_on_purpose_is_noted_for_good(hub):
    hub.gc1()
    sid = hub.submit(_short_sample(hub)).sample_id
    _run(hub)
    pipeline.request_reprocess(sid, by="Ryan C (10.0.0.5)", allow_short=True, db=hub.db)
    _run(hub)
    s = hub.sample(sid)
    note = "Computed on purpose though its run ends at 2.00 of 8.0 min (by Ryan C, "
    assert (s["review_note"] or "").startswith(note)
    rev = store.get_revision(sid, db=hub.db)
    if rev is not None:
        assert json.loads(rev["notes"])["computed_on_purpose"].startswith(note)
