"""Schema v5 (v9.0, the ChemStation bridge): one additive step (``user_version``
4 → 5). It adds the bridge's live status to ``agents``, the bridge settings,
control switch, trial window and QC only to ``instruments``, and the tables
``cs_checklist``, ``cs_timeline``, ``cs_inventory``, ``cs_requests``,
``sequences``, ``sequence_runs``, ``qc_verdicts`` and ``alert_outbox``. The v4
step is untouched, and v8.3.0's own store.py (frozen in ``tests/store/v8_3_0``)
still starts on a v5 database.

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
NOW = "2026-12-01T10:00:00.000000+00:00"

NEW_TABLES = {
    "cs_checklist": {"instrument_id", "item", "done_by", "done_at", "note"},
    "cs_timeline": {"id", "instrument_id", "agent_seq", "at", "kind", "from_state", "to_state",
                    "method", "data_file", "detail", "received_at"},
    "cs_inventory": {"instrument_id", "name", "seen_at"},
    "cs_requests": {"id", "instrument_id", "op", "args", "state", "issued_by", "issued_at",
                    "expires_at", "delivered_at", "accepted_at", "finished_at", "detail", "error",
                    "status_after"},
    "sequences": {"id", "instrument_id", "state", "method", "created_by", "created_at",
                  "updated_at", "started_at", "ended_at", "paused_at", "paused_by",
                  "pause_reason", "qc_only_carrier", "first_ask_at", "lease_expires_at"},
    "sequence_runs": {"id", "sequence_id", "position", "vial", "vial_pinned", "name", "kind",
                      "method", "attempt", "data_file", "state", "state_detail", "batch_id",
                      "added_in_qc_only", "started_at", "ended_at", "sample_id", "resolution",
                      "resolved_by", "note", "leased_at", "offline", "updated_at"},
    "qc_verdicts": {"id", "sample_id", "revision", "instrument_id", "run_id", "qc_name",
                    "injection_dt", "at", "outcome", "reason", "cuts", "limits", "first",
                    "updated_at"},
    "alert_outbox": {"id", "at", "instrument_id", "event", "title", "body", "priority", "click",
                     "dedupe_key", "state", "tries", "next_try_at", "sent_at", "error"},
    # lane W (spec D19, §23): one row per approval of held results (the audit; never purged)
    "vetting_approvals": {"id", "instrument_id", "approved_at", "approved_by", "comment",
                          "sample_ids", "qc_sample_id", "qc_outcome", "qc_overridden"},
}
NEW_COLUMNS = {
    "agents": {"chemstation", "cs_seen"},
    "instruments": {"cs_settings", "cs_control_enabled", "cs_trial_until", "cs_trial_by",
                    "qc_only_since", "qc_only_by", "qc_only_reason", "qc_only_ended_at",
                    # lane W: LEM-down vetting per GC (since NULL when off)
                    "vetting_since", "vetting_by", "vetting_reason", "vetting_ended_at"},
    # lane W: a held result and its approval
    "samples": {"vetting_hold", "vetted_at", "vetted_by", "vetting_approval_id"},
}
NEW_INDEXES = {"cs_timeline_seq", "cs_timeline_at", "cs_requests_inst", "sequences_inst",
               "sequences_one_active", "sequences_one_draft", "sequence_runs_seq",
               "sequence_runs_file", "sequence_runs_sample", "qc_verdicts_rev",
               "qc_verdicts_inst", "alert_outbox_due", "alert_outbox_dedupe"}


def _cols(conn, table) -> set:
    return {r["name"] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def _names(conn, kind: str) -> set:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type=? "
                                       "AND name NOT LIKE 'sqlite_%'", (kind,))}


def _schema(conn) -> dict:
    """``{(type, name): sql}`` for every table and index (SQLite's own left out)."""
    return {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE type IN ('table', 'index') "
        "AND name NOT LIKE 'sqlite_%'")}


def _table_info(conn, table) -> list:
    return [tuple(r) for r in conn.execute(f'PRAGMA table_info("{table}")')]


def _v4_db(path: Path) -> Path:
    """A schema-v4 database as v8.3.0 leaves it: the first four steps and the
    ensured indexes."""
    conn = store.open_db(path, create=True)
    try:
        for version, step in enumerate(store.MIGRATIONS[:4]):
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


