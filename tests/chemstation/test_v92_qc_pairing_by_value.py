"""v9.2 fix (Ryan: "step 5 won't progress"): the QC pairing finds the line
LabStation read. LEM's ``last_qc_at`` is when LabStation's module READ the line
from the results CSV (bench-local, naive), not the injection (GC-2, 2026-12-04:
AF26 injected 11:55:22, appended to the CSV 20:19:43Z, read 12:19:53 local), so
a ±60 s window on the injection never found it and the pairing stayed
"unknown". Now the candidates are this GC's export rows (``export_rows``) of the
QC sample appended from 24 h before ``last_qc_at`` to 60 s after it (the lines
LabStation could have read: a held or never-written run drops out), newest
first, compared with that line's own revision; the one LEM read holds LEM's
last value for every test that has one (in its paired column, or any result
column: then the pairing says which column matches). None: "unknown", never
an arbitrary newer run."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest

from lane_h_helpers import UID2, cshub, machine, utcnow  # noqa: F401

import cs_store
import qc_check
import run_setup
import store

READ_AT = "2026-12-04T12:19:53.386005"           # LEM: when LabStation read the line (bench local)
APPENDED = "2026-12-04T20:19:43Z"                # the hub wrote the line (UTC)
# GC-2's AF26 on 2026-12-04 (hub sample 15403): LEM's last values = the D86 columns
LAST = {"IBP": 158.53, "10% Recovery": 188.84, "50% Recovery": 252.23, "90% Recovery": 335.28,
        "FBP": 363.96}
D86 = {"IBP": "D86 IBP", "10% Recovery": "D86 T10", "50% Recovery": "D86 T50",
       "90% Recovery": "D86 T90", "FBP": "D86 FBP"}


@pytest.fixture(autouse=True)
def pacific(monkeypatch):
    """The bench's clock (LEM's last_qc_at and injection times are its local time)."""
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _short(test):
    return test.rsplit(",", 1)[-1].strip()


def _seed_lem(hub, read_at=READ_AT, last=LAST):
    m = machine(UID2)
    for s in m["effective_specs"]:
        s.update(last_qc_at=read_at, last_qc_value=last.get(_short(s["test_name"])), correction=0.0)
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


def _utc(text):
    return store._ts(datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc))


def _export(hub, sid, appended, iid="gc2"):
    """The hub wrote this run's line to the results CSV at ``appended`` (UTC)."""
    with store.connection(hub.db) as conn:
        with store.write_txn(conn):
            rev = conn.execute("SELECT current_revision FROM samples WHERE id=?", (sid,)).fetchone()[0]
            seq = store.export_rows.append_pending(conn, iid, sid, rev, "line")
    store.export_rows.mark_hub_appended(seq, at=_utc(appended), db=hub.db)


def _qc(hub, injected, values, appended=None, iid="gc2", lab_id="AF26"):
    sid = hub.final_sample(iid, lab_id, injected, _row(values, lab_id))
    if appended:
        _export(hub, sid, appended, iid)
    return sid


def _pairing(hub):
    return {_short(e["test"]): e for e in qc_check.pairing("gc2", db=hub.db, fetch=False)}


def _states(hub):
    return {e["state"] for e in _pairing(hub).values()}


def test_todays_case_the_line_read_24_minutes_after_its_injection_matches(cshub):   # noqa: F811
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    _qc(cshub, "2026-12-04 11:55:22", LAST, appended=APPENDED)
    out = _pairing(cshub)
    assert {e["state"] for e in out.values()} == {"matches"}
    assert out["IBP"]["hub_raw"] == 158.53 and out["FBP"]["column"] == "D86 FBP"
    # and "ever matched" is recorded (cs_pairing:<iid>), so item 5 ticks
    assert qc_check.ever_matched("gc2", tests, db=cshub.db) == {t: True for t in tests}
    assert set(json.loads(store.settings_kv.get(qc_check.PAIRING_KEY.format(iid="gc2"),
                                                db=cshub.db))) == set(tests)


def test_the_default_pairing_finds_the_line_and_names_the_column_that_matches(cshub):  # noqa: F811
    """GC-2's LEM values are its D86 columns, its default pairing the 2887 ones: the
    line is found by LEM's values, and the pairing says which column to pair."""
    _seed_lem(cshub)
    _qc(cshub, "2026-12-04 11:55:22", LAST, appended=APPENDED)
    out = _pairing(cshub)
    assert {e["state"] for e in out.values()} == {"differs"}
    assert out["IBP"]["column"] == "2887 IBP" and out["IBP"]["hub_raw"] == round(158.53 - 7.0, 2)
    assert out["IBP"]["matching_column"] == "D86 IBP"


