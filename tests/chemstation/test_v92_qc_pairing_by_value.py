"""v9.2 fix (Ryan: "step 5 won't progress"): the QC pairing finds the hub's QC
row by value, not by time. In production LEM's ``last_qc_at`` is when
LabStation's module READ the line from the results CSV, not the injection
(GC-2, 2026-12-04: AF26 injected 11:55:22, read 12:19:53), so a ±60 s window
never found it and the pairing stayed "unknown" for good. Now: among this GC's
final QC-sample rows injected from 24 h before ``last_qc_at`` to 60 s after it,
the newest whose paired columns hold LEM's last values for every target; none:
the newest such row (so "differs" shows real numbers)."""
from __future__ import annotations

import json

from lane_h_helpers import UID2, cshub, machine, utcnow  # noqa: F401

import qc_check
import run_setup
import store

READ_AT = "2026-12-04T12:19:53.386005"           # LEM: when LabStation read the line
# GC-2's AF26 on 2026-12-04 (hub sample 15403): LEM's last values = the D86 columns
LAST = {"IBP": 158.53, "10% Recovery": 188.84, "50% Recovery": 252.23, "90% Recovery": 335.28,
        "FBP": 363.96}
D86 = {"IBP": "D86 IBP", "10% Recovery": "D86 T10", "50% Recovery": "D86 T50",
       "90% Recovery": "D86 T90", "FBP": "D86 FBP"}


def _short(test):
    return test.rsplit(",", 1)[-1].strip()


def _seed_lem(hub, read_at=READ_AT, last=LAST):
    m = machine(UID2)
    for s in m["effective_specs"]:
        s.update(last_qc_at=read_at, last_qc_value=last[_short(s["test_name"])], correction=0.0)
    store.settings_kv.set(qc_check.LIMITS_KEY.format(uid=UID2),
                          json.dumps({"machine": m, "fetched_at": store._ts(utcnow())}), db=hub.db)
    qc_check.reset_cache()
    return [s["test_name"] for s in m["effective_specs"]]


def _pair_d86(hub, tests):
    run_setup.save_settings("gc2", {"settings": {"qc_columns": {t: D86[_short(t)] for t in tests}}},
                            by="Ryan", db=hub.db)


def _row(values, lab_id="AF26"):
    out = {"Lab ID": lab_id}
    for test, column in D86.items():
        out[column] = values[test]
        out[column.replace("D86", "2887")] = round(values[test] - 7.0, 2)       # D2887: other numbers
    return out


def _pairing(hub):
    return {_short(e["test"]): e for e in qc_check.pairing("gc2", db=hub.db, fetch=False)}


def test_todays_case_matches_a_qc_read_24_minutes_after_its_injection(cshub):   # noqa: F811
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    cshub.final_sample("gc2", "AF26", "2026-12-04 11:55:22", _row(LAST))
    out = _pairing(cshub)
    assert {e["state"] for e in out.values()} == {"matches"}
    assert out["IBP"]["hub_raw"] == 158.53 and out["FBP"]["column"] == "D86 FBP"
    # and "ever matched" is recorded, so item 5 ticks
    assert qc_check.ever_matched("gc2", tests, db=cshub.db) == {t: True for t in tests}
    assert set(json.loads(store.settings_kv.get(qc_check.PAIRING_KEY.format(iid="gc2"),
                                                db=cshub.db))) == set(tests)


def test_the_old_exact_time_case_still_matches(cshub):   # noqa: F811
    tests = _seed_lem(cshub, read_at="2026-12-04T11:55:22.120000")
    _pair_d86(cshub, tests)
    cshub.final_sample("gc2", "af26", "2026-12-04 11:55:22", _row(LAST))       # any case
    assert {e["state"] for e in _pairing(cshub).values()} == {"matches"}


def test_a_newer_qc_with_other_values_is_passed_over_for_the_one_lem_read(cshub):  # noqa: F811
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    cshub.final_sample("gc2", "AF26", "2026-12-04 11:55:22", _row(LAST))
    decoy = {k: v + 3.0 for k, v in LAST.items()}
    cshub.final_sample("gc2", "AF26", "2026-12-04 12:10:40", _row(decoy))
    out = _pairing(cshub)
    assert {e["state"] for e in out.values()} == {"matches"}
    assert out["IBP"]["hub_raw"] == 158.53


def test_none_matching_every_test_falls_back_to_the_newest_row(cshub):   # noqa: F811
    """With the default (D2887) pairing nothing matches: the newest row in the
    window is judged, so "differs" shows its numbers and names the column that
    holds LEM's value."""
    tests = _seed_lem(cshub)
    cshub.final_sample("gc2", "AF26", "2026-12-04 11:20:00", _row({k: v + 5.0 for k, v in LAST.items()}))
    cshub.final_sample("gc2", "AF26", "2026-12-04 11:55:22", _row(LAST))
    out = _pairing(cshub)
    assert {e["state"] for e in out.values()} == {"differs"}
    assert out["IBP"]["column"] == "2887 IBP" and out["IBP"]["hub_raw"] == round(158.53 - 7.0, 2)
    assert out["IBP"]["matching_column"] == "D86 IBP"
    assert qc_check.ever_matched("gc2", tests, db=cshub.db) == {t: False for t in tests}


def test_rows_outside_the_window_are_never_used(cshub):   # noqa: F811
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    cshub.final_sample("gc2", "AF26", "2026-12-03 12:19:00", _row(LAST))       # over 24 h before
    cshub.final_sample("gc2", "AF26", "2026-12-04 12:21:30", _row(LAST))       # after the read (+60 s)
    cshub.final_sample("gc2", "QC-OTHER", "2026-12-04 11:55:22", _row(LAST))   # not the QC sample
    assert {e["state"] for e in _pairing(cshub).values()} == {"unknown"}
    assert qc_check.ever_matched("gc2", tests, db=cshub.db) == {t: False for t in tests}