@pytest.fixture()
def db(tmp_path) -> Path:
    path = tmp_path / "gc.db"
    store.migrate(path)
    store.instruments.upsert({"id": "gc1", "name": "GC-1"}, db=path)
    store.instruments.upsert({"id": "gc2", "name": "GC-2"}, db=path)
    return path


def _sequence(conn, iid: str, state: str) -> int:
    return conn.execute("INSERT INTO sequences(instrument_id, state, created_at) VALUES (?, ?, ?)",
                        (iid, state, NOW)).lastrowid


def _run(conn, seq_id: int, position: int, data_file=None, sample_id=None) -> int:
    return conn.execute("INSERT INTO sequence_runs(sequence_id, position, name, kind, data_file, "
                        "sample_id) VALUES (?, ?, 'R', 'sample', ?, ?)",
                        (seq_id, position, data_file, sample_id)).lastrowid


def _sample(db, lab_id="AF26", dt="2026-12-01 09:00:00") -> int:
    return store.samples.insert_received("gc2", lab_id, dt, "cdf", cdf_sha256=f"sha-{lab_id}-{dt}",
                                         cdf_path=f"cdf/gc2/{lab_id}.CDF", method_name="SIMDISB.M",
                                         db=db)


# ── the step ────────────────────────────────────────────────────────────────

def test_schema_version_is_at_least_5():
    assert store.SCHEMA_VERSION == len(store.MIGRATIONS) >= 5      # v6 since v9.3


def test_the_v5_step_is_additive():
    step = store.MIGRATIONS[4]
    for stmt in step:
        head = " ".join(stmt.split()).upper()
        assert head.startswith(("CREATE TABLE ", "CREATE INDEX ", "CREATE UNIQUE INDEX ",
                                "ALTER TABLE ")), stmt
        if head.startswith("ALTER TABLE "):
            assert " ADD COLUMN " in head, stmt
            if "NOT NULL" in head:
                assert " DEFAULT " in head, stmt          # SQLite needs it on an existing table
    earlier = "\n".join("\n".join(s) for s in store.MIGRATIONS[:4])
    for table in NEW_TABLES:
        assert f"CREATE TABLE {table}(" in "\n".join(step), table
        assert f"CREATE TABLE {table}(" not in earlier, table


def test_the_v5_step_adds_exactly_the_contract(tmp_path):
    db = _v4_db(tmp_path / "gc.db")
    with store.connection(db) as conn:
        tables, indexes = _names(conn, "table"), _names(conn, "index")
        cols = {t: _cols(conn, t) for t in tables}
    conn = store.open_db(db)                    # the v5 step alone (v6 is test_store_v6's)
    try:
        with store.write_txn(conn):
            for stmt in store.MIGRATIONS[4]:
                conn.execute(stmt)
    finally:
        conn.close()
    with store.connection(db) as conn:
        assert _names(conn, "table") - tables == set(NEW_TABLES)
        assert _names(conn, "index") - indexes == NEW_INDEXES
        for t, want in NEW_TABLES.items():
            assert _cols(conn, t) == want, t
        for t in tables:
            assert _cols(conn, t) - cols[t] == NEW_COLUMNS.get(t, set()), t


