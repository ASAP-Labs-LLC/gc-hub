"""v10.0.1 follow-ups from v9.5.2's final check (846f875).

1. A reprocess keeps the recorded reference (the reviewer's test: kills F1); with
   ``use_current_full_run`` the new one decides, and a final sample stays final with
   "last reprocess failed: Short run …" (kills F2).
2. A blank choice with a skipped blank present names the blank used, in a bounded
   number of jobs, so F3 (the skipped blank picked again) and F4 (the write's re-check
   ignoring it: requeued for ever) fail at once instead of hanging.
3. ``run_minutes`` keys match whatever the method is called: ".M" and any folder are
   ignored, in any case, on both sides (SIMDISB and SIMDISB.M)."""
from __future__ import annotations

from pipeline_helpers import SIMDIS, hub  # noqa: F401

import json
from datetime import timedelta

import pytest

import cs_settings
import cs_store
import pipeline
import store
from test_v952_short_runs import S_AT, _short_sample


def _run(hub, max_jobs=100000):
    return hub.worker().run_until_idle(max_jobs=max_jobs)


def _notes(hub, sid):
    rev = store.get_revision(sid, db=hub.db)
    return json.loads(rev["notes"]) if rev and rev.get("notes") else {}


def _set_minutes(hub, minutes, key=SIMDIS):
    s = cs_settings.clean({"run_minutes": {key: minutes}}, base={})
    cs_store.cs_instrument.set_settings("gc1", s, db=hub.db)


# ── 1 ───────────────────────────────────────────────────────────────────────
def test_reprocess_keeps_the_recorded_reference(hub):
    hub.gc1()
    sid = hub.submit(hub.cdf(injected=S_AT)).sample_id
    _run(hub)
    rev1 = store.get_revision(sid, db=hub.db)["revision"]
    _set_minutes(hub, 20.0)                                  # a GC setting changed later
    pipeline.request_reprocess(sid, by="Ryan", use_current_blank=True, db=hub.db)
    _run(hub)
    s = hub.sample(sid)
    assert s["status"] == "final" and _notes(hub, sid)["full_run"]["source"] == "the calibration run"
    assert store.get_revision(sid, db=hub.db)["revision"] > rev1
    pipeline.request_reprocess(sid, by="Ryan", use_current_full_run=True, db=hub.db)
    _run(hub)
    s = hub.sample(sid)
    assert s["status"] == "final"                            # left final, never flipped
    assert s["error"].startswith("last reprocess failed: Short run: not computed (its run ends "
                                 "at 8.00 min and a full run at 20.0 min, from GC-1's run "
                                 "length for SIMDISB)")


# ── 2 ───────────────────────────────────────────────────────────────────────
def test_the_blank_used_with_a_skipped_blank_present_in_few_jobs(hub):
    hub.gc1()
    b = hub.submit(hub.cdf("blank", injected=S_AT - timedelta(hours=1))).sample_id
    stub = hub.submit(_short_sample(hub, 0.012, name="Blank")).sample_id
    store.samples.update(stub, is_blank=1, db=hub.db)            # stored as a blank before the rule
    sid = hub.submit(hub.cdf(injected=S_AT + timedelta(minutes=30))).sample_id
    jobs = _run(hub, max_jobs=10)                                # F4 would requeue for ever
    assert jobs < 10
    rev = store.get_revision(sid, db=hub.db)
    assert rev is not None and rev["blank_used"] == b            # F3: the stub, or none
    assert [x["sample_id"] for x in _notes(hub, sid)["blank_skipped"]] == [stub]


# ── 3 ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("key, method", [("SIMDISB", "SIMDISB.M"), ("SIMDISB.M", "SIMDISB"),
                                         ("simdisb.m", "SIMDISB.M"),
                                         ("C:\\Chem32\\1\\METHODS\\SIMDISB.M", "SIMDISB.M"),
                                         ("SIMDISB", "D:/methods/simdisb.m")])
def test_run_minutes_keys_ignore_dot_m_folders_and_case(hub, key, method):
    hub.gc1()
    _set_minutes(hub, 20.0, key=key)
    inst = store.instruments.get("gc1", db=hub.db)
    assert pipeline.full_run_ref(inst, method, hub.data, db=hub.db) == \
        (20.0, "GC-1's run length for SIMDISB")


def test_run_minutes_keys_are_stored_by_the_method_alone():
    got = cs_settings.clean({"run_minutes": {"C:\\Chem32\\1\\METHODS\\simdisb.m": 9}}, base={})
    assert got["run_minutes"] == {"SIMDISB": 9}
    with pytest.raises(cs_settings.CsSettingsError):            # one method twice
        cs_settings.clean({"run_minutes": {"SIMDISB": 9, "simdisb.M": 10}}, base={})


def test_help_says_how_to_set_a_methods_run_length():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent.parent / "templates" / "help.html").read_text(
        encoding="utf-8")
    assert 'id="run-length"' in html and "run_minutes" in html
    assert "/api/admin/instruments/" in html and "/chemstation/settings" in html
