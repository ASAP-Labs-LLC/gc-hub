"""v9.5.2: a sequence start, in stages, on the Run page and the GC's card.

Ryan's first hub sequence on GC-2: "it took forever to start and that needs a loading
bar too". The hub took about 7 s; ChemStation then waited about 3 min for the GC to be
ready, and the page said nothing useful. The view's ``start_stage``:
1 "Sent to GC-2's computer", 2 "Writing the block to ChemStation (n of m)", 3 "Read
back and checked", 4 "Started: ChemStation is getting the GC ready", 5 "Injected vial
N at h:mm"; a refusal is stage 0 with its words and its action; past twice a stage's
usual time, "Taking longer than usual: <what ChemStation shows>"."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences

LOG_BLOCK = {"service": "log", "bridge": "ok", "acq_status": "NOTREADY", "sequence_on": 1}


def _go(cshub):
    cshub.ready()
    rows = [{"name": "Blank", "kind": "blank", "vial": 1},
            {"name": "26-1183", "kind": "sample", "vial": 3},
            {"name": "AF26", "kind": "qc", "vial": 2}]
    seq_id, ids = make_sequence(cshub.db, rows)
    t0 = utcnow()
    go = sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db, now=t0)[1]
    return seq_id, ids, go["run"]["data_file"], t0


def _stage(cshub, seq_id, now):
    return sequences.view(seq_id, db=cshub.db, now=now)["start_stage"]


def test_1_sent_to_the_gcs_computer(cshub):   # noqa: F811
    seq_id, _ids, _df, t0 = _go(cshub)
    s = _stage(cshub, seq_id, t0 + timedelta(seconds=12))
    assert s["n"] == 1 and s["text"] == "Sent to GC-2's computer"
    assert s["since_s"] == pytest.approx(12, abs=1) and s["slow"] is None
    s = _stage(cshub, seq_id, t0 + timedelta(seconds=200))
    assert s["slow"] == "Taking longer than usual: GC-2's computer hasn't taken it yet"


def test_2_and_3_writing_the_block_then_read_back(cshub):   # noqa: F811
    seq_id, (blank, _s, _q), df, t0 = _go(cshub)
    sequences.report_run("gc2", blank, {"state": "progress", "data_file": df,
                                        "progress": "Writing the hub's block: row 2 of 3"},
                         db=cshub.db, now=t0 + timedelta(seconds=3))
    s = _stage(cshub, seq_id, t0 + timedelta(seconds=4))
    assert (s["n"], s["text"]) == (2, "Writing the block to ChemStation (2 of 3)")
    sequences.report_run("gc2", blank, {"state": "progress", "data_file": df,
                                        "progress": "Reading it back: row 3 of 3"},
                         db=cshub.db, now=t0 + timedelta(seconds=6))
    s = _stage(cshub, seq_id, t0 + timedelta(seconds=7))
    assert (s["n"], s["text"]) == (3, "Read back and checked")


def test_4_started_getting_the_gc_ready_says_what_chemstation_shows(cshub):   # noqa: F811
    seq_id, (blank, _s, _q), df, t0 = _go(cshub)
    t1 = t0 + timedelta(seconds=7)
    sequences.report_run("gc2", blank, {"state": "started", "data_file": df}, db=cshub.db, now=t1)
    cshub.heartbeat("gc2", block=LOG_BLOCK)
    s = _stage(cshub, seq_id, t1 + timedelta(seconds=130))
    assert (s["n"], s["text"]) == (4, "Started: ChemStation is getting the GC ready")
    assert s["since_s"] == pytest.approx(130, abs=1) and s["slow"] is None
    s = _stage(cshub, seq_id, t1 + timedelta(minutes=9))
    assert s["slow"] == "Taking longer than usual: ChemStation shows Not Ready"


def test_5_injected(cshub):   # noqa: F811
    seq_id, (blank, _s, _q), df, t0 = _go(cshub)
    sequences.report_run("gc2", blank, {"state": "started", "data_file": df}, db=cshub.db,
                         now=t0 + timedelta(seconds=7))
    t2 = t0 + timedelta(minutes=3, seconds=15)
    sequences.report_run("gc2", blank, {"state": "running", "data_file": df}, db=cshub.db, now=t2)
    s = _stage(cshub, seq_id, t2 + timedelta(seconds=5))
    assert s["n"] == 5 and s["text"] == "Injected vial 1 at " + cs_status.to_local(t2)[11:16]


def test_0_a_refusal_with_its_action(cshub):   # noqa: F811
    seq_id, (blank, _s, _q), df, t0 = _go(cshub)
    sequences.report_run("gc2", blank, {
        "state": "refused", "data_file": df, "error": "x",
        "table": {"count": 60, "first": ["Blank", "AF26", "42100"], "seq_on": False}},
        db=cshub.db, now=t0 + timedelta(seconds=3))
    s = _stage(cshub, seq_id, t0 + timedelta(seconds=5))
    assert s["n"] == 0 and s["action"] == "empty-table"
    assert s["text"].startswith("ChemStation's sequence table still holds a sequence the hub "
                                "didn't write (60 rows: Blank, the QC sample, 42100 …)")


def test_the_gcs_card_gets_the_stage(cshub):   # noqa: F811
    seq_id, _ids, _df, _t0 = _go(cshub)
    cs_status.refresh_live(db=cshub.db)
    assert cs_status.live_summary()["gc2"]["start_stage"]["n"] == 1


def test_an_abort_waiting_for_the_autosampler_shows_on_the_sequence(cshub):   # noqa: F811
    import cs_control
    seq_id, _ids, _df, t0 = _go(cshub)
    req = cs_control.issue("gc2", "abort", {}, by="Ryan", db=cshub.db)
    cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db, now=t0)
    cs_control.report("gc2", req["id"], {
        "state": "accepted", "progress": "Stopping once the autosampler has put vial 1 back (0:40 left)"},
        db=cshub.db, now=t0 + timedelta(seconds=20))
    v = sequences.view(seq_id, db=cshub.db, now=t0 + timedelta(seconds=22))
    assert v["abort_words"]["text"] == "Stopping once the autosampler has put vial 1 back (0:40 left)"
    assert sequences.view(seq_id, db=cshub.db, now=t0 + timedelta(seconds=90))["abort_words"] is None