def test_v4_to_v5_keeps_data_and_backs_up(tmp_path):
    db = _v4_db(tmp_path / "gc.db")
    with store.connection(db) as conn:
        conn.execute("INSERT INTO instruments(id, name, lem_machine_uid) VALUES ('gc2', 'GC-2', "
                     "'lem-gc2')")
        conn.execute("INSERT INTO samples(instrument_id, lab_id, injection_dt, injection_dt_source, "
                     "status, received_at) VALUES ('gc2', 'AF26', '2026-12-01 09:00:00', 'cdf', "
                     "'final', ?)", (NOW,))
        conn.execute("INSERT INTO agents(instrument_id, version, last_seen) VALUES ('gc2', '8.3.0', ?)",
                     (NOW,))
        conn.execute("INSERT INTO instrument_events(instrument_id, kind, at) VALUES ('gc2', "
                     "'created', ?)", (NOW,))
        before = {t: [tuple(r) for r in conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid')]
                  for t in ("instruments", "samples", "agents", "instrument_events")}
    assert store.migrate(db) == store.SCHEMA_VERSION
    with store.connection(db) as conn:
        for t, rows in before.items():
            after = [tuple(r)[:len(rows[0])] for r in conn.execute(
                f'SELECT * FROM "{t}" ORDER BY rowid')]
            assert after == rows, t
        inst = conn.execute("SELECT cs_settings, cs_control_enabled, cs_trial_until, "
                            "qc_only_since FROM instruments").fetchone()
        assert tuple(inst) == (None, 0, None, None)
        assert tuple(conn.execute("SELECT chemstation, cs_seen FROM agents").fetchone()) == (None, None)
        for t in NEW_TABLES:
            assert conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] == 0, t
    assert len(list((tmp_path / "backups").glob("pre-migrate-4-*.db"))) == 1


def test_a_migrated_v4_database_has_the_same_schema_as_a_fresh_one(tmp_path):
    fresh = tmp_path / "fresh" / "gc.db"
    store.migrate(fresh)
    old = _v4_db(tmp_path / "old" / "gc.db")
    assert store.migrate(old) == store.SCHEMA_VERSION
    with store.connection(fresh) as a, store.connection(old) as b:
        assert _schema(a) == _schema(b)
        for kind, name in _schema(a):
            if kind == "table":
                assert _table_info(a, name) == _table_info(b, name), name


def test_required_columns_name_every_new_table_and_column():
    for t, cols in NEW_TABLES.items():
        assert frozenset(cols) <= store.REQUIRED_COLUMNS[t], t      # v6 adds alert_outbox.devices
    for t, cols in NEW_COLUMNS.items():
        assert cols <= store.REQUIRED_COLUMNS[t], t


def test_a_v5_database_missing_a_new_table_is_refused(tmp_path):
    db = _v4_db(tmp_path / "gc.db")
    with sqlite3.connect(db) as raw:
        raw.execute(f"PRAGMA user_version = {store.SCHEMA_VERSION}")   # claims it, has none of v5
    with pytest.raises(store.SchemaError, match="qc_verdicts"):
        store.migrate(db)


# ── what the indexes and keys refuse ────────────────────────────────────────

def test_one_draft_per_instrument(db):
    with store.connection(db) as conn:
        _sequence(conn, "gc1", "draft")
        _sequence(conn, "gc2", "draft")              # another GC's draft
        _sequence(conn, "gc1", "running")            # a draft beside the active sequence
        with pytest.raises(sqlite3.IntegrityError):
            _sequence(conn, "gc1", "draft")


@pytest.mark.parametrize("first, second", [("starting", "running"), ("running", "paused"),
                                           ("paused", "starting"), ("running", "running")])
def test_one_active_sequence_per_instrument(db, first, second):
    with store.connection(db) as conn:
        _sequence(conn, "gc1", first)
        with pytest.raises(sqlite3.IntegrityError):
            _sequence(conn, "gc1", second)
        _sequence(conn, "gc2", second)               # another GC is free


def test_finished_and_cancelled_sequences_are_kept_without_limit(db):
    with store.connection(db) as conn:
        for state in ("finished", "finished", "cancelled", "cancelled", "running", "draft"):
            _sequence(conn, "gc1", state)
        assert conn.execute("SELECT COUNT(*) FROM sequences").fetchone()[0] == 6


def test_a_data_file_name_is_used_once(db):
    with store.connection(db) as conn:
        old = _sequence(conn, "gc1", "finished")
        new = _sequence(conn, "gc1", "running")
        _run(conn, old, 1, "GC1_R000001")
        _run(conn, old, 2)
        _run(conn, new, 1)                           # NULL is not a name: any number of them
        with pytest.raises(sqlite3.IntegrityError):
            _run(conn, new, 2, "GC1_R000001")


def test_a_run_belongs_to_a_sequence_and_links_only_an_existing_sample(db):
    sid = _sample(db)
    with store.connection(db) as conn:
        seq = _sequence(conn, "gc2", "running")
        _run(conn, seq, 1, sample_id=sid)
        with pytest.raises(sqlite3.IntegrityError):          # foreign_keys=ON
            _run(conn, seq, 2, sample_id=sid + 1000)
        with pytest.raises(sqlite3.IntegrityError):
            _run(conn, seq + 1000, 1)


