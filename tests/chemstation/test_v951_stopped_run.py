"""v9.5.1: a run the agent reported stopped (the hub's abort, a person at the PC,
an instrument error) is a stopped run: its sample never a blank, never a sample
result (status "stopped": never computed, exported or uploaded), and shown as
"Stopped run". Whichever comes first: the CDF (linked to its run in submit) or
the run's report."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

pytest.importorskip("netCDF4")

from lane_h_helpers import cshub, make_sequence  # noqa: F401,E402

import cs_store  # noqa: E402
import sequences  # noqa: E402
import store  # noqa: E402

INJECTED = datetime(2026, 9, 25, 14, 23, 0)          # the fixture CDF's local time
STOPPED = ("aborted (the hub's abort)", "A run was stopped at the PC",
           "A run was stopped by an instrument error")


def _utc(local_naive):
    return store._ts(local_naive.astimezone(timezone.utc))


def _run(db, name="Blank", kind="blank", state="running", detail=None):
    _seq, (rid,) = make_sequence(db, [{"name": name, "kind": kind}], iid="gc2")
    cs_store.runs.update(rid, state=state, state_detail=detail, attempt=1, data_file="GC2_R000001",
                         started_at=_utc(datetime(2026, 9, 25, 14, 20)),
                         ended_at=_utc(datetime(2026, 9, 25, 14, 24)) if state != "running" else None,
                         db=db)
    return rid


def _submit(cshub, rid, kind="blank", name="Blank"):
    cdf = cshub.hub.cdf(kind, injected=INJECTED) if kind == "blank" else \
        cshub.hub.cdf(name=name, injected=INJECTED)
    return cshub.hub.submit(cdf, instrument="gc2", run_id=rid, source_name="GC2_R000001.CDF")


@pytest.mark.parametrize("detail", STOPPED)
def test_a_cdf_of_a_run_reported_stopped_is_a_stopped_run(cshub, detail):
    rid = _run(cshub.db, state="failed", detail=detail)
    res = _submit(cshub, rid)
    s = store.samples.get(res.sample_id, db=cshub.db)
    assert (s["status"], s["is_blank"]) == ("stopped", 0)
    assert "stopped" in s["error"]
    cshub.hub.worker().run_until_idle()
    assert store.samples.get(res.sample_id, db=cshub.db)["status"] == "stopped"   # never computed
    assert store.get_revision(res.sample_id, db=cshub.db) is None
    assert not store.samples.is_gated(res.sample_id, db=cshub.db)


def test_a_sample_run_stopped_by_the_hub_is_no_result_either(cshub):
    rid = _run(cshub.db, name="26-1183", kind="sample", state="failed", detail=STOPPED[0])
    res = _submit(cshub, rid, kind="sample", name="26-1183")
    cshub.hub.worker().run_until_idle()
    assert store.samples.get(res.sample_id, db=cshub.db)["status"] == "stopped"


def test_the_stop_reported_after_the_cdf_arrived_marks_it_too(cshub):
    rid = _run(cshub.db)
    res = _submit(cshub, rid)
    assert store.samples.get(res.sample_id, db=cshub.db)["is_blank"] == 1
    code, _ = sequences.report_run("gc2", rid, {"state": "failed", "data_file": "GC2_R000001",
                                                "error": STOPPED[0]}, db=cshub.db)
    assert code == 200
    s = store.samples.get(res.sample_id, db=cshub.db)
    assert (s["status"], s["is_blank"]) == ("stopped", 0)


def test_a_run_that_failed_for_another_reason_is_not_a_stopped_run(cshub):
    rid = _run(cshub.db, state="failed", detail="the hub could not send this run: x")
    res = _submit(cshub, rid)
    assert store.samples.get(res.sample_id, db=cshub.db)["status"] == "received"


def test_stopped_is_a_known_status():
    assert "stopped" in store.STATUSES


@pytest.mark.parametrize("state, detail", [("failed", "ChemStation's sequence stopped during the run"),
                                           ("unknown", "ChemStation closed during the run")])
def test_the_runs_chemstation_cut_short_are_stopped_runs_too(cshub, state, detail):   # noqa: F811
    """The review of 32cb3c6: these runs end before their end, too."""
    rid = _run(cshub.db, state=state, detail=detail)
    res = _submit(cshub, rid)
    assert store.samples.get(res.sample_id, db=cshub.db)["status"] == "stopped"
