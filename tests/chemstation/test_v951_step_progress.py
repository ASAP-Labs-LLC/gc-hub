"""v9.5.1: a step's progress on the Setup page while the GC's PC works on it.

Ryan on GC-2: "Spiny wheel while waiting for 'read chemstation table' it took
long and I thought it errored out, for all the steps actually". The agent
posts its progress on the step's control report ("accepted", with the
words); the hub keeps it on the step's record, and the view says it with the
time so far and the usual time for that step (the last time it was done on
this GC, else GC-2's measured times)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import cshub, utcnow  # noqa: F401
from test_v94_steps_from_hub import BLOCK, hub  # noqa: F401 (fixture)

import cs_control
import run_setup


def _view(h, now=None):
    return run_setup.checklist("gc2", db=h.db, now=now or utcnow())["view"]


def _accepted(h, step=1, now=None):
    req = run_setup.run_step("gc2", step, by="Ryan", db=h.db, now=now)["request"]
    assert cs_control.report("gc2", req["id"], {"state": "accepted"}, db=h.db, now=now)[0] == 200
    return req


def test_progress_on_an_accepted_step_is_kept_and_shown(hub):
    t0 = utcnow()
    req = _accepted(hub, now=t0)
    code, _ = cs_control.report("gc2", req["id"], {
        "state": "accepted", "progress": "Reading ChemStation's table: row 23 of 60"},
        db=hub.db, now=t0 + timedelta(seconds=20))
    assert code == 200
    s1 = _view(hub, now=t0 + timedelta(seconds=30))["steps"][0]
    assert s1["state"] == "accepted"
    assert s1["progress"] == "Reading ChemStation's table: row 23 of 60"
    assert s1["running_s"] == pytest.approx(30, abs=1)
    assert s1["usual_s"] == run_setup.USUAL_S["1"]


def test_progress_is_plain_text_and_short(hub):
    req = _accepted(hub)
    cs_control.report("gc2", req["id"], {"state": "accepted", "progress": "x" * 900}, db=hub.db)
    assert len(_view(hub)["steps"][0]["progress"]) <= cs_control.TEXT_MAX
    cs_control.report("gc2", req["id"], {"state": "accepted", "progress": {"a": 1}}, db=hub.db)
    assert isinstance(_view(hub)["steps"][0]["progress"], str)


def test_progress_after_the_step_ended_changes_nothing(hub):
    req = _accepted(hub)
    assert cs_control.report("gc2", req["id"], {"state": "done", "detail": "2 rows"},
                             db=hub.db)[0] == 200
    code, _ = cs_control.report("gc2", req["id"], {"state": "accepted", "progress": "late"},
                                db=hub.db)
    assert code == 409
    s1 = _view(hub)["steps"][0]
    assert s1["state"] == "done" and s1["progress"] != "late"


def test_the_usual_time_is_the_last_time_it_took_on_this_gc(hub):
    t0 = utcnow()
    req = _accepted(hub, now=t0)
    cs_control.report("gc2", req["id"], {"state": "done", "detail": "2 rows"}, db=hub.db,
                      now=t0 + timedelta(seconds=40))
    req = _accepted(hub, now=t0 + timedelta(seconds=50))
    s1 = _view(hub, now=t0 + timedelta(seconds=53))["steps"][0]
    assert s1["state"] == "accepted" and s1["usual_s"] == pytest.approx(40, abs=1)
    assert s1["progress"] is None                           # a new run starts afresh


def test_the_put_back_has_its_progress_and_usual_time_too(hub):
    t0 = utcnow()
    req = _accepted(hub, step="restore", now=t0)
    cs_control.report("gc2", req["id"], {"state": "accepted",
                                         "progress": "Putting the lab's table back: row 20 of 60"},
                      db=hub.db, now=t0 + timedelta(seconds=10))
    r = _view(hub, now=t0 + timedelta(seconds=15))["restore"]
    assert r["progress"] == "Putting the lab's table back: row 20 of 60"
    assert r["running_s"] == pytest.approx(15, abs=1) and r["usual_s"] == run_setup.USUAL_S["restore"]


def test_a_pending_step_has_no_running_time(hub):
    run_setup.run_step("gc2", 1, by="Ryan", db=hub.db)
    s1 = _view(hub)["steps"][0]
    assert s1["state"] == "pending" and s1["running_s"] is None and s1["progress"] is None


# ── the hub's blocks: writing a block and reading it back, said on the run page ──
def _block(cshub):
    from lane_h_helpers import make_sequence
    import sequences
    cshub.ready()
    rows = [{"name": "Blank", "kind": "blank", "vial": 1},
            {"name": "26-1183", "kind": "sample", "vial": 3},
            {"name": "AF26", "kind": "qc", "vial": 2}]
    seq_id, ids = make_sequence(cshub.db, rows)
    go = sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)[1]
    return seq_id, ids, go["run"]["data_file"]


def _progress(cshub, run_id, df, text, now=None):
    import sequences
    return sequences.report_run("gc2", run_id, {"state": "progress", "data_file": df,
                                                "progress": text}, db=cshub.db, now=now)


def test_a_blocks_progress_shows_on_its_sequence_and_changes_no_state(cshub):   # noqa: F811
    import cs_store
    import sequences
    seq_id, (blank, _s, _qc), df = _block(cshub)
    before = cs_store.runs.get(blank, db=cshub.db)["state"]
    assert _progress(cshub, blank, df, "Writing the hub's block: row 2 of 3") == (200, {"ok": True})
    assert cs_store.runs.get(blank, db=cshub.db)["state"] == before
    v = sequences.view(seq_id, db=cshub.db)
    assert v["progress"]["text"] == "Writing the hub's block: row 2 of 3"
    assert v["progress"]["run_id"] == blank


def test_a_blocks_progress_fades_once_it_started_or_went_quiet(cshub):   # noqa: F811
    import sequences
    seq_id, (blank, _s, _qc), df = _block(cshub)
    t0 = utcnow()
    _progress(cshub, blank, df, "Reading it back: row 1 of 3", now=t0)
    assert sequences.view(seq_id, db=cshub.db, now=t0 + timedelta(seconds=30))["progress"]
    assert sequences.view(seq_id, db=cshub.db,
                          now=t0 + timedelta(seconds=sequences.PROGRESS_FRESH_S + 1))[
        "progress"] is None
    sequences.report_run("gc2", blank, {"state": "started", "data_file": df}, db=cshub.db,
                         now=t0 + timedelta(seconds=40))
    assert sequences.view(seq_id, db=cshub.db, now=t0 + timedelta(seconds=41))["progress"] is None


def test_a_progress_report_for_another_attempt_or_a_bad_body_is_refused(cshub):   # noqa: F811
    import sequences
    seq_id, (blank, _s, _qc), df = _block(cshub)
    assert _progress(cshub, blank, "GC2_R999999", "x")[0] == 409
    assert _progress(cshub, blank, df, {"a": 1})[0] == 400
    assert _progress(cshub, 99999, df, "x")[0] == 404
    assert sequences.view(seq_id, db=cshub.db)["progress"] is None


# ── Ryan: "step 5.1 stretches past the screen when it gets the sequence back" ───
def _rows_60():
    rows = [{"Vial": "1", "SampleName": "Blank"}, {"Vial": "2", "SampleName": "AF26"}]
    rows += [{"Vial": str(i), "SampleName": str(42097 + i)} for i in range(3, 61)]
    return [dict(r, **{"C%d" % c: "" for c in range(20)}) for r in rows]


def test_a_read_table_says_its_rows_in_one_line_and_never_the_qc_name(hub):
    req = _accepted(hub)
    cs_control.report("gc2", req["id"], {
        "state": "done", "detail": "ChemStation's sequence table holds 60 rows.",
        "result": {"rows": _rows_60(), "count": 60, "missing_columns": [],
                   "columns": {"Vial": 3, "SampleName": -40, **{"C%d" % c: 0 for c in range(20)}}}},
        db=hub.db)
    s1 = _view(hub)["steps"][0]
    assert s1["summary"].startswith("60 rows read: vial 1 Blank, vial 2 ")
    assert "then 58 samples" in s1["summary"] and "22 columns" in s1["summary"]
    assert "AF26" not in s1["summary"]


def test_the_summary_names_the_qc_sample_as_the_qc_sample():
    import run_setup_rules as rsr
    rows = [{"Vial": "1", "SampleName": "Blank"}, {"Vial": "2", "SampleName": "AF26"},
            {"Vial": "3", "SampleName": "42100"}, {"Vial": "4", "SampleName": "blank"}]
    s = rsr.table_summary(rows, "AF26", 3, "read")
    assert s == ("4 rows read: vial 1 Blank, vial 2 the QC sample, then 1 sample and 1 blank. "
                 "Every column read (3 columns); nothing was changed.")
    s = rsr.table_summary(rows[:2], "AF26", 3, "written")
    assert s == "2 rows written and read back: vial 1 Blank, vial 2 the QC sample."
    assert rsr.table_summary([], "AF26", 3, "read") is None