def test_new_rows_take_the_contract_defaults(db):
    with store.connection(db) as conn:
        seq = _sequence(conn, "gc2", "draft")
        run = _run(conn, seq, 1)
        r = conn.execute("SELECT vial_pinned, attempt, state, added_in_qc_only, offline, leased_at "
                         "FROM sequence_runs WHERE id=?", (run,)).fetchone()
        assert tuple(r) == (0, 0, "waiting", 0, 0, None)
        r = conn.execute("SELECT qc_only_carrier, lease_expires_at FROM sequences WHERE id=?",
                         (seq,)).fetchone()
        assert tuple(r) == (0, None)
        conn.execute("INSERT INTO alert_outbox(at, event, title, body, priority, next_try_at) "
                     "VALUES (?, 'test', 't', 'b', 'default', ?)", (NOW, NOW))
        assert tuple(conn.execute("SELECT state, tries FROM alert_outbox").fetchone()) == ("pending", 0)
        assert conn.execute("SELECT cs_control_enabled FROM instruments WHERE id='gc2'"
                            ).fetchone()[0] == 0
        assert tuple(conn.execute("SELECT vetting_since, vetting_by, vetting_reason, "
                                  "vetting_ended_at FROM instruments WHERE id='gc2'").fetchone()
                     ) == (None, None, None, None)
    sid = _sample(db)
    with store.connection(db) as conn:
        r = conn.execute("SELECT vetting_hold, vetted_at, vetted_by, vetting_approval_id "
                         "FROM samples WHERE id=?", (sid,)).fetchone()
        assert tuple(r) == (0, None, None, None)
        aid = conn.execute("INSERT INTO vetting_approvals(instrument_id, approved_at, approved_by, "
                           "comment, sample_ids) VALUES ('gc2', ?, 'Ryan C', 'checked', ?)",
                           (NOW, json.dumps([sid]))).lastrowid
        r = conn.execute("SELECT qc_sample_id, qc_outcome, qc_overridden FROM vetting_approvals "
                         "WHERE id=?", (aid,)).fetchone()
        assert tuple(r) == (None, None, 0)


def test_one_verdict_per_sample_revision_on_an_existing_sample(db):
    sid = _sample(db)
    sql = ("INSERT INTO qc_verdicts(sample_id, revision, instrument_id, qc_name, at, outcome) "
           "VALUES (?, ?, 'gc2', 'AF26', ?, 'pass')")
    with store.connection(db) as conn:
        conn.execute(sql, (sid, 1, NOW))
        conn.execute(sql, (sid, 2, NOW))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, (sid, 1, NOW))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, (sid + 1000, 1, NOW))
        assert conn.execute("SELECT first FROM qc_verdicts WHERE revision=2").fetchone()[0] == 0


def test_one_timeline_row_per_agent_seq_per_instrument(db):
    sql = ("INSERT INTO cs_timeline(instrument_id, agent_seq, at, kind, received_at) "
           "VALUES (?, ?, '2026-12-01 09:00:00', 'state', ?)")
    with store.connection(db) as conn:
        conn.execute(sql, ("gc1", 1, NOW))
        conn.execute(sql, ("gc2", 1, NOW))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, ("gc1", 1, NOW))


def test_an_alert_dedupe_key_is_used_once(db):
    sql = ("INSERT INTO alert_outbox(at, event, title, body, priority, dedupe_key, next_try_at) "
           "VALUES (?, 'qc-late', 't', 'b', 'urgent', ?, ?)")
    with store.connection(db) as conn:
        conn.execute(sql, (NOW, "qc-late:7", NOW))
        conn.execute(sql, (NOW, None, NOW))
        conn.execute(sql, (NOW, None, NOW))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, (NOW, "qc-late:7", NOW))


# ── event kinds (instrument_events.kind) ────────────────────────────────────

V4_EVENT_KINDS = ("created", "installer", "token_revoked", "calibration_cdf", "calibration_saved",
                  "corrections_saved", "method_mapped", "export_path", "export_adopted",
                  "live_since", "export_hub_only", "purge")
