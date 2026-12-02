"""qc_gate (master plan §3.5, spec §9) against the real LEM answer of
2026-12-01 (``tests/fixtures/chemstation/lem_machines_2026-12-01.json``, both
GCs, both RED while every cut was in spec)."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import cs_settings
import qc_gate
from qc_gate import QcSpecs, Spec

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "chemstation"
LEM = json.loads((FIXTURES / "lem_machines_2026-12-01.json").read_text(encoding="utf-8"))
GC1, GC2 = "bf8e64b59f12", "3afa991a66e9"
FETCHED = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
T = "ASTM D2887/D86 - Distillation in Petroleum Products, "
IBP, T10, T50, T90, FBP = (T + "IBP", T + "10% Recovery", T + "50% Recovery",
                           T + "90% Recovery", T + "FBP")


def payload_with(uid, edit):
    """A deep copy of the fixture with ``edit(machine)`` applied to machine ``uid``."""
    body = copy.deepcopy(LEM)
    edit(next(m for m in body["machines"] if m["machine_uid"] == uid))
    return body


def test_fixture_is_the_stale_red_case():
    assert {m["status"] for m in LEM["machines"]} == {"RED"}
    assert all(e["last_qc_in_spec"] for m in LEM["machines"] for e in m["effective_specs"])


def test_parse_gc2():
    specs = qc_gate.parse_qc_specs(LEM, GC2, FETCHED)
    assert specs.uid == GC2 and specs.fetched_at == FETCHED
    assert specs.targets == {"af26": (IBP, T10, T50, T90, FBP)}
    assert specs.names == {"af26": "AF26"}
    assert set(specs.specs) == {("af26", t) for t in (IBP, T10, T50, T90, FBP)}
    assert specs.specs[("af26", T90)] == Spec(
        test_name=T90, sample="AF26", expected=334.9, low=331.48, high=338.32, correction=0.0,
        last_qc_value=335.62, last_qc_at="2026-12-01T09:58:27.294201")


def test_parse_keeps_lem_order_per_machine():
    assert qc_gate.parse_qc_specs(LEM, GC1, FETCHED).targets == {
        "af26": (T10, T50, T90, FBP, IBP)}


@pytest.mark.parametrize("body", [None, [], {}, {"machines": None}, {"machines": "x"},
                                  {"machines": [None, 5]}])
def test_parse_bad_bodies(body):
    assert qc_gate.parse_qc_specs(body, GC2, FETCHED) is None


def test_parse_unknown_machine():
    assert qc_gate.parse_qc_specs(LEM, "nope", FETCHED) is None
    assert qc_gate.parse_qc_specs(LEM, None, FETCHED) is None


def test_parse_drops_bad_targets_and_repeats():
    def edit(m):
        m["qc_targets"] += [{"sample": "AF26", "test": IBP}, {"sample": "", "test": IBP},
                            {"sample": "AF26", "test": " "}, {"sample": None, "test": T90},
                            "junk", {"sample": " QC2 ", "test": T90}]
    specs = qc_gate.parse_qc_specs(payload_with(GC2, edit), GC2, FETCHED)
    assert specs.targets == {"af26": (IBP, T10, T50, T90, FBP), "qc2": (T90,)}
    assert specs.names == {"af26": "AF26", "qc2": "QC2"}


def test_parse_no_targets_or_specs_lists():
    def edit(m):
        m["qc_targets"] = {"sample": "AF26"}
        m["effective_specs"] = None
    specs = qc_gate.parse_qc_specs(payload_with(GC2, edit), GC2, FETCHED)
    assert specs.targets == {} and specs.specs == {}


@pytest.mark.parametrize("field,value", [
    ("low", 340.0),                 # low > high
    ("low", float("nan")),
    ("high", float("inf")),
    ("expected", True),
    ("correction", None),
    ("correction", "0.0"),
    ("sample_id", None),
    ("sample_id", ""),
    ("test_name", 5),
])
def test_parse_drops_an_invalid_entry(field, value):
    def edit(m):
        for e in m["effective_specs"]:
            if e["test_name"] == T90:
                e[field] = value
    specs = qc_gate.parse_qc_specs(payload_with(GC2, edit), GC2, FETCHED)
    assert ("af26", T90) not in specs.specs
    assert ("af26", IBP) in specs.specs


def test_parse_last_qc_fields_are_optional():
    def edit(m):
        for e in m["effective_specs"]:
            if e["test_name"] == T90:
                e["last_qc_value"] = "335.62"
                e["last_qc_at"] = ""
    spec = qc_gate.parse_qc_specs(payload_with(GC2, edit), GC2, FETCHED).specs[("af26", T90)]
    assert spec.last_qc_value is None and spec.last_qc_at is None


def test_parse_first_valid_entry_wins():
    def edit(m):
        dup = dict(next(e for e in m["effective_specs"] if e["test_name"] == T90))
        dup["low"] = 1.0
        m["effective_specs"].append(dup)
    spec = qc_gate.parse_qc_specs(payload_with(GC2, edit), GC2, FETCHED).specs[("af26", T90)]
    assert spec.low == 331.48


def test_short_test():
    assert qc_gate.short_test(T90) == "90% Recovery"
    assert qc_gate.short_test("IBP") == "IBP"
    assert qc_gate.short_test("odd,") == "odd,"


NOW = FETCHED + timedelta(minutes=5)
TESTS = (IBP, T10, T50, T90, FBP)
COLUMNS = cs_settings.qc_columns_for(cs_settings.DEFAULTS, TESTS)
COL = {IBP: "2887 IBP", T10: "2887 T10", T50: "2887 T50", T90: "2887 T90", FBP: "2887 FBP"}
LIMITS = {IBP: (148.15, 161.87), T10: (185.05, 190.21), T50: (249.29, 253.45),
          T90: (331.48, 338.32), FBP: (358.96, 368.2)}


def gc2(edit=None):
    body = payload_with(GC2, edit) if edit else LEM
    return qc_gate.parse_qc_specs(body, GC2, FETCHED)


def lem_row(uid):
    """A hub result row holding LEM's own last QC values (correction 0.0)."""
    machine = next(m for m in LEM["machines"] if m["machine_uid"] == uid)
    row = {"Lab ID": "AF26", "2887 T5": "", "D86 T90": 999.0}
    for e in machine["effective_specs"]:
        row[COL[e["test_name"]]] = e["last_qc_value"]
    return row


