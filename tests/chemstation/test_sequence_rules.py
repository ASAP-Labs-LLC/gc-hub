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
            assert exp["problem"] in (None, "clash", "over-tray", "no-vial", "reserved")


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
    ("blank", 2, {2}, (2, "reserved")),
    ("qc", 5, {5}, (5, "clash")),
    ("sample", 2, {3}, (2, "reserved")),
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
        "Row 3: no Lab ID.",
        "Row 4: the vial must be a whole number.",
        "Row 5: the kind must be one of sample, test, qc, blank, cal.",
        "Row 6: the vial must be a whole number.",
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


def test_parse_csv_a_huge_cell_refuses_the_file():
    out = sequence_rules.parse_csv('Lab ID\n"' + "x" * 200000 + '"\n')
    assert out == {"rows": [], "errors": [
        "Row 2: a cell is longer than 1000 characters. Nothing was added."]}


INVENTORY = {"D2887.M", "SIMDIS.M"}


def _run(kind, name, vial=None):
    return {"kind": kind, "vial": vial, "name": name}


GOOD = [_run("blank", "Blank"), _run("qc", "AF26"), _run("sample", "26-1001"),
        _run("sample", "26-1002", 9)]


def test_check_runs_ok():
    out = sequence_rules.check_runs(GOOD, SETTINGS, INVENTORY, "D2887.M", {})
    assert out == {"ok": True, "errors": [], "notes": [],
                   "vials": assign_vials(GOOD, SETTINGS)}
    assert [v["vial"] for v in out["vials"]] == [1, 2, 3, 9]


@pytest.mark.parametrize("method,inventory,message", [
    (None, INVENTORY, "Choose a method."),
    ("D2887", INVENTORY, "The method must be a ChemStation method name like D2887.M."),
    ("D2887.M", set(), "The GC PC hasn't sent its method list yet."),
    ("OTHER.M", INVENTORY, "OTHER.M is not on the GC PC."),
    ("d2887.M", INVENTORY, "d2887.M is not on the GC PC."),
])
def test_check_runs_method_errors(method, inventory, message):
    out = sequence_rules.check_runs(GOOD, SETTINGS, inventory, method, {})
    assert out["ok"] is False
    assert out["errors"] == [{"row": None, "message": message}]


def test_check_runs_no_rows():
    out = sequence_rules.check_runs([], SETTINGS, INVENTORY, "D2887.M", {})
    assert out == {"ok": False, "errors": [{"row": None, "message": "Add at least one run."}],
                   "notes": [], "vials": []}


def test_check_runs_too_many_rows():
    rows = [_run("blank", "Blank") for _ in range(201)]
    out = sequence_rules.check_runs(rows, SETTINGS, INVENTORY, "D2887.M", {})
    assert out["errors"] == [{"row": None,
                              "message": "A sequence holds at most 200 runs; this one has 201."}]
    rows = rows[:200]
    assert sequence_rules.check_runs(rows, SETTINGS, INVENTORY, "D2887.M", {})["ok"] is True


def test_check_runs_row_errors():
    rows = [_run("customer", "26-1001"), _run("sample", " 26-1002"), _run("sample", '26"1003'),
            _run("sample", None), _run("sample", "26-1005", 3), _run("sample", "26-1006", 3),
            _run("sample", "26-1007", 101)]
    out = sequence_rules.check_runs(rows, SETTINGS, INVENTORY, "D2887.M", {})
    assert out["ok"] is False
    assert out["errors"] == [
        {"row": 0, "message": "The kind must be one of sample, test, qc, blank, cal."},
        {"row": 1, "message": sequence_rules.NAME_RULE},
        {"row": 2, "message": sequence_rules.NAME_RULE},
        {"row": 3, "message": sequence_rules.NAME_RULE},
        {"row": 4, "message": "Vial 3 is used by more than one run."},
        {"row": 5, "message": "Vial 3 is used by more than one run."},
        {"row": 6, "message": "This vial is not in the tray (1–100)."},
        {"row": 1, "message": "Put a QC before the first sample."},      # none before row 1
    ]