V5_EVENT_KINDS = ("cs_settings_saved", "cs_control_changed", "cs_request", "cs_setup_ticked",
                  "cs_trial", "sequence_started", "sequence_paused", "sequence_resumed",
                  "sequence_cancelled", "sequence_finished", "sequence_edited", "run_resolved",
                  "qc_verdict", "qc_failed", "qc_only_started", "qc_only_ended",
                  "vetting_on", "vetting_off", "vetting_approved")
# v9.5.2: someone's table in ChemStation emptied from the hub (a copy kept), put back
V952_EVENT_KINDS = ("cs_table_emptied", "cs_table_put_back")
# v10.2: a GC's LabVision tests chosen (labvision_choice)
V102_EVENT_KINDS = ("labvision_tests",)


def test_the_v5_event_kinds_follow_the_v4_ones_in_order():
    assert store.EVENT_KINDS == V4_EVENT_KINDS + V5_EVENT_KINDS + V952_EVENT_KINDS + V102_EVENT_KINDS


@pytest.mark.parametrize("kind", V5_EVENT_KINDS)
def test_each_v5_event_kind_is_recorded(db, kind):
    store.instrument_events.add(db, "gc2", kind, by="Ryan C (10.0.0.5)", detail={"sequence_id": 1})
    got = store.instrument_events.list(instrument_id="gc2", db=db)
    assert [(e["kind"], e["detail"]) for e in got] == [(kind, {"sequence_id": 1})]


# ── v8.3.0 (schema v4 code) and a v5 database: the rollback ─────────────────

ROOT = HERE.parent.parent
V830 = HERE / "v8_3_0"


def _v8_3_0(tmp_path: Path, body: str, **args) -> dict:
    """Run ``body`` in a subprocess with v8.3.0's store.py imported as ``store``
    (``ARGS`` = ``args`` as strings); its last stdout line is JSON."""
    old = tmp_path / "v8_3_0"
    if not old.exists():
        shutil.copytree(V830, old, ignore=shutil.ignore_patterns("__pycache__"))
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


