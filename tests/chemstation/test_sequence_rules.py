"""sequence_rules (master plan §3.3). The vial cases are shared with
``tests/js/sequence_logic.test.js`` through
``tests/fixtures/chemstation/assign_vials_cases.json``."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import cs_rules
import sequence_rules
from sequence_rules import assign_vials

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "chemstation"
CASES = json.loads((FIXTURES / "assign_vials_cases.json").read_text(encoding="utf-8"))
SETTINGS = {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100}


def test_case_file_shape():
    assert len(CASES) >= 25
    names = [c["name"] for c in CASES]
    assert len(set(names)) == len(names)
    for case in CASES:
        assert set(case) == {"name", "settings", "rows", "expect"}
        assert set(case["settings"]) == {"tray_size", "blank_vial", "qc_vial", "cal_vial"}
        assert len(case["rows"]) == len(case["expect"])
        for row in case["rows"]:
            assert set(row) == {"kind", "vial", "name"}
        for exp in case["expect"]:
            assert set(exp) == {"vial", "pinned", "problem"}
            assert exp["problem"] in (None, "clash", "over-tray", "no-vial")


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_assign_vials_case(case):
    assert assign_vials(case["rows"], case["settings"]) == case["expect"]


def test_assign_vials_leaves_its_inputs_alone():
    rows = [{"kind": "sample", "vial": None, "name": "26-1001"}]
    settings = dict(SETTINGS)
    assign_vials(rows, settings)
    assert rows == [{"kind": "sample", "vial": None, "name": "26-1001"}]
    assert settings == SETTINGS


def test_constants():
    assert sequence_rules.RUN_KINDS == ("sample", "test", "qc", "blank", "cal")
    assert sequence_rules.REUSABLE == {"blank": "blank_vial", "qc": "qc_vial", "cal": "cal_vial"}
    assert sequence_rules.MAX_RUNS == 200
