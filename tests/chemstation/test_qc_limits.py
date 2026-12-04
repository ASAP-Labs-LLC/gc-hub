"""Spec §9 limits and pairing: LEM's effective_specs for the GC's machine,
kept in settings_kv (last good, survives a restart), 60 s in memory, 30 s
back-off after a failure, never fetched with fetch=False; PAIRING_KEY records
every test that ever matched, and how."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from lane_h_helpers import UID2, cshub, lem_payload, machine, target_tests, utcnow  # noqa: F401

import cs_settings
import qc_check
import store
from test_lem_machines import Stub


def _counting(payload):
    calls = []

    def fetch(url):
        calls.append(url)
        return payload
    return fetch, calls


def test_a_fetch_is_parsed_kept_and_cached(cshub):
    fetch, calls = _counting(lem_payload())
    specs = qc_check.limits("gc2", db=cshub.db, fetch=fetch)
    assert specs.uid == UID2 and len(specs.targets["af26"]) == 5
    stored = json.loads(store.settings_kv.get(qc_check.LIMITS_KEY.format(uid=UID2), db=cshub.db))
    assert stored["machine"]["machine_uid"] == UID2 and stored["fetched_at"]
    qc_check.limits("gc2", db=cshub.db, fetch=fetch)
    assert len(calls) == 1                                   # 60 s in memory


def test_a_failed_fetch_falls_back_to_the_last_good(cshub):
    cshub.seed_limits(at=utcnow() - timedelta(hours=3))

    def boom(url):
        raise TimeoutError("LEM down")
    specs = qc_check.limits("gc2", db=cshub.db, fetch=boom)
    assert specs is not None and utcnow() - specs.fetched_at > timedelta(hours=2)


def test_the_failure_back_off(cshub):
    calls = []

    def boom(url):
        calls.append(url)
        raise TimeoutError("LEM down")
    qc_check.limits("gc2", db=cshub.db, fetch=boom)
    qc_check.limits("gc2", db=cshub.db, fetch=boom)
    assert len(calls) == 1


def test_fetch_false_never_fetches(cshub):
    assert qc_check.limits("gc2", db=cshub.db, fetch=False) is None
    cshub.seed_limits()
    assert qc_check.limits("gc2", db=cshub.db, fetch=False).uid == UID2


def test_no_lem_machine_no_limits(cshub):
    assert qc_check.limits("gc1", db=cshub.db, fetch=lambda url: lem_payload()) is None


def test_the_default_fetch_reads_lem(cshub, monkeypatch):
    stub = Stub()
    try:
        stub.body = lem_payload()
        monkeypatch.setenv("LEM_URL", stub.url)
        assert qc_check.limits("gc2", db=cshub.db).uid == UID2
        assert stub.paths == ["/api/machines"]
    finally:
        stub.close()


def _corrected_payload(delta=1.5):
    p = lem_payload()
    for m in p["machines"]:
        for s in m["effective_specs"]:
            s["correction"] = delta
    return p


def test_pairing_records_every_match_and_its_form(cshub):
    row = {"Lab ID": "AF26"}
    for s in machine()["effective_specs"]:
        row[cs_settings.default_qc_column(s["test_name"])] = round(s["last_qc_value"] - 1.5, 2)
    sid = cshub.final_sample("gc2", "AF26", "2026-12-01 09:58:27", row)
    # v9.2: the line the hub wrote, a little before LEM read it (its last_qc_at, bench local)
    from datetime import datetime, timezone
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            seq = store.export_rows.append_pending(conn, "gc2", sid, 1, "line")
    store.export_rows.mark_hub_appended(
        seq, at=store._ts(datetime(2026, 12, 1, 9, 58, 0).astimezone().astimezone(timezone.utc)), db=cshub.db)
    payload = _corrected_payload()
    out = qc_check.pairing("gc2", db=cshub.db, fetch=lambda url: payload)
    assert len(out) == 5 and {e["state"] for e in out} == {"matches"}
    rec = json.loads(store.settings_kv.get(qc_check.PAIRING_KEY.format(iid="gc2"), db=cshub.db))
    assert set(rec) == set(target_tests())
    assert {r["form"] for r in rec.values()} == {"corrected"}
    assert qc_check.forms_for("gc2", db=cshub.db) == {t: "corrected" for t in target_tests()}
    assert qc_check.ever_matched("gc2", target_tests(), db=cshub.db) == \
        {t: True for t in target_tests()}


def test_unknown_never_removes_a_match(cshub):
    cshub.seed_pairing()
    before = store.settings_kv.get(qc_check.PAIRING_KEY.format(iid="gc2"), db=cshub.db)
    out = qc_check.pairing("gc2", db=cshub.db, fetch=lambda url: lem_payload())
    assert {e["state"] for e in out} == {"unknown"}
    assert store.settings_kv.get(qc_check.PAIRING_KEY.format(iid="gc2"), db=cshub.db) == before


def test_no_specs_no_pairing(cshub):
    assert qc_check.pairing("gc1", db=cshub.db) == []
    assert qc_check.ever_matched("gc2", ["x"], db=cshub.db) == {"x": False}
