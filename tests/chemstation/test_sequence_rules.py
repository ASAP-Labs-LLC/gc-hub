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


@pytest.mark.parametrize("kind,typed,used,expect", [
    ("sample", 7, {3, 4}, (7, None)),
    ("sample", 4, {3, 4}, (4, "clash")),
    ("sample", 101, set(), (101, "over-tray")),
    ("sample", 0, set(), (0, "over-tray")),
    ("blank", 1, {1, 3}, (1, None)),
    ("qc", 2, {2, 3}, (2, None)),
    ("cal", 100, {100}, (100, None)),
    ("blank", 2, {2}, (2, "clash")),
    ("qc", 5, {5}, (5, "clash")),
    ("sample", 2, {3}, (2, None)),
    ("blank", None, {1, 3, 4}, (1, None)),
    ("qc", None, {2}, (2, None)),
    ("cal", None, set(), (100, None)),
    ("sample", None, {3, 4, 6}, (5, None)),
    ("test", None, set(), (3, None)),
    ("sample", None, set(range(3, 100)), (None, "no-vial")),
])
def test_vial_for_insert(kind, typed, used, expect):
    assert sequence_rules.vial_for_insert(kind, typed, used, SETTINGS) == expect


def test_vial_for_insert_refuses_a_typed_vial_that_is_not_a_whole_number():
    for bad in ("5", 5.0, True):
        with pytest.raises(ValueError):
            sequence_rules.vial_for_insert("sample", bad, set(), SETTINGS)


@pytest.mark.parametrize("iid,run_id,attempt,name", [
    ("gc2", 417, 1, "GC2_R000417"),
    ("gc2", 417, 2, "GC2_R000417_2"),
    ("gc-2", 417, 1, "GC2_R000417"),
    ("gc1", 1, 1, "GC1_R000001"),
    ("gc_long_name_x", 5, 3, "GCLONGNA_R000005_3"),
    ("gc2", 1234567, 1, "GC2_R1234567"),
    ("gc2", 999999, 12, "GC2_R999999_12"),
])
def test_data_file_name(iid, run_id, attempt, name):
    assert sequence_rules.data_file_name(iid, run_id, attempt) == name
    assert cs_rules.valid_data_file(name)


@pytest.mark.parametrize("run_id,attempt", [(0, 1), (417, 0), (-1, 1), (417, True), ("417", 1),
                                            (10 ** 30, 1)])
def test_data_file_name_refuses(run_id, attempt):
    with pytest.raises(ValueError):
        sequence_rules.data_file_name("gc2", run_id, attempt)


@pytest.mark.parametrize("text,names", [
    ("26-1001", ["26-1001"]),
    ("26-1001\n26-1002\r\n26-1003\r26-1004", ["26-1001", "26-1002", "26-1003", "26-1004"]),
    ("26-1001, 26-1002;26-1003\t26-1004", ["26-1001", "26-1002", "26-1003", "26-1004"]),
    ("  26-1001  \n\n,,;\t\n 26-1002 ", ["26-1001", "26-1002"]),
    ("Blank\nAF26 1\n26-1001", ["Blank", "AF26 1", "26-1001"]),
    ("", []),
    (" \n\t ", []),
    (None, []),
])
def test_split_paste(text, names):
    assert sequence_rules.split_paste(text) == names


def _rows(*items):
    return [{"name": n, "vial": v, "kind": k} for n, v, k in items]


def test_parse_csv_one_lab_id_per_line():
    out = sequence_rules.parse_csv("26-1001\n26-1002\n26-1003\n")
    assert out == {"rows": _rows(("26-1001", None, None), ("26-1002", None, None),
                                 ("26-1003", None, None)), "errors": []}


def test_parse_csv_no_header_reads_only_the_first_cell():
    out = sequence_rules.parse_csv("26-1001,5,qc\n26-1002,x,y\n")
    assert out["rows"] == _rows(("26-1001", None, None), ("26-1002", None, None))
    assert out["errors"] == []


@pytest.mark.parametrize("header", ["Lab ID", "LabID", "lab_id", "SAMPLE ID", " Sample "])
def test_parse_csv_header_variants(header):
    out = sequence_rules.parse_csv(f"Customer,{header},Vial,Kind\nAcme,26-1001,7,sample\n"
                                   "Acme,AF26,,QC\n")
    assert out == {"rows": _rows(("26-1001", 7, "sample"), ("AF26", None, "qc")), "errors": []}


def test_parse_csv_header_without_vial_or_kind():
    out = sequence_rules.parse_csv("Lab ID\n26-1001\n26-1002\n")
    assert out["rows"] == _rows(("26-1001", None, None), ("26-1002", None, None))


def test_parse_csv_quoted_cells_and_bom():
    text = '﻿"Lab ID","Note","Vial"\r\n"26-1001","a, b ""quoted""",3\r\n' \
           '"26-1002","two\nlines",4\r\n'
    out = sequence_rules.parse_csv(text)
    assert out == {"rows": _rows(("26-1001", 3, None), ("26-1002", 4, None)), "errors": []}


def test_parse_csv_blank_lines_skipped():
    out = sequence_rules.parse_csv("\n\nLab ID,Vial\n\n26-1001,3\n , \n26-1002,\n\n")
    assert out == {"rows": _rows(("26-1001", 3, None), ("26-1002", None, None)), "errors": []}


def test_parse_csv_bad_rows_are_left_out_with_their_line():
    text = "Lab ID,Vial,Kind\n26-1001,3,sample\n,4,sample\n26-1003,x,sample\n" \
           "26-1004,5,customer\n26-1005,-1,\n26-1006,6,Blank\n"
    out = sequence_rules.parse_csv(text)
    assert out["rows"] == _rows(("26-1001", 3, "sample"), ("26-1006", 6, "blank"))
    assert out["errors"] == [
        "Line 3: no Lab ID.",
        "Line 4: the vial must be a whole number.",
        "Line 5: the kind must be one of sample, test, qc, blank, cal.",
        "Line 6: the vial must be a whole number.",
    ]


def test_parse_csv_200_rows_is_fine_201_is_an_error():
    ok = sequence_rules.parse_csv("Lab ID\n" + "".join(f"26-{i:04d}\n" for i in range(200)))
    assert len(ok["rows"]) == 200 and ok["errors"] == []
    too_many = sequence_rules.parse_csv("".join(f"26-{i:04d}\n" for i in range(201)))
    assert too_many["rows"] == []
    assert too_many["errors"] == [
        "The file has 201 rows; a sequence holds at most 200 runs. Nothing was added."]


@pytest.mark.parametrize("text", ["", "\n\n", "Lab ID\n", "Lab ID,Vial\n , \n"])
def test_parse_csv_nothing_in_it(text):
    assert sequence_rules.parse_csv(text) == {"rows": [], "errors": ["The file has no Lab IDs."]}


def test_parse_csv_not_text():
    assert sequence_rules.parse_csv(None) == {"rows": [], "errors": ["The file is not text."]}


def test_parse_csv_unreadable():
    out = sequence_rules.parse_csv('Lab ID\n"' + "x" * 200000 + '"\n')
    assert out["rows"] == [] and out["errors"][0].startswith("The file could not be read as CSV")