def test_check_runs_no_vial_left():
    settings = {"tray_size": 3, "blank_vial": 1, "qc_vial": 2, "cal_vial": 3}
    out = sequence_rules.check_runs([_run("sample", "26-1001")], settings, INVENTORY,
                                    "D2887.M", {})
    assert out["errors"] == [{"row": 0, "message": "No free vial is left in the tray."},
                             {"row": 0, "message": "Put a QC before the first sample."}]


def test_check_runs_notes_never_block():
    rows = [_run("blank", "Blank"), _run("qc", "AF26"), _run("sample", "26-1001"),
            _run("sample", "26-1002"), _run("sample", "26-1001"), _run("blank", "Blank"),
            _run("qc", "AF26"), _run("test", "26-1002"), _run("sample", "26-1002")]
    already = {"26-1002": "Ran on GC-1 yesterday", "AF26": "Ran on GC-2 today"}
    out = sequence_rules.check_runs(rows, SETTINGS, INVENTORY, "D2887.M", already)
    assert out["ok"] is True and out["errors"] == []
    assert out["notes"] == [
        {"row": 3, "message": "Ran on GC-1 yesterday · run again?"},
        {"row": 4, "message": "This Lab ID is also run 3 in this list."},
        {"row": 8, "message": "This Lab ID is also run 4 in this list."},
        {"row": 8, "message": "Ran on GC-1 yesterday · run again?"},
    ]


def test_check_runs_matches_lab_ids_case_insensitively():
    rows = [_run("sample", "26-100a"), _run("sample", "26-100A")]
    out = sequence_rules.check_runs(rows, SETTINGS, INVENTORY, "D2887.M",
                                    {"26-100A": "Ran on GC-2 today"})
    assert out["notes"] == [
        {"row": 0, "message": "Ran on GC-2 today · run again?"},
        {"row": 1, "message": "This Lab ID is also run 1 in this list."},
        {"row": 1, "message": "Ran on GC-2 today · run again?"},
    ]


def test_parse_csv_sample_alone_or_beside_a_value_is_not_a_header():
    # "sample" is a header only beside another column name (coordinator ruling)
    out = sequence_rules.parse_csv("26-1183,sample\n26-1184,qc\n")
    assert out == {"rows": _rows(("26-1183", None, None), ("26-1184", None, None)), "errors": []}


def test_parse_csv_header_with_a_known_first_cell_and_a_lab_id_cell():
    out = sequence_rules.parse_csv("Sample,Vial\n26-1183,4\n")
    assert out == {"rows": _rows(("26-1183", 4, None)), "errors": []}
    out = sequence_rules.parse_csv("Vial,Lab ID\n4,26-1183\n")
    assert out == {"rows": _rows(("26-1183", 4, None)), "errors": []}


def test_parse_csv_known_first_cell_without_a_lab_id_name_is_data():
    out = sequence_rules.parse_csv("Vial,Kind\n3,sample\n")
    assert out == {"rows": _rows(("Vial", None, None), ("3", None, None)), "errors": []}


def test_parse_csv_a_lone_sample_line_is_data():
    out = sequence_rules.parse_csv("Sample\n26-1183\n")
    assert out == {"rows": _rows(("Sample", None, None), ("26-1183", None, None)), "errors": []}


def test_parse_csv_lab_id_name_anywhere_makes_a_header():
    out = sequence_rules.parse_csv("Customer,Lab ID,Vial,Kind\nAcme,26-1183,4,qc\n")
    assert out == {"rows": _rows(("26-1183", 4, "qc")), "errors": []}


# Coordinator rulings (master §3.9): reserved vials.
@pytest.mark.parametrize("kind,typed,used,expect", [
    ("sample", 2, set(), (2, "reserved")),
    ("sample", 1, set(), (1, "reserved")),
    ("test", 100, set(), (100, "reserved")),
    ("blank", 2, set(), (2, "reserved")),
    ("qc", 2, {2}, (2, None)),
    ("sample", 101, set(), (101, "over-tray")),
    ("sample", 12345, set(), (12345, "over-tray")),
    ("sample", 7, {7}, (7, "clash")),
])
def test_vial_for_insert_reserved(kind, typed, used, expect):
    assert sequence_rules.vial_for_insert(kind, typed, used, SETTINGS) == expect