def test_default_columns_pair_every_target():
    assert COLUMNS == COL


@pytest.mark.parametrize("uid", [GC1, GC2])
def test_stale_red_machine_is_judged_from_limits_and_passes(uid):
    specs = qc_gate.parse_qc_specs(LEM, uid, FETCHED)
    verdict = qc_gate.judge(lem_row(uid), "AF26", specs, COLUMNS, {}, NOW)
    assert verdict.outcome == "pass"
    assert verdict.reason == "All 5 cuts within LEM's limits."
    assert len(verdict.cuts) == 5 and all(c["ok"] for c in verdict.cuts)


def test_cut_record():
    verdict = qc_gate.judge(lem_row(GC2), "AF26", gc2(), COLUMNS, {}, NOW)
    t90 = next(c for c in verdict.cuts if c["test"] == T90)
    assert t90 == {"test": T90, "column": "2887 T90", "raw": 335.62, "value": 335.62,
                   "low": 331.48, "high": 338.32, "expected": 334.9, "correction": 0.0,
                   "form": "corrected", "ok": True}
    assert [c["test"] for c in verdict.cuts] == list(TESTS)


@pytest.mark.parametrize("test", TESTS)
@pytest.mark.parametrize("side", ["low", "high"])
def test_each_cut_out_fails(test, side):
    low, high = LIMITS[test]
    row = lem_row(GC2)
    row[COL[test]] = round(low - 0.01, 2) if side == "low" else round(high + 0.01, 2)
    verdict = qc_gate.judge(row, "AF26", gc2(), COLUMNS, {}, NOW)
    assert verdict.outcome == "fail"
    assert [c["test"] for c in verdict.cuts if not c["ok"]] == [test]
    shown = row[COL[test]]
    assert verdict.reason == (f"{qc_gate.short_test(test)} read {shown:.2f}, "
                              f"limits {low:.2f}–{high:.2f}")


@pytest.mark.parametrize("test", TESTS)
def test_limits_are_inclusive(test):
    low, high = LIMITS[test]
    for edge in (low, high):
        row = lem_row(GC2)
        row[COL[test]] = edge
        assert qc_gate.judge(row, "AF26", gc2(), COLUMNS, {}, NOW).outcome == "pass"


