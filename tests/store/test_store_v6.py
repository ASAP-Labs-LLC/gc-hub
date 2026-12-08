"""Schema v6 (v9.3, alerts through Web Push, spec §26): one additive step
(``user_version`` 5 → 6). It adds ``push_subscriptions`` (one row per device
with alerts on) and ``alert_outbox.devices`` (each device's outcome for that
alert). The v5 step is untouched, and v9.2.0's own store.py (frozen in
``tests/store/v9_2_0``) still starts on a v6 database: the rollback.

No ``__init__.py`` here (see test_store.py).
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import store

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
V920 = HERE / "v9_2_0"
NOW = "2026-12-04T10:00:00.000000+00:00"

NEW_TABLES = {
    "push_subscriptions": {"id", "endpoint", "p256dh", "auth", "user_name", "label",
                           "user_agent", "created_at", "updated_at", "last_try_at",
                           "last_ok_at", "last_error", "last_error_at", "fails", "test_ok_at"},
}
NEW_COLUMNS = {"alert_outbox": {"devices"}}
NEW_INDEXES = {"push_subscriptions_endpoint", "push_subscriptions_user"}


def _cols(conn, table) -> set:
    return {r["name"] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def _names(conn, kind: str) -> set:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type=? "
                                       "AND name NOT LIKE 'sqlite_%'", (kind,))}


def _schema(conn) -> dict:
    return {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE type IN ('table', 'index') "
        "AND name NOT LIKE 'sqlite_%'")}


def _table_info(conn, table) -> list:
    return [tuple(r) for r in conn.execute(f'PRAGMA table_info("{table}")')]


def _v5_db(path: Path) -> Path:
    """A schema-v5 database as v9.2.0 leaves it: five steps and the ensured indexes."""
    conn = store.open_db(path, create=True)
    try:
        for version, step in enumerate(store.MIGRATIONS[:5]):
            with store.write_txn(conn):
                for stmt in step:
                    conn.execute(stmt)
                conn.execute(f"PRAGMA user_version = {version + 1}")
        with store.write_txn(conn):
            for stmt in store.ENSURED_INDEXES:
                conn.execute(stmt)
    finally:
        conn.close()
    return path


def _subscription(conn, endpoint="https://fcm.googleapis.com/fcm/send/a1", name="Ryan C"):
    return conn.execute(
        "INSERT INTO push_subscriptions(endpoint, p256dh, auth, user_name, label, created_at, "
        "updated_at) VALUES (?, 'BPk', 'au', ?, 'Chrome on Windows', ?, ?)",
        (endpoint, name, NOW, NOW)).lastrowid


# ── the step ────────────────────────────────────────────────────────────────

def test_schema_version_is_6():
    assert store.SCHEMA_VERSION == 6 == len(store.MIGRATIONS)


def test_the_v6_step_is_additive():
    step = store.MIGRATIONS[5]
    for stmt in step:
        head = " ".join(stmt.split()).upper()
        assert head.startswith(("CREATE TABLE ", "CREATE INDEX ", "CREATE UNIQUE INDEX ",
                                "ALTER TABLE ")), stmt
        if head.startswith("ALTER TABLE "):
            assert " ADD COLUMN " in head, stmt
            assert "NOT NULL" not in head or " DEFAULT " in head, stmt
    earlier = "\n".join("\n".join(s) for s in store.MIGRATIONS[:5])
    assert "push_subscriptions" not in earlier


def test_the_v6_step_adds_exactly_the_contract(tmp_path):
    db = _v5_db(tmp_path / "gc.db")
    with store.connection(db) as conn:
        tables, indexes = _names(conn, "table"), _names(conn, "index")
        cols = {t: _cols(conn, t) for t in tables}
    assert store.migrate(db) == 6
    with store.connection(db) as conn:
        assert _names(conn, "table") - tables == set(NEW_TABLES)
        assert _names(conn, "index") - indexes == NEW_INDEXES
        for t, want in NEW_TABLES.items():
            assert _cols(conn, t) == want, t
        for t in tables:
            assert _cols(conn, t) - cols[t] == NEW_COLUMNS.get(t, set()), t


def test_v5_to_v6_keeps_data_and_backs_up(tmp_path):
    db = _v5_db(tmp_path / "gc.db")
    with store.connection(db) as conn:
        conn.execute("INSERT INTO instruments(id, name) VALUES ('gc2', 'GC-2')")
        conn.execute("INSERT INTO alert_outbox(at, instrument_id, event, title, body, priority, "
                     "click, dedupe_key, state, tries, next_try_at) VALUES (?, 'gc2', 'qc-late', "
                     "'GC-2: QC late', 'No QC result after 20 min.', 'urgent', NULL, 'qc-late:1', "
                     "'pending', 0, ?)", (NOW, NOW))
        conn.execute("INSERT INTO settings_kv(key, value) VALUES ('alerts_ntfy', ?)",
                     (json.dumps({"topic": "t0pic", "events": {"qc-late": False}}),))
        before = {t: [tuple(r) for r in conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid')]
                  for t in ("instruments", "alert_outbox", "settings_kv")}
    assert store.migrate(db) == 6
    with store.connection(db) as conn:
        for t, rows in before.items():
            after = [tuple(r)[:len(rows[0])] for r in conn.execute(
                f'SELECT * FROM "{t}" ORDER BY rowid')]
            assert after == rows, t
        assert conn.execute("SELECT devices FROM alert_outbox").fetchone()[0] is None
        assert conn.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0] == 0
    assert len(list((tmp_path / "backups").glob("pre-migrate-5-*.db"))) == 1


def test_a_migrated_v5_database_has_the_same_schema_as_a_fresh_one(tmp_path):
    fresh = tmp_path / "fresh" / "gc.db"
    store.migrate(fresh)
    old = _v5_db(tmp_path / "old" / "gc.db")
    assert store.migrate(old) == 6
    with store.connection(fresh) as a, store.connection(old) as b:
        assert _schema(a) == _schema(b)
        for kind, name in _schema(a):
            if kind == "table":
                assert _table_info(a, name) == _table_info(b, name), name


def test_required_columns_name_every_new_table_and_column():
    for t, cols in NEW_TABLES.items():
        assert store.REQUIRED_COLUMNS[t] == frozenset(cols), t
    for t, cols in NEW_COLUMNS.items():
        assert cols <= store.REQUIRED_COLUMNS[t], t


def test_one_row_per_endpoint(tmp_path):
    db = tmp_path / "gc.db"
    store.migrate(db)
    with store.connection(db) as conn:
        _subscription(conn)
        _subscription(conn, endpoint="https://fcm.googleapis.com/fcm/send/b2")
        with pytest.raises(sqlite3.IntegrityError):
            _subscription(conn, name="Someone else")


# ── v9.2.0 (schema v5 code) and a v6 database: the rollback ─────────────────

def _v9_2_0(tmp_path: Path, body: str, **args) -> dict:
    """Run ``body`` with v9.2.0's store.py imported as ``store`` (``ARGS`` =
    ``args`` as strings); its last stdout line is JSON."""
    old = tmp_path / "v9_2_0"
    if not old.exists():
        shutil.copytree(V920, old, ignore=shutil.ignore_patterns("__pycache__"))
    script = ("import json, sys\n"
              f"sys.path.insert(0, {str(old)!r})\n"
              "import store\n"
              f"assert store.__file__.startswith({str(old)!r}), store.__file__\n"
              "ARGS = json.loads(sys.argv[1])\n"
              + textwrap.dedent(body))
    out = subprocess.run([sys.executable, "-c", script,
                          json.dumps({k: str(v) for k, v in args.items()})],
                         capture_output=True, text=True, cwd=tmp_path, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_frozen_v9_2_0_copy_matches_the_tag():
    for name in ("store.py", "paths.py"):
        try:
            tagged = subprocess.run(["git", "show", f"v9.2.0:{name}"], cwd=ROOT,
                                    capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            pytest.skip("tag v9.2.0 is not available in this checkout")
        assert (V920 / name).read_bytes() == tagged, name


def test_v9_2_0_store_starts_and_works_on_a_v6_database(tmp_path):
    db = tmp_path / "gc.db"
    store.migrate(db)
    store.instruments.upsert({"id": "gc2", "name": "GC-2"}, db=db)
    with store.connection(db) as conn:
        _subscription(conn)
        conn.execute("INSERT INTO alert_outbox(at, instrument_id, event, title, body, priority, "
                     "click, dedupe_key, state, tries, next_try_at, devices) VALUES (?, 'gc2', "
                     "'qc-late', 'GC-2: QC late', 'x', 'urgent', NULL, 'qc-late:7', 'sent', 0, ?, "
                     "'{\"1\": \"sent\"}')", (NOW, NOW))
    store.settings_kv.set("alerts_events", json.dumps({"qc-late": True}), db=db)
    got = _v9_2_0(tmp_path, """
        db = ARGS["db"]
        v = store.migrate(db)
        sid = store.samples.insert_received("gc2", "40306", "2026-12-04 09:30:00", "cdf",
                                            cdf_sha256="sha-old", cdf_path="cdf/gc2/x.CDF",
                                            method_name="SIMDISB.M", db=db)
        with store.connection(db) as conn:
            # v9.2.0's cs_store.outbox.add, verbatim: its column list has no ``devices``
            conn.execute(
                "INSERT INTO alert_outbox(at, instrument_id, event, title, body, priority, click, "
                "dedupe_key, state, tries, next_try_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?) "
                "ON CONFLICT(dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING",
                ("2026-12-04T11:00:00.000000+00:00", "gc2", "qc-failed", "GC-2: QC failed",
                 "y", "urgent", None, "qc-failed:1", "2026-12-04T11:00:00.000000+00:00"))
            n = conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0]
        print(json.dumps({"version": v, "schema": store.SCHEMA_VERSION, "sample": sid,
                          "outbox": n,
                          "ntfy": store.settings_kv.get("alerts_ntfy", db=db)}))
    """, db=db)
    assert got["schema"] == 5 and got["version"] == 6
    assert got["outbox"] == 2 and got["sample"] > 0
    with store.connection(db) as conn:                       # v9.2.0 left v6 alone
        assert conn.execute("SELECT user_name FROM push_subscriptions").fetchone()[0] == "Ryan C"
        rows = conn.execute("SELECT dedupe_key, devices FROM alert_outbox ORDER BY id").fetchall()
        assert [tuple(r) for r in rows] == [("qc-late:7", '{"1": "sent"}'), ("qc-failed:1", None)]
    assert store.migrate(db) == 6


def test_a_v5_database_written_by_v9_2_0_migrates_to_v6_like_a_fresh_one(tmp_path):
    db = tmp_path / "gc.db"
    got = _v9_2_0(tmp_path, """
        db = ARGS["db"]
        v = store.migrate(db)
        store.instruments.upsert({"id": "gc2", "name": "GC-2"}, db=db)
        store.settings_kv.set("alerts_ntfy", json.dumps({"topic": "t0pic"}), db=db)
        print(json.dumps({"version": v}))
    """, db=db)
    assert got["version"] == 5
    assert store.migrate(db) == 6
    fresh = tmp_path / "fresh" / "gc.db"
    store.migrate(fresh)
    with store.connection(db) as conn, store.connection(fresh) as new:
        assert _schema(conn) == _schema(new)
        for kind, name in _schema(new):
            if kind == "table":
                assert _table_info(conn, name) == _table_info(new, name), name
        assert conn.execute("SELECT value FROM settings_kv WHERE key='alerts_ntfy'"
                            ).fetchone()[0] == '{"topic": "t0pic"}'
    assert len(list((tmp_path / "backups").glob("pre-migrate-5-*.db"))) == 1


def test_v10_2_s_labvision_tests_are_invisible_to_older_code(tmp_path):
    """v10.2 keeps a GC's LabVision tests in ``settings_kv`` and records each
    change as an ``instrument_events`` row of a new kind, with no schema step:
    older code (v9.2.0's store here; v10.1.0's has the same tables) starts,
    lists the event as it is and writes its own beside it."""
    db = tmp_path / "gc.db"
    store.migrate(db)
    store.instruments.upsert({"id": "gc2", "name": "GC-2"}, db=db)
    store.settings_kv.set("labvision_tests:gc2", json.dumps(
        {"tests": ["D2887", "D2887 Ext."], "by": "Ryan C (10.0.0.5)", "at": NOW}), db=db)
    store.instrument_events.add(db, "gc2", "labvision_tests", by="Ryan C (10.0.0.5)",
                                detail={"tests": ["D2887", "D2887 Ext."], "before": ["D2887"]})
    got = _v9_2_0(tmp_path, """
        db = ARGS["db"]
        v = store.migrate(db)
        store.instrument_events.add(db, "gc2", "sequence_started", by="Jane Doe (10.0.0.6)")
        kinds = [e["kind"] for e in store.instrument_events.list("gc2", db=db)]
        print(json.dumps({"version": v, "kinds": sorted(kinds),
                          "kv": store.settings_kv.get("labvision_tests:gc2", db=db)}))
    """, db=db)
    assert got["version"] == 6 and got["kinds"] == ["labvision_tests", "sequence_started"]
    assert json.loads(got["kv"])["tests"] == ["D2887", "D2887 Ext."]
    assert store.migrate(db) == 6
