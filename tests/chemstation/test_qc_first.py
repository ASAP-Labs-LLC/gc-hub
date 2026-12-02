"""Plan §3.9 "A QC before every sample": an insert, remove or move that leaves
a waiting sample with no QC run before it is refused (409 qc-first), checked
only for samples the edit added or moved, or that lost their QC through it
(an unrelated edit is never blocked by an older state); only blanks and tests
may be inserted at the front; QC-only inserts (Put back in the queue) obey it."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence, qc_row  # noqa: F401

import cs_status
import cs_store
import qc_check
import sequences

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1183", "kind": "sample", "vial": 3}]


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(cs_status, "alert", lambda *a, **k: None)

    def lem_down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", lem_down)


def _reason(fn, *a, **k):
    with pytest.raises(cs_status.Refused) as exc:
        fn(*a, **k)
    return exc.value.reason


def _insert(cshub, seq_id, rows, **where):
    return sequences.edit_runs(seq_id, {"insert": dict({"rows": rows}, **where)}, by="Ryan",
                               db=cshub.db)


def _waiting_names(cshub, seq_id):
    rows = sorted(cs_store.runs.list_for(seq_id, db=cshub.db), key=lambda r: r["position"])
    return [r["name"] for r in rows if r["state"] == "waiting"]


def test_only_a_blank_or_a_test_goes_at_the_front(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    for kind in ("sample", "qc", "cal"):
        assert _reason(_insert, cshub, seq_id, [{"name": "X1", "kind": kind}], front=True) == "front"
    _insert(cshub, seq_id, [{"name": "Blank", "kind": "blank"}], front=True)
    _insert(cshub, seq_id, [{"name": "T1", "kind": "test"}], front=True)
    assert _waiting_names(cshub, seq_id)[:2] == ["Blank", "T1"] or \
        _waiting_names(cshub, seq_id)[:2] == ["T1", "Blank"]


def test_a_sample_inserted_before_every_qc_is_refused(cshub):
    cshub.ready()
    seq_id, (blank, qc, s1) = make_sequence(cshub.db, ROWS)
    before = _waiting_names(cshub, seq_id)
    assert _reason(_insert, cshub, seq_id, [{"name": "26-2000", "kind": "sample"}],
                   after=blank) == "qc-first"
    assert _waiting_names(cshub, seq_id) == before                       # rolled back
    _insert(cshub, seq_id, [{"name": "26-2000", "kind": "sample"}], after=qc)
    _insert(cshub, seq_id, [{"name": "26-2001", "kind": "sample"}])      # at the end
    assert _waiting_names(cshub, seq_id) == ["Blank", "AF26", "26-2000", "26-1183", "26-2001"]


def test_an_older_state_never_blocks_an_unrelated_edit(cshub):
    """A sample already without a QC before it (an older sequence) blocks only
    edits that add or move such a sample, or take a sample's QC away."""
    cshub.ready()
    seq_id, (old, qc, s2, s3) = make_sequence(cshub.db, [
        {"name": "26-0001", "kind": "sample", "vial": 5}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1183", "kind": "sample", "vial": 3}, {"name": "26-1184", "kind": "sample", "vial": 4}])
    sequences.edit_runs(seq_id, {"remove": [s3]}, by="Ryan", db=cshub.db)      # 26-0001 untouched
    _insert(cshub, seq_id, [{"name": "26-1185", "kind": "sample"}])             # at the end
    new = next(r["id"] for r in cs_store.runs.list_for(seq_id, db=cshub.db)
               if r["name"] == "26-1185")
    sequences.edit_runs(seq_id, {"move": [old, qc, s2, new]}, by="Ryan", db=cshub.db)  # same order
    assert _reason(sequences.edit_runs, seq_id, {"move": [new, old, qc, s2]}, by="Ryan",
                   db=cshub.db) == "qc-first"                                    # 26-1185 moved up
    sequences.edit_runs(seq_id, {"move": [qc, s2, old, new]}, by="Ryan", db=cshub.db)  # fixes 26-0001
    assert _reason(sequences.edit_runs, seq_id, {"remove": [qc]}, by="Ryan", db=cshub.db) == "qc-first"


def test_put_back_into_a_carrier_without_a_qc_is_refused(cshub):
    cshub.ready()
    before = cshub.final_sample("gc2", "26-1183", "2026-12-01 09:30:00")
    failed = cshub.final_sample("gc2", "AF26", "2026-12-01 10:00:00", qc_row(fail="FBP"))
    assert qc_check.on_final(failed, db=cshub.db)["outcome"] == "fail"       # QC only is on
    v = qc_check.run_calibration("gc2", blank_first=False, by="Ryan", db=cshub.db)
    assert v["sequence"]["qc_only_carrier"] == 1
    with pytest.raises(cs_status.Refused) as exc:
        qc_check.requeue("gc2", sample_ids=[before], by="Ryan", db=cshub.db)
    assert exc.value.reason == "qc-first"
    assert exc.value.message == "Run a QC batch first: the samples go back after it."
    assert _waiting_names(cshub, v["sequence"]["id"]) == ["CAL D2887"]
    qc_check.run_qc("gc2", count=1, by="Ryan", db=cshub.db)
    out = qc_check.requeue("gc2", sample_ids=[before], by="Ryan", db=cshub.db)
    assert [r["name"] for r in out["runs"] if r["state"] == "waiting"] == ["CAL D2887", "AF26", "26-1183"]


def test_check_qc_first_needs_only_the_two_lists():
    """Lane H re-review: an added sample is never in the 'before' list, so it is
    always checked; the redundant ``added=`` parameter is gone (an inserted
    sample without a QC before it stays refused:
    test_a_sample_inserted_before_every_qc_is_refused)."""
    import inspect
    assert list(inspect.signature(sequences.check_qc_first).parameters) == ["before", "after"]