def test_two_cuts_out_are_both_named():
    row = lem_row(GC2)
    row["2887 T90"], row["2887 FBP"] = 329.1, 370.0
    verdict = qc_gate.judge(row, "AF26", gc2(), COLUMNS, {}, NOW)
    assert verdict.reason == ("90% Recovery read 329.10, limits 331.48–338.32; "
                              "FBP read 370.00, limits 358.96–368.20")


@pytest.mark.parametrize("cell", ["", "  ", None, "abc", "nan", "inf", True, float("nan")])
def test_empty_or_unreadable_cell_fails(cell):
    row = lem_row(GC2)
    row["2887 T50"] = cell
    verdict = qc_gate.judge(row, "AF26", gc2(), COLUMNS, {}, NOW)
    assert verdict.outcome == "fail"
    assert verdict.reason == "50% Recovery had no value"
    cut = next(c for c in verdict.cuts if c["test"] == T50)
    assert cut["raw"] is None and cut["value"] is None and cut["ok"] is False


def test_missing_cell_fails():
    row = lem_row(GC2)
    del row["2887 IBP"]
    assert qc_gate.judge(row, "AF26", gc2(), COLUMNS, {}, NOW).outcome == "fail"


def test_numeric_text_cells_are_read():
    row = {k: (str(v) if isinstance(v, float) else v) for k, v in lem_row(GC2).items()}
    assert qc_gate.judge(row, "AF26", gc2(), COLUMNS, {}, NOW).outcome == "pass"


def with_correction(value):
    def edit(m):
        for e in m["effective_specs"]:
            if e["test_name"] == T90:
                e["correction"] = value
    return gc2(edit)


def test_correction_corrected_form_is_the_default():
    specs = with_correction(1.5)
    row = lem_row(GC2)
    row["2887 T90"] = 330.5                       # 330.5 + 1.5 = 332.0, inside
    for forms in ({}, {T90: "corrected"}, {T90: None}, {T90: "odd"}):
        verdict = qc_gate.judge(row, "AF26", specs, COLUMNS, forms, NOW)
        assert verdict.outcome == "pass", forms
        t90 = next(c for c in verdict.cuts if c["test"] == T90)
        assert (t90["raw"], t90["value"], t90["form"]) == (330.5, 332.0, "corrected")


def test_correction_raw_form_uses_the_cell_as_is():
    row = lem_row(GC2)
    row["2887 T90"] = 330.5
    verdict = qc_gate.judge(row, "AF26", with_correction(1.5), COLUMNS, {T90: "raw"}, NOW)
    assert verdict.outcome == "fail"
    assert verdict.reason == "90% Recovery read 330.50, limits 331.48–338.32"


def test_corrected_value_on_the_edge_is_not_lost_to_float_noise():
    row = lem_row(GC2)
    row["2887 T90"] = 338.22                      # 338.22 + 0.1 = 338.32000000000005 in floats
    verdict = qc_gate.judge(row, "AF26", with_correction(0.1), COLUMNS, {}, NOW)
    assert verdict.outcome == "pass"


def test_no_limits():
    verdict = qc_gate.judge(lem_row(GC2), "AF26", None, COLUMNS, {}, NOW)
    assert (verdict.outcome, verdict.reason, verdict.cuts) == (
        "no-verdict", "LEM's limits are not available.", ())


def test_limits_24_hours_old_are_used_one_second_more_are_not():
    specs = gc2()
    at_limit = qc_gate.judge(lem_row(GC2), "AF26", specs, COLUMNS, {}, FETCHED + timedelta(hours=24))
    assert at_limit.outcome == "pass"
    too_old = qc_gate.judge(lem_row(GC2), "AF26", specs, COLUMNS, {},
                            FETCHED + timedelta(hours=24, seconds=1))
    assert (too_old.outcome, too_old.reason) == ("no-verdict",
                                                 "LEM's limits are more than 24 hours old.")


def test_missing_target_test_is_no_verdict():
    def edit(m):
        m["qc_targets"].append({"sample": "AF26", "test": T + "95% Recovery"})
    verdict = qc_gate.judge(lem_row(GC2), "AF26", gc2(edit), COLUMNS, {}, NOW)
    assert (verdict.outcome, verdict.reason) == (
        "no-verdict", "LEM's limits for AF26 are incomplete (no valid limits for 95% Recovery).")


