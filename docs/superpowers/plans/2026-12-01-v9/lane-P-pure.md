# Lane P: Pure logic — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and §3 contracts first.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the eight pure modules of master §3 (`cs_rules`, `cs_settings`, `sequence_rules`, `gate`, `qc_gate`, `eta`, `alerts_text`, `run_setup_rules`) and the two shared case files, each tested without Flask, a database or a clock. Includes spec rev 3 (D17): `gate.MAX_LEASE`, `gate.lease`, the `offline-runs` alert and the lease vial in `agent-offline`.

**Architecture:** stdlib-only modules at the repo root, importing nothing but each other (`cs_settings` → `cs_rules`, `sequence_rules` → `cs_rules`, `qc_gate` → `cs_settings`). Every input comes in as arguments (`now` included); every answer is a plain value. Task P17 pins that with an AST guard.

**Tech stack:** Python 3.12+ (CI 3.12 and 3.14), pytest. The code below was run task by task before this plan was written: every "Expected" count is what the run printed (732 tests at the end).

## Contract notes

1. **Injection-time form.** Master §3 says naive `YYYY-MM-DDTHH:MM:SS`, but the store keeps `samples.injection_dt` as `YYYY-MM-DD HH:MM:SS` (`store.local_dt`), and the two forms don't compare as strings (`T` sorts after a space). Resolution: `qc_gate.samples_before_bounds` accepts either form and returns the store's space form; both bounds are exclusive (`start < injection_dt < end`). Lane H normalises LEM's `last_qc_at` (`2026-12-01T09:58:27.294201`) with `store.local_dt` before it looks up the pairing row.
2. **`RESULT_COLUMNS` without importing `distill`.** `tuple(distill.CSV_HEADER[2:28])` would make `cs_settings`, and through it `qc_gate`, import numpy, scipy, netCDF4 and plotly. Resolution: same name, same value, written out; `test_cs_settings.py` pins it equal to `distill.CSV_HEADER[2:28]`.
3. **Gate row 1** names only `cancelled` and `finished`. Resolution: any state other than `starting`/`running`/`paused` (a `starting` sequence sent back to `draft` after 2 minutes, or an unknown state) answers `stop` `stopped`. Fail closed.
4. **Gate row 2 and the trial.** Read literally, an open trial lets a blank on `blank_vial` through even when a re-derived control item has failed since (2: ChemStation gone, 8: consent off). Resolution: the trial passes only when `control_item is None` (only the switch is off); a failing item holds `control-off` with its number, trial or not.
5. **`settled()` and a resolution left on a run.** Resolution: a `waiting`, `starting` or `running` run is never settled, whatever its `resolution`. **Lane H must set `resolution` back to `None` when "retry" returns a run to `waiting`**: row 5 holds only runs with `resolution is None`, so a stale `retry` would let a second failure of the same run through. A `qc` verdict that is not `pass`, `fail`, `no-verdict` or `None` holds `no-limits` (fail closed).
6. **`gate.lease` (D17, from the coordinator, master §3.4 rev 3).** Built exactly as listed: () in a trial, after a `qc` go and for an unknown go run; `waiting` runs after the go run by `(position, id)`; stops after the first `qc` (included), before a `sample` when `qc_only` or the latest first verdict is `fail`; at most `MAX_LEASE` = 50. It does not re-check rows 2–6 for later runs: those can only change at the hub's next answer, which voids the lease (spec §5).
7. **`judge` forms.** `forms.get(test, "corrected")` then `== "corrected"` would read a `None` form (a test never matched) as raw. Resolution: only `"raw"` means raw; anything else is corrected (spec §9 "until known, plus correction"; matches `qc_check.PAIRING_KEY`). `value` is rounded to 6 places before the inclusive compare (338.22 + 0.1 is 338.32000000000005 in floats).
8. **`pairing_check` when both forms match** (a zero correction, as in LEM's data today). Resolution: `form = "corrected"` (checked first; the spec's default). A `matches` entry has `matching_column` = its column; a test with no paired column, given a hub row, is `differs` with a suggested column. The 0.005 tolerance gets 1e-9 of float slack.
9. **`assign_vials` "over-tray"** also covers a typed vial below 1 or not a whole number (kept as typed; the case file pins `0` and `"5"`), and `over-tray` wins over `clash`. Lane J's `assignVials` must match (same case file).
10. **`parse_csv` details** (no shared case file, so lane J mirrors this plan's tests): more than 200 data rows gives no rows and one error ("… Nothing was added."); a row with no name, a vial that is not `[0-9]{1,4}`, or a kind not in `RUN_KINDS` is left out with "Line n: …" (n counts every record, header and blank lines included); header and kind cells compared with `.lower()` (JS `toLowerCase`); a leading BOM is dropped; nothing at all gives "The file has no Lab IDs."
11. **`check_runs`.** `row` is the 0-based index into `rows` (`None` for the whole sequence); messages never repeat the row number; notes only for `sample` runs; Lab IDs compared case-insensitively, the method exactly (the agent checks the same inventory); a malformed method name is its own error; the "already ran" note is `"<already_run text> · run again?"` (lane H passes e.g. "Ran on GC-1 yesterday").
12. **`vial_for_insert` and `data_file_name` raise `ValueError`** on bad input (a typed vial that is not an `int`; a run id or attempt below 1; a name that would fail `valid_data_file`). Lane H answers 400.
13. **`alerts_text` rendering.** Readings and limits `.1f`; minutes `.0f` ("12 min", spec §12); runs and vial whole numbers (the vial must pass `valid_vial(v, TRAY_MAX)`); a number fact must be an `int`/`float` (a numeric string is dropped). `cut` takes a label or a LEM test name (its ending gives the label); `state` only from a fixed list of ChemStation states; `finish` only `HH:MM` (lane H formats hub-local time). `person` absent: the phrase is left out; present but failing the check: "someone". **Lane H passes the signed-in name, not `web_auth.actor()`** (its " (address)" fails the check). Rev 3 (coordinator): `EVENTS["offline-runs"] = "default"` (title "<GC>: ran on its own while the hub was unreachable", body "<GC> ran <n> runs while the hub was unreachable. The results are on the run page."), and `agent-offline` says "It may run on its own up to vial <vial>, then waits." when given `vial`. Master §3.7's EVENTS literal does not list `offline-runs` yet.
14. **`run_setup_rules`** uses the coordinator's split (`pairing` list, `ever_matched` dict). Item 1 is not done when the block is older than `BLOCK_MAX_AGE_S` = 300 s (300 rather than live.py's 90, so a heartbeat delayed by an upload batch does not drop control mid-sequence) or reports `bridge: "disabled"` (**coordinator:** a v9 agent always sends a block, marked disabled while its bridge is off); 2, 3 and 8 fail with it. Item 8 also needs item 1 (no consent read from a stale block). Facts: `inst_name` is what the hub sends as a go's `instrument_name` (`cs_settings` `cs_inst_name`, else the display name); `cs_inst_name` is the name ChemStation reported (`_InstName$`, the block's `inst_name`). **Coordinator ruling:** item 2 needs `bridge == "ok"` AND the names to match (trimmed, casefolded), since the agent refuses every vial while they differ; when they differ and ChemStation reported a name, item 2's `action` is `"use-cs-name"` (the page offers "Use '<name>'", which saves it as `cs_inst_name`). Ticks count only with a non-empty `done_at` (int or str keys). Item 9 says "Blocked by phase 0" (action `None`) while `vial_supported`/`abort_supported` are not true. The `action` values are listed in the module docstring.
15. **`eta`.** `hold_reason` comes back only when on hold; nothing running or waiting gives `finish_at` `None`, `minutes_left` `0.0`; an unusable cycle counts as 20; times are whole seconds.
16. **`cs_settings`** gains `"cs_inst_name": None` after `dde_service` (**coordinator**; master §3.2 does not list it yet): ChemStation's own name for this GC, `None` or `cs_rules.valid_sample_name`; the hub sends `cs_inst_name` or the display name as a go's `instrument_name` and as the facts' `inst_name`. `clean` trims `dde_service`, `cs_inst_name`, `cal_name` and `default_method` and turns `""` into `None`; `from_row` drops keys it does not know (a newer release's row after a rollback) instead of resetting everything.
17. **Extra public names** (defined here; other lanes may use them): `cs_settings.RECOVERY_LEVELS`, `QC_COLUMNS_MAX`, `QC_TEST_NAME_MAX`; `sequence_rules.HEADER_NAMES`, `NAME_RULE`; `gate.ACTIVE`, `IN_FLIGHT`, `NEEDS_A_PERSON`, `JUDGED`; `qc_gate.short_test`; `eta.HOLD_REASONS`; `alerts_text.CUT_LABELS`, `REASON_CODES`, `CS_STATES`; `run_setup_rules.TITLES`, `WHO`, `TRIAL_ITEMS`, `TRIAL_OPS`, `BLOCK_MAX_AGE_S`, `BRIDGE_WORDS`.
18. **Test folder.** `tests/chemstation/` gets no `__init__.py` and no `conftest.py` (like `tests/store`): `tests/conftest.py` already puts the repo root on `sys.path`, and every basename in it must stay unique across the non-package test folders. Lane S (`test_cs_store.py`) and lane H share the folder; whichever lands first creates it (`mkdir -p`, Task P1).

## Files

- Create: `cs_rules.py`, `cs_settings.py`, `sequence_rules.py`, `gate.py`, `qc_gate.py`, `eta.py`, `alerts_text.py`, `run_setup_rules.py`
- Create (shared case files): `tests/fixtures/chemstation/name_rules.json` (lane A's `tests/agent/test_cs_rules.py` runs it too), `tests/fixtures/chemstation/assign_vials_cases.json` (lane J's `tests/js/sequence_logic.test.js` runs it too)
- Test: `tests/chemstation/test_cs_rules.py`, `test_cs_settings.py`, `test_sequence_rules.py`, `test_gate.py`, `test_qc_gate.py`, `test_eta.py`, `test_alerts_text.py`, `test_run_setup_rules.py`, `test_pure_modules.py`
- Read (unchanged): `tests/fixtures/chemstation/lem_machines_2026-12-01.json`, `distill.CSV_HEADER`
- Modify: nothing.

## Before you start

- Work in your own worktree off `feat/chemstation-bridge` (master §0).
- `python` below is the repo's virtualenv: `source ~/Projects/gc-hub/.venv/bin/activate` (Python 3.12 with pytest, numpy and the rest; the system `python3` has no pytest).
- Run each command exactly as written, with no pipe after it: its exit status is the result. Never `pytest | tail && git commit`.
- "Append" means: add the block at the end of the file, two blank lines after the last line.

### Task P1: `cs_rules` and the shared name-rule cases

**Files:**
- Create: `cs_rules.py`
- Create: `tests/fixtures/chemstation/name_rules.json`
- Test: `tests/chemstation/test_cs_rules.py`

- [ ] **Step 1: Write the failing test**

Create the test folders if absent (no `__init__.py`, no `conftest.py`; Contract note 18):

```bash
mkdir -p tests/chemstation tests/fixtures/chemstation
```

