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