def test_invalid_entry_dropped_is_no_verdict_never_a_pass():
    def edit(m):
        for e in m["effective_specs"]:
            if e["test_name"] == T90:
                e["low"], e["high"] = 338.32, 331.48
    verdict = qc_gate.judge(lem_row(GC2), "AF26", gc2(edit), COLUMNS, {}, NOW)
    assert (verdict.outcome, verdict.reason) == (
        "no-verdict", "LEM's limits for AF26 are incomplete (no valid limits for 90% Recovery).")


@pytest.mark.parametrize("column", [None, "Lab ID", "2887 T99"])
def test_target_test_without_a_column_is_no_verdict(column):
    columns = dict(COLUMNS)
    columns[T90] = column
    verdict = qc_gate.judge(lem_row(GC2), "AF26", gc2(), columns, {}, NOW)
    assert (verdict.outcome, verdict.reason) == (
        "no-verdict", "No result column is paired with 90% Recovery.")


@pytest.mark.parametrize("name", ["af26", "AF26", " Af26 "])
def test_qc_name_is_case_insensitive(name):
    assert qc_gate.judge(lem_row(GC2), name, gc2(), COLUMNS, {}, NOW).outcome == "pass"


def test_qc_name_not_a_target():
    verdict = qc_gate.judge(lem_row(GC2), "AF27", gc2(), COLUMNS, {}, NOW)
    assert (verdict.outcome, verdict.reason) == ("no-verdict", "LEM has no QC tests for AF27.")


def test_no_targets_at_all():
    def edit(m):
        m["qc_targets"] = []
    verdict = qc_gate.judge(lem_row(GC2), "AF26", gc2(edit), COLUMNS, {}, NOW)
    assert (verdict.outcome, verdict.reason) == ("no-verdict",
                                                 "LEM names no QC sample for this GC.")


def test_no_row_fails_every_cut():
    verdict = qc_gate.judge(None, "AF26", gc2(), COLUMNS, {}, NOW)
    assert verdict.outcome == "fail" and not any(c["ok"] for c in verdict.cuts)


def test_pairing_matches_raw_and_corrected_record_corrected_when_correction_is_zero():
    out = qc_gate.pairing_check(gc2(), "AF26", COLUMNS, lem_row(GC2))
    assert [e["test"] for e in out] == list(TESTS)
    assert {e["state"] for e in out} == {"matches"}
    assert {e["form"] for e in out} == {"corrected"}
    t90 = next(e for e in out if e["test"] == T90)
    assert t90 == {"test": T90, "column": "2887 T90", "lem_value": 335.62, "hub_raw": 335.62,
                   "hub_corrected": 335.62, "state": "matches", "form": "corrected",
                   "matching_column": "2887 T90"}


def test_pairing_matches_raw():
    row = lem_row(GC2)                            # T90 holds 335.62 = LEM's value
    t90 = next(e for e in qc_gate.pairing_check(with_correction(1.5), "AF26", COLUMNS, row)
               if e["test"] == T90)
    assert (t90["state"], t90["form"], t90["hub_corrected"]) == ("matches", "raw", 337.12)


def test_pairing_matches_corrected():
    row = lem_row(GC2)
    row["2887 T90"] = 334.12                      # 334.12 + 1.5 = 335.62 = LEM's value
    t90 = next(e for e in qc_gate.pairing_check(with_correction(1.5), "AF26", COLUMNS, row)
               if e["test"] == T90)
    assert (t90["state"], t90["form"], t90["matching_column"]) == ("matches", "corrected",
                                                                   "2887 T90")


def test_pairing_tolerance_is_0_005():
    row = lem_row(GC2)
    row["2887 T90"] = 335.625
    assert qc_gate.pairing_check(gc2(), "AF26", COLUMNS, row)[3]["state"] == "matches"
    row["2887 T90"] = 335.63
    assert qc_gate.pairing_check(gc2(), "AF26", COLUMNS, row)[3]["state"] == "differs"