Create `tests/fixtures/chemstation/name_rules.json` (lane A's agent copy runs every case too):

```json
{
 "method": [
  ["D2887.M", true],
  ["SIMDIS_2887.M", true],
  ["D-2887_v2.M", true],
  ["a.M", true],
  ["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA.M", true],
  ["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA.M", false],
  ["D2887.m", false],
  ["D2887", false],
  [".M", false],
  ["D 2887.M", false],
  ["D2887.M.M", false],
  ["..\\D2887.M", false],
  ["C:\\METHODS\\D2887.M", false],
  ["D2887.M\n", false],
  ["D\"2887.M", false],
  ["", false],
  [null, false],
  [5, false],
  [true, false]
 ],
 "sample_name": [
  ["26-1183", true],
  ["AF26", true],
  ["Blank", true],
  ["A", true],
  ["a b", true],
  ["a  b", true],
  ["Run_1.2-x", true],
  ["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", true],
  ["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", false],
  [" AF26", false],
  ["AF26 ", false],
  [" ", false],
  ["", false],
  ["26\"1183", false],
  ["26'1183", false],
  ["26,1183", false],
  ["26;1183", false],
  ["tab\tname", false],
  ["line\nbreak", false],
  ["\u00dcnic\u00f6de", false],
  [null, false],
  [7, false]
 ],
 "data_file": [
  ["GC2_R000417", true],
  ["GC2_R000417_2", true],
  ["gc-2_r1", true],
  ["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", true],
  ["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", false],
  ["GC2 R000417", false],
  ["GC2.R000417", false],
  ["GC2_R000417\n", false],
  ["..\\x", false],
  ["", false],
  [null, false],
  [417, false]
 ],
 "vial": [
  [1, 100, true],
  [5, 100, true],
  [100, 100, true],
  [101, 100, false],
  [0, 100, false],
  [-1, 100, false],
  [1, 1, true],
  [2, 1, false],
  [150, 150, true],
  [151, 150, false],
  [true, 100, false],
  [2.0, 100, false],
  ["5", 100, false],
  [null, 100, false]
 ],
 "dde_service": [
  [null, true],
  ["HPCore", true],
  ["CHEMSTATION 1", true],
  ["chem_station-2.0", true],
  ["SSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSS", true],
  ["SSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSS", false],
  ["", false],
  ["bad;name", false],
  ["bad\"name", false],
  ["line\nbreak", false],
  [5, false],
  [true, false]
 ],
 "instrument_number": [
  [1, true],
  [2, true],
  [8, true],
  [0, false],
  [9, false],
  [-1, false],
  [true, false],
  ["1", false],
  [1.0, false],
  [null, false]
 ]
}
```

Create `tests/chemstation/test_cs_rules.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_cs_rules.py -q
```

Expected: FAIL, 1 error during collection: `ModuleNotFoundError: No module named 'cs_rules'`.

- [ ] **Step 3: Write minimal implementation**

Create `cs_rules.py`:

```python
"""Name, file and vial rules for the ChemStation bridge (spec §4 "Argument rules").

Stdlib only, no I/O. The agent's copy is ``agent/gc_agent/chemstation/rules.py``;
both are pinned by ``tests/fixtures/chemstation/name_rules.json`` (hub:
``tests/chemstation/test_cs_rules.py``, agent: ``tests/agent/test_cs_rules.py``).
Every text check is a ``fullmatch`` on a ``str`` and every number check wants an
``int`` that is not a ``bool``, so nothing else ever passes.
"""
from __future__ import annotations

import re

METHOD_RE = re.compile(r"[A-Za-z0-9_-]{1,32}\.M")          # fullmatch
SAMPLE_NAME_RE = re.compile(r"[A-Za-z0-9_.\-](?:[A-Za-z0-9 _.\-]{0,38}[A-Za-z0-9_.\-])?")  # 1–40, no edge spaces, no quotes
DATA_FILE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
DDE_SERVICE_RE = re.compile(r"[A-Za-z0-9 _.-]{1,64}")
INSTRUMENT_NUMBER = range(1, 9)
TRAY_MAX = 150


def _matches(value, pattern: re.Pattern) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def valid_method(v) -> bool:
    """A ChemStation method name such as ``D2887.M`` (no folder, upper-case ``.M``)."""
    return _matches(v, METHOD_RE)


def valid_sample_name(v) -> bool:
    """1–40 of letters, digits, space, ``_ . -``; no space at either end, no quotes."""
    return _matches(v, SAMPLE_NAME_RE)


def valid_data_file(v) -> bool:
    """A data file name such as ``GC2_R000417`` (1–32 of letters, digits, ``_ -``)."""
    return _matches(v, DATA_FILE_RE)


def valid_vial(v, tray_size: int) -> bool:
    """An ``int`` (not ``bool``) from 1 to ``tray_size``."""
    return _is_int(v) and _is_int(tray_size) and 1 <= v <= tray_size


def valid_dde_service(v) -> bool:
    """``None`` (read the name from win.ini) or 1–64 of letters, digits, space, ``_ . -``."""
    return v is None or _matches(v, DDE_SERVICE_RE)


def valid_instrument_number(v) -> bool:
    """ChemStation's instrument number: an ``int`` (not ``bool``) from 1 to 8."""
    return _is_int(v) and v in INSTRUMENT_NUMBER
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_cs_rules.py -q
```

Expected: PASS, `91 passed`.

- [ ] **Step 5: Commit**

```bash
git add cs_rules.py tests/chemstation/test_cs_rules.py tests/fixtures/chemstation/name_rules.json
git commit -m "v9 P: cs_rules and the shared name-rule cases" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P2: `cs_settings`: defaults, `RESULT_COLUMNS`, `clean`, `from_row`

**Files:**
- Create: `cs_settings.py`
- Test: `tests/chemstation/test_cs_settings.py`

- [ ] **Step 1: Write the failing test**

Create `tests/chemstation/test_cs_settings.py`:

```python
"""cs_settings (master plan §3.2): DEFAULTS, RESULT_COLUMNS, clean, from_row."""
from __future__ import annotations

import json

import pytest

import cs_settings
from cs_settings import CsSettingsError, clean


def test_defaults_are_the_contract():
    assert cs_settings.DEFAULTS == {
        "bridge_enabled": False, "cs_instrument": 1, "dde_service": None, "cs_inst_name": None,
        "tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100,
        "cal_name": None, "default_method": None,
        "stuck_minutes": 10, "verdict_minutes": 20, "qc_columns": {}}


def test_result_columns_are_distills_26_numeric_columns():
    assert len(cs_settings.RESULT_COLUMNS) == 26
    assert cs_settings.RESULT_COLUMNS[0] == "2887 IBP"
    assert cs_settings.RESULT_COLUMNS[-1] == "D86 FBP"
    pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    pytest.importorskip("netCDF4")
    pytest.importorskip("plotly")
    import distill
    assert cs_settings.RESULT_COLUMNS == tuple(distill.CSV_HEADER[2:28])


def test_clean_none_is_a_copy_of_the_defaults():
    out = clean(None)
    assert out == cs_settings.DEFAULTS
    out["qc_columns"]["x"] = "2887 T90"
    assert cs_settings.DEFAULTS["qc_columns"] == {}


def test_clean_updates_base_with_known_keys():
    base = clean({"tray_size": 50, "cal_vial": 50})
    out = clean({"bridge_enabled": True, "cal_name": "CAL MIX", "default_method": "D2887.M",
                 "qc_columns": {"T90 test": "2887 T90"}}, base=base)
    assert out["tray_size"] == 50 and out["cal_vial"] == 50
    assert out["bridge_enabled"] is True and out["cal_name"] == "CAL MIX"
    assert out["default_method"] == "D2887.M"
    assert out["qc_columns"] == {"T90 test": "2887 T90"}
    assert base["bridge_enabled"] is False


def test_empty_strings_mean_none():
    out = clean({"dde_service": "  ", "cs_inst_name": "", "cal_name": "", "default_method": " "})
    assert out["dde_service"] is None and out["cs_inst_name"] is None
    assert out["cal_name"] is None and out["default_method"] is None
    assert clean({"cal_name": " CAL MIX "})["cal_name"] == "CAL MIX"


@pytest.mark.parametrize("raw,field", [
    ({"nope": 1}, "_"),
    ({"bridge_enabled": 1}, "bridge_enabled"),
    ({"bridge_enabled": "true"}, "bridge_enabled"),
    ({"cs_instrument": 0}, "cs_instrument"),
    ({"cs_instrument": 9}, "cs_instrument"),
    ({"cs_instrument": True}, "cs_instrument"),
    ({"dde_service": "bad;name"}, "dde_service"),
    ({"cs_inst_name": 'GC "2"'}, "cs_inst_name"),
    ({"cs_inst_name": "GC,2"}, "cs_inst_name"),
    ({"cs_inst_name": "G" * 41}, "cs_inst_name"),
    ({"cs_inst_name": 2}, "cs_inst_name"),
    ({"tray_size": 0}, "tray_size"),
    ({"tray_size": 151}, "tray_size"),
    ({"tray_size": 100.0}, "tray_size"),
    ({"tray_size": 50}, "cal_vial"),
    ({"blank_vial": 0}, "blank_vial"),
    ({"qc_vial": True}, "qc_vial"),
    ({"qc_vial": 1}, "qc_vial"),
    ({"cal_vial": 2}, "cal_vial"),
    ({"cal_vial": 1}, "cal_vial"),
    ({"cal_name": "CAL,1"}, "cal_name"),
    ({"cal_name": 'CAL "A"'}, "cal_name"),
    ({"default_method": "D2887"}, "default_method"),
    ({"default_method": "C:\\M\\D2887.M"}, "default_method"),
    ({"stuck_minutes": 1}, "stuck_minutes"),
    ({"stuck_minutes": 121}, "stuck_minutes"),
    ({"verdict_minutes": 4}, "verdict_minutes"),
    ({"verdict_minutes": 241}, "verdict_minutes"),
    ({"qc_columns": []}, "qc_columns"),
    ({"qc_columns": {"t": "2887 T99"}}, "qc_columns"),
    ({"qc_columns": {"t": "Lab ID"}}, "qc_columns"),
    ({"qc_columns": {"": "2887 T90"}}, "qc_columns"),
    ({"qc_columns": {"x" * 201: "2887 T90"}}, "qc_columns"),
    ({"qc_columns": {f"t{i}": "2887 T90" for i in range(21)}}, "qc_columns"),
])
def test_clean_refuses(raw, field):
    with pytest.raises(CsSettingsError) as info:
        clean(raw)
    assert info.value.field == field
    assert info.value.message


def test_cs_inst_name_is_chemstations_own_name_for_the_gc():
    # None means "send the instrument's display name"; a saved name is sent instead.
    assert clean(None)["cs_inst_name"] is None
    assert clean({"cs_inst_name": "GC 2"})["cs_inst_name"] == "GC 2"
    assert clean({"cs_inst_name": "  Instrument_1 "})["cs_inst_name"] == "Instrument_1"
    assert clean({"cs_inst_name": "G" * 40})["cs_inst_name"] == "G" * 40
    assert clean({"cs_inst_name": None}, base=clean({"cs_inst_name": "GC 2"}))["cs_inst_name"] is None


def test_clean_refuses_a_non_mapping():
    with pytest.raises(CsSettingsError) as info:
        clean(["bridge_enabled"])
    assert info.value.field == "_"


def test_clean_accepts_the_edges():
    out = clean({"tray_size": 150, "blank_vial": 150, "qc_vial": 149, "cal_vial": 1,
                 "stuck_minutes": 2, "verdict_minutes": 240, "cs_instrument": 8,
                 "dde_service": "HPCore", "cal_name": "C" * 40,
                 "qc_columns": {f"t{i}": "D86 T50" for i in range(20)}})
    assert out["tray_size"] == 150 and len(out["qc_columns"]) == 20


def test_error_is_a_value_error():
    assert issubclass(CsSettingsError, ValueError)


def test_from_row_round_trip():
    saved = clean({"bridge_enabled": True, "tray_size": 60, "cal_vial": 60, "cs_inst_name": "GC 2"})
    assert cs_settings.from_row(json.dumps(saved)) == saved


@pytest.mark.parametrize("text", [None, "", "   ", "not json", "[1, 2]", '"text"',
                                  json.dumps({"tray_size": 999}), "[" * 100000])
def test_from_row_bad_or_absent_gives_defaults(text):
    assert cs_settings.from_row(text) == cs_settings.DEFAULTS


def test_from_row_drops_keys_from_a_newer_release():
    text = json.dumps({"bridge_enabled": True, "camera": {"on": True}})
    out = cs_settings.from_row(text)
    assert out["bridge_enabled"] is True and "camera" not in out


def test_from_row_returns_a_fresh_copy():
    out = cs_settings.from_row(None)
    out["qc_columns"]["x"] = "2887 T90"
    assert cs_settings.from_row(None)["qc_columns"] == {}
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_cs_settings.py -q
```

Expected: FAIL, 1 error during collection: `ModuleNotFoundError: No module named 'cs_settings'`.

- [ ] **Step 3: Write minimal implementation**

Create `cs_settings.py`:

```python
"""Per-GC ChemStation settings, ``instruments.cs_settings`` (spec §6, master plan §3.2).

``cs_inst_name`` is ChemStation's own name for this GC (``_InstName$``);
``None`` means the instrument's display name. The hub sends ``cs_inst_name``
or the display name as a ``go``'s ``instrument_name``, and the agent refuses a
vial when ChemStation's name differs (spec §4).

Pure and stdlib-only: ``clean`` validates what an admin saves, ``from_row``
reads what the store holds, and ``default_qc_column``/``qc_columns_for`` pair
LEM's QC test names with the hub's result columns (spec §9 "Pairing").

``RESULT_COLUMNS`` is ``tuple(distill.CSV_HEADER[2:28])`` written out, so this
module (and ``qc_gate``) import without numpy/scipy/netCDF4;
``tests/chemstation/test_cs_settings.py`` pins it to ``distill``.
"""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable, Mapping

import cs_rules

DEFAULTS = {"bridge_enabled": False, "cs_instrument": 1, "dde_service": None,
            "cs_inst_name": None,
            "tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100,
            "cal_name": None, "default_method": None,
            "stuck_minutes": 10, "verdict_minutes": 20, "qc_columns": {}}
RESULT_COLUMNS = (
    "2887 IBP", "2887 T5", "2887 T10", "2887 T20", "2887 T30", "2887 T40",
    "2887 T50", "2887 T60", "2887 T70", "2887 T80", "2887 T90", "2887 T95", "2887 FBP",
    "D86 IBP", "D86 T5", "D86 T10", "D86 T20", "D86 T30", "D86 T40",
    "D86 T50", "D86 T60", "D86 T70", "D86 T80", "D86 T90", "D86 T95", "D86 FBP",
)
QC_COLUMNS_MAX = 20
QC_TEST_NAME_MAX = 200
_VIAL_WORDS = {"blank_vial": "Blank", "qc_vial": "QC", "cal_vial": "CAL"}


class CsSettingsError(ValueError):
    """A setting that can't be saved: ``field`` names it (``"_"`` for the whole
    object), ``message`` says why in plain words."""

    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


def _whole(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _none_if_blank(value):
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def clean(raw: Mapping | None, *, base: Mapping | None = None) -> dict:
    """``base`` (default ``DEFAULTS``) updated with ``raw``'s keys, validated.

    An unknown key, or any rule broken, raises ``CsSettingsError``. Empty
    strings in ``dde_service``, ``cs_inst_name``, ``cal_name`` and
    ``default_method`` mean ``None``. Returns a new dict; neither argument is changed.
    """
    out = copy.deepcopy(dict(DEFAULTS if base is None else base))
    if raw is not None:
        if not isinstance(raw, Mapping):
            raise CsSettingsError("_", "The settings must be a JSON object.")
        for key, value in raw.items():
            if key not in DEFAULTS:
                raise CsSettingsError("_", f"Unknown setting: {str(key)[:40]!r}.")
            out[key] = copy.deepcopy(value)
    for key in list(out):
        if key not in DEFAULTS:
            raise CsSettingsError("_", f"Unknown setting: {str(key)[:40]!r}.")
    for key, value in DEFAULTS.items():
        out.setdefault(key, copy.deepcopy(value))
    for key in ("dde_service", "cs_inst_name", "cal_name", "default_method"):
        out[key] = _none_if_blank(out[key])

    if not isinstance(out["bridge_enabled"], bool):
        raise CsSettingsError("bridge_enabled", "Bridge on must be true or false.")
    if not cs_rules.valid_instrument_number(out["cs_instrument"]):
        raise CsSettingsError("cs_instrument",
                              "The ChemStation instrument number must be a whole number from 1 to 8.")
    if not cs_rules.valid_dde_service(out["dde_service"]):
        raise CsSettingsError("dde_service", "The DDE service name must be 1–64 letters, digits, "
                                             "spaces, _ . or -, or empty to read it from win.ini.")
    if out["cs_inst_name"] is not None and not cs_rules.valid_sample_name(out["cs_inst_name"]):
        raise CsSettingsError("cs_inst_name", "ChemStation's instrument name must be 1–40 letters, "
                                              "digits, spaces, _ - or ., with no space at either "
                                              "end, or empty to use the GC's name.")
    if not _whole(out["tray_size"], 1, cs_rules.TRAY_MAX):
        raise CsSettingsError("tray_size",
                              f"The tray size must be a whole number from 1 to {cs_rules.TRAY_MAX}.")
    tray = out["tray_size"]
    for key, word in _VIAL_WORDS.items():
        if not cs_rules.valid_vial(out[key], tray):
            raise CsSettingsError(key, f"The {word} vial must be a whole number from 1 to {tray}.")
    if out["qc_vial"] == out["blank_vial"]:
        raise CsSettingsError("qc_vial", "The Blank, QC and CAL vials must be three different vials.")
    if out["cal_vial"] in (out["blank_vial"], out["qc_vial"]):
        raise CsSettingsError("cal_vial", "The Blank, QC and CAL vials must be three different vials.")
    if out["cal_name"] is not None and not cs_rules.valid_sample_name(out["cal_name"]):
        raise CsSettingsError("cal_name", "The CAL name must be 1–40 letters, digits, spaces, _ - "
                                          "or ., with no space at either end.")
    if out["default_method"] is not None and not cs_rules.valid_method(out["default_method"]):
        raise CsSettingsError("default_method",
                              "The default method must be a ChemStation method name like D2887.M.")
    if not _whole(out["stuck_minutes"], 2, 120):
        raise CsSettingsError("stuck_minutes",
                              "Stuck after must be a whole number of minutes from 2 to 120.")
    if not _whole(out["verdict_minutes"], 5, 240):
        raise CsSettingsError("verdict_minutes",
                              "QC result late after must be a whole number of minutes from 5 to 240.")
    columns = out["qc_columns"]
    if not isinstance(columns, Mapping):
        raise CsSettingsError("qc_columns", "The QC column pairing must be an object.")
    if len(columns) > QC_COLUMNS_MAX:
        raise CsSettingsError("qc_columns", f"At most {QC_COLUMNS_MAX} QC column pairings.")
    for test, column in columns.items():
        if not isinstance(test, str) or not 1 <= len(test) <= QC_TEST_NAME_MAX:
            raise CsSettingsError("qc_columns",
                                  f"Each LEM test name must be 1–{QC_TEST_NAME_MAX} characters.")
        if column not in RESULT_COLUMNS:
            raise CsSettingsError("qc_columns", f"{str(column)[:40]!r} is not a result column.")
    out["qc_columns"] = dict(columns)
    return out


def from_row(text: str | None) -> dict:
    """The stored JSON, cleaned. Keys this version doesn't know are dropped
    (a newer release's row after a rollback); anything unreadable or invalid
    gives a copy of ``DEFAULTS`` (bridge off)."""
    if not isinstance(text, str) or not text.strip():
        return copy.deepcopy(DEFAULTS)
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        return copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        return copy.deepcopy(DEFAULTS)
    try:
        return clean({k: v for k, v in raw.items() if k in DEFAULTS})
    except CsSettingsError:
        return copy.deepcopy(DEFAULTS)
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_cs_settings.py -q
```

Expected: PASS, `54 passed` (`53 passed, 1 skipped` only on an interpreter without numpy/scipy/netCDF4/plotly; CI has them).

- [ ] **Step 5: Commit**

```bash
git add cs_settings.py tests/chemstation/test_cs_settings.py
git commit -m "v9 P: cs_settings clean and from_row" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P3: `cs_settings`: default QC column pairing

**Files:**
- Modify: `cs_settings.py` (append)
- Test: `tests/chemstation/test_cs_settings.py` (append)

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_settings.py`:

```python
LEM = "ASTM D2887/D86 - Distillation in Petroleum Products, "


@pytest.mark.parametrize("name,column", [
    (LEM + "IBP", "2887 IBP"),
    (LEM + "5% Recovery", "2887 T5"),
    (LEM + "10% Recovery", "2887 T10"),
    (LEM + "20% Recovery", "2887 T20"),
    (LEM + "30% Recovery", "2887 T30"),
    (LEM + "40% Recovery", "2887 T40"),
    (LEM + "50% Recovery", "2887 T50"),
    (LEM + "60% Recovery", "2887 T60"),
    (LEM + "70% Recovery", "2887 T70"),
    (LEM + "80% Recovery", "2887 T80"),
    (LEM + "90% Recovery", "2887 T90"),
    (LEM + "95% Recovery", "2887 T95"),
    (LEM + "FBP", "2887 FBP"),
    ("IBP", "2887 IBP"),
    ("90% recovery", "2887 T90"),
    ("  fbp  ", "2887 FBP"),
    ("Distillation FBP", "2887 FBP"),
    (LEM + "15% Recovery", None),
    (LEM + "100% Recovery", None),
    (LEM + "90% Recovered", None),
    (LEM + "Density", None),
    ("IBP, Density", None),
    ("", None),
    (None, None),
    (90, None),
])
def test_default_qc_column(name, column):
    assert cs_settings.default_qc_column(name) == column


def test_qc_columns_for_saved_pairing_wins():
    tests = [LEM + "IBP", LEM + "90% Recovery", "Odd test"]
    settings = clean({"qc_columns": {LEM + "90% Recovery": "D86 T90", "Odd test": "2887 T50"}})
    assert cs_settings.qc_columns_for(settings, tests) == {
        LEM + "IBP": "2887 IBP", LEM + "90% Recovery": "D86 T90", "Odd test": "2887 T50"}


def test_qc_columns_for_defaults_and_unpaired():
    tests = (LEM + "FBP", "Density")
    assert cs_settings.qc_columns_for(cs_settings.DEFAULTS, tests) == {
        LEM + "FBP": "2887 FBP", "Density": None}
    assert cs_settings.qc_columns_for({}, tests) == {LEM + "FBP": "2887 FBP", "Density": None}
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_cs_settings.py -q
```

Expected: FAIL, `27 failed, 54 passed`: `AttributeError: module 'cs_settings' has no attribute 'default_qc_column'`.

- [ ] **Step 3: Write minimal implementation**

Append to `cs_settings.py`:

```python
RECOVERY_LEVELS = (5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95)
_ENDING_RE = re.compile(r"(?:^|\s)(ibp|fbp|(\d{1,2})% recovery)$")


def default_qc_column(test_name: str) -> str | None:
    """The result column a LEM test name pairs with by default (spec §9): by
    the name's ending, case-insensitive, after the last comma if any.
    ``IBP``/``FBP`` and ``<n>% Recovery`` for n in 5, 10, 20 … 90, 95 map to
    the ``2887`` columns (LEM's own GC mapping uses them); anything else is
    ``None`` (an admin pairs it on the run setup page)."""
    if not isinstance(test_name, str):
        return None
    tail = test_name.rsplit(",", 1)[-1].strip().casefold()
    match = _ENDING_RE.search(tail)
    if match is None:
        return None
    if match.group(1) == "ibp":
        return "2887 IBP"
    if match.group(1) == "fbp":
        return "2887 FBP"
    level = int(match.group(2))
    return f"2887 T{level}" if level in RECOVERY_LEVELS else None


def qc_columns_for(settings: dict, test_names: Iterable[str]) -> dict[str, str | None]:
    """``{test name: column or None}``: the saved pairing
    (``settings["qc_columns"]``) wins, else ``default_qc_column``."""
    saved = settings.get("qc_columns") if isinstance(settings, Mapping) else None
    saved = saved if isinstance(saved, Mapping) else {}
    out: dict[str, str | None] = {}
    for name in test_names:
        column = saved.get(name)
        out[name] = column if column in RESULT_COLUMNS else default_qc_column(name)
    return out
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_cs_settings.py -q
```

Expected: PASS, `81 passed`.

- [ ] **Step 5: Commit**

```bash
git add cs_settings.py tests/chemstation/test_cs_settings.py
git commit -m "v9 P: cs_settings default QC columns" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P4: `sequence_rules.assign_vials` and the shared vial cases

**Files:**
- Create: `sequence_rules.py`
- Create: `tests/fixtures/chemstation/assign_vials_cases.json`
- Test: `tests/chemstation/test_sequence_rules.py`

- [ ] **Step 1: Write the failing test**

Create `tests/fixtures/chemstation/assign_vials_cases.json`. Format `[{"name", "settings", "rows", "expect"}]`; `settings` carries exactly the four keys `assign_vials` reads; `expect` is the list `assign_vials` returns. The expectations were written by hand from spec §7, not generated by the code. Lane J's `tests/js/sequence_logic.test.js` runs every case through `assignVials`:

```json
[
 {
  "name": "empty run list",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [],
  "expect": []
 },
 {
  "name": "plain order: samples take the lowest free vials after the reserved ones",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"}
  ],
  "expect": [
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 4, "pinned": false, "problem": null},
   {"vial": 5, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "builder start: Blank and QC on their saved vials, samples after",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "blank", "vial": null, "name": "Blank"},
   {"kind": "qc", "vial": null, "name": "AF26"},
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"}
  ],
  "expect": [
   {"vial": 1, "pinned": false, "problem": null},
   {"vial": 2, "pinned": false, "problem": null},
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 4, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "untyped blank, qc and cal take their saved vials",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "blank", "vial": null, "name": "Blank"},
   {"kind": "qc", "vial": null, "name": "AF26"},
   {"kind": "cal", "vial": null, "name": "CAL MIX"}
  ],
  "expect": [
   {"vial": 1, "pinned": false, "problem": null},
   {"vial": 2, "pinned": false, "problem": null},
   {"vial": 100, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a typed vial is kept and pinned; auto rows skip it",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": 4, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"}
  ],
  "expect": [
   {"vial": 4, "pinned": true, "problem": null},
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 5, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a vial typed further down is skipped by the rows above it",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "sample", "vial": 3, "name": "26-1003"}
  ],
  "expect": [
   {"vial": 4, "pinned": false, "problem": null},
   {"vial": 5, "pinned": false, "problem": null},
   {"vial": 3, "pinned": true, "problem": null}
  ]
 },
 {
  "name": "a test run takes an auto vial like a sample",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "test", "vial": null, "name": "Leak check"},
   {"kind": "sample", "vial": null, "name": "26-1001"}
  ],
  "expect": [
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 4, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "re-injecting the blank from one vial is not a clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "blank", "vial": null, "name": "Blank"},
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "blank", "vial": null, "name": "Blank"}
  ],
  "expect": [
   {"vial": 1, "pinned": false, "problem": null},
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 1, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "three QCs on the QC vial are not a clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "qc", "vial": null, "name": "AF26"},
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "qc", "vial": null, "name": "AF26"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "qc", "vial": null, "name": "AF26"}
  ],
  "expect": [
   {"vial": 2, "pinned": false, "problem": null},
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 2, "pinned": false, "problem": null},
   {"vial": 4, "pinned": false, "problem": null},
   {"vial": 2, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a blank typed onto the blank vial beside an untyped blank is not a clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "blank", "vial": 1, "name": "Blank"},
   {"kind": "blank", "vial": null, "name": "Blank"}
  ],
  "expect": [
   {"vial": 1, "pinned": true, "problem": null},
   {"vial": 1, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a QC typed onto the QC vial beside an untyped QC is not a clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "qc", "vial": 2, "name": "AF26"},
   {"kind": "qc", "vial": null, "name": "AF26"}
  ],
  "expect": [
   {"vial": 2, "pinned": true, "problem": null},
   {"vial": 2, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "two blanks typed onto a vial that is not the blank vial clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "blank", "vial": 5, "name": "Blank"},
   {"kind": "blank", "vial": 5, "name": "Blank"}
  ],
  "expect": [
   {"vial": 5, "pinned": true, "problem": "clash"},
   {"vial": 5, "pinned": true, "problem": "clash"}
  ]
 },
 {
  "name": "two QCs typed onto another vial clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "qc", "vial": 50, "name": "AF26"},
   {"kind": "qc", "vial": 50, "name": "AF26"}
  ],
  "expect": [
   {"vial": 50, "pinned": true, "problem": "clash"},
   {"vial": 50, "pinned": true, "problem": "clash"}
  ]
 },
 {
  "name": "one QC typed onto another vial alone is fine",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "qc", "vial": 50, "name": "AF26"},
   {"kind": "sample", "vial": null, "name": "26-1001"}
  ],
  "expect": [
   {"vial": 50, "pinned": true, "problem": null},
   {"vial": 3, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a sample typed onto the QC vial with no QC run is kept",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": 2, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"}
  ],
  "expect": [
   {"vial": 2, "pinned": true, "problem": null},
   {"vial": 3, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a sample typed onto the QC vial with a QC run: both clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "qc", "vial": null, "name": "AF26"},
   {"kind": "sample", "vial": 2, "name": "26-1001"}
  ],
  "expect": [
   {"vial": 2, "pinned": false, "problem": "clash"},
   {"vial": 2, "pinned": true, "problem": "clash"}
  ]
 },
 {
  "name": "a blank typed onto the QC vial with a QC run: different kinds clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "qc", "vial": null, "name": "AF26"},
   {"kind": "blank", "vial": 2, "name": "Blank"}
  ],
  "expect": [
   {"vial": 2, "pinned": false, "problem": "clash"},
   {"vial": 2, "pinned": true, "problem": "clash"}
  ]
 },
 {
  "name": "a blank and a QC both typed onto the blank vial clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "blank", "vial": 1, "name": "Blank"},
   {"kind": "qc", "vial": 1, "name": "AF26"}
  ],
  "expect": [
   {"vial": 1, "pinned": true, "problem": "clash"},
   {"vial": 1, "pinned": true, "problem": "clash"}
  ]
 },
 {
  "name": "a sample typed onto the CAL vial with a CAL run: both clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "cal", "vial": null, "name": "CAL MIX"},
   {"kind": "sample", "vial": 100, "name": "26-1001"}
  ],
  "expect": [
   {"vial": 100, "pinned": false, "problem": "clash"},
   {"vial": 100, "pinned": true, "problem": "clash"}
  ]
 },
 {
  "name": "two samples typed onto one vial both clash; other rows keep going",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": 7, "name": "26-1001"},
   {"kind": "sample", "vial": 7, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"}
  ],
  "expect": [
   {"vial": 7, "pinned": true, "problem": "clash"},
   {"vial": 7, "pinned": true, "problem": "clash"},
   {"vial": 3, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a clash does not move the rows after it",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": 3, "name": "26-1001"},
   {"kind": "sample", "vial": 3, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"},
   {"kind": "sample", "vial": null, "name": "26-1004"}
  ],
  "expect": [
   {"vial": 3, "pinned": true, "problem": "clash"},
   {"vial": 3, "pinned": true, "problem": "clash"},
   {"vial": 4, "pinned": false, "problem": null},
   {"vial": 5, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a typed vial over the tray is over-tray",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": 101, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"}
  ],
  "expect": [
   {"vial": 101, "pinned": true, "problem": "over-tray"},
   {"vial": 3, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a typed vial 0 is outside the tray",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": 0, "name": "26-1001"}
  ],
  "expect": [
   {"vial": 0, "pinned": true, "problem": "over-tray"}
  ]
 },
 {
  "name": "a typed vial that is not a number is outside the tray",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": "5", "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"}
  ],
  "expect": [
   {"vial": "5", "pinned": true, "problem": "over-tray"},
   {"vial": 3, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "two rows typed onto one vial over the tray stay over-tray, not clash",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": 120, "name": "26-1001"},
   {"kind": "sample", "vial": 120, "name": "26-1002"}
  ],
  "expect": [
   {"vial": 120, "pinned": true, "problem": "over-tray"},
   {"vial": 120, "pinned": true, "problem": "over-tray"}
  ]
 },
 {
  "name": "clearing a typed vial: the row takes the lowest free vial, unpinned",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100},
  "rows": [
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": 9, "name": "26-1002"}
  ],
  "expect": [
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 9, "pinned": true, "problem": null}
  ]
 },
 {
  "name": "reserved vials are skipped even when their kinds are absent",
  "settings": {"tray_size": 100, "blank_vial": 3, "qc_vial": 5, "cal_vial": 7},
  "rows": [
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"},
   {"kind": "sample", "vial": null, "name": "26-1004"},
   {"kind": "sample", "vial": null, "name": "26-1005"},
   {"kind": "sample", "vial": null, "name": "26-1006"}
  ],
  "expect": [
   {"vial": 1, "pinned": false, "problem": null},
   {"vial": 2, "pinned": false, "problem": null},
   {"vial": 4, "pinned": false, "problem": null},
   {"vial": 6, "pinned": false, "problem": null},
   {"vial": 8, "pinned": false, "problem": null},
   {"vial": 9, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a CAL vial in the middle of the tray is skipped",
  "settings": {"tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 4},
  "rows": [
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"}
  ],
  "expect": [
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 5, "pinned": false, "problem": null},
   {"vial": 6, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "a tray of 10: Blank, QC, seven samples and CAL fill it exactly",
  "settings": {"tray_size": 10, "blank_vial": 1, "qc_vial": 2, "cal_vial": 10},
  "rows": [
   {"kind": "blank", "vial": null, "name": "Blank"},
   {"kind": "qc", "vial": null, "name": "AF26"},
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"},
   {"kind": "sample", "vial": null, "name": "26-1004"},
   {"kind": "sample", "vial": null, "name": "26-1005"},
   {"kind": "sample", "vial": null, "name": "26-1006"},
   {"kind": "sample", "vial": null, "name": "26-1007"},
   {"kind": "cal", "vial": null, "name": "CAL MIX"}
  ],
  "expect": [
   {"vial": 1, "pinned": false, "problem": null},
   {"vial": 2, "pinned": false, "problem": null},
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 4, "pinned": false, "problem": null},
   {"vial": 5, "pinned": false, "problem": null},
   {"vial": 6, "pinned": false, "problem": null},
   {"vial": 7, "pinned": false, "problem": null},
   {"vial": 8, "pinned": false, "problem": null},
   {"vial": 9, "pinned": false, "problem": null},
   {"vial": 10, "pinned": false, "problem": null}
  ]
 },
 {
  "name": "running out of vials: the eighth sample on a tray of 10 gets no vial",
  "settings": {"tray_size": 10, "blank_vial": 1, "qc_vial": 2, "cal_vial": 10},
  "rows": [
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"},
   {"kind": "sample", "vial": null, "name": "26-1004"},
   {"kind": "sample", "vial": null, "name": "26-1005"},
   {"kind": "sample", "vial": null, "name": "26-1006"},
   {"kind": "sample", "vial": null, "name": "26-1007"},
   {"kind": "sample", "vial": null, "name": "26-1008"}
  ],
  "expect": [
   {"vial": 3, "pinned": false, "problem": null},
   {"vial": 4, "pinned": false, "problem": null},
   {"vial": 5, "pinned": false, "problem": null},
   {"vial": 6, "pinned": false, "problem": null},
   {"vial": 7, "pinned": false, "problem": null},
   {"vial": 8, "pinned": false, "problem": null},
   {"vial": 9, "pinned": false, "problem": null},
   {"vial": null, "pinned": false, "problem": "no-vial"}
  ]
 },
 {
  "name": "a typed vial on a tray of 10 takes one of the free vials",
  "settings": {"tray_size": 10, "blank_vial": 1, "qc_vial": 2, "cal_vial": 10},
  "rows": [
   {"kind": "sample", "vial": 3, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"},
   {"kind": "sample", "vial": null, "name": "26-1003"},
   {"kind": "sample", "vial": null, "name": "26-1004"},
   {"kind": "sample", "vial": null, "name": "26-1005"},
   {"kind": "sample", "vial": null, "name": "26-1006"},
   {"kind": "sample", "vial": null, "name": "26-1007"},
   {"kind": "sample", "vial": null, "name": "26-1008"}
  ],
  "expect": [
   {"vial": 3, "pinned": true, "problem": null},
   {"vial": 4, "pinned": false, "problem": null},
   {"vial": 5, "pinned": false, "problem": null},
   {"vial": 6, "pinned": false, "problem": null},
   {"vial": 7, "pinned": false, "problem": null},
   {"vial": 8, "pinned": false, "problem": null},
   {"vial": 9, "pinned": false, "problem": null},
   {"vial": null, "pinned": false, "problem": "no-vial"}
  ]
 },
 {
  "name": "rows with no vial left do not clash with each other",
  "settings": {"tray_size": 3, "blank_vial": 1, "qc_vial": 2, "cal_vial": 3},
  "rows": [
   {"kind": "sample", "vial": null, "name": "26-1001"},
   {"kind": "sample", "vial": null, "name": "26-1002"}
  ],
  "expect": [
   {"vial": null, "pinned": false, "problem": "no-vial"},
   {"vial": null, "pinned": false, "problem": "no-vial"}
  ]
 },
 {
  "name": "a vial typed over a smaller tray is over-tray",
  "settings": {"tray_size": 10, "blank_vial": 1, "qc_vial": 2, "cal_vial": 10},
  "rows": [
   {"kind": "sample", "vial": 11, "name": "26-1001"}
  ],
  "expect": [
   {"vial": 11, "pinned": true, "problem": "over-tray"}
  ]
 }
]
```

Create `tests/chemstation/test_sequence_rules.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_sequence_rules.py -q
```

Expected: FAIL, 1 error during collection: `ModuleNotFoundError: No module named 'sequence_rules'`.

- [ ] **Step 3: Write minimal implementation**

Create `sequence_rules.py`:

```python
"""Sequence rules (spec §7, master plan §3.3): vials, data file names, paste
and CSV input, and the checks before a draft starts.

Pure and stdlib-only. ``static/js/sequence_logic.js`` mirrors ``assign_vials``;
both run every case in ``tests/fixtures/chemstation/assign_vials_cases.json``.
"""
from __future__ import annotations

import csv
import io
import re

import cs_rules

RUN_KINDS = ("sample", "test", "qc", "blank", "cal")
REUSABLE = {"blank": "blank_vial", "qc": "qc_vial", "cal": "cal_vial"}
MAX_RUNS = 200


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _reserved(settings: dict) -> set:
    return {settings[key] for key in REUSABLE.values()}


def assign_vials(rows: list[dict], settings: dict) -> list[dict]:
    """One ``{"vial", "pinned", "problem"}`` per row, in run order.

    1. A typed vial (``row["vial"]`` not ``None``) is kept, ``pinned``;
       ``"over-tray"`` when it is not a whole number from 1 to ``tray_size``.
    2. An untyped ``blank``/``qc``/``cal`` takes its saved vial, not pinned.
    3. Every other untyped row, in order, takes the lowest vial from 1 that no
       row typed, that is not reserved (the three saved vials) and that no
       earlier row was given; none left: vial ``None``, ``"no-vial"``.
    4. Two or more rows on one vial (inside the tray) all get ``"clash"``,
       unless every row on it is the same reusable kind and the vial is that
       kind's saved vial (re-injecting from one vial). ``"over-tray"`` wins
       over ``"clash"``.

    ``settings`` needs ``tray_size``, ``blank_vial``, ``qc_vial``, ``cal_vial``.
    """
    tray = settings["tray_size"]
    reserved = _reserved(settings)
    typed = {row.get("vial") for row in rows if _is_int(row.get("vial"))}
    out: list[dict] = []
    candidate = 1
    for row in rows:
        kind, vial = row.get("kind"), row.get("vial")
        if vial is not None:
            ok = _is_int(vial) and 1 <= vial <= tray
            out.append({"vial": vial, "pinned": True, "problem": None if ok else "over-tray"})
        elif kind in REUSABLE:
            saved = settings[REUSABLE[kind]]
            out.append({"vial": saved, "pinned": False,
                        "problem": None if 1 <= saved <= tray else "over-tray"})
        else:
            while candidate <= tray and (candidate in typed or candidate in reserved):
                candidate += 1
            if candidate <= tray:
                out.append({"vial": candidate, "pinned": False, "problem": None})
                candidate += 1
            else:
                out.append({"vial": None, "pinned": False, "problem": "no-vial"})
    on_vial: dict[int, list[int]] = {}
    for i, assigned in enumerate(out):
        if assigned["problem"] is None:
            on_vial.setdefault(assigned["vial"], []).append(i)
    for vial, indexes in on_vial.items():
        if len(indexes) < 2:
            continue
        kinds = {rows[i].get("kind") for i in indexes}
        if len(kinds) == 1:
            kind = next(iter(kinds))
            if kind in REUSABLE and settings[REUSABLE[kind]] == vial:
                continue
        for i in indexes:
            out[i]["problem"] = "clash"
    return out
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_sequence_rules.py -q
```

Expected: PASS, `36 passed` (33 cases, shape, inputs untouched, constants).

- [ ] **Step 5: Commit**

```bash
git add sequence_rules.py tests/chemstation/test_sequence_rules.py tests/fixtures/chemstation/assign_vials_cases.json
git commit -m "v9 P: assign_vials and the shared vial cases" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P5: `sequence_rules.vial_for_insert` and `data_file_name`

**Files:**
- Modify: `sequence_rules.py` (append)
- Test: `tests/chemstation/test_sequence_rules.py` (append)

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_sequence_rules.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_sequence_rules.py -q
```

Expected: FAIL, `30 failed, 36 passed`: `AttributeError: module 'sequence_rules' has no attribute 'vial_for_insert'` (and `data_file_name`).

- [ ] **Step 3: Write minimal implementation**

Append to `sequence_rules.py`:

```python
def vial_for_insert(kind: str, typed: int | None, used: set[int],
                    settings: dict) -> tuple[int | None, str | None]:
    """The vial for a run inserted after start (vials are frozen then).

    Typed: ``(typed, problem)``, problem ``"over-tray"`` outside 1..tray_size,
    ``"clash"`` when ``typed`` is in ``used`` and it is not a reusable kind on
    its saved vial, else ``None``. Untyped reusable kind: its saved vial.
    Otherwise the lowest vial not in ``used`` and not reserved; none left:
    ``(None, "no-vial")``. ``typed`` must be an ``int`` or ``None``
    (``ValueError`` otherwise: the route answers 400).
    """
    tray = settings["tray_size"]
    if typed is not None:
        if not _is_int(typed):
            raise ValueError("the vial must be a whole number")
        if not 1 <= typed <= tray:
            return typed, "over-tray"
        own = kind in REUSABLE and settings[REUSABLE[kind]] == typed
        if typed in used and not own:
            return typed, "clash"
        return typed, None
    if kind in REUSABLE:
        return settings[REUSABLE[kind]], None
    reserved = _reserved(settings)
    for vial in range(1, tray + 1):
        if vial not in used and vial not in reserved:
            return vial, None
    return None, "no-vial"


def data_file_name(instrument_id: str, run_id: int, attempt: int) -> str:
    """``<CODE>_R<run id, 6 digits>`` for attempt 1, ``…_<n>`` for attempt n > 1.

    CODE is the instrument id upper-cased with only ``A-Z0-9`` kept, at most 8
    characters (``"gc2"`` → ``"GC2"``, ``"gc-2"`` → ``"GC2"``). The name always
    passes ``cs_rules.valid_data_file``; a run id or attempt below 1 is a
    ``ValueError``.
    """
    for label, value in (("run_id", run_id), ("attempt", attempt)):
        if not _is_int(value) or value < 1:
            raise ValueError(f"{label} must be a whole number from 1")
    code = re.sub(r"[^A-Z0-9]", "", str(instrument_id).upper())[:8]
    name = f"{code}_R{run_id:06d}" + (f"_{attempt}" if attempt > 1 else "")
    if not cs_rules.valid_data_file(name):
        raise ValueError(f"{name!r} is not a valid data file name")
    return name
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_sequence_rules.py -q
```

Expected: PASS, `66 passed`.

- [ ] **Step 5: Commit**

```bash
git add sequence_rules.py tests/chemstation/test_sequence_rules.py
git commit -m "v9 P: vial_for_insert and data_file_name" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P6: `sequence_rules.split_paste` and `parse_csv`

**Files:**
- Modify: `sequence_rules.py` (append)
- Test: `tests/chemstation/test_sequence_rules.py` (append)

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_sequence_rules.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_sequence_rules.py -q
```

Expected: FAIL, `26 failed, 66 passed`: `AttributeError: module 'sequence_rules' has no attribute 'split_paste'` (and `parse_csv`).

- [ ] **Step 3: Write minimal implementation**

Append to `sequence_rules.py`:

```python
_PASTE_SPLIT = re.compile(r"[\r\n,;\t]")
HEADER_NAMES = ("lab id", "labid", "lab_id", "sample id", "sample")
_VIAL_TEXT = re.compile(r"[0-9]{1,4}")


def _cell_at(cells: list[str], col: int | None) -> str:
    return cells[col] if col is not None and col < len(cells) else ""


def split_paste(text: str) -> list[str]:
    """A scan box paste as names: split on CR, LF, comma, semicolon and tab;
    each trimmed; empties dropped; order kept."""
    if not isinstance(text, str):
        return []
    return [part.strip() for part in _PASTE_SPLIT.split(text) if part.strip()]


def parse_csv(text: str) -> dict:
    """``{"rows": [{"name", "vial", "kind"}], "errors": [str]}`` from a CSV upload.

    Quotes per RFC 4180 (Python's ``csv``, comma-separated; a leading BOM is
    dropped). Records whose cells are all blank are skipped. The first
    non-blank record is a header when one of its cells, trimmed and
    lower-cased, is in ``HEADER_NAMES``: that cell's column holds the names,
    and optional ``vial`` and ``kind`` columns are read. Without a header the
    first cell of each record is the name. More than ``MAX_RUNS`` data rows:
    no rows and one error. A row with no name, a vial that is not a whole
    number, or a kind not in ``RUN_KINDS`` is left out with an error naming
    its line (the record's number in the file, the header and blank lines
    counted). Names are not checked here (``check_runs`` does that).
    """
    if not isinstance(text, str):
        return {"rows": [], "errors": ["The file is not text."]}
    if text.startswith("﻿"):
        text = text[1:]
    try:
        records = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        return {"rows": [], "errors": [f"The file could not be read as CSV ({exc})."]}
    numbered = [(n, [cell.strip() for cell in record])
                for n, record in enumerate(records, start=1)
                if any(cell.strip() for cell in record)]
    name_col, vial_col, kind_col = 0, None, None
    if numbered:
        first = [cell.lower() for cell in numbered[0][1]]
        header = next((i for i, cell in enumerate(first) if cell in HEADER_NAMES), None)
        if header is not None:
            name_col = header
            vial_col = first.index("vial") if "vial" in first else None
            kind_col = first.index("kind") if "kind" in first else None
            numbered = numbered[1:]
    if len(numbered) > MAX_RUNS:
        return {"rows": [], "errors": [
            f"The file has {len(numbered)} rows; a sequence holds at most {MAX_RUNS} runs. "
            "Nothing was added."]}
    rows: list[dict] = []
    errors: list[str] = []
    for n, cells in numbered:
        name = _cell_at(cells, name_col)
        if not name:
            errors.append(f"Line {n}: no Lab ID.")
            continue
        vial_text, kind = _cell_at(cells, vial_col), _cell_at(cells, kind_col).lower()
        if vial_text and not _VIAL_TEXT.fullmatch(vial_text):
            errors.append(f"Line {n}: the vial must be a whole number.")
            continue
        if kind and kind not in RUN_KINDS:
            errors.append(f"Line {n}: the kind must be one of {', '.join(RUN_KINDS)}.")
            continue
        rows.append({"name": name, "vial": int(vial_text) if vial_text else None,
                     "kind": kind or None})
    if not rows and not errors:
        errors.append("The file has no Lab IDs.")
    return {"rows": rows, "errors": errors}
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_sequence_rules.py -q
```

Expected: PASS, `92 passed`.

- [ ] **Step 5: Commit**

```bash
git add sequence_rules.py tests/chemstation/test_sequence_rules.py
git commit -m "v9 P: split_paste and parse_csv" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P7: `sequence_rules.check_runs`

**Files:**
- Modify: `sequence_rules.py` (append)
- Test: `tests/chemstation/test_sequence_rules.py` (append)

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_sequence_rules.py`:

```python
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
    ]


def test_check_runs_no_vial_left():
    settings = {"tray_size": 3, "blank_vial": 1, "qc_vial": 2, "cal_vial": 3}
    out = sequence_rules.check_runs([_run("sample", "26-1001")], settings, INVENTORY,
                                    "D2887.M", {})
    assert out["errors"] == [{"row": 0, "message": "No free vial is left in the tray."}]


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
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_sequence_rules.py -q
```

Expected: FAIL, `12 failed, 92 passed`: `AttributeError: module 'sequence_rules' has no attribute 'check_runs'`.

- [ ] **Step 3: Write minimal implementation**

Append to `sequence_rules.py`:

```python
NAME_RULE = ("The name must be 1–40 letters, digits, spaces, _ - or ., "
             "with no space at either end.")


def check_runs(rows: list[dict], settings: dict, inventory: set[str], method: str | None,
               already_run: dict[str, str]) -> dict:
    """The checks before a draft starts (spec §7 "Checks"); no side effects.

    ``{"ok", "errors": [{"row", "message"}], "notes": [{"row", "message"}],
    "vials": assign_vials(rows, settings)}``. ``row`` is the 0-based index
    into ``rows`` (``None`` for the whole sequence); messages never repeat the
    row number (the page shows them beside the row). ``ok`` is "no errors";
    notes never block. ``inventory`` is the GC PC's method names (exact
    match); ``already_run`` maps a Lab ID (matched case-insensitively) to
    where and when it ran, e.g. ``"Ran on GC-1 yesterday"``. Notes are for
    ``sample`` runs only: a Lab ID that is in the list more than once, and
    one that already ran.
    """
    errors: list[dict] = []
    notes: list[dict] = []
    count = len(rows)
    if count == 0:
        errors.append({"row": None, "message": "Add at least one run."})
    if count > MAX_RUNS:
        errors.append({"row": None,
                       "message": f"A sequence holds at most {MAX_RUNS} runs; this one has {count}."})
    if method is None:
        errors.append({"row": None, "message": "Choose a method."})
    elif not cs_rules.valid_method(method):
        errors.append({"row": None,
                       "message": "The method must be a ChemStation method name like D2887.M."})
    elif not inventory:
        errors.append({"row": None, "message": "The GC PC hasn't sent its method list yet."})
    elif method not in inventory:
        errors.append({"row": None, "message": f"{method} is not on the GC PC."})
    vials = assign_vials(rows, settings)
    tray = settings["tray_size"]
    ran = {str(key).casefold(): text for key, text in (already_run or {}).items()}
    first_at: dict[str, int] = {}
    for i, (row, vial) in enumerate(zip(rows, vials)):
        kind, name = row.get("kind"), row.get("name")
        if kind not in RUN_KINDS:
            errors.append({"row": i, "message": "The kind must be one of "
                                                f"{', '.join(RUN_KINDS)}."})
        if not cs_rules.valid_sample_name(name):
            errors.append({"row": i, "message": NAME_RULE})
        if vial["problem"] == "clash":
            errors.append({"row": i, "message": f"Vial {vial['vial']} is used by more than one run."})
        elif vial["problem"] == "over-tray":
            errors.append({"row": i, "message": f"This vial is not in the tray (1–{tray})."})
        elif vial["problem"] == "no-vial":
            errors.append({"row": i, "message": "No free vial is left in the tray."})
        if kind == "sample" and isinstance(name, str):
            key = name.casefold()
            if key in first_at:
                notes.append({"row": i,
                              "message": f"This Lab ID is also run {first_at[key] + 1} in this list."})
            else:
                first_at[key] = i
            if key in ran:
                notes.append({"row": i, "message": f"{ran[key]} · run again?"})
    return {"ok": not errors, "errors": errors, "notes": notes, "vials": vials}
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_sequence_rules.py -q
```

Expected: PASS, `104 passed`.

- [ ] **Step 5: Commit**

```bash
git add sequence_rules.py tests/chemstation/test_sequence_rules.py
git commit -m "v9 P: check_runs" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P8: `gate`: the facts, `settled`, `all_settled`, `next_waiting`

**Files:**
- Create: `gate.py`
- Test: `tests/chemstation/test_gate.py`

- [ ] **Step 1: Write the failing test**

Create `tests/chemstation/test_gate.py`:

```python
"""gate (master plan §3.4, spec §10): settled, next_waiting and every row of
decide in order, with the earlier row winning where two apply."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import gate
from gate import Decision, GateFacts, RunFact

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)


def run(rid, kind="sample", state="waiting", *, position=None, vial=None, resolution=None,
        verdict=None, ended_at=None):
    return RunFact(id=rid, position=rid if position is None else position, kind=kind,
                   state=state, vial=vial, resolution=resolution, verdict=verdict,
                   ended_at=ended_at)


def facts(*runs, **changes):
    values = dict(seq_state="running", runs=tuple(runs), control_ok=True, control_item=None,
                  trial_open=False, blank_vial=1, qc_only=False, latest_first_verdict=None,
                  verdict_minutes=20, now=NOW)
    values.update(changes)
    return GateFacts(**values)


@pytest.mark.parametrize("r,expected", [
    (run(1, state="removed"), True),
    (run(1, state="skipped"), True),
    (run(1, state="ended"), True),
    (run(1, "blank", "ended"), True),
    (run(1, "qc", "ended", verdict="pass"), True),
    (run(1, "qc", "ended", verdict="fail"), True),
    (run(1, "qc", "ended"), False),
    (run(1, "qc", "ended", verdict="no-verdict"), False),
    (run(1, "qc", "ended", verdict="no-verdict", resolution="rerun-qc"), True),
    (run(1, "qc", "ended", resolution="treat-as-failed"), True),
    (run(1, state="failed"), False),
    (run(1, state="failed", resolution="skip"), True),
    (run(1, state="refused"), False),
    (run(1, state="unknown"), False),
    (run(1, state="ended", resolution="ran"), True),
    (run(1), False),
    (run(1, state="starting"), False),
    (run(1, state="running"), False),
    (run(1, state="waiting", resolution="retry"), False),
    (run(1, state="starting", resolution="retry"), False),
])
def test_settled(r, expected):
    assert gate.settled(r) is expected


def test_all_settled():
    assert gate.all_settled([]) is True
    assert gate.all_settled([run(1, state="ended"), run(2, state="removed")]) is True
    assert gate.all_settled([run(1, state="ended"), run(2, "qc", "ended")]) is False


def test_next_waiting_is_the_lowest_position():
    runs = [run(5, position=3), run(6, state="ended", position=1), run(7, position=2)]
    assert gate.next_waiting(runs).id == 7
    assert gate.next_waiting([run(1, state="ended")]) is None
    assert gate.next_waiting([]) is None


def test_dataclasses_are_frozen_and_decision_defaults():
    d = Decision("hold", "paused")
    assert (d.run_id, d.item, d.late) == (None, None, False)
    with pytest.raises(Exception):
        d.reason = "go"
    with pytest.raises(Exception):
        run(1).state = "ended"
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_gate.py -q
```

Expected: FAIL, 1 error during collection: `ModuleNotFoundError: No module named 'gate'`.

- [ ] **Step 3: Write minimal implementation**

Create `gate.py`:

```python
"""The gate (spec §10, master plan §3.4): one pure answer to every
``POST /api/agent/chemstation/sequences/<id>/next``.

``decide`` walks spec §10's rows in order and the first that applies wins.
It returns codes only (``Decision.reason``); the run page words them
(``static/js/run_view.js``). Times are aware UTC ``datetime``s.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

ACTIVE = ("starting", "running", "paused")
IN_FLIGHT = ("starting", "running")
NEEDS_A_PERSON = ("failed", "refused", "unknown")
JUDGED = ("pass", "fail")


@dataclass(frozen=True)
class RunFact:
    id: int
    position: int
    kind: str                  # RUN_KINDS
    state: str                 # waiting|starting|running|ended|failed|refused|unknown|removed|skipped
    vial: int | None
    resolution: str | None     # retry|skip|ran|rerun-qc|treat-as-failed|None
    verdict: str | None        # qc runs: first verdict outcome pass|fail|no-verdict, else None
    ended_at: datetime | None


@dataclass(frozen=True)
class GateFacts:
    seq_state: str
    runs: tuple[RunFact, ...]
    control_ok: bool           # cs_control_enabled AND run_setup items 1,2,3,5,8 pass
    control_item: int | None   # the first failing item (None when only the switch is off)
    trial_open: bool
    blank_vial: int
    qc_only: bool
    latest_first_verdict: str | None   # GC's newest first verdict since QC only last ended
    verdict_minutes: int
    now: datetime


@dataclass(frozen=True)
class Decision:
    decision: str              # go|hold|stop
    reason: str                # stopped|control-off|paused|run-in-progress|needs-a-person|
                               # waiting-qc|no-limits|qc-only|nothing-to-run|go
    run_id: int | None = None  # go: the run to start; needs-a-person/waiting-qc/no-limits: the run
    item: int | None = None    # control-off: the failing checklist item
    late: bool = False         # waiting-qc past verdict_minutes


def settled(r: RunFact) -> bool:
    """Removed, skipped, resolved, or ended (a ``qc`` run only with a pass or
    fail verdict). A waiting, starting or running run is never settled, even
    with a resolution left on it."""
    if r.state == "waiting" or r.state in IN_FLIGHT:
        return False
    if r.state in ("removed", "skipped") or r.resolution is not None:
        return True
    return r.state == "ended" and (r.kind != "qc" or r.verdict in JUDGED)


def all_settled(runs: Iterable[RunFact]) -> bool:
    """Every run settled (true for no runs): the caller then finishes the sequence."""
    return all(settled(r) for r in runs)


def _in_order(runs: Iterable[RunFact]) -> list[RunFact]:
    return sorted(runs, key=lambda r: (r.position, r.id))


def next_waiting(runs: Iterable[RunFact]) -> RunFact | None:
    """The ``waiting`` run with the lowest position, or ``None``."""
    return next((r for r in _in_order(runs) if r.state == "waiting"), None)
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_gate.py -q
```

Expected: PASS, `23 passed`.

- [ ] **Step 5: Commit**

```bash
git add gate.py tests/chemstation/test_gate.py
git commit -m "v9 P: gate facts and settled" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P9: `gate.decide`: spec §10 rows 1–9

**Files:**
- Modify: `gate.py` (append)
- Test: `tests/chemstation/test_gate.py` (append)

Every row of §10 in order, the lost-report case (row 4), the trial (row 2), late `waiting-qc` (row 6), and one case per adjacent pair of rows where both apply (the earlier wins). Codes only: the wording is lane J's `run_view.js`.

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_gate.py`:

```python
def hold(reason, **kw):
    return Decision("hold", reason, **kw)


# Row 1: the sequence is over (or never started) -> stop.
@pytest.mark.parametrize("state", ["cancelled", "finished", "draft", "something-new"])
def test_row1_stop(state):
    assert gate.decide(facts(run(1), seq_state=state)) == Decision("stop", "stopped")


def test_row1_starting_is_active():
    assert gate.decide(facts(run(1), seq_state="starting")) == Decision("go", "go", run_id=1)


# Row 2: control off, and the supervised trial.
def test_row2_control_off_switch():
    assert gate.decide(facts(run(1), control_ok=False)) == hold("control-off")


def test_row2_control_off_names_the_item():
    assert gate.decide(facts(run(1), control_ok=False, control_item=2)) == hold("control-off",
                                                                                  item=2)


def test_row2_trial_lets_a_blank_on_the_blank_vial_through():
    f = facts(run(1, "blank", vial=1), run(2, "blank", vial=1), control_ok=False,
              trial_open=True)
    assert gate.decide(f) == Decision("go", "go", run_id=1)


@pytest.mark.parametrize("upcoming", [
    run(1, "blank", vial=5),
    run(1, "blank", vial=None),
    run(1, "sample", vial=1),
    run(1, "qc", vial=1),
    run(1, "test", vial=1),
    run(1, "cal", vial=1),
])
def test_row2_trial_holds_anything_else(upcoming):
    f = facts(upcoming, control_ok=False, trial_open=True)
    assert gate.decide(f) == hold("control-off")


def test_row2_trial_never_overrides_a_failing_item():
    f = facts(run(1, "blank", vial=1), control_ok=False, control_item=2, trial_open=True)
    assert gate.decide(f) == hold("control-off", item=2)


def test_row2_trial_closed_holds_the_blank():
    f = facts(run(1, "blank", vial=1), control_ok=False, trial_open=False)
    assert gate.decide(f) == hold("control-off")


def test_row2_trial_with_nothing_waiting_holds_control_off():
    f = facts(run(1, "blank", "ended", vial=1), control_ok=False, trial_open=True)
    assert gate.decide(f) == hold("control-off")


def test_row2_trial_still_holds_while_its_blank_runs():
    f = facts(run(1, "blank", "running", vial=1), run(2, "blank", vial=1), control_ok=False,
              trial_open=True)
    assert gate.decide(f) == hold("run-in-progress")


# Row 3: paused.
def test_row3_paused():
    assert gate.decide(facts(run(1), seq_state="paused")) == hold("paused")


# Row 4: a run in progress, including a lost report.
@pytest.mark.parametrize("state", ["starting", "running"])
def test_row4_run_in_progress(state):
    f = facts(run(1, state="ended"), run(2, state=state), run(3))
    assert gate.decide(f) == hold("run-in-progress")


def test_row4_lost_report_holds_until_the_outbox_delivers_it():
    # The go marked run 2 starting; its "started"/"ended" reports were lost, so the
    # hub still has it starting an hour later. The agent asks again: nothing starts.
    f = facts(run(1, state="ended"), run(2, state="starting"), run(3),
              now=NOW + timedelta(hours=1))
    assert gate.decide(f) == hold("run-in-progress")


# Row 5: a run that needs a person.
@pytest.mark.parametrize("state", ["failed", "refused", "unknown"])
def test_row5_needs_a_person(state):
    f = facts(run(1, state="ended"), run(2, state=state), run(3))
    assert gate.decide(f) == hold("needs-a-person", run_id=2)


def test_row5_names_the_earliest_run():
    f = facts(run(7, state="unknown", position=4), run(8, state="failed", position=2), run(9))
    assert gate.decide(f) == hold("needs-a-person", run_id=8)


@pytest.mark.parametrize("resolution", ["skip", "ran"])
def test_row5_resolved_runs_do_not_hold(resolution):
    f = facts(run(1, state="failed", resolution=resolution), run(2))
    assert gate.decide(f) == Decision("go", "go", run_id=2)


# Row 6: a QC waiting for its verdict.
def test_row6_waiting_qc():
    f = facts(run(1, "qc", "ended", ended_at=NOW - timedelta(minutes=10)), run(2))
    assert gate.decide(f) == hold("waiting-qc", run_id=1)


def test_row6_waiting_qc_late_after_verdict_minutes():
    on_time = facts(run(1, "qc", "ended", ended_at=NOW - timedelta(minutes=20)), run(2))
    late = facts(run(1, "qc", "ended", ended_at=NOW - timedelta(minutes=20, seconds=1)), run(2))
    assert gate.decide(on_time) == hold("waiting-qc", run_id=1)
    assert gate.decide(late) == hold("waiting-qc", run_id=1, late=True)
    longer = facts(run(1, "qc", "ended", ended_at=NOW - timedelta(minutes=21)), run(2),
                   verdict_minutes=30)
    assert gate.decide(longer) == hold("waiting-qc", run_id=1)


def test_row6_waiting_qc_without_an_end_time_is_not_late():
    f = facts(run(1, "qc", "ended", ended_at=None), run(2))
    assert gate.decide(f) == hold("waiting-qc", run_id=1)


def test_row6_waiting_qc_even_with_nothing_left_to_run():
    f = facts(run(1, "qc", "ended", ended_at=NOW))
    assert gate.decide(f) == hold("waiting-qc", run_id=1)


def test_row6_no_limits():
    f = facts(run(1, "qc", "ended", verdict="no-verdict", ended_at=NOW), run(2))
    assert gate.decide(f) == hold("no-limits", run_id=1)


def test_row6_an_unexpected_verdict_holds_as_no_limits():
    f = facts(run(1, "qc", "ended", verdict="maybe", ended_at=NOW), run(2))
    assert gate.decide(f) == hold("no-limits", run_id=1)


@pytest.mark.parametrize("r", [
    run(1, "qc", "ended", verdict="pass"),
    run(1, "qc", "ended", verdict="no-verdict", resolution="rerun-qc"),
    run(1, "qc", "ended", resolution="treat-as-failed"),
    run(1, "qc", "removed"),
])
def test_row6_settled_qc_runs_do_not_hold(r):
    assert gate.decide(facts(r, run(2))) == Decision("go", "go", run_id=2)


# Row 7: QC only holds customer samples.
@pytest.mark.parametrize("qc_only,latest", [(True, None), (True, "pass"), (False, "fail")])
def test_row7_qc_only_holds_a_sample(qc_only, latest):
    f = facts(run(1, "qc", "ended", verdict="fail"), run(2), qc_only=qc_only,
              latest_first_verdict=latest)
    assert gate.decide(f) == hold("qc-only")


@pytest.mark.parametrize("kind", ["blank", "cal", "qc", "test"])
def test_row7_qc_only_lets_other_kinds_run(kind):
    f = facts(run(1, kind, vial=1), run(2), qc_only=True, latest_first_verdict="fail")
    assert gate.decide(f) == Decision("go", "go", run_id=1)


@pytest.mark.parametrize("latest", [None, "pass", "no-verdict"])
def test_row7_no_hold_without_qc_only_or_a_failed_verdict(latest):
    f = facts(run(1), latest_first_verdict=latest)
    assert gate.decide(f) == Decision("go", "go", run_id=1)


# Row 8: nothing waiting.
def test_row8_nothing_to_run():
    f = facts(run(1, state="ended"), run(2, state="removed"), run(3, state="skipped"))
    assert gate.decide(f) == hold("nothing-to-run")
    assert gate.all_settled(f.runs) is True


def test_row8_empty_sequence():
    assert gate.decide(facts()) == hold("nothing-to-run")


# Row 9: go with the first waiting run by position.
def test_row9_go_first_waiting_by_position():
    f = facts(run(10, position=3), run(11, state="ended", position=1), run(12, position=2),
              run(13, state="removed", position=0))
    assert gate.decide(f) == Decision("go", "go", run_id=12)


# Two rows apply: the earlier one wins.
@pytest.mark.parametrize("label,f,expected", [
    ("1 over 2", facts(run(1), seq_state="cancelled", control_ok=False),
     Decision("stop", "stopped")),
    ("2 over 3", facts(run(1), seq_state="paused", control_ok=False, control_item=8),
     hold("control-off", item=8)),
    ("3 over 4", facts(run(1, state="running"), run(2), seq_state="paused"), hold("paused")),
    ("4 over 5", facts(run(1, state="failed"), run(2, state="running"), run(3)),
     hold("run-in-progress")),
    ("5 over 6", facts(run(1, "qc", "ended"), run(2, state="refused"), run(3)),
     hold("needs-a-person", run_id=2)),
    ("6 over 7", facts(run(1, "qc", "ended", ended_at=NOW), run(2), qc_only=True),
     hold("waiting-qc", run_id=1)),
    ("6 no-limits over 7", facts(run(1, "qc", "ended", verdict="no-verdict"), run(2),
                                 latest_first_verdict="fail"),
     hold("no-limits", run_id=1)),
    ("7 over 9", facts(run(1), run(2, "blank", vial=1), qc_only=True), hold("qc-only")),
])
def test_earlier_row_wins(label, f, expected):
    assert gate.decide(f) == expected
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_gate.py -q
```

Expected: FAIL, `59 failed, 23 passed`: `AttributeError: module 'gate' has no attribute 'decide'`.

- [ ] **Step 3: Write minimal implementation**

Append to `gate.py`:

```python
def decide(f: GateFacts) -> Decision:
    """Spec §10, first match wins:

    1. sequence not starting/running/paused (cancelled, finished, or a draft
       the agent still asks about) → stop ``stopped``;
    2. control not ok → hold ``control-off`` (with the item), unless a trial
       window is open, only the switch is off (``control_item is None``) and
       the next waiting run is a ``blank`` on ``blank_vial``;
    3. paused → hold ``paused``;
    4. a run starting or running → hold ``run-in-progress`` (also a run whose
       report was lost: it stays ``starting`` until the outbox delivers it);
    5. a failed/refused/unknown run with no resolution → hold ``needs-a-person``;
    6. an ended, unresolved ``qc`` run: no verdict yet → hold ``waiting-qc``
       (``late`` past ``verdict_minutes``); a verdict that is not pass or fail
       → hold ``no-limits``;
    7. the next waiting run is a ``sample`` and QC only is on or the latest
       first verdict is a fail → hold ``qc-only``;
    8. no waiting run → hold ``nothing-to-run``;
    9. go with the first waiting run by position.
    """
    runs = _in_order(f.runs)
    upcoming = next_waiting(runs)
    if f.seq_state not in ACTIVE:
        return Decision("stop", "stopped")
    if not f.control_ok:
        trial = (f.trial_open and f.control_item is None and upcoming is not None
                 and upcoming.kind == "blank" and upcoming.vial == f.blank_vial)
        if not trial:
            return Decision("hold", "control-off", item=f.control_item)
    if f.seq_state == "paused":
        return Decision("hold", "paused")
    if any(r.state in IN_FLIGHT for r in runs):
        return Decision("hold", "run-in-progress")
    for r in runs:
        if r.state in NEEDS_A_PERSON and r.resolution is None:
            return Decision("hold", "needs-a-person", run_id=r.id)
    for r in runs:
        if r.kind == "qc" and r.state == "ended" and r.resolution is None:
            if r.verdict is None:
                late = (r.ended_at is not None
                        and f.now - r.ended_at > timedelta(minutes=f.verdict_minutes))
                return Decision("hold", "waiting-qc", run_id=r.id, late=late)
            if r.verdict not in JUDGED:
                return Decision("hold", "no-limits", run_id=r.id)
    if upcoming is not None and upcoming.kind == "sample" and (
            f.qc_only or f.latest_first_verdict == "fail"):
        return Decision("hold", "qc-only")
    if upcoming is None:
        return Decision("hold", "nothing-to-run")
    return Decision("go", "go", run_id=upcoming.id)
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_gate.py -q
```

Expected: PASS, `82 passed`.

- [ ] **Step 5: Commit**

```bash
git add gate.py tests/chemstation/test_gate.py
git commit -m "v9 P: gate.decide" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P10: `gate.lease` (spec D17)

**Files:**
- Modify: `gate.py` (append)
- Test: `tests/chemstation/test_gate.py` (append)

Uses the `run`, `facts` helpers already in `test_gate.py` (Task P8).

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_gate.py`:

```python
def lease_of(*runs, go=1, **changes):
    return gate.lease(facts(*runs, **changes), go)


def test_max_lease():
    assert gate.MAX_LEASE == 50


def test_lease_stops_after_the_first_qc():
    runs = (run(1, "blank", vial=1), run(2), run(3), run(4, "qc", vial=2), run(5),
            run(6, "qc", vial=2))
    assert lease_of(*runs) == (2, 3, 4)


def test_lease_runs_to_the_end_without_a_qc():
    assert lease_of(run(1), run(2), run(3, "test"), run(4, "cal", vial=100)) == (2, 3, 4)


def test_lease_is_empty_after_a_qc_go():
    assert lease_of(run(1, "qc", vial=2), run(2), run(3)) == ()


def test_lease_is_empty_in_a_trial():
    f = facts(run(1, "blank", vial=1), run(2, "blank", vial=1), control_ok=False,
              trial_open=True)
    assert gate.lease(f, 1) == ()


def test_lease_in_qc_only_stops_before_a_sample():
    runs = (run(1, "cal", vial=100), run(2, "blank", vial=1), run(3, "test"),
            run(4, "cal", vial=100), run(5), run(6, "blank", vial=1))
    assert lease_of(*runs, qc_only=True) == (2, 3, 4)


def test_lease_in_qc_only_still_stops_after_a_qc():
    runs = (run(1, "blank", vial=1), run(2, "cal", vial=100), run(3, "qc", vial=2),
            run(4, "qc", vial=2), run(5))
    assert lease_of(*runs, qc_only=True) == (2, 3)


def test_lease_stops_before_a_sample_after_a_failed_verdict():
    assert lease_of(run(1, "blank", vial=1), run(2), run(3, "qc", vial=2),
                    latest_first_verdict="fail") == ()


@pytest.mark.parametrize("latest", [None, "pass", "no-verdict"])
def test_lease_takes_samples_otherwise(latest):
    assert lease_of(run(1), run(2), run(3, "qc", vial=2),
                    latest_first_verdict=latest) == (2, 3)


def test_lease_is_capped():
    runs = tuple(run(i) for i in range(1, 81)) + (run(81, "qc", vial=2),)
    out = lease_of(*runs)
    assert out == tuple(range(2, 52)) and len(out) == gate.MAX_LEASE


def test_lease_ignores_runs_that_are_not_waiting():
    runs = (run(1, state="ended"), run(2), run(3, state="removed"), run(4, state="skipped"),
            run(5, state="ended"), run(6, state="failed", resolution="skip"), run(7),
            run(8, "qc", state="removed", vial=2), run(9, "qc", vial=2))
    assert lease_of(*runs, go=2) == (7, 9)


def test_lease_keeps_position_order():
    runs = (run(30, "qc", position=4, vial=2), run(10, position=1), run(40, position=5),
            run(20, position=3), run(50, "blank", position=2, vial=1))
    assert lease_of(*runs, go=10) == (50, 20, 30)


def test_lease_after_the_go_run_was_marked_starting():
    assert lease_of(run(1, state="starting"), run(2), run(3, "qc", vial=2)) == (2, 3)


def test_lease_unknown_go_run_is_empty():
    assert lease_of(run(1), run(2), go=99) == ()


def test_lease_nothing_after_the_go_run():
    assert lease_of(run(1)) == ()
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_gate.py -q
```

Expected: FAIL, `17 failed, 82 passed`: `AttributeError: module 'gate' has no attribute 'MAX_LEASE'` (and `lease`).

- [ ] **Step 3: Write minimal implementation**

Append to `gate.py`:

```python
MAX_LEASE = 50


def lease(f: GateFacts, go_run_id: int) -> tuple[int, ...]:
    """The runs the agent may start on its own after the ``go`` for
    ``go_run_id`` while the hub is unreachable (spec D17, §10 "The lease").

    The ``waiting`` runs after the go run in position order, each one the
    gate would pass once the runs before it end normally: it stops after the
    first ``qc`` run (included: nothing starts after a QC nobody has judged)
    and before a ``sample`` while QC only is on or the latest first verdict is
    a fail. Empty when the go run is a ``qc`` run (or unknown) and while a
    trial window is open. At most ``MAX_LEASE`` runs.
    """
    if f.trial_open:
        return ()
    runs = _in_order(f.runs)
    go = next((r for r in runs if r.id == go_run_id), None)
    if go is None or go.kind == "qc":
        return ()
    samples_held = f.qc_only or f.latest_first_verdict == "fail"
    out: list[int] = []
    for r in runs:
        if (r.position, r.id) <= (go.position, go.id) or r.state != "waiting":
            continue
        if r.kind == "sample" and samples_held:
            break
        out.append(r.id)
        if r.kind == "qc" or len(out) == MAX_LEASE:
            break
    return tuple(out)
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_gate.py -q
```

Expected: PASS, `99 passed`.

- [ ] **Step 5: Commit**

```bash
git add gate.py tests/chemstation/test_gate.py
git commit -m "v9 P: gate.lease" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P11: `qc_gate`: `Spec`, `QcSpecs`, `Verdict`, `parse_qc_specs`

**Files:**
- Create: `qc_gate.py`
- Test: `tests/chemstation/test_qc_gate.py`

Against the real LEM answer of 2026-12-01 (both GCs `RED` while every cut was in spec).

- [ ] **Step 1: Write the failing test**

Create `tests/chemstation/test_qc_gate.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_qc_gate.py -q
```

Expected: FAIL, 1 error during collection: `ModuleNotFoundError: No module named 'qc_gate'`.

- [ ] **Step 3: Write minimal implementation**

Create `qc_gate.py`:

```python
"""The QC judge (spec §9, master plan §3.5): LEM's limits in, a verdict out.

Pure and stdlib-only. The hub judges every QC from LEM's ``effective_specs``
and its own result row; LEM's RED/GREEN ``status`` is never read (on
2026-12-01 LEM showed both GCs RED while every cut was in spec).
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import cs_settings

@dataclass(frozen=True)
class Spec:
    test_name: str
    sample: str
    expected: float
    low: float
    high: float
    correction: float
    last_qc_value: float | None
    last_qc_at: str | None


@dataclass(frozen=True)
class QcSpecs:
    uid: str
    targets: dict[str, tuple[str, ...]]   # casefolded QC sample name -> its test names (LEM order)
    names: dict[str, str]                 # casefolded -> LEM's spelling
    specs: dict[tuple[str, str], Spec]    # (casefolded sample, test_name) -> Spec (valid entries only)
    fetched_at: datetime


@dataclass(frozen=True)
class Verdict:
    outcome: str                # pass|fail|no-verdict
    reason: str                 # plain words, e.g. "90% Recovery read 329.10, limits 331.48–338.32"
    cuts: tuple[dict, ...]      # {test, column, raw, value, low, high, expected, correction, form, ok}


def _number(value) -> float | None:
    """A finite JSON number (never a bool), else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _cell(value) -> float | None:
    """A result cell as a finite float: a number, or text that reads as one."""
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    return _number(value)


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _key(name) -> str:
    return name.strip().casefold() if isinstance(name, str) else ""


def short_test(test_name: str) -> str:
    """The part a person reads: after the last comma (``"90% Recovery"``)."""
    return test_name.rsplit(",", 1)[-1].strip() or test_name


def _spec(entry) -> Spec | None:
    if not isinstance(entry, Mapping):
        return None
    test, sample = entry.get("test_name"), entry.get("sample_id")
    if not (_text(test) and _text(sample)):
        return None
    numbers = [_number(entry.get(k)) for k in ("expected", "low", "high", "correction")]
    if any(n is None for n in numbers):
        return None
    expected, low, high, correction = numbers
    if low > high:
        return None
    at = entry.get("last_qc_at")
    return Spec(test_name=test, sample=sample.strip(), expected=expected, low=low, high=high,
                correction=correction, last_qc_value=_number(entry.get("last_qc_value")),
                last_qc_at=at if _text(at) else None)


def parse_qc_specs(payload, uid: str, fetched_at: datetime) -> QcSpecs | None:
    """The QC limits of LEM machine ``uid`` from a ``/api/machines`` body,
    or ``None`` when the body has no such machine.

    ``qc_targets`` entries need a non-empty ``sample`` and ``test``; test
    names keep LEM's spelling and order (repeats dropped). An
    ``effective_specs`` entry is kept only when ``test_name`` and
    ``sample_id`` are non-empty strings and ``expected``, ``low``, ``high``
    and ``correction`` are finite numbers (not bools) with ``low <= high``;
    the first valid entry for a (sample, test) wins. ``status`` is ignored.
    """
    if not isinstance(payload, Mapping):
        return None
    machine = next((m for m in _list(payload.get("machines"))
                    if isinstance(m, Mapping) and isinstance(uid, str)
                    and m.get("machine_uid") == uid), None)
    if machine is None:
        return None
    targets: dict[str, list[str]] = {}
    names: dict[str, str] = {}
    for target in _list(machine.get("qc_targets")):
        if not isinstance(target, Mapping):
            continue
        sample, test = target.get("sample"), target.get("test")
        if not (_text(sample) and _text(test)):
            continue
        key = _key(sample)
        names.setdefault(key, sample.strip())
        tests = targets.setdefault(key, [])
        if test not in tests:
            tests.append(test)
    specs: dict[tuple[str, str], Spec] = {}
    for entry in _list(machine.get("effective_specs")):
        spec = _spec(entry)
        if spec is not None:
            specs.setdefault((_key(spec.sample), spec.test_name), spec)
    return QcSpecs(uid=uid, targets={k: tuple(v) for k, v in targets.items()}, names=names,
                   specs=specs, fetched_at=fetched_at)
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_qc_gate.py -q
```

Expected: PASS, `24 passed`.

- [ ] **Step 5: Commit**

```bash
git add qc_gate.py tests/chemstation/test_qc_gate.py
git commit -m "v9 P: qc_gate parse_qc_specs" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P12: `qc_gate.judge`

**Files:**
- Modify: `qc_gate.py` (append)
- Test: `tests/chemstation/test_qc_gate.py` (append)

Pass, each cut out at both edges, inclusive edges, empty and unreadable cells, the correction in raw and corrected form, float noise on an edge, no limits, limits 24 h and 24 h + 1 s old, a missing target test, an invalid entry dropped, no column, the QC name in any case, no targets, and the stale-RED machines passing.

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_qc_gate.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_qc_gate.py -q
```

Expected: FAIL, `45 failed, 25 passed`: `AttributeError: module 'qc_gate' has no attribute 'judge'` (`test_default_columns_pair_every_target` already passes).

- [ ] **Step 3: Write minimal implementation**

Append to `qc_gate.py`:

```python
def _no_verdict(reason: str) -> Verdict:
    return Verdict(outcome="no-verdict", reason=reason, cuts=())


def _cut_reason(cut: dict) -> str:
    name = short_test(cut["test"])
    if cut["value"] is None:
        return f"{name} had no value"
    return (f"{name} read {cut['value']:.2f}, limits {cut['low']:.2f}–{cut['high']:.2f}")


def judge(row: Mapping[str, Any], qc_name: str, specs: QcSpecs | None,
          columns: Mapping[str, str | None], forms: Mapping[str, str], now: datetime,
          max_age: timedelta = timedelta(hours=24)) -> Verdict:
    """Judge one QC result row against LEM's limits (spec §9 "Judging").

    ``no-verdict`` (never a pass) when: no limits; limits older than
    ``max_age``; LEM names no QC sample; ``qc_name`` (case-insensitive) is
    not one of them; any of its target tests has no valid limits; any target
    test has no paired result column. Otherwise, per target test in LEM's
    order: ``raw`` is the paired cell as a number (empty or not a number:
    ``None``, the cut fails with "no value"); ``form`` is ``"raw"`` only when
    ``forms[test] == "raw"``, else ``"corrected"`` (spec §9: until the pairing
    is known, add the correction); ``value`` is ``raw`` or ``raw +
    correction``, rounded to 6 places; ``ok`` is ``low <= value <= high``.
    Any cut not ok: ``fail``; else ``pass``.
    """
    if specs is None:
        return _no_verdict("LEM's limits are not available.")
    if now - specs.fetched_at > max_age:
        hours = int(max_age.total_seconds() // 3600)
        return _no_verdict(f"LEM's limits are more than {hours} hours old.")
    if not specs.targets:
        return _no_verdict("LEM names no QC sample for this GC.")
    key = _key(qc_name)
    tests = specs.targets.get(key)
    if not tests:
        return _no_verdict(f"LEM has no QC tests for {str(qc_name).strip()}.")
    label = specs.names.get(key, str(qc_name).strip())
    for test in tests:
        if (key, test) not in specs.specs:
            return _no_verdict(f"LEM's limits for {label} are incomplete "
                               f"(no valid limits for {short_test(test)}).")
    for test in tests:
        if columns.get(test) not in cs_settings.RESULT_COLUMNS:
            return _no_verdict(f"No result column is paired with {short_test(test)}.")
    row = row if isinstance(row, Mapping) else {}
    cuts = []
    for test in tests:
        spec = specs.specs[(key, test)]
        column = columns[test]
        raw = _cell(row.get(column))
        form = "raw" if forms.get(test) == "raw" else "corrected"
        value = None if raw is None else round(raw + spec.correction if form == "corrected"
                                               else raw, 6)
        cuts.append({"test": test, "column": column, "raw": raw, "value": value,
                     "low": spec.low, "high": spec.high, "expected": spec.expected,
                     "correction": spec.correction, "form": form,
                     "ok": value is not None and spec.low <= value <= spec.high})
    failed = [cut for cut in cuts if not cut["ok"]]
    if failed:
        return Verdict(outcome="fail", reason="; ".join(_cut_reason(c) for c in failed),
                       cuts=tuple(cuts))
    return Verdict(outcome="pass", reason=f"All {len(cuts)} cuts within LEM's limits.",
                   cuts=tuple(cuts))
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_qc_gate.py -q
```

Expected: PASS, `70 passed`.

- [ ] **Step 5: Commit**

```bash
git add qc_gate.py tests/chemstation/test_qc_gate.py
git commit -m "v9 P: qc_gate.judge" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P13: `qc_gate.pairing_check` and `samples_before_bounds`

**Files:**
- Modify: `qc_gate.py` (append)
- Test: `tests/chemstation/test_qc_gate.py` (append)

Uses `with_correction`, `lem_row`, `gc2`, `COLUMNS` from Task P12's block.

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_qc_gate.py`:

```python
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
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_qc_gate.py -q
```

Expected: FAIL, `15 failed, 70 passed`: `AttributeError: module 'qc_gate' has no attribute 'pairing_check'` (and `samples_before_bounds`).

- [ ] **Step 3: Write minimal implementation**

Append to `qc_gate.py`:

```python
def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol + 1e-9


def _matching_column(hub_row: Mapping[str, Any], lem: float, correction: float,
                     tol: float) -> str | None:
    for column in cs_settings.RESULT_COLUMNS:
        raw = _cell(hub_row.get(column))
        if raw is not None and (_close(lem, raw, tol) or _close(lem, raw + correction, tol)):
            return column
    return None


def pairing_check(specs: QcSpecs, qc_name: str, columns: Mapping[str, str | None],
                  hub_row: Mapping[str, Any] | None, tol: float = 0.005) -> list[dict]:
    """Does each paired column hold what LEM recorded? (spec §9 "The pairing check")

    ``hub_row`` is the hub's result row for LEM's ``last_qc_at`` injection on
    this GC (``None``: not in the hub yet). One entry per target test of
    ``qc_name``, in LEM's order: ``{test, column, lem_value, hub_raw,
    hub_corrected, state, form, matching_column}``.

    * ``unknown``: no hub row, no valid limits for the test, or LEM has no
      ``last_qc_value``.
    * ``matches``: ``|lem - (raw + correction)| <= tol`` (form
      ``"corrected"``, checked first, so a zero correction records
      ``"corrected"``, the spec's default) or ``|lem - raw| <= tol`` (form
      ``"raw"``); ``matching_column`` is the paired column.
    * ``differs``: neither (or the paired cell is empty, or no column is
      paired); ``matching_column`` is the first of ``RESULT_COLUMNS`` whose
      raw or corrected value matches LEM, else ``None``.
    """
    key = _key(qc_name)
    out = []
    for test in specs.targets.get(key, ()):
        spec = specs.specs.get((key, test))
        column = columns.get(test)
        column = column if column in cs_settings.RESULT_COLUMNS else None
        lem = spec.last_qc_value if spec is not None else None
        correction = spec.correction if spec is not None else 0.0
        raw = _cell(hub_row.get(column)) if hub_row is not None and column else None
        corrected = None if raw is None else round(raw + correction, 6)
        entry = {"test": test, "column": column, "lem_value": lem, "hub_raw": raw,
                 "hub_corrected": corrected, "state": "unknown", "form": None,
                 "matching_column": None}
        if hub_row is not None and spec is not None and lem is not None:
            if corrected is not None and _close(lem, corrected, tol):
                entry.update(state="matches", form="corrected", matching_column=column)
            elif raw is not None and _close(lem, raw, tol):
                entry.update(state="matches", form="raw", matching_column=column)
            else:
                entry.update(state="differs",
                             matching_column=_matching_column(hub_row, lem, correction, tol))
        out.append(entry)
    return out


def _local(text: str) -> datetime:
    value = datetime.fromisoformat(str(text).strip())
    if value.tzinfo is not None:
        raise ValueError(f"{text!r} has a time zone; injection times are naive local")
    return value


def samples_before_bounds(failed_injection: str, last_pass_injection: str | None,
                          last_qc_only_end_local: str | None) -> tuple[str, str]:
    """The window of "samples that ran before a failed QC" (spec §9).

    ``start`` is the latest of the last passing QC's injection, the end of
    the GC's last QC only (as a hub-local time) and 24 hours before the
    failed QC; ``end`` is the failed QC's injection. Inputs are naive local
    ISO strings with ``T`` or a space; both come back in the store's
    ``samples.injection_dt`` form (``YYYY-MM-DD HH:MM:SS``, ``store.local_dt``)
    so the caller compares them with ``injection_dt`` as strings. Both bounds
    are exclusive (``start < injection_dt < end``).
    """
    failed = _local(failed_injection)
    start = failed - timedelta(hours=24)
    for other in (last_pass_injection, last_qc_only_end_local):
        if other is not None:
            start = max(start, _local(other))
    fmt = "%Y-%m-%d %H:%M:%S"
    return start.strftime(fmt), failed.strftime(fmt)
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_qc_gate.py -q
```

Expected: PASS, `85 passed`.

- [ ] **Step 5: Commit**

```bash
git add qc_gate.py tests/chemstation/test_qc_gate.py
git commit -m "v9 P: pairing_check and samples_before_bounds" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P14: `eta`

**Files:**
- Create: `eta.py`
- Test: `tests/chemstation/test_eta.py`

- [ ] **Step 1: Write the failing test**

Create `tests/chemstation/test_eta.py`:

```python
"""eta (master plan §3.6, spec §13): cycle times and the finish estimate."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import eta

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)


def test_constants():
    assert eta.DEFAULT_CYCLE_MIN == 20.0 and eta.FALLBACK_CAP_MIN == 90.0
    assert eta.HOLD_REASONS == ("paused", "qc-only", "needs-a-person")


def test_cycle_median_of_sequence_gaps_when_five_or_more():
    assert eta.cycle_minutes([30, 31, 29, 33, 30], [10, 10]) == 30.0
    assert eta.cycle_minutes([30, 31, 29, 33, 30, 28], []) == 30.0


def test_cycle_uses_only_the_last_20_sequence_gaps():
    gaps = [100.0] * 5 + [25.0] * 20
    assert eta.cycle_minutes(gaps, []) == 25.0
    gaps = [25.0] * 5 + [100.0] * 11 + [25.0] * 9   # all 25: median 25; last 20: 100
    assert eta.cycle_minutes(gaps, []) == 100.0


def test_cycle_four_sequence_gaps_fall_back_to_the_day():
    assert eta.cycle_minutes([30, 30, 30, 30], [40, 44, 50]) == 44.0


def test_cycle_day_gaps_capped_at_90():
    assert eta.cycle_minutes([], [95, 120, 200]) == 90.0


def test_cycle_nothing_known_is_20():
    assert eta.cycle_minutes([], []) == 20.0
    assert eta.cycle_minutes(None, None) == 20.0


def test_cycle_ignores_unusable_gaps():
    junk = [0, -5, float("nan"), float("inf"), True, "30", None]
    assert eta.cycle_minutes(junk + [30, 30, 30, 30], junk) == 20.0
    assert eta.cycle_minutes(junk, junk + [33]) == 33.0


def est(**kw):
    values = dict(current_started_at=None, current_cycle_min=None, waiting_cycles_min=[],
                  hold_reason=None, held_since=None)
    values.update(kw)
    return eta.estimate(NOW, **values)


def test_estimate_current_run_plus_waiting():
    out = est(current_started_at=NOW - timedelta(minutes=5), current_cycle_min=20.0,
              waiting_cycles_min=[20.0, 20.0])
    assert out == {"finish_at": "2026-12-01T15:55:00+00:00", "minutes_left": 55.0,
                   "on_hold": False, "hold_reason": None, "was_due_at": None}


def test_estimate_current_run_over_its_cycle_counts_zero():
    out = est(current_started_at=NOW - timedelta(minutes=30), current_cycle_min=20.0,
              waiting_cycles_min=[25.0])
    assert (out["finish_at"], out["minutes_left"]) == ("2026-12-01T15:25:00+00:00", 25.0)


def test_estimate_current_run_started_in_the_future_has_its_whole_cycle():
    out = est(current_started_at=NOW + timedelta(minutes=3), current_cycle_min=18.0)
    assert out["minutes_left"] == 18.0


def test_estimate_current_run_without_a_cycle_uses_20():
    out = est(current_started_at=NOW - timedelta(minutes=2), current_cycle_min=None)
    assert out["minutes_left"] == 18.0


def test_estimate_waiting_only():
    out = est(waiting_cycles_min=[20.0, 30.5, None, -1])
    assert out["minutes_left"] == 90.5
    assert out["finish_at"] == "2026-12-01T16:30:30+00:00"


def test_estimate_nothing_left():
    assert est() == {"finish_at": None, "minutes_left": 0.0, "on_hold": False,
                     "hold_reason": None, "was_due_at": None}


@pytest.mark.parametrize("reason", ["paused", "qc-only", "needs-a-person"])
def test_estimate_on_hold_shows_when_it_was_due(reason):
    out = est(current_started_at=NOW - timedelta(minutes=40), current_cycle_min=20.0,
              waiting_cycles_min=[20.0, 20.0], hold_reason=reason,
              held_since=NOW - timedelta(minutes=30))
    # At the hold (14:30) the run (started 14:20) had 10 min left, plus 40 waiting.
    assert out == {"finish_at": None, "minutes_left": None, "on_hold": True,
                   "hold_reason": reason, "was_due_at": "2026-12-01T15:20:00+00:00"}


def test_estimate_on_hold_without_held_since():
    out = est(waiting_cycles_min=[20.0], hold_reason="paused", held_since=None)
    assert (out["on_hold"], out["was_due_at"], out["finish_at"]) == (True, None, None)


def test_estimate_on_hold_with_nothing_left():
    out = est(hold_reason="qc-only", held_since=NOW)
    assert (out["on_hold"], out["was_due_at"]) == (True, None)


@pytest.mark.parametrize("reason", ["waiting-qc", "run-in-progress", "no-limits",
                                    "control-off", "nothing-to-run", "go"])
def test_estimate_other_reasons_are_not_a_hold(reason):
    out = est(current_started_at=NOW - timedelta(minutes=5), current_cycle_min=20.0,
              waiting_cycles_min=[20.0], hold_reason=reason, held_since=NOW)
    assert out == {"finish_at": "2026-12-01T15:35:00+00:00", "minutes_left": 35.0,
                   "on_hold": False, "hold_reason": None, "was_due_at": None}
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_eta.py -q
```

Expected: FAIL, 1 error during collection: `ModuleNotFoundError: No module named 'eta'`.

- [ ] **Step 3: Write minimal implementation**

Create `eta.py`:

```python
"""The finish-time estimate (spec §13 "ETA", master plan §3.6). Pure: the
caller passes ``now`` and the gaps; times are aware UTC ``datetime``s in and
ISO strings out."""
from __future__ import annotations

import math
import statistics
from datetime import datetime, timedelta

DEFAULT_CYCLE_MIN = 20.0
FALLBACK_CAP_MIN = 90.0
SEQUENCE_GAPS_USED = 20
SEQUENCE_GAPS_NEEDED = 5
HOLD_REASONS = ("paused", "qc-only", "needs-a-person")


def _minutes(values) -> list[float]:
    """The usable gaps: finite numbers above zero (never bools)."""
    out = []
    for value in values or ():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isfinite(value) and value > 0:
            out.append(float(value))
    return out


def cycle_minutes(sequence_gaps_min: list[float], day_gaps_min: list[float]) -> float:
    """One run's cycle time on this GC and method.

    The median of the last 20 start-to-start gaps of runs that followed one
    another in a sequence, when there are at least 5; else the median gap
    between consecutive same-day injections, at most 90; else 20. Gaps that
    are not positive finite numbers are ignored.
    """
    in_sequence = _minutes(sequence_gaps_min)[-SEQUENCE_GAPS_USED:]
    if len(in_sequence) >= SEQUENCE_GAPS_NEEDED:
        return float(statistics.median(in_sequence))
    same_day = _minutes(day_gaps_min)
    if same_day:
        return min(float(statistics.median(same_day)), FALLBACK_CAP_MIN)
    return DEFAULT_CYCLE_MIN


def _cycle(value) -> float:
    usable = _minutes([value])
    return usable[0] if usable else DEFAULT_CYCLE_MIN


def _iso(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat()


def estimate(now: datetime, *, current_started_at: datetime | None,
             current_cycle_min: float | None, waiting_cycles_min: list[float],
             hold_reason: str | None, held_since: datetime | None) -> dict:
    """``{"finish_at", "minutes_left", "on_hold", "hold_reason", "was_due_at"}``.

    Time left = the current run's ``max(0, cycle - elapsed)`` (a run started
    "in the future" has its whole cycle left; a missing cycle is 20) plus
    each waiting run's cycle (a missing or unusable one is 20).

    * On hold (``hold_reason`` in ``HOLD_REASONS``): ``finish_at`` and
      ``minutes_left`` are ``None``; ``was_due_at`` is the finish this
      estimate gave at ``held_since`` (``None`` without it).
    * Any other reason (``waiting-qc`` included) is not a hold: the estimate
      continues, and ``hold_reason`` comes back ``None``.
    * Nothing running and nothing waiting: ``finish_at`` ``None``,
      ``minutes_left`` ``0.0``.
    """
    waiting = [_cycle(c) for c in waiting_cycles_min or ()]
    has_work = current_started_at is not None or bool(waiting)

    def left_at(moment: datetime) -> float:
        current = 0.0
        if current_started_at is not None:
            elapsed = max(0.0, (moment - current_started_at).total_seconds() / 60.0)
            current = max(0.0, _cycle(current_cycle_min) - elapsed)
        return current + sum(waiting)

    if hold_reason in HOLD_REASONS:
        was_due = None
        if held_since is not None and has_work:
            was_due = _iso(held_since + timedelta(minutes=left_at(held_since)))
        return {"finish_at": None, "minutes_left": None, "on_hold": True,
                "hold_reason": hold_reason, "was_due_at": was_due}
    if not has_work:
        return {"finish_at": None, "minutes_left": 0.0, "on_hold": False, "hold_reason": None,
                "was_due_at": None}
    left = left_at(now)
    return {"finish_at": _iso(now + timedelta(minutes=left)), "minutes_left": round(left, 1),
            "on_hold": False, "hold_reason": None, "was_due_at": None}
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_eta.py -q
```

Expected: PASS, `24 passed`.

- [ ] **Step 5: Commit**

```bash
git add eta.py tests/chemstation/test_eta.py
git commit -m "v9 P: eta" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P15: `alerts_text`

**Files:**
- Create: `alerts_text.py`
- Test: `tests/chemstation/test_alerts_text.py`

Every event's exact words (with and without its facts), and the hostile test: facts carrying `lab_id` 26-1183, `customer` Acme Fuels, instrument `GC-2; 26-1183`, and hostile values in every allowed key; none of `26-1183`, `1183`, `Acme`, `Fuels` may appear in any title or body, for every event and every reason code.

- [ ] **Step 1: Write the failing test**

Create `tests/chemstation/test_alerts_text.py`:

```python
"""alerts_text (master plan §3.7, spec §12): every event's words, and no Lab
ID or customer name ever reaches a title or body."""
from __future__ import annotations

import pytest

import alerts_text
from alerts_text import compose


def test_events_and_priorities():
    assert alerts_text.EVENTS == {
        "qc-failed": "urgent", "sequence-paused": "urgent", "qc-late": "urgent",
        "qc-no-limits": "urgent", "agent-offline": "urgent", "pc-used": "high",
        "agent-restarted": "high", "sequence-started": "default",
        "sequence-finished": "default", "qc-only-ended": "default", "offline-runs": "default",
        "test": "default"}


@pytest.mark.parametrize("event,facts,title,body", [
    ("qc-failed", {"instrument": "GC-2", "cut": "90%", "value": 329.1, "low": 331.48,
                   "high": 338.32, "vial": 13},
     "GC-2: QC failed, sequence held",
     "QC 90% read 329.1 (limits 331.5–338.3). Held before vial 13; nothing else injected. "
     "GC-2 is QC only."),
    ("qc-failed", {"instrument": "GC-2",
                   "cut": "ASTM D2887/D86 - Distillation in Petroleum Products, 90% Recovery",
                   "low": 331.48, "high": 338.32},
     "GC-2: QC failed, sequence held",
     "QC 90% had no value (limits 331.5–338.3). Held before the next vial; nothing else "
     "injected. GC-2 is QC only."),
    ("qc-failed", {"instrument": "GC-2", "value": 329.1},
     "GC-2: QC failed, sequence held",
     "A QC cut read 329.1, outside LEM's limits. Held before the next vial; nothing else "
     "injected. GC-2 is QC only."),
    ("qc-failed", {},
     "The GC: QC failed, sequence held",
     "A QC cut was outside LEM's limits. Held before the next vial; nothing else injected. "
     "The GC is QC only."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "stuck", "state": "NOTREADY",
                         "minutes": 12, "vial": 14},
     "GC-2: sequence paused", "Stuck in NOTREADY for 12 min at vial 14."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "stuck"},
     "GC-2: sequence paused", "Stuck."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "error", "state": "ERROR",
                         "vial": 3},
     "GC-2: sequence paused", "ChemStation showed ERROR at vial 3."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "error"},
     "GC-2: sequence paused", "ChemStation showed an error."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "no-injection", "vial": 7},
     "GC-2: sequence paused", "Vial 7 did not inject."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "refused", "vial": 7},
     "GC-2: sequence paused", "The GC PC refused to start vial 7."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "failed", "vial": 7},
     "GC-2: sequence paused", "Vial 7 did not start."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "unknown", "vial": 7},
     "GC-2: sequence paused", "The GC PC lost track of vial 7; check it before resuming."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "external-run"},
     "GC-2: sequence paused", "A run was started at the PC."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "restarted"},
     "GC-2: sequence paused", "The agent on the GC PC restarted mid-sequence."),
    ("sequence-paused", {"instrument": "GC-2", "reason_code": "agent-offline"},
     "GC-2: sequence paused", "The GC PC stopped answering."),
    ("sequence-paused", {"instrument": "GC-2", "person": "Ryan"},
     "GC-2: sequence paused", "Paused by Ryan."),
    ("sequence-paused", {"instrument": "GC-2"},
     "GC-2: sequence paused", "A person needs to look at it."),
    ("qc-late", {"instrument": "GC-2", "minutes": 20},
     "GC-2: no QC result after 20 min",
     "The next vial waits for the QC verdict. Re-run the QC or treat it as failed on the run "
     "page."),
    ("qc-late", {"instrument": "GC-2"},
     "GC-2: QC result is late",
     "The next vial waits for the QC verdict. Re-run the QC or treat it as failed on the run "
     "page."),
    ("qc-no-limits", {"instrument": "GC-2"},
     "GC-2: can't judge QC, LEM's limits are unavailable",
     "The next vial waits. The QC is judged again when LEM's limits are back."),
    ("agent-offline", {"instrument": "GC-2", "minutes": 2},
     "GC-2: the GC PC stopped answering",
     "No word from the GC PC for 2 min while a sequence is active. It starts nothing until it "
     "is back."),
    ("agent-offline", {"instrument": "GC-2", "minutes": 2, "vial": 14},
     "GC-2: the GC PC stopped answering",
     "No word from the GC PC for 2 min while a sequence is active. It may run on its own up to "
     "vial 14, then waits."),
    ("offline-runs", {"instrument": "GC-2", "runs": 6},
     "GC-2: ran on its own while the hub was unreachable",
     "GC-2 ran 6 runs while the hub was unreachable. The results are on the run page."),
    ("offline-runs", {"instrument": "GC-2", "runs": 1},
     "GC-2: ran on its own while the hub was unreachable",
     "GC-2 ran 1 run while the hub was unreachable. The results are on the run page."),
    ("offline-runs", {},
     "The GC: ran on its own while the hub was unreachable",
     "The GC ran on its own while the hub was unreachable. The results are on the run page."),
    ("pc-used", {"instrument": "GC-2", "state": "PRERUN"},
     "GC-2: sequence paused, a run was started at the PC",
     "ChemStation went to PRERUN with no run from the hub. Resume on the run page when the PC "
     "is free."),
    ("pc-used", {"instrument": "GC-2"},
     "GC-2: sequence paused, a run was started at the PC",
     "Someone started a run at the GC PC. Resume on the run page when the PC is free."),
    ("agent-restarted", {"instrument": "GC-2", "vial": 14},
     "GC-2: sequence paused, the agent restarted",
     "The GC PC lost track of vial 14; check it before resuming."),
    ("agent-restarted", {"instrument": "GC-2"},
     "GC-2: sequence paused, the agent restarted",
     "The agent on the GC PC restarted mid-sequence. Resume on the run page."),
    ("sequence-started", {"instrument": "GC-2", "runs": 40, "finish": "17:20",
                          "person": "Ryan"},
     "GC-2: sequence started", "40 runs, done ~17:20. Started by Ryan."),
    ("sequence-started", {"instrument": "GC-2", "runs": 1},
     "GC-2: sequence started", "1 run."),
    ("sequence-started", {"instrument": "GC-2", "finish": "09:05"},
     "GC-2: sequence started", "Done ~09:05."),
    ("sequence-started", {"instrument": "GC-2"}, "GC-2: sequence started", "Started."),
    ("sequence-finished", {"instrument": "GC-2", "runs": 40},
     "GC-2: sequence finished, 40 runs", "Every run is settled; nothing is left to run."),
    ("sequence-finished", {"instrument": "GC-2"},
     "GC-2: sequence finished", "Every run is settled; nothing is left to run."),
    ("qc-only-ended", {"instrument": "GC-2", "person": "Ryan"},
     "GC-2: QC only ended by Ryan", "Customer samples can run again."),
    ("qc-only-ended", {"instrument": "GC-2"},
     "GC-2: QC only ended", "Customer samples can run again."),
    ("test", {"instrument": "GC-2", "person": "Ryan"},
     "GC-2: test alert", "Alerts from the GC hub reach this phone. Sent by Ryan."),
    ("test", {}, "GC hub: test alert", "Alerts from the GC hub reach this phone."),
])
def test_compose(event, facts, title, body):
    assert compose(event, facts) == (title, body, alerts_text.EVENTS[event])


def test_every_event_has_a_case_above():
    covered = {"qc-failed", "sequence-paused", "qc-late", "qc-no-limits", "agent-offline",
               "pc-used", "agent-restarted", "sequence-started", "sequence-finished",
               "qc-only-ended", "offline-runs", "test"}
    assert covered == set(alerts_text.EVENTS)


def test_unknown_event():
    with pytest.raises(ValueError):
        compose("lab-id-leak", {})


def test_facts_not_a_mapping():
    assert compose("qc-no-limits", None)[0] == "The GC: can't judge QC, LEM's limits are unavailable"


@pytest.mark.parametrize("cut,label", [
    ("IBP", "IBP"), ("FBP", "FBP"), ("5%", "5%"), ("95%", "95%"),
    ("ASTM D2887/D86 - Distillation in Petroleum Products, IBP", "IBP"),
    ("ASTM D2887/D86 - Distillation in Petroleum Products, 10% Recovery", "10%"),
    ("15%", None), ("100%", None), ("T90", None), ("26-1183", None), (90, None),
])
def test_cut_labels(cut, label):
    _, body, _ = compose("qc-failed", {"instrument": "GC-2", "cut": cut, "value": 1.0})
    assert body.startswith(f"QC {label} read" if label else "A QC cut read")


HOSTILE = {
    "lab_id": "26-1183", "customer": "Acme Fuels", "sample": "Acme Fuels 26-1183",
    "qc_name": "26-1183", "detail": "26-1183 for Acme Fuels", "name": "Acme Fuels",
    "instrument": "GC-2; 26-1183", "person": "Acme Fuels (26-1183)",
    "cut": "Acme Fuels 26-1183", "state": "Acme Fuels", "finish": "26-1183",
    "reason_code": "26-1183", "value": "26-1183", "low": "Acme", "high": "26-1183",
    "vial": "26-1183", "minutes": "1183 Acme", "runs": "26-1183",
}
LEAKS = ("26-1183", "1183", "Acme", "Fuels")


@pytest.mark.parametrize("event", sorted(alerts_text.EVENTS))
def test_hostile_facts_never_reach_the_text(event):
    title, body, priority = compose(event, HOSTILE)
    for leak in LEAKS:
        assert leak not in title, (event, title)
        assert leak not in body, (event, body)
    assert priority == alerts_text.EVENTS[event]


@pytest.mark.parametrize("event", sorted(alerts_text.EVENTS))
@pytest.mark.parametrize("reason", alerts_text.REASON_CODES)
def test_hostile_with_every_reason_code(event, reason):
    title, body, _ = compose(event, dict(HOSTILE, reason_code=reason))
    assert not any(leak in title + body for leak in LEAKS)


def test_hostile_instrument_and_person_are_replaced():
    title, body, _ = compose("qc-only-ended", HOSTILE)
    assert title == "The GC: QC only ended by someone"


def test_numbers_are_re_rendered():
    _, body, _ = compose("qc-failed", {"instrument": "GC-2", "cut": "90%", "value": 329.149,
                                       "low": 331, "high": 338.25, "vial": True})
    assert body.startswith("QC 90% read 329.1 (limits 331.0–338.2). Held before the next vial")
    _, body, _ = compose("qc-failed", {"value": float("nan"), "low": float("inf"), "high": 1})
    assert body.startswith("A QC cut was outside LEM's limits.")
    title, _, _ = compose("qc-late", {"minutes": 19.6})
    assert title == "The GC: no QC result after 20 min"
    _, body, _ = compose("sequence-paused", {"reason_code": "stuck", "vial": 151})
    assert body == "Stuck."
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_alerts_text.py -q
```

Expected: FAIL, 1 error during collection: `ModuleNotFoundError: No module named 'alerts_text'`.

- [ ] **Step 3: Write minimal implementation**

Create `alerts_text.py`:

```python
"""The words of every ntfy alert (spec §12, master plan §3.7). Pure.

No customer names or Lab IDs, ever (decision D7): ``compose`` reads only
``ALLOWED_FACTS`` and re-renders each one: numbers through ``format``, the
instrument and person names only when they pass a strict character check,
cuts, ChemStation states, finish times and reason codes only from fixed
lists. Anything else is dropped or replaced by fixed words.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping

import cs_rules

EVENTS = {  # event: priority (ntfy names)
    "qc-failed": "urgent", "sequence-paused": "urgent", "qc-late": "urgent", "qc-no-limits": "urgent",
    "agent-offline": "urgent", "pc-used": "high", "agent-restarted": "high",
    "sequence-started": "default", "sequence-finished": "default", "qc-only-ended": "default",
    "offline-runs": "default", "test": "default"}
ALLOWED_FACTS = ("instrument", "cut", "value", "low", "high", "vial", "minutes", "state",
                 "runs", "finish", "person", "reason_code")
CUT_LABELS = ("IBP", "5%", "10%", "20%", "30%", "40%", "50%", "60%", "70%", "80%", "90%",
              "95%", "FBP")
REASON_CODES = ("stuck", "error", "no-injection", "refused", "failed", "unknown",
                "external-run", "restarted", "agent-offline")
CS_STATES = ("STANDBY", "PRERUN", "INJECTING", "RUN", "POSTRUN", "NOTREADY", "ERROR", "BREAK",
             "READY", "BUSY")
_NAME_RE = re.compile(r"[A-Za-z0-9 _.\-]{1,40}")
_TIME_RE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_CUT_TAIL_RE = re.compile(r"(?:^|\s)(ibp|fbp|(\d{1,2})%(?: recovery)?)$")


def _name(value, fallback: str | None) -> str | None:
    """A name from the hub's own records, or ``fallback`` when it is absent or
    holds anything but letters, digits, space, ``_ . -`` (1–40)."""
    if value is None:
        return fallback
    if isinstance(value, str) and _NAME_RE.fullmatch(value.strip()):
        return value.strip()
    return fallback


def _cut(value) -> str | None:
    """A known cut label, from a label or a LEM test name's ending."""
    if not isinstance(value, str):
        return None
    if value in CUT_LABELS:
        return value
    match = _CUT_TAIL_RE.search(value.rsplit(",", 1)[-1].strip().casefold())
    if match is None:
        return None
    label = match.group(1).upper() if match.group(2) is None else f"{int(match.group(2))}%"
    return label if label in CUT_LABELS else None


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _reading(value) -> str | None:
    number = _number(value)
    return None if number is None else format(number, ".1f")


def _minutes(value) -> str | None:
    number = _number(value)
    return None if number is None or number < 0 else format(number, ".0f")


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _vial(value) -> str | None:
    ok = cs_rules.valid_vial(value, cs_rules.TRAY_MAX)
    return str(value) if ok else None


def _runs(n: int) -> str:
    return f"{n} run" if n == 1 else f"{n} runs"


def compose(event: str, facts: Mapping) -> tuple[str, str, str]:
    """``(title, body, priority)`` for one alert; ``ValueError`` for an unknown event."""
    if event not in EVENTS:
        raise ValueError(f"unknown alert event: {event!r}")
    raw = facts if isinstance(facts, Mapping) else {}
    f = {key: raw.get(key) for key in ALLOWED_FACTS}
    gc = _name(f["instrument"], None)
    who = gc or "The GC"
    person = _name(f["person"], "someone")
    cut = _cut(f["cut"])
    value, low, high = _reading(f["value"]), _reading(f["low"]), _reading(f["high"])
    vial, minutes = _vial(f["vial"]), _minutes(f["minutes"])
    runs = _count(f["runs"])
    state = f["state"] if f["state"] in CS_STATES else None
    finish = f["finish"] if isinstance(f["finish"], str) and _TIME_RE.fullmatch(f["finish"]) else None
    code = f["reason_code"] if f["reason_code"] in REASON_CODES else None

    if event == "qc-failed":
        title = f"{who}: QC failed, sequence held"
        what = f"QC {cut}" if cut else "A QC cut"
        limits = f"limits {low}–{high}" if low is not None and high is not None else None
        if value is not None:
            first = f"{what} read {value} ({limits})." if limits else \
                f"{what} read {value}, outside LEM's limits."
        else:
            first = f"{what} had no value ({limits})." if limits else \
                f"{what} was outside LEM's limits."
        held = f"Held before vial {vial}" if vial else "Held before the next vial"
        body = f"{first} {held}; nothing else injected. {who} is QC only."
    elif event == "sequence-paused":
        title = f"{who}: sequence paused"
        at = f" at vial {vial}" if vial else ""
        if code == "stuck":
            body = ("Stuck" + (f" in {state}" if state else "")
                    + (f" for {minutes} min" if minutes else "") + f"{at}.")
        elif code == "error":
            body = f"ChemStation showed {state or 'an error'}{at}."
        elif code == "no-injection":
            body = f"Vial {vial} did not inject." if vial else "A vial did not inject."
        elif code == "refused":
            body = f"The GC PC refused to start vial {vial}." if vial else \
                "The GC PC refused to start the next vial."
        elif code == "failed":
            body = f"Vial {vial} did not start." if vial else "A vial did not start."
        elif code == "unknown":
            body = f"The GC PC lost track of vial {vial}; check it before resuming." if vial else \
                "The GC PC lost track of the run in progress; check it before resuming."
        elif code == "external-run":
            body = "A run was started at the PC."
        elif code == "restarted":
            body = "The agent on the GC PC restarted mid-sequence."
        elif code == "agent-offline":
            body = "The GC PC stopped answering."
        elif f["person"] is not None:
            body = f"Paused by {person}."
        else:
            body = "A person needs to look at it."
    elif event == "qc-late":
        title = (f"{who}: no QC result after {minutes} min" if minutes
                 else f"{who}: QC result is late")
        body = ("The next vial waits for the QC verdict. Re-run the QC or treat it as failed "
                "on the run page.")
    elif event == "qc-no-limits":
        title = f"{who}: can't judge QC, LEM's limits are unavailable"
        body = "The next vial waits. The QC is judged again when LEM's limits are back."
    elif event == "agent-offline":
        title = f"{who}: the GC PC stopped answering"
        quiet = f" for {minutes} min" if minutes else ""
        then = (f"It may run on its own up to vial {vial}, then waits." if vial
                else "It starts nothing until it is back.")
        body = f"No word from the GC PC{quiet} while a sequence is active. {then}"
    elif event == "pc-used":
        title = f"{who}: sequence paused, a run was started at the PC"
        seen = (f"ChemStation went to {state} with no run from the hub." if state
                else "Someone started a run at the GC PC.")
        body = f"{seen} Resume on the run page when the PC is free."
    elif event == "agent-restarted":
        title = f"{who}: sequence paused, the agent restarted"
        body = (f"The GC PC lost track of vial {vial}; check it before resuming." if vial
                else "The agent on the GC PC restarted mid-sequence. Resume on the run page.")
    elif event == "sequence-started":
        title = f"{who}: sequence started"
        parts = _runs(runs) if runs is not None else ""
        if finish:
            parts = f"{parts}, done ~{finish}" if parts else f"Done ~{finish}"
        body = f"{parts}." if parts else "Started."
        if f["person"] is not None:
            body = f"{body} Started by {person}."
    elif event == "sequence-finished":
        title = (f"{who}: sequence finished, {_runs(runs)}" if runs is not None
                 else f"{who}: sequence finished")
        body = "Every run is settled; nothing is left to run."
    elif event == "offline-runs":
        title = f"{who}: ran on its own while the hub was unreachable"
        body = (f"{who} ran {_runs(runs)} while the hub was unreachable." if runs is not None
                else f"{who} ran on its own while the hub was unreachable.")
        body += " The results are on the run page."
    elif event == "qc-only-ended":
        title = (f"{who}: QC only ended by {person}" if f["person"] is not None
                 else f"{who}: QC only ended")
        body = "Customer samples can run again."
    else:  # "test"
        title = f"{gc}: test alert" if gc else "GC hub: test alert"
        body = "Alerts from the GC hub reach this phone."
        if f["person"] is not None:
            body = f"{body} Sent by {person}."
    return title, body, EVENTS[event]
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_alerts_text.py -q
```

Expected: PASS, `176 passed`.

- [ ] **Step 5: Commit**

```bash
git add alerts_text.py tests/chemstation/test_alerts_text.py
git commit -m "v9 P: alerts_text" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P16: `run_setup_rules`

**Files:**
- Create: `run_setup_rules.py`
- Test: `tests/chemstation/test_run_setup_rules.py`

Starts from a fully done set of facts and takes one fact away at a time: every item done and not done (item 1 with a stale block or one marked `disabled`; item 2 with names that differ, offering `use-cs-name`), `blocked_by`, `action`, `control_gate` and `trial_allowed`.

- [ ] **Step 1: Write the failing test**

Create `tests/chemstation/test_run_setup_rules.py`:

```python
"""run_setup_rules (master plan §3.8, spec §14): every item done and not
done, control_gate and trial_allowed."""
from __future__ import annotations

import copy

import pytest

import run_setup_rules as rsr

T = "ASTM D2887/D86 - Distillation in Petroleum Products, "
TARGETS = [T + "IBP", T + "10% Recovery", T + "50% Recovery", T + "90% Recovery", T + "FBP"]
COLUMNS = ["2887 IBP", "2887 T10", "2887 T50", "2887 T90", "2887 FBP"]
BLOCK = {"bridge": "ok", "service": "HPCore", "cp_status": "READY", "acq_status": "STANDBY",
         "method": "D2887.M", "inst_name": "GC 2", "control_enabled": True,
         "vial_supported": True, "abort_supported": True}
TICK = {"done_by": "Ryan", "done_at": "2026-12-08T10:00:00+00:00"}
READY = {
    "bridge_enabled": True, "block": BLOCK, "block_age_s": 20, "inst_name": "GC 2",
    "cs_inst_name": "GC 2", "timeline_starts": 40, "timeline_ends": 39, "timeline_days": 8,
    "settings_complete": True, "lem_uid": "3afa991a66e9", "qc_name": "AF26",
    "targets": TARGETS,
    "pairing": [{"test": t, "column": c, "lem_value": 1.0, "hub_raw": 1.0, "hub_corrected": 1.0,
                 "state": "matches", "form": "corrected", "matching_column": c}
                for t, c in zip(TARGETS, COLUMNS)],
    "ever_matched": {t: True for t in TARGETS}, "alerts_ready": True,
    "ticks": {7: TICK, 9: TICK}, "consent": True, "trial": None,
    "tries": {"load-method": {"state": "done", "finished_at": "2026-12-09T10:00:00+00:00"},
              "abort": {"state": "done", "finished_at": "2026-12-09T10:20:00+00:00"}},
    "control_enabled": True,
}


def facts(**changes):
    f = copy.deepcopy(READY)
    f.update(changes)
    return f


def by_item(item_list):
    return {i["item"]: i for i in item_list}


def not_done(f):
    return {i["item"] for i in rsr.items(f) if not i["done"]}


def test_constants():
    assert rsr.ITEMS == (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
    assert rsr.CONTROL_ITEMS == (1, 2, 3, 5, 8)


def test_everything_done():
    out = rsr.items(READY)
    assert [i["item"] for i in out] == list(rsr.ITEMS)
    for i in out:
        assert set(i) == {"item", "title", "done", "detail", "who", "blocked_by", "action"}
        assert i["done"] is True and i["blocked_by"] is None
        assert i["title"] == rsr.TITLES[i["item"]] and i["who"] == rsr.WHO[i["item"]]
        assert isinstance(i["detail"], str) and i["detail"]
    assert rsr.control_gate(out, True) == (True, None)
    assert rsr.trial_allowed(out) is True


def test_titles_follow_the_spec():
    assert rsr.TITLES == {
        1: "Bridge on", 2: "ChemStation found", 3: "Status reads right", 4: "Tray and vials",
        5: "QC check matches LEM", 6: "Alerts", 7: "A week of runs watched",
        8: "Allowed at the PC", 9: "Each control tried once, with someone at the PC",
        10: "Remote control on"}


def test_empty_facts_nothing_done():
    out = rsr.items({})
    assert {i["item"] for i in out if not i["done"]} == set(rsr.ITEMS)
    assert rsr.control_gate(out, False) == (False, 1)
    assert rsr.trial_allowed(out) is False


@pytest.mark.parametrize("change,missing,detail", [
    ({"bridge_enabled": False}, {1, 2, 3, 8, 10},
     "Turn the bridge on here; the hub sends it to the GC PC."),
    ({"block": None}, {1, 2, 3, 8, 10},
     "Waiting for the GC PC's agent to report ChemStation's status."),
    ({"block_age_s": 301}, {1, 2, 3, 8, 10}, "The GC PC's last ChemStation report is 5 min old."),
    ({"block_age_s": None}, {1, 2, 3, 8, 10}, "The GC PC's last ChemStation report has no time."),
    ({"block": dict(BLOCK, bridge="disabled")}, {1, 2, 3, 8, 10},
     "The GC PC still reports its bridge off; it turns on when the agent next checks in."),
])
def test_item1_not_done(change, missing, detail):
    f = facts(**change)
    assert not_done(f) == missing
    assert by_item(rsr.items(f))[1]["detail"] == detail
    assert rsr.control_gate(rsr.items(f), True) == (False, 1)


def test_item1_block_300_seconds_old_still_counts():
    assert not_done(facts(block_age_s=300)) == set()


@pytest.mark.parametrize("bridge,words", [
    ("no-chemstation", "ChemStation is not running on the GC PC."),
    ("dde-error", "ChemStation does not answer over DDE."),
    ("cp-busy-stuck", "ChemStation has been busy for too long."),
    ("odd", "ChemStation was not found."),
])
def test_item2_not_done(bridge, words):
    f = facts(block=dict(BLOCK, bridge=bridge))
    assert not_done(f) == {2, 3, 10}
    item = by_item(rsr.items(f))[2]
    assert (item["detail"], item["blocked_by"]) == (words, None)
    assert rsr.control_gate(rsr.items(f), True) == (False, 2)


def test_item2_detail_names_the_service_and_the_match():
    assert by_item(rsr.items(READY))[2]["detail"] == (
        "Found ChemStation (HPCore). Its instrument name, GC 2, matches.")
    other = by_item(rsr.items(facts(cs_inst_name="Instrument 1")))[2]
    assert other["done"] is False          # coordinator: item 2 needs the names to match
    assert other["detail"] == ("Found ChemStation (HPCore). Its instrument name is Instrument 1, "
                               "but the hub sends GC 2: the GC PC will refuse vials until they "
                               "match.")
    silent = by_item(rsr.items(facts(cs_inst_name=None)))[2]
    assert silent["done"] is False
    assert silent["detail"] == "Found ChemStation (HPCore). It did not report an instrument name."
    # case and edge spaces don't matter (the agent's interlock compares the same way)
    assert by_item(rsr.items(facts(cs_inst_name=" gc 2 ")))[2]["done"] is True


def test_item2_offers_chemstations_name_when_the_names_differ():
    other = by_item(rsr.items(facts(cs_inst_name="Instrument 1")))[2]
    assert (other["done"], other["action"]) == (False, "use-cs-name")
    f = facts(cs_inst_name="Instrument 1")
    assert rsr.control_gate(rsr.items(f), True) == (False, 2)
    assert not_done(f) == {2, 3, 10}


@pytest.mark.parametrize("change", [
    {},                                                 # names match
    {"cs_inst_name": " gc 2 "},                         # match ignoring case and edge spaces
    {"cs_inst_name": None},                             # ChemStation reported no name
    {"block": dict(BLOCK, bridge="dde-error"), "cs_inst_name": "Instrument 1"},
    {"bridge_enabled": False, "cs_inst_name": "Instrument 1"},
])
def test_item2_offers_no_name_otherwise(change):
    assert by_item(rsr.items(facts(**change)))[2]["action"] is None


def test_item2_blocked_by_item1():
    item = by_item(rsr.items(facts(bridge_enabled=False)))[2]
    assert (item["detail"], item["blocked_by"]) == ("Waits for item 1.", 1)


@pytest.mark.parametrize("change", [{"block": dict(BLOCK, acq_status="")},
                                    {"block": dict(BLOCK, method=None)}])
def test_item3_status_does_not_read(change):
    f = facts(**change)
    assert not_done(f) == {3, 10}
    assert by_item(rsr.items(f))[3]["detail"] == "ChemStation's ACQSTATUS$ or method did not read."
    assert rsr.control_gate(rsr.items(f), True) == (False, 3)


@pytest.mark.parametrize("change", [{"timeline_starts": 0}, {"timeline_ends": 0},
                                    {"timeline_ends": None}])
def test_item3_needs_a_run_start_and_end(change):
    f = facts(**change)
    assert 3 in not_done(f)
    assert by_item(rsr.items(f))[3]["detail"].endswith(
        "Waiting for a run to start and end on the GC.")


def test_item3_detail():
    assert by_item(rsr.items(READY))[3]["detail"] == (
        "ACQSTATUS$ reads STANDBY, method D2887.M. The timeline holds 40 run starts and 39 run "
        "ends.")


def test_item4():
    f = facts(settings_complete=False)
    assert not_done(f) == {4, 10}
    item = by_item(rsr.items(f))[4]
    assert item["action"] == "settings" and item["detail"].startswith("Save the tray size")
    assert rsr.control_gate(rsr.items(f), True) == (True, None)


def test_item5_needs_the_lem_machine():
    item = by_item(rsr.items(facts(lem_uid=None)))[5]
    assert (item["done"], item["action"]) == (False, "lem-machine")
    assert item["detail"] == "Choose this GC's LEM machine on the instrument page."


@pytest.mark.parametrize("change", [{"qc_name": None}, {"targets": []}])
def test_item5_needs_a_qc_sample_with_tests(change):
    item = by_item(rsr.items(facts(**change)))[5]
    assert item["done"] is False
    assert item["detail"] == "LEM names no QC sample with tests for this machine."


def test_item5_differs_fails_and_names_the_columns():
    pairing = copy.deepcopy(READY["pairing"])
    pairing[3].update(state="differs", lem_value=335.62, hub_raw=333.0, form=None,
                      matching_column="D86 T90")
    f = facts(pairing=pairing)
    item = by_item(rsr.items(f))[5]
    assert item["done"] is False and item["action"] == "qc-columns"
    assert item["detail"] == ("90% Recovery: LEM's last QC was 335.62, the hub's 2887 T90 reads "
                              "333.00; D86 T90 matches.")
    assert rsr.control_gate(rsr.items(f), True) == (False, 5)


def test_item5_not_every_test_matched_yet():
    ever = {t: True for t in TARGETS[:4]}
    item = by_item(rsr.items(facts(ever_matched=ever)))[5]
    assert item["done"] is False
    assert item["detail"] == ("4 of 5 QC tests have matched LEM so far; waiting for a QC that "
                              "LEM and the hub both have.")


def test_item5_unknown_does_not_revoke_once_every_test_matched():
    pairing = [dict(p, state="unknown", hub_raw=None, form=None) for p in READY["pairing"]]
    assert by_item(rsr.items(facts(pairing=pairing)))[5]["done"] is True
    assert by_item(rsr.items(facts(pairing=[])))[5]["done"] is True


def test_item5_done_detail():
    assert by_item(rsr.items(READY))[5]["detail"] == "All 5 QC tests match LEM."


def test_item6():
    f = facts(alerts_ready=False)
    assert not_done(f) == {6, 10}
    assert by_item(rsr.items(f))[6]["action"] == "alerts"
    assert rsr.control_gate(rsr.items(f), True) == (True, None)


@pytest.mark.parametrize("ticks", [{9: TICK}, {7: {"done_by": "Ryan", "done_at": None}, 9: TICK},
                                   {}, None])
def test_item7_needs_a_tick(ticks):
    f = facts(ticks=ticks)
    item = by_item(rsr.items(f))[7]
    assert item["done"] is False and item["action"] == "tick"
    assert item["detail"] == ("The timeline holds 8 days and 40 runs; compare it with "
                              "ChemStation's logbook, then tick.")
    assert rsr.control_gate(rsr.items(f), True) == (True, None)
    assert rsr.trial_allowed(rsr.items(f)) is False


def test_item7_ticked_says_who_and_accepts_string_keys():
    item = by_item(rsr.items(facts(ticks={"7": TICK, "9": TICK})))[7]
    assert item["done"] is True
    assert item["detail"].endswith("Ticked by Ryan on 2026-12-08T10:00:00+00:00.")


def test_item7_blocked_by_item3():
    item = by_item(rsr.items(facts(timeline_ends=0, ticks={})))[7]
    assert item["blocked_by"] == 3


@pytest.mark.parametrize("consent,words", [
    (False, "Turn on Allow remote control in the agent's tray on the GC PC."),
    (None, "The GC PC has not said whether remote control is allowed."),
])
def test_item8_not_done(consent, words):
    f = facts(consent=consent)
    assert not_done(f) == {8, 10}
    assert by_item(rsr.items(f))[8]["detail"] == words
    assert rsr.control_gate(rsr.items(f), True) == (False, 8)


def test_item8_needs_a_fresh_block():
    item = by_item(rsr.items(facts(block_age_s=1000)))[8]
    assert (item["done"], item["blocked_by"]) == (False, 1)


def test_item9_not_ticked_offers_the_trial():
    f = facts(ticks={7: TICK})
    assert not_done(f) == {9, 10}
    item = by_item(rsr.items(f))[9]
    assert (item["action"], item["blocked_by"]) == ("trial", None)
    assert item["detail"] == ("load-method: done 2026-12-09T10:00:00+00:00; run-vial: not tried "
                              "yet; pause: not tried yet; abort: done 2026-12-09T10:20:00+00:00.")
    assert rsr.control_gate(rsr.items(f), True) == (True, None)


def test_item9_shows_an_open_trial():
    f = facts(ticks={7: TICK}, trial={"until": "2026-12-09T11:00:00+00:00", "by": "Ryan"},
              tries={})
    assert by_item(rsr.items(f))[9]["detail"] == (
        "Trial open until 2026-12-09T11:00:00+00:00 (Ryan). load-method: not tried yet; "
        "run-vial: not tried yet; pause: not tried yet; abort: not tried yet.")


def test_item9_blocked_by_phase_0():
    f = facts(ticks={7: TICK}, block=dict(BLOCK, vial_supported=False, abort_supported=False))
    item = by_item(rsr.items(f))[9]
    assert item["action"] is None
    assert item["detail"].startswith("Blocked by phase 0: the vial variable and the abort command "
                                     "are not confirmed on this ChemStation yet.")
    f = facts(ticks={7: TICK}, block=dict(BLOCK, abort_supported=False))
    assert by_item(rsr.items(f))[9]["detail"].startswith(
        "Blocked by phase 0: the abort command is not confirmed on this ChemStation yet.")


def test_item9_blocked_by_the_first_open_item():
    item = by_item(rsr.items(facts(alerts_ready=False, ticks={7: TICK})))[9]
    assert (item["done"], item["blocked_by"], item["action"]) == (False, 6, None)


def test_item9_ticked():
    item = by_item(rsr.items(READY))[9]
    assert item["action"] == "tick"
    assert item["detail"].endswith("Ticked by Ryan on 2026-12-08T10:00:00+00:00.")


def test_item10_switch_off():
    f = facts(control_enabled=False)
    assert not_done(f) == {10}
    item = by_item(rsr.items(f))[10]
    assert (item["action"], item["detail"]) == (
        "control", "Items 1–9 are done; an admin can turn remote control on.")
    assert rsr.control_gate(rsr.items(f), False) == (False, None)


def test_item10_locked_until_1_to_9():
    item = by_item(rsr.items(facts(control_enabled=False, alerts_ready=False)))[10]
    assert (item["done"], item["blocked_by"], item["action"]) == (False, 6, None)
    assert item["detail"] == "Unlocks when items 1–9 are done (next: item 6)."


def test_item10_switch_on_with_an_item_open():
    item = by_item(rsr.items(facts(ticks={9: TICK})))[10]
    assert (item["done"], item["action"]) == (False, "control")
    assert item["detail"] == "The switch is on, but item 7 is not done."
    item = by_item(rsr.items(facts(consent=False)))[10]
    assert item["detail"] == "The switch is on, but item 8 is not done. The GC holds until it is."


def test_control_gate_first_failing_control_item():
    out = rsr.items(facts(block=dict(BLOCK, bridge="dde-error"), lem_uid=None))
    assert rsr.control_gate(out, True) == (False, 2)
    assert rsr.control_gate(out, False) == (False, 2)
    rows = [{"item": n, "done": n not in (5, 8)} for n in rsr.ITEMS]
    assert rsr.control_gate(rows, True) == (False, 5)


def test_trial_allowed_needs_items_1_to_8_only():
    rows = [{"item": n, "done": n <= 8} for n in rsr.ITEMS]
    assert rsr.trial_allowed(rows) is True
    rows[3]["done"] = False
    assert rsr.trial_allowed(rows) is False
```

- [ ] **Step 2: Run it to verify it fails**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_run_setup_rules.py -q
```

Expected: FAIL, 1 error during collection: `ModuleNotFoundError: No module named 'run_setup_rules'`.

- [ ] **Step 3: Write minimal implementation**

Create `run_setup_rules.py`:

```python
"""The run setup checklist (spec §14, master plan §3.8). Pure: ``items``
derives the ten items from facts ``run_setup.py`` gathers; ``control_gate``
is what the gate's ``control_ok``/``control_item`` come from.

Each item is ``{"item", "title", "done", "detail", "who", "blocked_by",
"action"}``. ``blocked_by`` is the item that has to be done first (``None``
when done, or when nothing blocks it). ``action`` is what the page offers:
``"bridge"`` (the bridge switch), ``"settings"`` (tray and vials),
``"use-cs-name"`` (save the name ChemStation reported as ``cs_settings``
``cs_inst_name``), ``"lem-machine"`` (the instrument page's LEM machine),
``"qc-columns"``
(pair LEM's tests with result columns), ``"alerts"`` (Settings → Alerts),
``"tick"`` (tick or untick), ``"trial"`` (open the trial, then tick),
``"control"`` (the remote control switch), or ``None``.
"""
from __future__ import annotations

from collections.abc import Mapping

ITEMS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
CONTROL_ITEMS = (1, 2, 3, 5, 8)      # re-derived every time; any failing -> gate control-off
TRIAL_ITEMS = (1, 2, 3, 4, 5, 6, 7, 8)
BLOCK_MAX_AGE_S = 300                # an older ChemStation block does not count
TRIAL_OPS = ("load-method", "run-vial", "pause", "abort")
TITLES = {
    1: "Bridge on",
    2: "ChemStation found",
    3: "Status reads right",
    4: "Tray and vials",
    5: "QC check matches LEM",
    6: "Alerts",
    7: "A week of runs watched",
    8: "Allowed at the PC",
    9: "Each control tried once, with someone at the PC",
    10: "Remote control on",
}
WHO = {
    1: "Admin, on this page (sent to the GC PC)",
    2: "Automatic",
    3: "Automatic",
    4: "Admin",
    5: "Automatic (an admin pairs the columns here)",
    6: "Admin (Settings → Alerts)",
    7: "Admin tick, name logged",
    8: "The person at the GC PC (tray: Allow remote control)",
    9: "Admin tick, name logged",
    10: "Admin; the switch unlocks when items 1–9 are done",
}
BRIDGE_WORDS = {
    "no-chemstation": "ChemStation is not running on the GC PC.",
    "dde-error": "ChemStation does not answer over DDE.",
    "cp-busy-stuck": "ChemStation has been busy for too long.",
}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _text(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _tick(ticks, item: int) -> dict | None:
    if not isinstance(ticks, Mapping):
        return None
    record = ticks.get(item, ticks.get(str(item)))
    return record if isinstance(record, Mapping) and record.get("done_at") else None


def _ticked_by(record: Mapping) -> str:
    who = _text(record.get("done_by")) or "someone"
    return f" Ticked by {who} on {record.get('done_at')}."


def _short(test: str) -> str:
    return test.rsplit(",", 1)[-1].strip() or test


def _num(value) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return format(value, ".2f")
    return "no value"


def _try_text(op: str, record) -> str:
    if not isinstance(record, Mapping):
        return f"{op}: not tried yet"
    state = _text(record.get("state")) or "tried"
    when = _text(record.get("finished_at")) or _text(record.get("at")) or _text(
        record.get("issued_at"))
    return f"{op}: {state}" + (f" {when}" if when else "")


def _item(n: int, done: bool, detail: str, blocked_by: int | None, action: str | None) -> dict:
    return {"item": n, "title": TITLES[n], "done": bool(done), "detail": detail,
            "who": WHO[n], "blocked_by": None if done else blocked_by, "action": action}


def items(f: Mapping) -> list[dict]:
    """The ten checklist items (spec §14's table) from ``f``.

    ``f`` keys: ``bridge_enabled``, ``block`` (the agent's ``chemstation``
    dict or ``None``), ``block_age_s``, ``inst_name`` (the name the hub sends
    as a run's ``instrument_name``: ``cs_settings`` ``cs_inst_name``, else the
    instrument's display name), ``cs_inst_name`` (the name ChemStation
    reported, ``_InstName$``: the block's ``inst_name``), ``timeline_starts``,
    ``timeline_ends``, ``timeline_days``, ``settings_complete``, ``lem_uid``, ``qc_name``, ``targets`` (LEM's test
    names for the QC sample), ``pairing`` (``qc_gate.pairing_check``'s list,
    ``[]`` when LEM has no answer), ``ever_matched`` (``{test: bool}``),
    ``alerts_ready``, ``ticks`` (``{item: {done_by, done_at}}``), ``consent``
    (``bool | None``), ``trial`` (``{until, by}`` or ``None``), ``tries``
    (``{op: request row}``), ``control_enabled``. Missing keys count as
    "not known yet".
    """
    g = f.get
    block = g("block") if isinstance(g("block"), Mapping) else None
    age = g("block_age_s")
    fresh = (block is not None and isinstance(age, (int, float)) and not isinstance(age, bool)
             and age <= BLOCK_MAX_AGE_S)
    out: list[dict] = []

    # 1 Bridge on
    one = g("bridge_enabled") is True and fresh and block.get("bridge") != "disabled"
    if g("bridge_enabled") is not True:
        detail = "Turn the bridge on here; the hub sends it to the GC PC."
    elif block is None:
        detail = "Waiting for the GC PC's agent to report ChemStation's status."
    elif not fresh:
        minutes = int(age // 60) if isinstance(age, (int, float)) and not isinstance(age, bool) else None
        detail = (f"The GC PC's last ChemStation report is {minutes} min old." if minutes is not None
                  else "The GC PC's last ChemStation report has no time.")
    elif block.get("bridge") == "disabled":
        detail = "The GC PC still reports its bridge off; it turns on when the agent next checks in."
    else:
        detail = "The GC PC reports ChemStation's status."
    out.append(_item(1, one, detail, None, "bridge"))

    # 2 ChemStation found
    bridge = block.get("bridge") if block else None
    hub_name, cs_name = _text(g("inst_name")), _text(g("cs_inst_name"))
    names_match = (hub_name is not None and cs_name is not None
                   and cs_name.strip().casefold() == hub_name.strip().casefold())
    # coordinator: the agent refuses every vial while the names differ, so
    # item 2 (a control item) needs them to match
    two = one and bridge == "ok" and names_match
    if not one:
        detail = "Waits for item 1."
    elif bridge != "ok":
        detail = BRIDGE_WORDS.get(bridge, "ChemStation was not found.")
    else:
        service = _text(block.get("service"))
        detail = f"Found ChemStation ({service})." if service else "Found ChemStation."
        if cs_name is None:
            detail += " It did not report an instrument name."
        elif names_match:
            detail += f" Its instrument name, {cs_name}, matches."
        elif hub_name is not None:
            detail += (f" Its instrument name is {cs_name}, but the hub sends {hub_name}: "
                       "the GC PC will refuse vials until they match.")
    # the page offers "Use '<name>'", which saves it as cs_settings cs_inst_name
    offer = one and bridge == "ok" and cs_name is not None and not names_match
    out.append(_item(2, two, detail, None if one else 1, "use-cs-name" if offer else None))

    # 3 Status reads right
    starts, ends = _count(g("timeline_starts")), _count(g("timeline_ends"))
    acq = _text(block.get("acq_status")) if block else None
    method = _text(block.get("method")) if block else None
    three = two and acq is not None and method is not None and starts >= 1 and ends >= 1
    if not two:
        detail = "Waits for item 2."
    elif acq is None or method is None:
        detail = "ChemStation's ACQSTATUS$ or method did not read."
    else:
        detail = (f"ACQSTATUS$ reads {acq}, method {method}. The timeline holds "
                  f"{_plural(starts, 'run start')} and {_plural(ends, 'run end')}.")
        if starts < 1 or ends < 1:
            detail += " Waiting for a run to start and end on the GC."
    out.append(_item(3, three, detail, None if two else 2, None))

    # 4 Tray and vials
    four = g("settings_complete") is True
    out.append(_item(4, four, "Saved." if four else
                     "Save the tray size, the Blank, QC and CAL vials, the CAL name and the "
                     "default method.", None, "settings"))

    # 5 QC check matches LEM
    targets = [t for t in (g("targets") or ()) if isinstance(t, str)]
    pairing = [p for p in (g("pairing") or ()) if isinstance(p, Mapping)]
    ever = g("ever_matched") if isinstance(g("ever_matched"), Mapping) else {}
    differs = [p for p in pairing if p.get("state") == "differs"]
    matched = [t for t in targets if ever.get(t) is True]
    five = (bool(_text(g("lem_uid"))) and bool(_text(g("qc_name"))) and bool(targets)
            and not differs and len(matched) == len(targets))
    action = "qc-columns"
    if not _text(g("lem_uid")):
        detail, action = "Choose this GC's LEM machine on the instrument page.", "lem-machine"
    elif not _text(g("qc_name")) or not targets:
        detail = "LEM names no QC sample with tests for this machine."
    elif differs:
        parts = []
        for p in differs:
            test = str(p.get("test", ""))
            line = (f"{_short(test)}: LEM's last QC was {_num(p.get('lem_value'))}, "
                    f"the hub's {p.get('column') or 'unpaired column'} reads {_num(p.get('hub_raw'))}")
            if p.get("matching_column"):
                line += f"; {p['matching_column']} matches"
            parts.append(line + ".")
        detail = " ".join(parts)
    elif len(matched) < len(targets):
        detail = (f"{len(matched)} of {_plural(len(targets), 'QC test')} have matched LEM so far; "
                  "waiting for a QC that LEM and the hub both have.")
    else:
        detail = f"All {_plural(len(targets), 'QC test')} match LEM."
    out.append(_item(5, five, detail, None, action))

    # 6 Alerts
    six = g("alerts_ready") is True
    out.append(_item(6, six, "Topic set and a test sent." if six else
                     "Set the ntfy topic and send a test in Settings → Alerts.", None, "alerts"))

    # 7 A week of runs watched
    tick7 = _tick(g("ticks"), 7)
    days = _count(g("timeline_days"))
    detail = (f"The timeline holds {_plural(days, 'day')} and {_plural(starts, 'run')}; "
              "compare it with ChemStation's logbook, then tick.")
    if tick7:
        detail += _ticked_by(tick7)
    out.append(_item(7, tick7 is not None, detail, None if three else 3, "tick"))

    # 8 Allowed at the PC
    consent = g("consent")
    eight = one and consent is True
    if not one:
        detail = "Waits for item 1."
    elif consent is True:
        detail = "Allow remote control is on at the GC PC."
    elif consent is False:
        detail = "Turn on Allow remote control in the agent's tray on the GC PC."
    else:
        detail = "The GC PC has not said whether remote control is allowed."
    out.append(_item(8, eight, detail, None if one else 1, None))

    # 9 Each control tried once
    done_1_8 = [i["done"] for i in out]
    first_open = next((i["item"] for i in out if not i["done"]), None)
    tick9 = _tick(g("ticks"), 9)
    missing = []
    if block is None or block.get("vial_supported") is not True:
        missing.append("the vial variable")
    if block is None or block.get("abort_supported") is not True:
        missing.append("the abort command")
    parts = []
    if missing and tick9 is None:
        parts.append(f"Blocked by phase 0: {' and '.join(missing)} "
                     f"{'is' if len(missing) == 1 else 'are'} not confirmed on this ChemStation yet.")
    trial = g("trial") if isinstance(g("trial"), Mapping) else None
    if trial:
        parts.append(f"Trial open until {trial.get('until')}"
                     + (f" ({_text(trial.get('by'))})" if _text(trial.get("by")) else "") + ".")
    tries = g("tries") if isinstance(g("tries"), Mapping) else {}
    parts.append("; ".join(_try_text(op, tries.get(op)) for op in TRIAL_OPS) + ".")
    if tick9:
        parts.append(_ticked_by(tick9).strip())
    if tick9:
        action = "tick"
    elif all(done_1_8) and not missing:
        action = "trial"
    else:
        action = None
    out.append(_item(9, tick9 is not None, " ".join(parts), first_open, action))

    # 10 Remote control on
    first_open_9 = next((i["item"] for i in out if not i["done"]), None)
    control = g("control_enabled") is True
    ten = control and first_open_9 is None
    if ten:
        detail = "Remote control is on."
    elif control:
        detail = f"The switch is on, but item {first_open_9} is not done."
        if first_open_9 in CONTROL_ITEMS:
            detail += " The GC holds until it is."
    elif first_open_9 is None:
        detail = "Items 1–9 are done; an admin can turn remote control on."
    else:
        detail = f"Unlocks when items 1–9 are done (next: item {first_open_9})."
    out.append(_item(10, ten, detail, first_open_9,
                     "control" if control or first_open_9 is None else None))
    return out


def _done(item_list) -> dict[int, bool]:
    return {i["item"]: bool(i["done"]) for i in item_list}


def control_gate(item_list: list[dict], control_enabled: bool) -> tuple[bool, int | None]:
    """``(True, None)`` when ``control_enabled`` and every ``CONTROL_ITEMS``
    item is done; else ``(False, the first failing CONTROL_ITEMS item)``, or
    ``(False, None)`` when only the switch is off."""
    done = _done(item_list)
    failing = next((n for n in CONTROL_ITEMS if not done.get(n, False)), None)
    if control_enabled is True and failing is None:
        return True, None
    return False, failing


def trial_allowed(item_list) -> bool:
    """The supervised trial needs items 1–8 done."""
    done = _done(item_list)
    return all(done.get(n, False) for n in TRIAL_ITEMS)
```

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_run_setup_rules.py -q
```

Expected: PASS, `56 passed`.

- [ ] **Step 5: Commit**

```bash
git add run_setup_rules.py tests/chemstation/test_run_setup_rules.py
git commit -m "v9 P: run_setup_rules" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task P17: The purity guard

**Files:**
- Test: `tests/chemstation/test_pure_modules.py`

The guard covers code that exists already, so Step 2 makes `eta.py` impure on purpose to watch the guard catch it, and Step 3 puts `eta.py` back.

- [ ] **Step 1: Write the failing test**

Create `tests/chemstation/test_pure_modules.py`:

```python
"""Lane P's modules stay pure (master plan §3): stdlib only, no Flask, store,
SQLite or network, no clock reads and no file I/O, so the gate, the QC judge
and the rest are decided only by what their callers pass in."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MODULES = ("cs_rules", "cs_settings", "sequence_rules", "gate", "qc_gate", "eta",
           "alerts_text", "run_setup_rules")
ALLOWED_IMPORTS = {"__future__", "collections.abc", "copy", "csv", "dataclasses", "datetime",
                   "io", "json", "math", "re", "statistics", "typing",
                   "cs_rules", "cs_settings"}
CLOCK_ATTRS = {"now", "utcnow", "today", "time", "monotonic", "perf_counter", "time_ns"}
FORBIDDEN_CALLS = {"open", "print", "input", "exec", "eval", "compile", "__import__"}


@pytest.mark.parametrize("name", MODULES)
def test_module_is_pure(name):
    tree = ast.parse((REPO / f"{name}.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in ALLOWED_IMPORTS, (name, alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module in ALLOWED_IMPORTS, (name, node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                assert node.func.attr not in CLOCK_ATTRS, (name, node.func.attr)
            if isinstance(node.func, ast.Name):
                assert node.func.id not in FORBIDDEN_CALLS, (name, node.func.id)



@pytest.mark.parametrize("name", MODULES)
def test_module_imports_nothing_heavy(name):
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import " + name + "; "
            "bad = sorted({'flask', 'store', 'distill', 'numpy', 'sqlite3', 'urllib.request', "
            "'socket', 'threading'} & set(sys.modules)); print(','.join(bad))")
    out = subprocess.run([sys.executable, "-I", "-c", code, str(REPO)], capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == ""
```

- [ ] **Step 2: Run it to verify it fails**

Make `eta.py` read the clock, then run the guard:

```bash
printf '\n\nimport time\nLOADED_AT = time.time()\n' >> eta.py
python -m pytest -p no:cacheprovider tests/chemstation/test_pure_modules.py -q
```

Expected: FAIL, `1 failed, 15 passed`: `test_module_is_pure[eta]` (`AssertionError: ('eta', 'time')`).

- [ ] **Step 3: Write minimal implementation**

Put `eta.py` back as committed in Task P14 (nothing else changes):

```bash
git checkout -- eta.py
git status --short eta.py
```

Expected: `git status` prints nothing for `eta.py`.

- [ ] **Step 4: Run to verify it passes**

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_pure_modules.py -q
```

Expected: PASS, `16 passed`.

- [ ] **Step 5: Commit**

```bash
git add tests/chemstation/test_pure_modules.py
git commit -m "v9 P: purity guard for the pure modules" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

## Lane P done when

All of these exit 0, run from the worktree root with the venv active:

```bash
python -m pytest -p no:cacheprovider tests/chemstation/test_cs_rules.py tests/chemstation/test_cs_settings.py tests/chemstation/test_sequence_rules.py tests/chemstation/test_gate.py tests/chemstation/test_qc_gate.py tests/chemstation/test_eta.py tests/chemstation/test_alerts_text.py tests/chemstation/test_run_setup_rules.py tests/chemstation/test_pure_modules.py -q
```

Expected: `732 passed`.

```bash
python -m pytest -p no:cacheprovider tests/ -q
```

Expected: PASS (the whole suite, once, before the lane merges). Lane P only adds files, and no existing test scans for them: `tests/test_release_package.py` follows imports from `app.py`, `tools/` and `agent/` (none import lane P yet), and `tests/test_no_hardcoded_credentials.py` finds no credential shapes here. If something fails, run the same command on `feat/chemstation-bridge` without lane P's commits; a failure there too is not lane P's.

```bash
git status --short
git log --oneline feat/chemstation-bridge..HEAD
```

Expected: a clean tree and seventeen commits, `v9 P: cs_rules and the shared name-rule cases` … `v9 P: purity guard for the pure modules`. When lane J has merged too, `node tests/js/run.js` must also pass (its `sequence_logic.test.js` reads `assign_vials_cases.json`).

## Self-review

| Master §3 name | Task |
|---|---|
| `cs_rules` `METHOD_RE`, `SAMPLE_NAME_RE`, `DATA_FILE_RE`, `DDE_SERVICE_RE`, `INSTRUMENT_NUMBER`, `TRAY_MAX`, `valid_method`, `valid_sample_name`, `valid_data_file`, `valid_vial`, `valid_dde_service`, `valid_instrument_number`; `name_rules.json` | P1 |
| `cs_settings.DEFAULTS` (with the coordinator's `cs_inst_name`), `RESULT_COLUMNS`, `CsSettingsError(field, message)`, `clean(raw, *, base)`, `from_row(text)` | P2 |
| `cs_settings.default_qc_column`, `qc_columns_for` | P3 |
| `sequence_rules.RUN_KINDS`, `REUSABLE`, `MAX_RUNS`, `assign_vials`; `assign_vials_cases.json` (33 cases) | P4 |
| `sequence_rules.vial_for_insert`, `data_file_name` | P5 |
| `sequence_rules.split_paste`, `parse_csv` | P6 |
| `sequence_rules.check_runs` | P7 |
| `gate.RunFact`, `GateFacts`, `Decision`, `settled`, `all_settled`, `next_waiting` | P8 |
| `gate.decide` | P9 |
| `gate.MAX_LEASE`, `gate.lease` | P10 |
| `qc_gate.Spec`, `QcSpecs`, `Verdict`, `parse_qc_specs` | P11 |
| `qc_gate.judge` | P12 |
| `qc_gate.pairing_check`, `samples_before_bounds` | P13 |
| `eta.DEFAULT_CYCLE_MIN`, `FALLBACK_CAP_MIN`, `cycle_minutes`, `estimate` | P14 |
| `alerts_text.EVENTS` (with `offline-runs`), `ALLOWED_FACTS`, `compose` | P15 |
| `run_setup_rules.ITEMS`, `CONTROL_ITEMS`, `items`, `control_gate`, `trial_allowed` | P16 |
| "all pure: no Flask, DB or clock reads" | P17 |

Field names and types are the master's (`RunFact`, `GateFacts`, `Decision`, `Spec`, `QcSpecs`, `Verdict` field for field; `estimate` keyword-only; `compose` returns `(title, body, priority)`). No placeholders: every step holds the full code that was run.

## Critic brief

A blind reviewer gets this plan's code, master §3 and spec §§7, 9–14 (rev 3), and should try to break:

1. **The gate fails open anywhere.** Find `GateFacts` for which `decide` answers `go` while: a run is `starting`/`running`; a failed/refused/unknown run is unresolved; a `qc` run ended without a pass or fail; the next run is a `sample` in QC only or after a failed first verdict; control is off outside a valid trial; a control item fails during a trial; the sequence is a draft or unknown. Also a waiting run with a leftover `resolution` (Contract note 5).
2. **The lease reaches too far.** Any lease that contains a run after its first `qc`, a `sample` while samples are held, a run in a trial, anything after a `qc` go, more than 50 runs, a non-waiting run, or runs out of position order.
3. **A QC passes that should not.** Any path to `pass` with limits missing, older than 24 h, invalid (NaN, inf, bool, string, `low > high`, empty `sample_id`), a target test without limits or a column, an empty or unreadable cell, or a corrected value outside the limits. Confirm nothing reads LEM's `status`.
4. **Pairing** that says `matches` in the wrong form, or `differs` without suggesting a column that does match.
5. **Vials:** a pair of rows on one vial that is not flagged (other than reusable re-injection on its saved vial), an auto vial that lands on a reserved or typed vial, an over-tray vial accepted, a case where the Python rule and the case file's spec §7 reading disagree. Try cases the file lacks and say which the JS lane should add.
6. **CSV and paste:** quoted commas and newlines, a BOM, a header only, 200 vs 201 rows, a vial like `１` (full-width) or `3.0`, a kind in capitals, cells past the row's end.
7. **Alert text leaks.** Any fact value, in any allowed key, that reaches a title or body unchanged: look-alike characters, a Lab ID-shaped instrument name, a numeric string, a huge or negative number, an unknown event.
8. **Run setup:** facts that make `control_gate` true while item 1, 2, 3, 5 or 8 is not truly done (a stale block, a block marked `disabled`, consent from a stale block, ChemStation's name not matching what the hub sends, a `differs` row, a target test never matched, an empty target list); `use-cs-name` offered when it should not be, or missing when the names differ.
9. **ETA:** negative or `NaN` gaps, a run started in the future, a hold with no `held_since`, `waiting-qc` treated as a hold.
10. **Purity:** an import, clock read or file access the AST guard would miss.