def test_frozen_v8_3_0_copy_matches_the_tag():
    """The frozen copy is v8.3.0's, byte for byte (when the tag is here)."""
    for name in ("store.py", "paths.py"):
        try:
            tagged = subprocess.run(["git", "show", f"v8.3.0:{name}"], cwd=ROOT,
                                    capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            pytest.skip("tag v8.3.0 is not available in this checkout")
        assert (V830 / name).read_bytes() == tagged, name


def test_v8_3_0_store_starts_and_works_on_a_v5_database(tmp_path):
    db = tmp_path / "gc.db"
    store.migrate(db)
    store.instruments.upsert({"id": "gc1", "name": "GC-1"}, db=db)
    with store.connection(db) as conn:
        conn.execute("UPDATE instruments SET cs_control_enabled=1, cs_settings=? WHERE id='gc1'",
                     ('{"tray_size": 100}',))
        conn.execute("INSERT INTO agents(instrument_id, chemstation, cs_seen) VALUES ('gc1', ?, ?)",
                     ('{"bridge": "ok"}', NOW))
        seq = _sequence(conn, "gc1", "running")
        _run(conn, seq, 1, "GC1_R000001")
    store.instrument_events.add(db, "gc1", "sequence_started", by="Ryan C (10.0.0.5)",
                                at="2026-12-01T09:00:00+00:00")
    got = _v8_3_0(tmp_path, """
        db = ARGS["db"]
        v = store.migrate(db)
        sid = store.samples.insert_received("gc1", "40306", "2026-12-01 09:30:00", "cdf",
                                            cdf_sha256="sha-old", cdf_path="cdf/gc1/x.CDF",
                                            method_name="SIMDISB.M", db=db)
        store.instruments.upsert({"id": "gc1", "live_since": "2026-12-01 08:00:00"}, db=db)
        store.instrument_events.add(db, "gc1", "created", by="Old (10.0.0.6)",
                                    at="2026-12-01T10:00:00+00:00")
        print(json.dumps({
            "version": v, "schema": store.SCHEMA_VERSION, "sample": sid,
            "found": [s["id"] for s in store.samples.search(instrument="gc1", db=db)],
            "name": store.instruments.get("gc1", db=db)["name"],
            "kinds": [e["kind"] for e in store.instrument_events.list(instrument_id="gc1",
                                                                       db=db)]}))
    """, db=db)
    assert got["schema"] == 4 and got["version"] == store.SCHEMA_VERSION
    assert got["found"] == [got["sample"]] and got["name"] == "GC-1"
    assert got["kinds"] == ["created", "sequence_started"]     # v9's kind is read back
    with store.connection(db) as conn:                           # and v8.3.0 left v5 alone
        row = conn.execute("SELECT cs_control_enabled, cs_settings, live_since FROM instruments "
                           "WHERE id='gc1'").fetchone()
        assert tuple(row) == (1, '{"tray_size": 100}', "2026-12-01 08:00:00")
        assert conn.execute("SELECT chemstation FROM agents").fetchone()[0] == '{"bridge": "ok"}'
        assert conn.execute("SELECT data_file FROM sequence_runs").fetchone()[0] == "GC1_R000001"
    assert store.migrate(db) == store.SCHEMA_VERSION


def test_v8_3_0_ignores_the_vetting_hold(tmp_path):
    """Lane W (spec §23 "Safety and rollback"): v8.3.0's gate has no vetting
    clause, so after a rollback a held result passes it (it goes out on a
    reprocess, a Write fresh or a QBench upload) and every new result goes out
    unchecked. DEPLOY.md says to approve (or stay on v9) while anything is
    held, and Roll back lists them as busy; this pins why."""
    db = tmp_path / "gc.db"
    store.migrate(db)
    store.instruments.upsert({"id": "gc2", "name": "GC-2"}, db=db)
    sid = _sample(db)
    store.samples.update(sid, status="final", vetting_hold=1, db=db)
    assert store.samples.is_gated(sid, db=db) is False
    got = _v8_3_0(tmp_path, """
        print(json.dumps({"gated": store.samples.is_gated(int(ARGS["sid"]), db=ARGS["db"])}))
    """, db=db, sid=sid)
    assert got["gated"] is True


def test_a_v4_database_written_by_v8_3_0_migrates_to_v5_like_a_fresh_one(tmp_path):
    db = tmp_path / "gc.db"
    got = _v8_3_0(tmp_path, """
        db = ARGS["db"]
        v = store.migrate(db)
        store.instruments.upsert({"id": "gc2", "name": "GC-2", "lem_machine_uid": "lem-gc2"},
                                 db=db)
        sid = store.samples.insert_received("gc2", "AF26", "2026-12-01 09:00:00", "cdf",
                                            cdf_sha256="sha-af26", cdf_path="cdf/gc2/AF26.CDF",
                                            method_name="SIMDISB.M", db=db)
        store.instrument_events.add(db, "gc2", "created", by="Old (10.0.0.6)")
        store.settings_kv.set("hub_url", "https://gc.example.test", db=db)
        print(json.dumps({"version": v, "sample": sid}))
    """, db=db)
    assert got["version"] == 4
    tables = ("instruments", "samples", "instrument_events", "settings_kv")
    with store.connection(db) as conn:
        before = {t: [tuple(r) for r in conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid')]
                  for t in tables}
    assert store.migrate(db) == store.SCHEMA_VERSION
    fresh = tmp_path / "fresh" / "gc.db"
    store.migrate(fresh)
    with store.connection(db) as conn, store.connection(fresh) as new:
        for t, rows in before.items():
            after = [tuple(r)[:len(rows[0])] for r in conn.execute(
                f'SELECT * FROM "{t}" ORDER BY rowid')]
            assert after == rows, t
        row = conn.execute("SELECT cs_settings, cs_control_enabled, qc_only_since "
                           "FROM instruments").fetchone()
        assert tuple(row) == (None, 0, None)
        assert _schema(conn) == _schema(new)
        for kind, name in _schema(new):
            if kind == "table":
                assert _table_info(conn, name) == _table_info(new, name), name
    assert len(list((tmp_path / "backups").glob("pre-migrate-4-*.db"))) == 1
