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

from datetime import datetime, timedelta

import numpy as np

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
    assert s["error"].startswith("Short run: not computed (its run ends at 2.00 min and a full "
                                 "run at 8.0 min)")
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


def _timeline_runs(hub, iid, minutes, n=3):
    import cs_store
    events, seq, t = [], 0, datetime(2026, 12, 1, 8, 0, 0)
    for _ in range(n):
        for frm, to, at in (("PRERUN", "RUN", t), ("RUN", "POSTRUN", t + timedelta(minutes=minutes))):
            seq += 1
            events.append({"seq": seq, "at": at.isoformat(timespec="seconds"), "kind": "state",
                           "from": frm, "to": to})
        t += timedelta(minutes=minutes + 10)
    cs_store.timeline.add_many(iid, events, received_at=store.now_iso(), db=hub.db)


def test_a_full_run_is_this_gcs_recent_runs_then_the_calibration(hub):
    inst = hub.gc1()
    assert round(pipeline.full_run_for(inst, hub.data, db=hub.db), 1) == 8.0   # the calibration
    _timeline_runs(hub, "gc1", 20.0, n=2)
    assert round(pipeline.full_run_for(inst, hub.data, db=hub.db), 1) == 8.0   # two: not enough
    _timeline_runs(hub, "gc1", 20.0, n=3)
    assert pipeline.full_run_for(inst, hub.data, db=hub.db) == 20.0


def test_a_blank_shorter_than_this_gcs_runs_is_no_blank(hub):
    hub.gc1()
    _timeline_runs(hub, "gc1", 20.0)
    res = hub.submit(hub.cdf("blank", injected=S_AT))             # 8 min against 20
    assert hub.sample(res.sample_id)["is_blank"] == 0
