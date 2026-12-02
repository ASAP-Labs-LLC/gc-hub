"""Spec §7 drafts: one per GC, vials assigned (typed vials pinned), the checks
(no side effects), view of a draft and of an active sequence."""
from __future__ import annotations

import pytest

from lane_h_helpers import METHOD, cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences

ROWS = [{"name": "Blank", "kind": "blank"}, {"name": "AF26", "kind": "qc"},
        {"name": "26-1183", "kind": "sample"}, {"name": "26-1184", "kind": "sample", "vial": 7}]


def test_refused_is_the_shared_class():
    assert sequences.Refused is cs_status.Refused


def test_save_draft_assigns_vials(cshub):
    cshub.save_settings()
    v = sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert v["sequence"]["state"] == "draft" and v["sequence"]["method"] == METHOD
    assert [(r["name"], r["vial"], r["vial_pinned"]) for r in v["runs"]] == [
        ("Blank", 1, 0), ("AF26", 2, 0), ("26-1183", 3, 0), ("26-1184", 7, 1)]
    assert v["gate"] is None and v["eta"]["finish_at"]
    assert v["rack"] == {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100}


def test_one_draft_per_gc_replaced_on_save(cshub):
    a = sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    b = sequences.save_draft("gc2", runs=ROWS[:2], method=None, by="Ryan", db=cshub.db)
    assert a["sequence"]["id"] == b["sequence"]["id"] and len(b["runs"]) == 2
    assert b["sequence"]["method"] is None


@pytest.mark.parametrize("runs", [
    "Blank", [{"name": "x", "kind": "customer"}], [{"name": "x", "kind": "sample", "vial": "3"}],
    [{"name": 5, "kind": "sample"}], [{"name": "x" * 101, "kind": "sample"}],
    [{"name": "x", "kind": "sample", "vial": True}], ["x"],
    [{"name": f"S{i}", "kind": "sample"} for i in range(201)]])
def test_bad_rows_are_400(cshub, runs):
    with pytest.raises(cs_status.BadRequest):
        sequences.save_draft("gc2", runs=runs, method=METHOD, by="t", db=cshub.db)


def test_unknown_instrument_is_404(cshub):
    with pytest.raises(cs_status.NotFound):
        sequences.save_draft("nope", runs=ROWS, method=METHOD, by="t", db=cshub.db)


def test_discard(cshub):
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="t", db=cshub.db)
    sequences.discard_draft("gc2", by="t", db=cshub.db)
    assert cs_store.sequences.draft_for("gc2", db=cshub.db) is None
    with pytest.raises(cs_status.NotFound):
        sequences.discard_draft("gc2", by="t", db=cshub.db)


def test_check_has_no_side_effects_and_names_problems(cshub):
    out = sequences.check("gc2", runs=ROWS, method=METHOD, db=cshub.db)
    assert out["ok"] is False and out["errors"]                    # no inventory yet
    assert cs_store.sequences.draft_for("gc2", db=cshub.db) is None
    cs_store.inventory.replace("gc2", [METHOD], seen_at="2026-12-01T00:00:00+00:00", db=cshub.db)
    out = sequences.check("gc2", runs=ROWS, method=METHOD, db=cshub.db)
    assert out["ok"] is True and out["method"] == METHOD and out["tray_size"] == 100
    clash = sequences.check("gc2", runs=ROWS + [{"name": "26-1185", "kind": "sample", "vial": 7}],
                            method=METHOD, db=cshub.db)
    assert clash["ok"] is False


def test_check_notes_a_lab_id_already_run(cshub):
    cs_store.inventory.replace("gc2", [METHOD], seen_at="2026-12-01T00:00:00+00:00", db=cshub.db)
    cshub.final_sample("gc1", "26-1183", "2026-11-30 10:00:00")
    out = sequences.check("gc2", runs=ROWS, method=METHOD, db=cshub.db)
    assert out["ok"] is True and "Ran on" in str(out["notes"])


def test_the_method_defaults_to_the_settings(cshub):
    cshub.save_settings()
    cs_store.inventory.replace("gc2", [METHOD], seen_at="2026-12-01T00:00:00+00:00", db=cshub.db)
    assert sequences.check("gc2", runs=ROWS, method=None, db=cshub.db)["method"] == METHOD


def test_view_of_an_active_sequence_has_the_gate(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS[:3])
    v = sequences.view(seq_id, db=cshub.db, now=utcnow())
    assert v["gate"]["decision"] == "go" and v["gate"]["reason"] == "go"
    assert v["gate"]["run_id"] == v["runs"][0]["id"]
    assert v["runs"][1]["verdict"] is None and v["eta"] is not None
    assert cs_store.runs.get(v["runs"][0]["id"], db=cshub.db)["state"] == "waiting"   # read-only


def test_view_unknown_is_404(cshub):
    with pytest.raises(cs_status.NotFound):
        sequences.view(999999, db=cshub.db)
