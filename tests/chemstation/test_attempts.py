"""Plan §3.9 "Attempts" (lane H review): a run's verdict is the verdict of its
CURRENT attempt's sample. ``retry`` clears ``sample_id`` and ``data_file`` (a
new name on the next go), and the gate, the view and every QC check read only
the current attempt's verdict, so an old attempt's pass never lets a sample
through."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence, qc_row, utcnow  # noqa: F401

import cs_status
import cs_store
import qc_check
import sequences
import store

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1183", "kind": "sample", "vial": 3}]


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert", lambda iid, event, facts, **k: seen.append(event))

    def lem_down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", lem_down)
    return seen


def _ask(cshub, seq_id):
    return sequences.next_for_agent("gc2", seq_id, restarted=False, status=None, db=cshub.db,
                                    now=utcnow())[1]


def _judged(cshub, run_id, dt, fail=None):
    sid = cshub.final_sample("gc2", "AF26", dt, qc_row(fail=fail))
    cs_store.runs.update(run_id, sample_id=sid, db=cshub.db)
    return qc_check.on_final(sid, db=cshub.db)


def _unknown_qc_that_passed(cshub):
    """The review's sequence: the QC's start was unknown, its CDF still came,
    linked and passed; a person then chose Retry."""
    cshub.ready()
    seq_id, (b, q, s) = make_sequence(cshub.db, ROWS)
    cs_store.runs.update(b, state="ended", attempt=1, data_file=f"GC2_R{b:06d}",
                         started_at=store.now_iso(), ended_at=store.now_iso(), db=cshub.db)
    cs_store.runs.update(q, state="unknown", attempt=1, data_file=f"GC2_R{q:06d}",
                         started_at=store.now_iso(), ended_at=store.now_iso(), db=cshub.db)
    cs_store.sequences.update(seq_id, state="paused", pause_reason="unknown", db=cshub.db)
    assert _judged(cshub, q, "2026-12-01 10:00:00")["outcome"] == "pass"
    sequences.resolve_run(seq_id, q, action="retry", by="Ryan", db=cshub.db)
    return seq_id, q, s


def test_retry_clears_the_link_and_the_data_file(cshub):
    seq_id, q, _s = _unknown_qc_that_passed(cshub)
    run = cs_store.runs.get(q, db=cshub.db)
    assert run["state"] == "waiting" and run["sample_id"] is None and run["data_file"] is None
    assert run["attempt"] == 1
    v = sequences.view(seq_id, db=cshub.db)
    assert next(r for r in v["runs"] if r["id"] == q)["verdict"] is None


def test_a_retried_qc_waits_for_its_own_verdict(cshub):
    seq_id, q, s = _unknown_qc_that_passed(cshub)
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    go = _ask(cshub, seq_id)
    assert go["run"]["id"] == q and go["run"]["data_file"] == f"GC2_R{q:06d}_2"
    sequences.report_run("gc2", q, {"state": "ended", "data_file": go["run"]["data_file"],
                                    "at": "2026-12-01T11:00:00"}, db=cshub.db)
    held = _ask(cshub, seq_id)
    assert (held["decision"], held["reason"]) == ("hold", "waiting-qc")     # attempt 1's pass is gone
    assert _judged(cshub, q, "2026-12-01 11:00:00")["outcome"] == "pass"
    nxt = _ask(cshub, seq_id)
    assert nxt["decision"] == "go" and nxt["run"]["id"] == s


def test_a_failed_attempt_2_is_a_fail_whatever_attempt_1_said(cshub):
    seq_id, q, _s = _unknown_qc_that_passed(cshub)
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    go = _ask(cshub, seq_id)
    sequences.report_run("gc2", q, {"state": "ended", "data_file": go["run"]["data_file"],
                                    "at": "2026-12-01T11:00:00"}, db=cshub.db)
    assert _judged(cshub, q, "2026-12-01 11:00:00", fail="FBP")["outcome"] == "fail"
    assert _ask(cshub, seq_id)["reason"] in ("paused", "qc-only")
    assert cs_store.cs_instrument.get("gc2", db=cshub.db)["qc_only"] is not None