def test_pairing_differs_names_the_column_that_matches():
    row = lem_row(GC2)
    row["2887 T90"], row["D86 T90"] = 333.0, 335.62
    t90 = next(e for e in qc_gate.pairing_check(gc2(), "AF26", COLUMNS, row)
               if e["test"] == T90)
    assert t90 == {"test": T90, "column": "2887 T90", "lem_value": 335.62, "hub_raw": 333.0,
                   "hub_corrected": 333.0, "state": "differs", "form": None,
                   "matching_column": "D86 T90"}


def test_pairing_differs_with_no_matching_column():
    row = lem_row(GC2)
    row["2887 T90"] = 333.0
    t90 = next(e for e in qc_gate.pairing_check(gc2(), "AF26", COLUMNS, row)
               if e["test"] == T90)
    assert (t90["state"], t90["matching_column"]) == ("differs", None)


def test_pairing_unpaired_test_differs_and_suggests_a_column():
    columns = dict(COLUMNS)
    columns[T90] = None
    t90 = next(e for e in qc_gate.pairing_check(gc2(), "AF26", columns, lem_row(GC2))
               if e["test"] == T90)
    assert (t90["column"], t90["hub_raw"], t90["state"], t90["matching_column"]) == (
        None, None, "differs", "2887 T90")


def test_pairing_unknown_without_a_hub_row():
    out = qc_gate.pairing_check(gc2(), "AF26", COLUMNS, None)
    assert len(out) == 5
    assert all(e["state"] == "unknown" and e["form"] is None and e["hub_raw"] is None
               and e["matching_column"] is None for e in out)
    assert out[0]["lem_value"] == 155.22


def test_pairing_unknown_without_lem_value_or_limits():
    def edit(m):
        for e in m["effective_specs"]:
            if e["test_name"] == T90:
                e["last_qc_value"] = None
            if e["test_name"] == FBP:
                e["low"] = 999.0
    out = {e["test"]: e for e in qc_gate.pairing_check(gc2(edit), "AF26", COLUMNS, lem_row(GC2))}
    assert out[T90]["state"] == "unknown" and out[T90]["lem_value"] is None
    assert out[FBP]["state"] == "unknown"
    assert out[IBP]["state"] == "matches"


def test_pairing_unknown_qc_name_is_empty():
    assert qc_gate.pairing_check(gc2(), "AF27", COLUMNS, lem_row(GC2)) == []
    assert qc_gate.pairing_check(gc2(), "af26", COLUMNS, lem_row(GC2))[0]["state"] == "matches"


def test_samples_before_bounds_24_hour_floor_wins():
    assert qc_gate.samples_before_bounds("2026-12-01 14:00:00", "2026-11-29 09:00:00",
                                         None) == ("2026-11-30 14:00:00", "2026-12-01 14:00:00")


def test_samples_before_bounds_last_pass_wins():
    assert qc_gate.samples_before_bounds("2026-12-01 14:00:00", "2026-12-01 09:30:00",
                                         "2026-12-01 08:00:00") == (
        "2026-12-01 09:30:00", "2026-12-01 14:00:00")


def test_samples_before_bounds_qc_only_end_wins():
    assert qc_gate.samples_before_bounds("2026-12-01T14:00:00", "2026-12-01T09:30:00",
                                         "2026-12-01T11:15:42.5") == (
        "2026-12-01 11:15:42", "2026-12-01 14:00:00")


def test_samples_before_bounds_mixes_t_and_space_forms():
    # As strings "2026-12-01T10:00:00" > "2026-12-01 12:00:00"; as times it is earlier.
    assert qc_gate.samples_before_bounds("2026-12-01 14:00:00", "2026-12-01T10:00:00",
                                         "2026-12-01 12:00:00") == (
        "2026-12-01 12:00:00", "2026-12-01 14:00:00")


def test_samples_before_bounds_refuses_aware_times():
    with pytest.raises(ValueError):
        qc_gate.samples_before_bounds("2026-12-01T14:00:00+00:00", None, None)


def test_limits_fetched_in_the_future_give_no_verdict():
    specs = gc2()
    future = qc_gate.judge(lem_row(GC2), "AF26", specs, COLUMNS, {},
                           specs.fetched_at - timedelta(seconds=1))
    assert (future.outcome, future.reason) == ("no-verdict",
                                               "LEM's limits have a time in the future.")
    same = qc_gate.judge(lem_row(GC2), "AF26", specs, COLUMNS, {}, specs.fetched_at)
    assert same.outcome == "pass"