def test_the_weekend_case_the_append_time_counts_not_the_injection(cshub):   # noqa: F811
    """LEM down Friday to Monday: Friday's QC was held, approved and written Monday
    (40 h after its injection) and read then; Monday's own QC is held (never written)."""
    tests = _seed_lem(cshub, read_at="2026-12-07T09:05:00")
    _pair_d86(cshub, tests)
    _qc(cshub, "2026-12-05 17:00:00", LAST, appended="2026-12-07T16:59:10Z")      # 08:59 Monday, local
    sid = _qc(cshub, "2026-12-07 08:30:00", {k: v + 2 for k, v in LAST.items()})   # held: no line
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            cs_store.vetting.hold(sid, db=conn)
    assert _states(cshub) == {"matches"}


def test_a_newer_held_qc_with_other_values_is_not_a_line_lem_read(cshub):   # noqa: F811
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    _qc(cshub, "2026-12-04 11:55:22", LAST, appended=APPENDED)
    _qc(cshub, "2026-12-04 12:15:00", {k: v + 2 for k, v in LAST.items()})         # never written
    out = _pairing(cshub)
    assert {e["state"] for e in out.values()} == {"matches"} and out["IBP"]["hub_raw"] == 158.53


def test_a_newer_written_qc_with_other_values_is_passed_over(cshub):   # noqa: F811
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    _qc(cshub, "2026-12-04 11:30:00", LAST, appended="2026-12-04T19:50:00Z")
    _qc(cshub, "2026-12-04 11:55:22", {k: v + 3 for k, v in LAST.items()}, appended=APPENDED)
    out = _pairing(cshub)
    assert {e["state"] for e in out.values()} == {"matches"} and out["IBP"]["hub_raw"] == 158.53


def test_a_test_with_no_lem_value_is_left_out_not_a_failure(cshub):   # noqa: F811
    tests = _seed_lem(cshub, last={k: v for k, v in LAST.items() if k != "FBP"})
    _pair_d86(cshub, tests)
    _qc(cshub, "2026-12-04 11:55:22", LAST, appended=APPENDED)
    _qc(cshub, "2026-12-04 12:10:00", {k: v + 2 for k, v in LAST.items()}, appended="2026-12-04T20:11:00Z")
    out = _pairing(cshub)
    assert out["IBP"]["state"] == "matches" and out["IBP"]["hub_raw"] == 158.53
    assert out["FBP"]["state"] == "unknown"


def test_the_line_s_own_revision_is_compared(cshub):   # noqa: F811
    """A run re-processed after its line was written: LEM read the written revision."""
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    sid = _qc(cshub, "2026-12-04 11:55:22", LAST, appended=APPENDED)
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            store.add_revision(conn, sid, _row({k: v + 1 for k, v in LAST.items()}), reason="reprocessed")
    assert _states(cshub) == {"matches"}


def test_no_line_holds_lem_s_values_is_unknown(cshub):   # noqa: F811
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    _qc(cshub, "2026-12-04 11:55:22", {k: v + 4 for k, v in LAST.items()}, appended=APPENDED)
    assert _states(cshub) == {"unknown"}
    assert qc_check.ever_matched("gc2", tests, db=cshub.db) == {t: False for t in tests}


def test_lines_outside_the_window_or_of_others_are_never_used(cshub):   # noqa: F811
    tests = _seed_lem(cshub)
    _pair_d86(cshub, tests)
    _qc(cshub, "2026-12-03 11:00:00", LAST, appended="2026-12-03T20:15:00Z")       # over 24 h before
    _qc(cshub, "2026-12-04 12:19:00", LAST, appended="2026-12-04T20:21:30Z")       # after the read (+60 s)
    _qc(cshub, "2026-12-04 11:55:22", LAST, appended=APPENDED, lab_id="QC-OTHER")  # not the QC sample
    _qc(cshub, "2026-12-04 11:55:22", LAST, appended=APPENDED, iid="gc1")          # another GC
    _qc(cshub, "2026-12-04 11:50:00", LAST)                                         # never written
    assert _states(cshub) == {"unknown"}
    assert qc_check.ever_matched("gc2", tests, db=cshub.db) == {t: False for t in tests}
