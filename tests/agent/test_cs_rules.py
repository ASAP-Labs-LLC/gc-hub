"""rules.py: the same name, file and vial rules as the hub's cs_rules.py
(master §3.1), pinned by lane P's shared case file."""
import json
from pathlib import Path

import pytest

from gc_agent.chemstation import rules

REPO = Path(__file__).resolve().parents[2]
CASES = REPO / "tests" / "fixtures" / "chemstation" / "name_rules.json"

CHECK = {
    "method": rules.valid_method,
    "sample_name": rules.valid_sample_name,
    "data_file": rules.valid_data_file,
    "dde_service": rules.valid_dde_service,
    "instrument_number": rules.valid_instrument_number,
}

INLINE = {
    "method": [["DIESEL.M", True], ["D2887_V2.M", True], ["A" * 32 + ".M", True],
               ["A" * 33 + ".M", False], ["diesel.m", False], ["DIESEL", False], [".M", False],
               ["DI ESEL.M", False], ['D"X.M', False], ["DIESEL.M\n", False], [None, False],
               [5, False]],
    "sample_name": [["40329", True], ["Blank", True], ["AF26", True], ["A b.c-d_e", True],
                    ["x" * 40, True], ["x" * 41, False], [" lead", False], ["trail ", False],
                    ["", False], ['say "hi"', False], ["it's", False], ["a\nb", False],
                    ["a;b", False], [None, False], [12, False]],
    "data_file": [["GC2_R000417", True], ["GC2_R000417_2", True], ["A" * 32, True],
                  ["A" * 33, False], ["GC2 R1", False], ["GC2.R1", False], ["", False],
                  ["..\\x", False], [None, False]],
    "vial": [[1, 100, True], [100, 100, True], [101, 100, False], [0, 100, False],
             [-1, 100, False], [True, 100, False], [2.0, 100, False], ["2", 100, False],
             [None, 100, False], [150, 150, True]],
    "dde_service": [[None, True], ["HPCORE", True], ["HPCORE 1", True], ["a.b_c-d", True],
                    ["x" * 64, True], ["x" * 65, False], ["", False], ["bad|name", False],
                    ['q"', False], [5, False]],
    "instrument_number": [[1, True], [8, True], [0, False], [9, False], [True, False],
                          [1.0, False], ["1", False], [None, False]],
}


def _run(group, case):
    if group == "vial":
        value, tray, ok = case
        return rules.valid_vial(value, tray), ok
    value, ok = case
    return CHECK[group](value), ok


@pytest.mark.parametrize("group", sorted(INLINE))
def test_inline_cases(group):
    for case in INLINE[group]:
        got, ok = _run(group, case)
        assert got is ok, (group, case)


def test_shared_case_file_every_case():
    if not CASES.is_file():
        pytest.skip("lane P's tests/fixtures/chemstation/name_rules.json is not merged yet")
    data = json.loads(CASES.read_text(encoding="utf-8"))
    assert set(data) == set(CHECK) | {"vial"}
    n = 0
    for group, cases in data.items():
        assert cases, group
        for case in cases:
            got, ok = _run(group, case)
            assert got is ok, (group, case)
            n += 1
    assert n >= 30


def test_constants_match_the_master_contract():
    assert rules.TRAY_MAX == 150
    assert list(rules.INSTRUMENT_NUMBER) == list(range(1, 9))
    assert rules.METHOD_RE.pattern == r"[A-Za-z0-9_-]{1,32}\.M"
    assert rules.DATA_FILE_RE.pattern == r"[A-Za-z0-9_-]{1,32}"
