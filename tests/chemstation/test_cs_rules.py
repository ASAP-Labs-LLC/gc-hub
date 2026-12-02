"""cs_rules (master plan §3.1): every case in the shared file
``tests/fixtures/chemstation/name_rules.json``, which the agent's copy
(``agent/gc_agent/chemstation/rules.py``, ``tests/agent/test_cs_rules.py``) runs too."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import cs_rules

CASES = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "chemstation"
                    / "name_rules.json").read_text(encoding="utf-8"))
CHECKS = {"method": cs_rules.valid_method, "sample_name": cs_rules.valid_sample_name,
          "data_file": cs_rules.valid_data_file, "dde_service": cs_rules.valid_dde_service,
          "instrument_number": cs_rules.valid_instrument_number}


def test_the_case_file_covers_every_rule():
    assert set(CASES) == set(CHECKS) | {"vial"}
    for key, cases in CASES.items():
        assert any(c[-1] is True for c in cases), key
        assert any(c[-1] is False for c in cases), key


@pytest.mark.parametrize("key,value,ok", [(k, c[0], c[1]) for k in CHECKS for c in CASES[k]])
def test_text_and_number_rules(key, value, ok):
    assert CHECKS[key](value) is ok


@pytest.mark.parametrize("value,tray_size,ok", [tuple(c) for c in CASES["vial"]])
def test_vial_rule(value, tray_size, ok):
    assert cs_rules.valid_vial(value, tray_size) is ok


def test_constants():
    assert cs_rules.TRAY_MAX == 150
    assert list(cs_rules.INSTRUMENT_NUMBER) == [1, 2, 3, 4, 5, 6, 7, 8]
