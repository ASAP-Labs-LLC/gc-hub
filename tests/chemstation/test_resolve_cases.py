"""Lane U review: the run page offers exactly the resolve actions the hub
accepts. Each case of tests/fixtures/chemstation/resolve_cases.json (also run
by tests/js/run_view.test.js against GCRunView.runActions) is tried with every
action of sequences.RESOLVE_ACTIONS on a fresh sequence: the accepted ones
are the case's ``accepted``, and every action the page offers (``offered``) is
one of them: the page never offers what the hub refuses."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from lane_h_helpers import cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences
import store

CASES = json.loads((Path(__file__).resolve().parent.parent / "fixtures" / "chemstation" /
                    "resolve_cases.json").read_text(encoding="utf-8"))["cases"]
NAMES = {"qc": "AF26", "blank": "Blank", "cal": "D2887 Cal Std", "test": "Trial 1", "sample": "26-1183"}
VIALS = {"qc": 2, "blank": 1, "cal": 100, "test": 3, "sample": 3}


def _run_in(cshub, case) -> tuple[int, int]:
    seq_id, (rid, _after) = make_sequence(cshub.db, [
        {"name": NAMES[case["kind"]], "kind": case["kind"], "vial": VIALS[case["kind"]]},
        {"name": "26-1184", "kind": "sample", "vial": 4}])
    fields = {"state": case["state"], "attempt": 1, "data_file": f"GC2_R{rid:06d}",
              "resolution": case["resolution"]}
    if case["ended_minutes_ago"] is not None:
        fields["ended_at"] = store._ts(utcnow() - timedelta(minutes=case["ended_minutes_ago"]))
    if case["verdict"]:
        inj = f"2026-12-01 08:{rid // 60 % 60:02d}:{rid % 60:02d}"         # one QC sample per try
        sid = cshub.final_sample("gc2", "AF26", inj)
        cs_store.verdicts.add(sample_id=sid, revision=1, instrument_id="gc2", run_id=rid, qc_name="AF26",
                              injection_dt=inj, at=store.now_iso(), outcome=case["verdict"],
                              reason=None, cuts=[], limits={"source": "lem"}, first=True, db=cshub.db)
        fields["sample_id"] = sid
    cs_store.runs.update(rid, db=cshub.db, **fields)
    cs_store.sequences.update(seq_id, state="paused", pause_reason="person", db=cshub.db)
    return seq_id, rid


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_hub_accepts_exactly_the_actions_the_page_offers(cshub, case):
    cshub.ready()
    accepted = []
    for action in sequences.RESOLVE_ACTIONS:
        seq_id, rid = _run_in(cshub, case)
        try:
            sequences.resolve_run(seq_id, rid, action=action, by="Ryan", db=cshub.db)
            accepted.append(action)
        except cs_status.Refused:
            pass
        # one active sequence per GC: end this one before the next try
        cs_store.sequences.update(seq_id, state="cancelled", ended_at=store.now_iso(), db=cshub.db)
    assert sorted(accepted) == sorted(case["accepted"]), case["name"]
    assert set(case["offered"]) <= set(case["accepted"]), case["name"]