def test_vial_for_insert_over_tray_beats_reserved():
    settings = dict(SETTINGS, tray_size=50)
    assert sequence_rules.vial_for_insert("sample", 100, set(), settings) == (100, "over-tray")


def test_check_runs_reports_a_reserved_vial_as_an_error():
    rows = [{"kind": "sample", "vial": 2, "name": "26-1001"}]
    out = sequence_rules.check_runs(rows, SETTINGS, {"D2887.M"}, "D2887.M", {})
    assert out["ok"] is False
    assert [e["row"] for e in out["errors"]] == [0, 0]       # the vial, then the missing QC
    assert "kept for another kind" in out["errors"][0]["message"]


# The shared CSV cases (master §3.9); tests/js/sequence_logic.test.js runs them too.
CSV_CASES = json.loads((FIXTURES / "csv_cases.json").read_text(encoding="utf-8"))


def test_csv_case_file_shape():
    assert set(CSV_CASES) == {"parse_csv", "split_paste"}
    for cases in CSV_CASES.values():
        assert len({c["name"] for c in cases}) == len(cases)
        for case in cases:
            assert set(case) == {"name", "input", "expect"}


@pytest.mark.parametrize("case", CSV_CASES["parse_csv"], ids=[c["name"] for c in CSV_CASES["parse_csv"]])
def test_parse_csv_shared_case(case):
    assert sequence_rules.parse_csv(case["input"]) == case["expect"]


@pytest.mark.parametrize("case", CSV_CASES["split_paste"], ids=[c["name"] for c in CSV_CASES["split_paste"]])
def test_split_paste_shared_case(case):
    assert sequence_rules.split_paste(case["input"]) == case["expect"]


def test_parse_csv_refuses_a_text_over_a_million_characters():
    out = sequence_rules.parse_csv("A\n" * 500_001)
    assert out == {"rows": [], "errors": ["The file is too large (more than 1,000,000 characters)."]}
    assert sequence_rules.parse_csv("A" * 1_000_000)["errors"][0].startswith("Row 1: a cell is longer")


def test_parse_csv_field_size_limit_is_raised_at_import():
    import csv
    assert csv.field_size_limit() >= 1_000_001


def test_parse_csv_never_raises_on_odd_input():
    for text in ("\x00", '"', '"\n"', "\r", "a,b\r\r\n", "﻿", None, 5):
        assert set(sequence_rules.parse_csv(text)) == {"rows", "errors"}


# Master §3.9: a QC before every sample.
QC_MSG = "Put a QC before the first sample."


def _qc_errors(rows):
    out = sequence_rules.check_runs(rows, SETTINGS, {"D2887.M"}, "D2887.M", {})
    return [e for e in out["errors"] if e["message"] == QC_MSG], out


def test_check_runs_needs_a_qc_before_the_first_sample():
    errs, out = _qc_errors([_run("blank", "Blank"), _run("sample", "26-1001"),
                            _run("sample", "26-1002")])
    assert errs == [{"row": 1, "message": QC_MSG}]
    assert out["ok"] is False


def test_check_runs_a_qc_first_is_enough():
    errs, out = _qc_errors([_run("qc", "AF26"), _run("sample", "26-1001"),
                            _run("sample", "26-1002")])
    assert errs == [] and out["ok"] is True


def test_check_runs_a_qc_after_the_sample_does_not_count():
    errs, _ = _qc_errors([_run("sample", "26-1001"), _run("qc", "AF26")])
    assert errs == [{"row": 0, "message": QC_MSG}]


def test_check_runs_without_samples_needs_no_qc():
    errs, out = _qc_errors([_run("blank", "Blank"), _run("cal", "CAL MIX")])
    assert errs == [] and out["ok"] is True
