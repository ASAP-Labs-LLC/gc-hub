"""v9.5.1: a stopped run is never a blank (Ryan's trial on GC-2, 2026-12-07).

Step 4 stopped its blank, GCHUB_261207164240_1, at 0.012 min; the hub took it
as sample 15420, a genuine blank: ``is_plausible_blank`` only rejects a blank
WITH sample signal, and a stub has none. Under "at or before" it then became
the blank every later GC-2 sample subtracted (np.interp holds its last value
across the whole run: the bleed is never taken off). A11c's blank, stopped at
0.7 min, was the same.

The rule: a blank's trace must reach at least ``FULL_RUN_FRACTION`` (80 %) of
a full run: the instrument's calibration run (the same D2887 program, which
every result already needs), else ``D2887_FULL_RUN_MIN``. Decided from the
CDF when it arrives; a blank already stored is checked again when it is picked,
and one that fails is never picked again (``is_blank`` set to 0, a note
saying why); the hub's subtraction refuses a blank that stops short of the
sample's own run."""
from __future__ import annotations

from pipeline_helpers import SIMDIS, hub  # noqa: F401  (hub: the fixture)

from datetime import datetime

import numpy as np
import pytest

import cdf_fixtures as fx
import distill
import pipeline
import store

FULL_AT = datetime(2026, 12, 7, 15, 0, 0)       # step 3's blank, run to the end
STUB_AT = datetime(2026, 12, 7, 16, 42, 40)     # step 4's, stopped at 0.012 min
S_AT = datetime(2026, 12, 7, 18, 0, 0)          # GC-2's next sample


def _stub(hub, minutes, injected=STUB_AT, name="Blank"):
    hub._n += 1
    t = np.arange(0.0, minutes, 1 / 1200.0)       # 20 points a second, as GC-2's files
    y = fx.gaussian(t, 0.30, 50000, 0.01) + 40 + 5 * t
    return fx.write_cdf(hub.src / f"stub{hub._n}.CDF", t, y, name, injected, method_name=SIMDIS)


def _run(hub):
    return hub.worker().run_until_idle()


@pytest.mark.parametrize("minutes", [0.012, 0.7, 5.0])
def test_a_blank_stopped_short_of_a_full_run_is_never_a_genuine_blank(hub, minutes):
    hub.gc1()
    res = hub.submit(_stub(hub, minutes))
    row = hub.sample(res.sample_id)
    assert row["is_blank"] == 0
    assert row["review_note"].startswith("Not a blank: its run ends at %.2f min" % (minutes - 1 / 1200.0))


def test_a_full_blank_is_still_one(hub):
    hub.gc1()
    res = hub.submit(hub.cdf("blank", injected=FULL_AT))
    assert hub.sample(res.sample_id)["is_blank"] == 1
    assert hub.sample(res.sample_id)["review_note"] is None


def test_the_next_sample_subtracts_the_full_blank_before_the_stub(hub):
    hub.gc1()
    full = hub.submit(hub.cdf("blank", injected=FULL_AT)).sample_id
    hub.submit(_stub(hub, 0.012))
    sid = hub.submit(hub.cdf(injected=S_AT)).sample_id
    _run(hub)
    assert store.get_revision(sid, db=hub.db)["blank_used"] == full


def test_a_stub_stored_as_a_blank_before_the_fix_is_never_picked_again(hub):
    """The live hub's sample 15420: is_blank=1 already. Checked again each time it would
    be picked: skipped, noted on the sample, and the blank before it used (the re-review
    of b9162fb: never demoted for good by the length rule)."""
    hub.gc1()
    full = hub.submit(hub.cdf("blank", injected=FULL_AT)).sample_id
    stub = hub.submit(_stub(hub, 0.012)).sample_id
    store.samples.update(stub, is_blank=1, db=hub.db)            # as v9.5.0 stored it
    sid = hub.submit(hub.cdf(injected=S_AT)).sample_id
    _run(hub)
    rev = store.get_revision(sid, db=hub.db)
    assert rev["blank_used"] == full
    assert hub.sample(stub)["is_blank"] == 1
    import json
    assert json.loads(rev["notes"])["blank_skipped"][0]["sample_id"] == stub


def test_with_only_a_stub_before_it_the_sample_has_no_blank_rather_than_the_stub(hub):
    hub.gc1()
    stub = hub.submit(_stub(hub, 0.7)).sample_id
    store.samples.update(stub, is_blank=1, db=hub.db)
    sid = hub.submit(hub.cdf(injected=S_AT)).sample_id
    _run(hub)
    assert store.get_revision(sid, db=hub.db)["blank_used"] is None


def test_the_full_run_is_the_calibration_run_else_the_d2887_length(tmp_path):
    distill._FULL_RUN_CACHE.clear()
    cal = fx.calibration_cdf(tmp_path / "cal.CDF")              # 8 min, as the fixtures
    assert distill.full_run_min(cal) == pytest.approx(8.0, abs=0.01)
    assert distill.full_run_min(None) == distill.D2887_FULL_RUN_MIN
    assert distill.full_run_min(tmp_path / "missing.CDF") == distill.D2887_FULL_RUN_MIN
    t = np.arange(0.0, 0.012, 1 / 1200.0)
    stub = fx.write_cdf(tmp_path / "s.CDF", t, 40 + 0 * t, "Blank", STUB_AT)
    why = distill.short_run_why(stub, 8.0)
    assert why and "0.01 min" in why and "8.0 min" in why
    assert distill.short_run_why(fx.blank_cdf(tmp_path / "b.CDF"), 8.0) is None


def test_the_hubs_subtraction_refuses_a_blank_that_stops_short_of_the_sample(tmp_path):
    import make_golden
    distill._CAL_CACHE.clear()
    inputs = make_golden.build_inputs(tmp_path)
    conf = make_golden.case_conf(tmp_path, inputs, "sample_40304_blank")
    cdf, _blank = make_golden.case_paths(inputs, "sample_40304_blank")
    t = np.arange(0.0, 0.7, 1 / 1200.0)
    stub = fx.write_cdf(tmp_path / "s.CDF", t, fx.gaussian(t, 0.30, 50000, 0.01) + 40 + 5 * t,
                        "Blank", STUB_AT)
    with pytest.raises(distill.BlankRejected) as got:
        distill.compute(cdf, conf, stub, corrections={}, honour_env=False, allow_auto=False,
                        strict_blank=True)
    assert "stopped" in str(got.value)
    # v1's mode (process_cdf, the golden files) is unchanged
    lax = distill.compute(cdf, conf, stub, corrections={}, honour_env=False, allow_auto=False)
    assert lax["blank_applied"] is True
