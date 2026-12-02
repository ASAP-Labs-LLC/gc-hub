"""Spec §7, §10 ways out: pause/resume/cancel (typed name), insert/remove/move
with vials frozen (inserts use sequence_rules.vial_for_insert), leased runs
not removable or movable while the agent is silent, and the resolve actions;
a QC is never passed by hand."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import qc_check
import sequences
import store

# A QC before the samples, as every started sequence has (plan §3.9: check_runs).
ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1183", "kind": "sample", "vial": 3}, {"name": "26-1184", "kind": "sample", "vial": 4}]
QC_FIRST = "Keep a QC before the samples: this would leave a sample with no QC before it."


def _reason(fn, *a, **k):
    with pytest.raises(cs_status.Refused) as exc:
        fn(*a, **k)
    return exc.value.reason


def test_pause_resume(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    v = sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)
    assert v["sequence"]["state"] == "paused" and v["sequence"]["paused_by"] == "Ryan"
    sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)          # idempotent
    v = sequences.resume(seq_id, by="Ryan", db=cshub.db)
    assert v["sequence"]["state"] == "running" and v["sequence"]["pause_reason"] is None
    assert [r["op"] for r in cs_store.requests.list_for("gc2", db=cshub.db)] == ["wake"]
    assert _reason(sequences.resume, seq_id, by="Ryan", db=cshub.db) == "not-paused"


def test_cancel_needs_the_typed_name(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    assert _reason(sequences.cancel, seq_id, by="Ryan", confirm="GC-1", db=cshub.db) == "confirm"
    v = sequences.cancel(seq_id, by="Ryan", confirm=" gc-2", db=cshub.db)
    assert v["sequence"]["state"] == "cancelled" and v["gate"]["decision"] == "stop"
    assert _reason(sequences.cancel, seq_id, by="Ryan", confirm="GC-2", db=cshub.db) == "not-active"


def test_insert_uses_frozen_vials(cshub):
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS)
    v = sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "26-1185", "kind": "sample"}]}},
                            by="Ryan", db=cshub.db)
    new = v["runs"][-1]
    assert new["name"] == "26-1185" and new["vial"] == 5 and new["position"] == 5
    v = sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "AF26", "kind": "qc"}],
                                                "after": ids[0]}}, by="Ryan", db=cshub.db)
    assert [r["name"] for r in v["runs"]][:2] == ["Blank", "AF26"] and v["runs"][1]["vial"] == 2
    assert _reason(sequences.edit_runs, seq_id,
                   {"insert": {"rows": [{"name": "26-1186", "kind": "sample", "vial": 3}]}},
                   by="Ryan", db=cshub.db) == "vial"
    # plan §3.9: a customer sample never sits in the QC (or blank, or CAL) vial
    for vial in (1, 2, 100):
        assert _reason(sequences.edit_runs, seq_id,
                       {"insert": {"rows": [{"name": "26-1186", "kind": "sample", "vial": vial}]}},
                       by="Ryan", db=cshub.db) == "reserved"
    with pytest.raises(cs_status.BadRequest):
        sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "bad'name", "kind": "sample"}]}},
                            by="Ryan", db=cshub.db)


def test_a_removed_runs_vial_never_goes_to_a_new_run(cshub):
    """Lane U review (safety): Remove leaves the run's tube in the tray (the
    run page's Remove dialog says so), so its vial is still used: a new run
    never takes it, and a vial typed onto it is refused."""
    cshub.ready()
    seq_id, (_blank, _qc, s1, _s2) = make_sequence(cshub.db, ROWS)
    sequences.edit_runs(seq_id, {"remove": [s1]}, by="Ryan", db=cshub.db)
    v = sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "26-1185", "kind": "sample"}]}},
                            by="Ryan", db=cshub.db)
    new = next(r for r in v["runs"] if r["name"] == "26-1185")
    assert new["vial"] == 5                                    # not 3: 26-1183's tube is still there
    assert _reason(sequences.edit_runs, seq_id,
                   {"insert": {"rows": [{"name": "26-1186", "kind": "sample", "vial": 3}]}},
                   by="Ryan", db=cshub.db) == "vial"


def test_remove_and_move_never_move_a_vial(cshub):
    cshub.ready()
    seq_id, (blank, qc, s1, s2) = make_sequence(cshub.db, ROWS)
    sequences.edit_runs(seq_id, {"remove": [s1]}, by="Ryan", db=cshub.db)
    v = sequences.edit_runs(seq_id, {"move": [qc, s2, blank]}, by="Ryan", db=cshub.db)
    by_id = {r["id"]: r for r in v["runs"]}
    assert by_id[s1]["state"] == "removed"
    assert {by_id[i]["vial"] for i in (blank, s2, qc)} == {1, 4, 2}
    assert [r["id"] for r in sorted(v["runs"], key=lambda r: r["position"])
            if r["state"] == "waiting"] == [qc, s2, blank]
    with pytest.raises(cs_status.BadRequest):
        sequences.edit_runs(seq_id, {"move": [qc, s2]}, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        sequences.edit_runs(seq_id, {"remove": [s2], "move": [s2]}, by="Ryan", db=cshub.db)


def test_a_sample_keeps_a_qc_before_it(cshub):
    """Plan §3.9: a remove or move that leaves a waiting sample with no QC run
    before it is refused (409 qc-first), and nothing changes."""
    cshub.ready()
    seq_id, (blank, qc, s1, s2) = make_sequence(cshub.db, ROWS)
    with pytest.raises(cs_status.Refused) as exc:
        sequences.edit_runs(seq_id, {"remove": [qc]}, by="Ryan", db=cshub.db)
    assert exc.value.reason == "qc-first" and exc.value.message == QC_FIRST
    assert _reason(sequences.edit_runs, seq_id, {"move": [blank, s1, qc, s2]}, by="Ryan",
                   db=cshub.db) == "qc-first"
    rows = {r["id"]: r for r in cs_store.runs.list_for(seq_id, db=cshub.db)}
    assert rows[qc]["state"] == "waiting"
    assert [r for r in sorted(rows, key=lambda i: rows[i]["position"])] == [blank, qc, s1, s2]
    # a QC that already ran still counts: the waiting QC may go once one ran before it
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000777",
                         ended_at=store.now_iso(), db=cshub.db)
    v = sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "AF26", "kind": "qc"}],
                                                "after": s1}}, by="Ryan", db=cshub.db)
    qc2 = next(r["id"] for r in v["runs"] if r["kind"] == "qc" and r["id"] != qc)
    sequences.edit_runs(seq_id, {"remove": [qc2]}, by="Ryan", db=cshub.db)
    # moving a sample above every QC is refused; a blank may go anywhere
    seq2, (b2, q2, x1, x2) = make_sequence(cshub.db, ROWS, iid="gc1")
    assert _reason(sequences.edit_runs, seq2, {"move": [x1, b2, q2, x2]}, by="Ryan",
                   db=cshub.db) == "qc-first"
    sequences.edit_runs(seq2, {"move": [q2, x1, x2, b2]}, by="Ryan", db=cshub.db)


def test_only_waiting_runs_are_removed(cshub):
    cshub.ready()
    seq_id, (blank, *_r) = make_sequence(cshub.db, ROWS)
    cs_store.runs.update(blank, state="ended", db=cshub.db)
    assert _reason(sequences.edit_runs, seq_id, {"remove": [blank]}, by="Ryan",
                   db=cshub.db) == "not-waiting"


def test_leased_runs_stay_while_the_agent_is_silent(cshub):
    cshub.ready()
    seq_id, (blank, qc, s1, s2) = make_sequence(cshub.db, ROWS)
    body = sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)[1]
    assert [r["id"] for r in body["lease"]] == [qc]          # the lease stops after the QC
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
                     (store._ts(utcnow() - timedelta(minutes=10)),))
    assert _reason(sequences.edit_runs, seq_id, {"remove": [qc]}, by="Ryan", db=cshub.db) == "leased"
    assert _reason(sequences.edit_runs, seq_id, {"move": [s1, qc, s2]}, by="Ryan",
                   db=cshub.db) == "leased"
    sequences.edit_runs(seq_id, {"remove": [s2]}, by="Ryan", db=cshub.db)    # not leased
    sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "26-1190", "kind": "sample"}]}},
                        by="Ryan", db=cshub.db)
    assert sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)["sequence"]["state"] == "paused"


def _problem(cshub, state="failed", kind="sample"):
    cshub.ready()
    rows = [{"name": "26-1183" if kind == "sample" else "AF26", "kind": kind, "vial": 3},
            {"name": "26-1184", "kind": "sample", "vial": 4}]
    seq_id, (r1, r2) = make_sequence(cshub.db, rows)
    cs_store.runs.update(r1, state=state, attempt=1, data_file="GC2_R000123",
                         ended_at=store.now_iso(), db=cshub.db)
    cs_store.sequences.update(seq_id, state="paused", pause_reason=state, db=cshub.db)
    return seq_id, r1, r2


def test_retry_puts_the_run_back_first(cshub):
    seq_id, r1, r2 = _problem(cshub)
    v = sequences.resolve_run(seq_id, r1, action="retry", by="Ryan", db=cshub.db)
    run = next(r for r in v["runs"] if r["id"] == r1)
    assert run["state"] == "waiting" and run["resolution"] is None and run["vial"] == 3
    waiting = [r["id"] for r in sorted(v["runs"], key=lambda r: r["position"]) if r["state"] == "waiting"]
    assert waiting == [r1, r2]
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    body = sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db)[1]
    assert body["run"]["id"] == r1 and body["run"]["data_file"].endswith("_2")


def test_skip(cshub):
    seq_id, r1, _r2 = _problem(cshub)
    v = sequences.resolve_run(seq_id, r1, action="skip", by="Ryan", db=cshub.db)
    assert next(r for r in v["runs"] if r["id"] == r1)["state"] == "skipped"


def test_ran(cshub):
    seq_id, r1, _r2 = _problem(cshub, state="unknown")
    v = sequences.resolve_run(seq_id, r1, action="ran", by="Ryan", db=cshub.db)
    run = next(r for r in v["runs"] if r["id"] == r1)
    assert (run["state"], run["resolution"]) == ("ended", "ran")


def test_a_qc_run_cannot_be_skipped(cshub):
    """Plan §3.9: skip on a QC run is refused (409 qc-skip), whatever its state."""
    seq_id, r1, _r2 = _problem(cshub, state="failed", kind="qc")
    with pytest.raises(cs_status.Refused) as exc:
        sequences.resolve_run(seq_id, r1, action="skip", by="Ryan", db=cshub.db)
    assert exc.value.reason == "qc-skip"
    assert exc.value.message == "A QC run can't be skipped: re-run it, or treat it as failed."
    assert cs_store.runs.get(r1, db=cshub.db)["state"] == "failed"


def test_an_ended_qc_without_a_verdict_cannot_be_skipped(cshub):
    seq_id, qc, _s1 = _qc_without_verdict(cshub)
    assert _reason(sequences.resolve_run, seq_id, qc, action="skip", by="Ryan",
                   db=cshub.db) == "qc-skip"


def test_ran_only_for_an_unknown_run(cshub):
    seq_id, r1, _r2 = _problem(cshub, state="failed")
    assert _reason(sequences.resolve_run, seq_id, r1, action="ran", by="Ryan", db=cshub.db) == "action"


def test_a_qc_marked_ran_still_waits_for_its_verdict(cshub):
    seq_id, r1, _r2 = _problem(cshub, state="unknown", kind="qc")
    v = sequences.resolve_run(seq_id, r1, action="ran", by="Ryan", db=cshub.db)
    assert next(r for r in v["runs"] if r["id"] == r1)["resolution"] is None
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    assert sequences.view(seq_id, db=cshub.db)["gate"]["reason"] == "waiting-qc"


def _qc_without_verdict(cshub):
    cshub.ready()
    seq_id, (qc, s1) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                {"name": "26-1183", "kind": "sample", "vial": 3}])
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000321",
                         ended_at=store.now_iso(), db=cshub.db)
    return seq_id, qc, s1


def test_rerun_qc(cshub):
    seq_id, qc, s1 = _qc_without_verdict(cshub)
    v = sequences.resolve_run(seq_id, qc, action="rerun-qc", by="Ryan", db=cshub.db)
    old = next(r for r in v["runs"] if r["id"] == qc)
    assert old["resolution"] == "rerun-qc"
    waiting = [r for r in sorted(v["runs"], key=lambda r: r["position"]) if r["state"] == "waiting"]
    assert waiting[0]["kind"] == "qc" and waiting[0]["vial"] == 2 and waiting[1]["id"] == s1


def test_treat_as_failed(cshub):
    seq_id, qc, _s1 = _qc_without_verdict(cshub)
    sequences.resolve_run(seq_id, qc, action="treat-as-failed", by="Ryan", db=cshub.db)
    inst = cs_store.cs_instrument.get("gc2", db=cshub.db)
    assert inst["qc_only"]["by"] == "Ryan"
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "qc-failed"
    kinds = [e["kind"] for e in store.instrument_events.list("gc2", db=cshub.db)]
    assert "qc_failed" in kinds and "qc_only_started" in kinds and "run_resolved" in kinds


@pytest.mark.parametrize("action", sequences.RESOLVE_ACTIONS)
def test_no_action_passes_a_qc(cshub, action):
    seq_id, qc, _s1 = _qc_without_verdict(cshub)
    try:
        sequences.resolve_run(seq_id, qc, action=action, by="Ryan", db=cshub.db)
    except cs_status.Refused:
        pass
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM qc_verdicts WHERE outcome='pass'").fetchone()[0] == 0
    v = sequences.view(seq_id, db=cshub.db)
    assert next(r for r in v["runs"] if r["id"] == qc)["verdict"] is None


def test_bad_actions(cshub):
    seq_id, r1, _r2 = _problem(cshub)
    with pytest.raises(cs_status.BadRequest):
        sequences.resolve_run(seq_id, r1, action="pass-it", by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.NotFound):
        sequences.resolve_run(seq_id, 999999, action="skip", by="Ryan", db=cshub.db)


def test_start_qc_only_by_a_person(cshub):
    with pytest.raises(cs_status.BadRequest):
        qc_check.start_qc_only("gc2", by="Ryan", reason=" ", db=cshub.db)
    assert qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db) is True
    assert qc_check.start_qc_only("gc2", by="Ryan", reason="drift", db=cshub.db) is False
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"]["reason"] == "drift"


def test_treat_as_failed_notes_the_samples_before_it(cshub):
    """Lane H review: treat-as-failed writes the same 'ran before a failed QC'
    review notes as a judged fail (spec §9), from the QC's start time."""
    from datetime import datetime, timezone
    cshub.ready()
    before = cshub.final_sample("gc2", "26-1183", "2026-12-01 09:30:00")
    later = cshub.final_sample("gc2", "26-1190", "2026-12-01 10:30:00")
    seq_id, (qc, _s1) = make_sequence(cshub.db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                                 {"name": "26-1185", "kind": "sample", "vial": 3}])
    started = datetime(2026, 12, 1, 10, 0, 0).astimezone(timezone.utc)      # hub-local 10:00
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000321",
                         started_at=store._ts(started), ended_at=store.now_iso(), db=cshub.db)
    sequences.resolve_run(seq_id, qc, action="treat-as-failed", by="Ryan", db=cshub.db)
    assert store.samples.get(before, db=cshub.db)["review_note"] == \
        "ran before a failed QC (2026-12-01 10:00)"
    assert store.samples.get(later, db=cshub.db)["review_note"] is None
