# Lane S: Store (schema v5) — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and §2/§4 contracts first.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Work in your own worktree off `feat/chemstation-bridge`. Run every pytest with `-p no:cacheprovider` and gate each commit on pytest's own exit status (`set -o pipefail`; never `pytest | tail && git commit`).

**Goal:** schema v5 in `store.py` (the master §2 step, `SCHEMA_VERSION` 5, `REQUIRED_COLUMNS`, `EVENT_KINDS`), the purge fates for the two new references to `samples`, v8.3.0's store frozen and proven on a v5 database, and `cs_store.py`: every read and write of the v5 tables (master §4).

**How this plan was checked:** every code block below was run in a scratch copy of this worktree (Python 3.12, the repo's `.venv`): each task's tests failed as Step 2 says, then passed after Step 3, and the whole suite then passed (3,775 tests; Node tests not run, this lane changes no JS). The store and `cs_store` tests also pass on Python 3.14. The code here is that code, byte for byte.

## Contract notes

Gaps between the master's contracts and the real code (or other lanes), and what this lane does:

1. **The lease columns (spec rev 3, D17) are in.** Master §2 now has `sequences.lease_expires_at` and `sequence_runs.leased_at`, `offline INTEGER NOT NULL DEFAULT 0`; Task S1 creates them exactly there, `REQUIRED_COLUMNS` and the v5 tests name them, and `sequences.update` / `runs.update` accept them. `runs.replace_all` / `runs.insert` rows cannot set them (`RUN_ROW_KEYS`): a new run is never leased.
2. **Instrument-clock times have a space, not a `T`.** Master §3/§5 write local times `YYYY-MM-DDTHH:MM:SS`; `samples.injection_dt` is stored `YYYY-MM-DD HH:MM:SS` (`pipeline` uses `isoformat(sep=" ")`; `store.py` warns that the `T` form sorts after the same moment with a space). `cs_store` normalises every instrument-clock value with `store.local_dt` on the way in (`qc_verdicts.injection_dt`, `cs_timeline.at`, and the `since_local`, `before_local`, `since` arguments), so either form compares right; values read back have the space. Hub stamps (UTC) are normalised with `store._ts` (a naive one is a `ValueError`). Lane H's note 1 does the same on its side; the two agree.
3. **`cs_settings` (lane P) is written in parallel.** It imports `distill` (numpy, netCDF4, scipy, plotly) at import time, so `cs_store` imports it inside the only two functions that need it (`cs_instrument.get`, `set_settings`) and stays stdlib + `store` (pinned by `test_cs_store_imports_without_numpy_or_netcdf`). No fallback code: lane S's tests put a stand-in module in `sys.modules` (`fake_cs_settings`) for those two calls. A test through the real `cs_settings` belongs to lane H (its heartbeat answer and settings route).
4. **`cs_instrument.get` adds `"settings_saved": bool`** (`instruments.cs_settings IS NOT NULL`): `from_row(None)` gives the defaults, so the contract's dict alone cannot say "never saved", which the heartbeat's `cs_config: null` needs. Lane H (its note 4) reads the raw column instead; both work.
5. **`timeline.add_many`** takes the wire's event shape (`seq, at, kind, from, to, method, data_file, detail`) and also the column spellings (`agent_seq`, `from_state`, `to_state`; lane H passes both). It returns the highest `seq` of the batch (every one is then stored or already was), or for an empty batch the instrument's highest stored seq (0 if none); the table's maximum is never returned for a batch, so an agent whose ledger restarted at 1 cannot be told to drop items it has not sent. A malformed event (seq not a whole number ≥ 0, no `at` or `kind`, an aware or unreadable `at`, a non-text text field) is a `ValueError` for the whole batch: lane H's clean step must drop such events first, or the agent would resend them forever.
6. **`timeline.stats`** (run setup items 3 and 7): `days` = distinct dates of `at`; `runs_started` = `state` events whose `to` is `RUN`; `runs_ended` = `state` events whose `from` is `RUN` (any case). Lane A's poller must send ACQSTATUS$ transitions as kind `state` with ChemStation's values.
7. **`outbox.add` dedupes without `INSERT OR IGNORE`.** Master §2 says `INSERT OR IGNORE`; in SQLite that also silently drops a row with a NULL `title` or `body` (checked). `outbox.add` looks the `dedupe_key` up and does a plain INSERT in the same `BEGIN IMMEDIATE`: the same at-most-once answer (None), and a bad row raises. `tries` counts failed attempts: `retry` and `failed` add one, `sent` does not (lane H's note 9 relies on it).
8. **Beyond master §4:** `VERDICT_OUTCOMES = ("pass", "fail", "no-verdict")` and `RUN_ROW_KEYS` (validated); a write naming a row or instrument that does not exist raises `KeyError`, an unknown column or state `ValueError`. Lane H's H2 adds three reads (`timeline.max_seq`, `runs.by_sample`, `verdicts.list_for`); lane S leaves them to H. Any **write** added to `cs_store` later must get a `JOIN_CASES` entry in `tests/chemstation/test_cs_store.py`: `test_every_write_has_a_join_case` finds the writes in the source.
9. **More existing tests pin v4 than `test_schema_version_is_4`:** `tests/store/test_store_v4.py` also asserts `migrate(...) == 4` twice and `got["version"] == 4`; `tests/store/test_store.py` `SPEC_COLUMNS` must equal the fresh schema; and `tests/store/test_store_v2.py::test_v1_to_v2_is_additive` pins every v1 table's columns (v5 is the first step to add columns to a v1 table, `agents` and `instruments`), so it now compares the old columns as a prefix. All are fixed in Task S1. From S1's commit until S2's, every test that runs a purge fails (the schema has references the purge does not handle yet): do S2 next and don't push between.
10. **Purge:** `preview`, the journal and the summary gain `unlinked: {"sequence_runs": n}`; `tables` keeps meaning "rows deleted". `static/js/purge.js` doesn't show `unlinked` (lane U may add a line).
11. **Rollback:** v8.3.0's own purge refuses a v5 database (409, "tables referencing samples that the purge does not handle"), which is the safe answer. Lane R's DEPLOY rollback text should say Purge is unavailable after a rollback to v8.3.0.
12. **Event kinds:** spec §6 lists 13; master §2 lists 16 (adds `cs_settings_saved`, `sequence_edited`, `qc_verdict`). The master's 16 are appended, in its order.
13. **Times `cs_store` does not normalise:** `sequences`/`sequence_runs` `**fields` (e.g. `started_at`, `ended_at`, `leased_at`) are stored as given. The gate compares a run's `ended_at` with UTC `now`, the link window with local `injection_dt`: lane H owns that choice.
14. **Small semantics:** `requests.take_next` delivers only while `expires_at > now`, `requests.expire` ends `pending`/`delivered` at `expires_at <= now`; `cancel_undelivered` cancels `pending` only and stamps `finished_at` from the hub clock (the signature has no `now`); `verdicts.latest_first` is strictly after `since_local`, `last_pass` strictly before `before_local`, both first verdicts only, never one without an injection time; `first_for_run` is the run's newest first verdict; `set_trial(iid, None, by)` clears `trial_by` too; every `cs_instrument` write sets `instruments.updated_at`.
15. **`tests/chemstation/` has no `__init__.py`** (like `tests/instruments_admin`): pytest puts the folder on `sys.path`, so test module names must be unique under `tests/` and no helper there may share a hub module's name.

## Files

- Modify: `store.py` (docstring "Schema v5" paragraph, `MIGRATIONS` step v5, `REQUIRED_COLUMNS`, `EVENT_KINDS`)
- Modify: `purge.py` (`OWNER_COLUMNS["qc_verdicts"]`, `UNLINK_COLUMNS`, `KNOWN_REFERENCES`, `_plan`, `_delete`, `preview`, `run`, docstring)
- Create: `cs_store.py`
- Create: `tests/store/test_store_v5.py`
- Create: `tests/store/v8_3_0/store.py`, `tests/store/v8_3_0/paths.py` (verbatim from tag v8.3.0)
- Create: `tests/chemstation/test_cs_store.py` (new folder, no `__init__.py`)
- Modify: `tests/store/test_store.py` (`SPEC_COLUMNS`), `tests/store/test_store_v4.py` (four v4 pins), `tests/store/test_store_v2.py` (`test_v1_to_v2_is_additive`)
- Modify: `tests/test_purge.py` (the schema guard; two new tests), `tests/purge_helpers.py` (`OWNER`)

Order: S1 → S2 back to back (note 9), then S3, S4, then S5–S14 (`cs_store`, one namespace per task).

---

### Task S1: Schema v5 migration step

**Files:**
- Modify: `store.py` (module docstring, `MIGRATIONS`, `REQUIRED_COLUMNS`)
- Create: `tests/store/test_store_v5.py`
- Modify: `tests/store/test_store.py`, `tests/store/test_store_v4.py`, `tests/store/test_store_v2.py`

- [ ] **Step 1: Write the failing test**

Create `tests/store/test_store_v5.py`:

```python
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
}
NEW_COLUMNS = {
    "agents": {"chemstation", "cs_seen"},
    "instruments": {"cs_settings", "cs_control_enabled", "cs_trial_until", "cs_trial_by",
                    "qc_only_since", "qc_only_by", "qc_only_reason", "qc_only_ended_at"},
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

def test_schema_version_is_5():
    assert store.SCHEMA_VERSION == 5 == len(store.MIGRATIONS)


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
    assert store.migrate(db) == 5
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
    assert store.migrate(db) == 5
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
    assert store.migrate(old) == 5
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


def test_a_v5_database_missing_a_new_table_is_refused(tmp_path):
    db = _v4_db(tmp_path / "gc.db")
    with sqlite3.connect(db) as raw:
        raw.execute("PRAGMA user_version = 5")        # claims v5 but has none of it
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
```

Then update the tests that pin the v4 schema.

In `tests/store/test_store.py`, replace:

```python
                    "token_hash", "token_issued_at", "export_path",
                    "method_map", "created_at", "updated_at"},
```

with:

```python
                    "token_hash", "token_issued_at", "export_path",
                    "method_map", "created_at", "updated_at",
                    # + v5 (v9.0, the ChemStation bridge)
                    "cs_settings", "cs_control_enabled", "cs_trial_until", "cs_trial_by",
                    "qc_only_since", "qc_only_by", "qc_only_reason", "qc_only_ended_at"},
```

In `tests/store/test_store.py`, replace:

```python
               "pending_command", "package_sha256"},   # package_sha256: 2B1 carry-over
```

with:

```python
               "pending_command", "package_sha256",    # package_sha256: 2B1 carry-over
               "chemstation", "cs_seen"},               # + v5
```

In `tests/store/test_store.py`, replace:

```python
    "instrument_events": {"id", "instrument_id", "kind", "by", "at", "detail"},
}
```

with:

```python
    "instrument_events": {"id", "instrument_id", "kind", "by", "at", "detail"},
    # schema v5 (v9.0, the ChemStation bridge)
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
}
```

In `tests/store/test_store_v4.py`, replace:

```python
def test_schema_version_is_4():
    assert store.SCHEMA_VERSION == 4 == len(store.MIGRATIONS)
```

with:

```python
def test_schema_version_is_at_least_4():
    assert store.SCHEMA_VERSION == len(store.MIGRATIONS) >= 4
```

In `tests/store/test_store_v4.py`, replace:

```python
    assert store.migrate(db) == 4
    with store.connection(db) as conn:
        assert EVENT_COLUMNS <= _cols(conn, "instrument_events")
```

with:

```python
    assert store.migrate(db) == store.SCHEMA_VERSION
    with store.connection(db) as conn:
        assert EVENT_COLUMNS <= _cols(conn, "instrument_events")
```

In `tests/store/test_store_v4.py`, replace:

```python
    assert got["schema"] == 3 and got["version"] == 4
```

with:

```python
    assert got["schema"] == 3 and got["version"] == store.SCHEMA_VERSION
```

In `tests/store/test_store_v4.py`, replace:

```python
    assert [e["kind"] for e in store.instrument_events.list(db=db)] == ["created"]
    assert store.migrate(db) == 4
```

with:

```python
    assert [e["kind"] for e in store.instrument_events.list(db=db)] == ["created"]
    assert store.migrate(db) == store.SCHEMA_VERSION
```

In `tests/store/test_store_v2.py`, replace:

```python
        for t, rows in before.items():            # nothing lost or rewritten
            assert _dump(conn, t) == rows, t
            assert [tuple(r) for r in conn.execute(f'PRAGMA table_info("{t}")')] == \
                cols_before[t], t
```

with:

```python
        for t, rows in before.items():            # nothing lost or rewritten
            n = len(cols_before[t])               # later steps only add columns at the end (v5)
            assert [r[:n] for r in _dump(conn, t)] == rows, t
            assert [tuple(r) for r in conn.execute(f'PRAGMA table_info("{t}")')][:n] == \
                cols_before[t], t
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/store -q`
Expected: FAIL, 21 tests. `test_store_v5.py`: `test_schema_version_is_5` (`assert 4 == 5`), every index/key test (`sqlite3.OperationalError: no such table: sequences` and the like), `test_required_columns_name_every_new_table_and_column` (`KeyError: 'cs_checklist'`); `test_store.py::test_schema_has_every_spec_table_and_column` and `::test_required_columns_equal_fresh_db` (the v5 tables are in `SPEC_COLUMNS`, not in the database). The edited v4/v2 tests still pass.

- [ ] **Step 3: Write minimal implementation**

The module docstring gains a "Schema v5" paragraph after the "Schema v4" one. In `store.py`, replace:

```python
  starts on a v4 database and ignores it (``tests/store/v3_0_0``).
* **Rollback safety.**
```

with:

```python
  starts on a v4 database and ignores it (``tests/store/v3_0_0``).
* **Schema v5** (v9.0, the ChemStation bridge) adds the bridge's latest status
  per agent (``agents.chemstation`` JSON, ``cs_seen``); per GC on
  ``instruments`` the bridge settings (``cs_settings`` JSON, validated by
  ``cs_settings.clean``), the control switch ``cs_control_enabled`` (0/1), the
  supervised trial window (``cs_trial_until``/``cs_trial_by``) and QC only
  (``qc_only_since``/``qc_only_by``/``qc_only_reason``, ``qc_only_since`` NULL
  when off, ``qc_only_ended_at``); and the tables ``cs_checklist``,
  ``cs_timeline`` (one row per ``(instrument_id, agent_seq)``),
  ``cs_inventory``, ``cs_requests``, ``sequences`` (at most one ``draft`` and
  one ``starting``/``running``/``paused`` per instrument: partial unique
  indexes; ``lease_expires_at``), ``sequence_runs`` (``data_file`` unique when
  set; ``leased_at``, ``offline``), ``qc_verdicts`` (one per ``(sample_id,
  revision)``) and ``alert_outbox`` (``dedupe_key`` unique when set). Every read
  and write of them is ``cs_store.py``. v8.3.0 (schema v4 code) starts on a v5
  database and ignores them (``tests/store/v8_3_0``); its purge refuses a v5
  database (tables referencing samples it does not handle), the safe answer.
* **Rollback safety.**
```

`MIGRATIONS` gains the v5 step (master §2, verbatim) after the v4 step; `SCHEMA_VERSION = len(MIGRATIONS)` then makes it 5. In `store.py`, replace:

```python
        "CREATE INDEX instrument_events_at ON instrument_events(at)",
    ),
)
SCHEMA_VERSION = len(MIGRATIONS)
```

with:

```python
        "CREATE INDEX instrument_events_at ON instrument_events(at)",
    ),
    (  # v5 (v9.0, the ChemStation bridge): live status, sequences, QC verdicts, alerts
        "ALTER TABLE agents ADD COLUMN chemstation TEXT",
        "ALTER TABLE agents ADD COLUMN cs_seen TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_settings TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_control_enabled INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE instruments ADD COLUMN cs_trial_until TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_trial_by TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_since TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_by TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_reason TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_ended_at TEXT",
        """CREATE TABLE cs_checklist(
            instrument_id TEXT NOT NULL,
            item INTEGER NOT NULL,
            done_by TEXT,
            done_at TEXT,
            note TEXT,
            PRIMARY KEY(instrument_id, item))""",
        """CREATE TABLE cs_timeline(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            agent_seq INTEGER NOT NULL,
            at TEXT NOT NULL,
            kind TEXT NOT NULL,
            from_state TEXT,
            to_state TEXT,
            method TEXT,
            data_file TEXT,
            detail TEXT,
            received_at TEXT NOT NULL)""",
        "CREATE UNIQUE INDEX cs_timeline_seq ON cs_timeline(instrument_id, agent_seq)",
        "CREATE INDEX cs_timeline_at ON cs_timeline(instrument_id, at)",
        """CREATE TABLE cs_inventory(
            instrument_id TEXT NOT NULL,
            name TEXT NOT NULL,
            seen_at TEXT NOT NULL,
            PRIMARY KEY(instrument_id, name))""",
        """CREATE TABLE cs_requests(
            id TEXT PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            op TEXT NOT NULL,
            args TEXT,
            state TEXT NOT NULL,
            issued_by TEXT,
            issued_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            delivered_at TEXT,
            accepted_at TEXT,
            finished_at TEXT,
            detail TEXT,
            error TEXT,
            status_after TEXT)""",
        "CREATE INDEX cs_requests_inst ON cs_requests(instrument_id, state, issued_at)",
        """CREATE TABLE sequences(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            state TEXT NOT NULL,
            method TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            started_at TEXT,
            ended_at TEXT,
            paused_at TEXT,
            paused_by TEXT,
            pause_reason TEXT,
            qc_only_carrier INTEGER NOT NULL DEFAULT 0,
            first_ask_at TEXT,
            lease_expires_at TEXT)""",
        "CREATE INDEX sequences_inst ON sequences(instrument_id, state, id)",
        "CREATE UNIQUE INDEX sequences_one_active ON sequences(instrument_id) "
        "WHERE state IN ('starting', 'running', 'paused')",
        "CREATE UNIQUE INDEX sequences_one_draft ON sequences(instrument_id) WHERE state='draft'",
        """CREATE TABLE sequence_runs(
            id INTEGER PRIMARY KEY,
            sequence_id INTEGER NOT NULL REFERENCES sequences(id),
            position INTEGER NOT NULL,
            vial INTEGER,
            vial_pinned INTEGER NOT NULL DEFAULT 0,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            method TEXT,
            attempt INTEGER NOT NULL DEFAULT 0,
            data_file TEXT,
            state TEXT NOT NULL DEFAULT 'waiting',
            state_detail TEXT,
            batch_id TEXT,
            added_in_qc_only INTEGER NOT NULL DEFAULT 0,
            started_at TEXT,
            ended_at TEXT,
            sample_id INTEGER REFERENCES samples(id),
            resolution TEXT,
            resolved_by TEXT,
            note TEXT,
            leased_at TEXT,
            offline INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT)""",
        "CREATE INDEX sequence_runs_seq ON sequence_runs(sequence_id, position)",
        "CREATE UNIQUE INDEX sequence_runs_file ON sequence_runs(data_file) WHERE data_file IS NOT NULL",
        "CREATE INDEX sequence_runs_sample ON sequence_runs(sample_id)",
        """CREATE TABLE qc_verdicts(
            id INTEGER PRIMARY KEY,
            sample_id INTEGER NOT NULL REFERENCES samples(id),
            revision INTEGER NOT NULL,
            instrument_id TEXT NOT NULL,
            run_id INTEGER,
            qc_name TEXT NOT NULL,
            injection_dt TEXT,
            at TEXT NOT NULL,
            outcome TEXT NOT NULL,
            reason TEXT,
            cuts TEXT,
            limits TEXT,
            first INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT)""",
        "CREATE UNIQUE INDEX qc_verdicts_rev ON qc_verdicts(sample_id, revision)",
        "CREATE INDEX qc_verdicts_inst ON qc_verdicts(instrument_id, first, injection_dt)",
        """CREATE TABLE alert_outbox(
            id INTEGER PRIMARY KEY,
            at TEXT NOT NULL,
            instrument_id TEXT,
            event TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            priority TEXT NOT NULL,
            click TEXT,
            dedupe_key TEXT,
            state TEXT NOT NULL DEFAULT 'pending',
            tries INTEGER NOT NULL DEFAULT 0,
            next_try_at TEXT NOT NULL,
            sent_at TEXT,
            error TEXT)""",
        "CREATE INDEX alert_outbox_due ON alert_outbox(state, next_try_at)",
        "CREATE UNIQUE INDEX alert_outbox_dedupe ON alert_outbox(dedupe_key) WHERE dedupe_key IS NOT NULL",
    ),
)
SCHEMA_VERSION = len(MIGRATIONS)
```

`REQUIRED_COLUMNS["instruments"]` gains the eight v5 columns. In `store.py`, replace:

```python
        "token_hash", "token_issued_at", "export_path", "method_map", "created_at",
        "updated_at"}),
```

with:

```python
        "token_hash", "token_issued_at", "export_path", "method_map", "created_at",
        "updated_at",
        # + v5
        "cs_settings", "cs_control_enabled", "cs_trial_until", "cs_trial_by", "qc_only_since",
        "qc_only_by", "qc_only_reason", "qc_only_ended_at"}),
```

`REQUIRED_COLUMNS["agents"]` gains the two v5 columns. In `store.py`, replace:

```python
        "last_error", "host", "agent_time", "last_seen", "results_seq", "pending_command",
        "package_sha256"}),
```

with:

```python
        "last_error", "host", "agent_time", "last_seen", "results_seq", "pending_command",
        "package_sha256",
        # + v5
        "chemstation", "cs_seen"}),
```

`REQUIRED_COLUMNS` gains the eight v5 tables, after `instrument_events`. In `store.py`, replace:

```python
    "instrument_events": frozenset({"id", "instrument_id", "kind", "by", "at", "detail"}),
}
```

with:

```python
    "instrument_events": frozenset({"id", "instrument_id", "kind", "by", "at", "detail"}),
    # v5 (v9.0, the ChemStation bridge; every read and write is cs_store.py)
    "cs_checklist": frozenset({"instrument_id", "item", "done_by", "done_at", "note"}),
    "cs_timeline": frozenset({
        "id", "instrument_id", "agent_seq", "at", "kind", "from_state", "to_state", "method",
        "data_file", "detail", "received_at"}),
    "cs_inventory": frozenset({"instrument_id", "name", "seen_at"}),
    "cs_requests": frozenset({
        "id", "instrument_id", "op", "args", "state", "issued_by", "issued_at", "expires_at",
        "delivered_at", "accepted_at", "finished_at", "detail", "error", "status_after"}),
    "sequences": frozenset({
        "id", "instrument_id", "state", "method", "created_by", "created_at", "updated_at",
        "started_at", "ended_at", "paused_at", "paused_by", "pause_reason", "qc_only_carrier",
        "first_ask_at", "lease_expires_at"}),
    "sequence_runs": frozenset({
        "id", "sequence_id", "position", "vial", "vial_pinned", "name", "kind", "method",
        "attempt", "data_file", "state", "state_detail", "batch_id", "added_in_qc_only",
        "started_at", "ended_at", "sample_id", "resolution", "resolved_by", "note", "leased_at",
        "offline", "updated_at"}),
    "qc_verdicts": frozenset({
        "id", "sample_id", "revision", "instrument_id", "run_id", "qc_name", "injection_dt", "at",
        "outcome", "reason", "cuts", "limits", "first", "updated_at"}),
    "alert_outbox": frozenset({
        "id", "at", "instrument_id", "event", "title", "body", "priority", "click", "dedupe_key",
        "state", "tries", "next_try_at", "sent_at", "error"}),
}
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/store -q`
Expected: PASS (a `v2.0.0` tag test may skip in a checkout without tags). `tests/test_purge*.py` now fail until Task S2: do it next.

- [ ] **Step 5: Commit**

```bash
git add store.py tests/store/test_store_v5.py tests/store/test_store.py tests/store/test_store_v4.py tests/store/test_store_v2.py
git commit -m "v9 S: schema v5 (bridge status, sequences, runs, verdicts, requests, timeline, alerts)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S2: Purge fates for QC verdicts and sequence runs

**Files:**
- Modify: `purge.py`
- Modify: `tests/test_purge.py`, `tests/purge_helpers.py`

- [ ] **Step 1: Write the failing test**

In `tests/purge_helpers.py`, replace:

```python
         "sample_comments": "sample_id", "report_log": "sample_id"}
```

with:

```python
         "sample_comments": "sample_id", "report_log": "sample_id",
         "qc_verdicts": "sample_id"}                       # schema v5
```

In `tests/test_purge.py`, replace:

```python
    assert {t for t, _c, _p in found} == set(purge.OWNER_COLUMNS)
    # the instrument's history (schema v4) references instruments, not samples
    assert "instrument_events" not in purge.OWNER_COLUMNS
    assert not any(t == "instrument_events" for t, _c, _p in found)
```

with:

```python
    assert {t for t, _c, _p in found} == set(purge.OWNER_COLUMNS) | set(purge.UNLINK_COLUMNS)
    assert not set(purge.OWNER_COLUMNS) & set(purge.UNLINK_COLUMNS)
    # schema v5: a QC verdict goes with its sample; a sequence run stays, unlinked
    assert purge.OWNER_COLUMNS["qc_verdicts"] == "sample_id"
    assert purge.UNLINK_COLUMNS == {"sequence_runs": "sample_id"}
    # the instrument's history (schema v4) and the v5 instrument-keyed tables
    # reference instruments, not samples: never purged
    for t in ("instrument_events", "cs_checklist", "cs_timeline", "cs_inventory", "cs_requests",
              "sequences", "alert_outbox"):
        assert t not in purge.OWNER_COLUMNS and t not in purge.UNLINK_COLUMNS, t
        assert not any(r[0] == t for r in found), t
```

Append to `tests/test_purge.py`, two blank lines after what is there:

```python
# ── schema v5: a QC verdict goes with its sample; a sequence run is unlinked ─

def _v5_rows(h) -> dict:
    """gc1's ``final`` and gc2's ``g2_final`` each get a finished sequence with
    one QC run linked to the sample, and a first verdict. Raw SQL: the purge
    must handle the rows whatever wrote them."""
    now = store.now_iso()
    out = {}
    with store.connection(h.db) as conn:
        with store.write_txn(conn):
            for key, inst in (("final", "gc1"), ("g2_final", "gc2")):
                sid = h.ids[key]
                rev = conn.execute("SELECT current_revision FROM samples WHERE id=?",
                                   (sid,)).fetchone()[0]
                seq = conn.execute("INSERT INTO sequences(instrument_id, state, created_at) "
                                   "VALUES (?, 'finished', ?)", (inst, now)).lastrowid
                run = conn.execute(
                    "INSERT INTO sequence_runs(sequence_id, position, name, kind, state, "
                    "sample_id, data_file) VALUES (?, 1, 'AF26', 'qc', 'ended', ?, ?)",
                    (seq, sid, f"{inst.upper()}_R{seq:06d}")).lastrowid
                ver = conn.execute(
                    "INSERT INTO qc_verdicts(sample_id, revision, instrument_id, run_id, qc_name, "
                    "injection_dt, at, outcome, first) VALUES (?, ?, ?, ?, 'AF26', "
                    "'2026-09-25 14:23:00', ?, 'pass', 1)", (sid, rev, inst, run, now)).lastrowid
                out[key] = {"sample": sid, "seq": seq, "run": run, "verdict": ver}
    return out


def test_purge_removes_qc_verdicts_and_unlinks_sequence_runs(h):
    rows = _v5_rows(h)
    pv = h.preview()
    assert pv["ok"], pv["problems"]
    assert pv["tables"]["qc_verdicts"] == 1 and pv["unlinked"] == {"sequence_runs": 1}
    summary = h.run()
    assert summary["tables"]["qc_verdicts"] == 1 and summary["unlinked"] == {"sequence_runs": 1}
    with store.connection(h.db) as conn:
        # gc1: the verdict went with its sample; the run stays on the record, unlinked
        assert conn.execute("SELECT COUNT(*) FROM qc_verdicts WHERE id=?",
                            (rows["final"]["verdict"],)).fetchone()[0] == 0
        run = conn.execute("SELECT sample_id, state, name, data_file FROM sequence_runs "
                           "WHERE id=?", (rows["final"]["run"],)).fetchone()
        assert tuple(run) == (None, "ended", "AF26", f"GC1_R{rows['final']['seq']:06d}")
        assert conn.execute("SELECT COUNT(*) FROM sequences WHERE id=?",
                            (rows["final"]["seq"],)).fetchone()[0] == 1
        # gc2: untouched
        assert conn.execute("SELECT sample_id FROM sequence_runs WHERE id=?",
                            (rows["g2_final"]["run"],)).fetchone()[0] == rows["g2_final"]["sample"]
        assert conn.execute("SELECT COUNT(*) FROM qc_verdicts WHERE id=?",
                            (rows["g2_final"]["verdict"],)).fetchone()[0] == 1
    assert store.samples.get(rows["final"]["sample"], db=h.db) is None
    _fk_and_integrity(h.db)


def test_a_crash_inside_the_transaction_keeps_the_run_linked_and_the_verdict(h):
    rows = _v5_rows(h)

    def boom(conn):
        # the unlink and every delete have run in this transaction by now
        assert conn.execute("SELECT sample_id FROM sequence_runs WHERE id=?",
                            (rows["final"]["run"],)).fetchone()[0] is None
        raise RuntimeError("power cut")

    with pytest.raises(RuntimeError, match="power cut"):
        h.run(_before_commit=boom)
    with store.connection(h.db) as conn:
        assert conn.execute("SELECT sample_id FROM sequence_runs WHERE id=?",
                            (rows["final"]["run"],)).fetchone()[0] == rows["final"]["sample"]
        assert conn.execute("SELECT COUNT(*) FROM qc_verdicts").fetchone()[0] == 2
    _fk_and_integrity(h.db)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/test_purge.py -q`
Expected: FAIL, 23 tests: `test_every_table_referencing_samples_is_handled` (`found ^ KNOWN_REFERENCES` is `qc_verdicts.sample_id`, `sequence_runs.sample_id`), and every test that previews or runs a purge (`purge.PurgeRefused: the database has tables referencing samples that the purge does not handle (update the hub first): qc_verdicts.sample_id -> samples, sequence_runs.sample_id -> samples`), the two new ones included.

- [ ] **Step 3: Write minimal implementation**

In `purge.py`, replace:

```python
        #  scope, confirm_text, samples, tables: {table: rows}, appended, appended_rows,
```

with:

```python
        #  scope, confirm_text, samples, tables: {table: rows deleted},
        #  unlinked: {table: rows unlinked}, appended, appended_rows,
```

In `purge.py`, replace:

```python
   listed in ``kept_samples``); every row owned by a purged sample is deleted
   (``OWNER_COLUMNS``, children first; conflicts only the instrument's own),
   then the samples; each delete must remove exactly what was counted, no row
```

with:

```python
   listed in ``kept_samples``); a row that only records a purged sample
   (``UNLINK_COLUMNS``: a sequence run, schema v5) keeps its place with that
   column set to NULL; every row owned by a purged sample is deleted
   (``OWNER_COLUMNS``, children first; conflicts only the instrument's own),
   then the samples; each unlink and delete must touch exactly what was counted, no row
```

In `purge.py`, replace:

```python
    "sample_comments": "sample_id",
    "report_log": "sample_id",
}
```

with:

```python
    "sample_comments": "sample_id",
    "report_log": "sample_id",
    "qc_verdicts": "sample_id",           # schema v5: a QC verdict goes with its sample
}

# table -> the column naming a sample that a row only records (schema v5). The
# purge sets it to NULL, before the samples are deleted (foreign_keys=ON
# refuses deleting a sample a row still names), and keeps the row: a sequence
# run stays on its sequence's record after its result is purged. Such a row
# never keeps a sample from being purged.
UNLINK_COLUMNS: dict = {
    "sequence_runs": "sample_id",
}
```

In `purge.py`, replace:

```python
    ("report_log", "sample_id", "samples"),
})
```

with:

```python
    ("report_log", "sample_id", "samples"),
    ("qc_verdicts", "sample_id", "samples"),        # schema v5: OWNER_COLUMNS
    ("sequence_runs", "sample_id", "samples"),      # schema v5: UNLINK_COLUMNS
})
```

In `purge.py`, replace:

```python
        for t, c, p in sorted(KNOWN_REFERENCES):
            if p != "samples":
                continue
            owner = OWNER_COLUMNS[t]
```

with:

```python
        for t, c, p in sorted(KNOWN_REFERENCES):
            if p != "samples" or t in UNLINK_COLUMNS:
                continue        # an unlinked row lets go of its sample; it never keeps one
            owner = OWNER_COLUMNS[t]
```

In `purge.py`, replace:

```python
    tables = {"samples": conn.execute("SELECT COUNT(*) FROM temp.purge_ids").fetchone()[0]}
```

with:

```python
    unlinked = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}" WHERE "{c}" IN {_P}').fetchone()[0]
                for t, c in UNLINK_COLUMNS.items()}
    tables = {"samples": conn.execute("SELECT COUNT(*) FROM temp.purge_ids").fetchone()[0]}
```

In `purge.py`, replace:

```python
    return {"samples": tables["samples"], "tables": tables, "appended": appended[0],
```

with:

```python
    return {"samples": tables["samples"], "tables": tables, "unlinked": unlinked,
            "appended": appended[0],
```

In `purge.py`, replace:

```python
                "samples": 0, "tables": {}, "appended": 0, "appended_rows": 0,
```

with:

```python
                "samples": 0, "tables": {}, "unlinked": {}, "appended": 0, "appended_rows": 0,
```

In `purge.py`, replace:

```python
            "samples": plan["samples"], "tables": plan["tables"],
```

with:

```python
            "samples": plan["samples"], "tables": plan["tables"], "unlinked": plan["unlinked"],
```

In `purge.py`, replace:

```python
                    "state": "done", "nothing_to_do": True, "samples": 0, "tables": {},
```

with:

```python
                    "state": "done", "nothing_to_do": True, "samples": 0, "tables": {},
                    "unlinked": {},
```

In `purge.py`, replace:

```python
                   "tables": pre["tables"], "appended": pre["appended"],
```

with:

```python
                   "tables": pre["tables"], "unlinked": pre["unlinked"],
                   "appended": pre["appended"],
```

In `purge.py`, replace:

```python
                                    tables=plan["tables"], appended=plan["appended"],
```

with:

```python
                                    tables=plan["tables"], unlinked=plan["unlinked"],
                                    appended=plan["appended"],
```

In `purge.py`, replace:

```python
def _delete(conn: sqlite3.Connection, plan: dict) -> None:
    for t in _delete_order():
```

with:

```python
def _delete(conn: sqlite3.Connection, plan: dict) -> None:
    # Unlink first: foreign_keys=ON refuses deleting a sample a kept row still names.
    for t, c in UNLINK_COLUMNS.items():
        n = conn.execute(f'UPDATE "{t}" SET "{c}" = NULL WHERE "{c}" IN {_P}').rowcount
        if n != plan["unlinked"][t]:
            raise PurgeError(f"{t}: {n} rows unlinked, {plan['unlinked'][t]} expected; rolled back")
    for t in _delete_order():
```

In `purge.py`, replace:

```python
                    log.warning("purge: %s (%s) deleted %s", inst_id, scope, plan["tables"])
```

with:

```python
                    log.warning("purge: %s (%s) deleted %s, unlinked %s", inst_id, scope,
                                plan["tables"], plan["unlinked"])
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/test_purge.py tests/test_purge_recovery.py tests/test_purge_boot.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add purge.py tests/test_purge.py tests/purge_helpers.py
git commit -m "v9 S: purge removes a sample's QC verdicts and unlinks its sequence runs" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S3: The v5 event kinds

**Files:**
- Modify: `store.py` (`EVENT_KINDS`)
- Modify: `tests/store/test_store_v5.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/store/test_store_v5.py`, two blank lines after what is there (its `db` fixture is at the top of the file, from Task S1):

```python
# ── event kinds (instrument_events.kind) ────────────────────────────────────

V4_EVENT_KINDS = ("created", "installer", "token_revoked", "calibration_cdf", "calibration_saved",
                  "corrections_saved", "method_mapped", "export_path", "export_adopted",
                  "live_since", "export_hub_only", "purge")
V5_EVENT_KINDS = ("cs_settings_saved", "cs_control_changed", "cs_request", "cs_setup_ticked",
                  "cs_trial", "sequence_started", "sequence_paused", "sequence_resumed",
                  "sequence_cancelled", "sequence_finished", "sequence_edited", "run_resolved",
                  "qc_verdict", "qc_failed", "qc_only_started", "qc_only_ended")


def test_the_v5_event_kinds_follow_the_v4_ones_in_order():
    assert store.EVENT_KINDS == V4_EVENT_KINDS + V5_EVENT_KINDS


@pytest.mark.parametrize("kind", V5_EVENT_KINDS)
def test_each_v5_event_kind_is_recorded(db, kind):
    store.instrument_events.add(db, "gc2", kind, by="Ryan C (10.0.0.5)", detail={"sequence_id": 1})
    got = store.instrument_events.list(instrument_id="gc2", db=db)
    assert [(e["kind"], e["detail"]) for e in got] == [(kind, {"sequence_id": 1})]
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/store/test_store_v5.py -q`
Expected: FAIL, 17 tests: the order test (the tuple ends at `"purge"`) and `test_each_v5_event_kind_is_recorded[...]` for every kind (`ValueError: unknown instrument event kind 'cs_settings_saved'`).

- [ ] **Step 3: Write minimal implementation**

In `store.py`, replace:

```python
    "export_hub_only", "purge",
)
```

with:

```python
    "export_hub_only", "purge",
    # schema v5 (v9.0): the ChemStation bridge, sequences and QC (lane H writes them)
    "cs_settings_saved", "cs_control_changed", "cs_request", "cs_setup_ticked", "cs_trial",
    "sequence_started", "sequence_paused", "sequence_resumed", "sequence_cancelled",
    "sequence_finished", "sequence_edited", "run_resolved", "qc_verdict", "qc_failed",
    "qc_only_started", "qc_only_ended",
)
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/store -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add store.py tests/store/test_store_v5.py
git commit -m "v9 S: instrument event kinds for the bridge, sequences and QC" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S4: v8.3.0's store, frozen, on a v5 database

**Files:**
- Create: `tests/store/v8_3_0/store.py`, `tests/store/v8_3_0/paths.py`
- Modify: `tests/store/test_store_v5.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/store/test_store_v5.py`, two blank lines after what is there (it uses `HERE`, `NOW`, `_sequence`, `_run`, `_schema` and `_table_info` from the top of the file, Task S1). The pattern is `test_store_v4.py`'s `test_v3_0_0_store_starts_on_a_v4_database` (the old store copied to `tmp_path` and imported first on `sys.path` in a subprocess) and `test_store_v2.py`'s tag check:

```python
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
    assert got["schema"] == 4 and got["version"] == 5
    assert got["found"] == [got["sample"]] and got["name"] == "GC-1"
    assert got["kinds"] == ["created", "sequence_started"]     # v9's kind is read back
    with store.connection(db) as conn:                           # and v8.3.0 left v5 alone
        row = conn.execute("SELECT cs_control_enabled, cs_settings, live_since FROM instruments "
                           "WHERE id='gc1'").fetchone()
        assert tuple(row) == (1, '{"tray_size": 100}', "2026-12-01 08:00:00")
        assert conn.execute("SELECT chemstation FROM agents").fetchone()[0] == '{"bridge": "ok"}'
        assert conn.execute("SELECT data_file FROM sequence_runs").fetchone()[0] == "GC1_R000001"
    assert store.migrate(db) == 5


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
    assert store.migrate(db) == 5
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
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/store/test_store_v5.py -q`
Expected: FAIL, 3 tests: `test_frozen_v8_3_0_copy_matches_the_tag` (`FileNotFoundError: .../tests/store/v8_3_0/store.py`) and the two subprocess tests (`FileNotFoundError` from `shutil.copytree`: `tests/store/v8_3_0` does not exist).

- [ ] **Step 3: Write minimal implementation**

Copy v8.3.0's files verbatim (read-only git; nothing else changes):

```bash
mkdir -p tests/store/v8_3_0
git show v8.3.0:store.py > tests/store/v8_3_0/store.py
git show v8.3.0:paths.py > tests/store/v8_3_0/paths.py
```

Do not add an `__init__.py` there (a `tests/store/v8_3_0` package is never wanted; the tests import it from a copy).

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/store -q`
Expected: PASS (the tag test skips only in a checkout without the `v8.3.0` tag).

- [ ] **Step 5: Commit**

```bash
git add tests/store/v8_3_0/store.py tests/store/v8_3_0/paths.py tests/store/test_store_v5.py
git commit -m "v9 S: v8.3.0's store, frozen, starts and works on a v5 database" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S5: `cs_store` skeleton and `agent_cs`

**Files:**
- Create: `cs_store.py`
- Create: `tests/chemstation/test_cs_store.py`

`store` facts used: `store._writing(db)` (store.py: a connection inside a write transaction, joining the caller's), `store.connection(db)`, `store._row`/`store._rows`, `store._in`, `store._ts` (UTC canonical; refuses naive), `store.local_dt` (naive local, space form), `store.now_iso()`, `store.Db`.

- [ ] **Step 1: Write the failing test**

Create `tests/chemstation/test_cs_store.py` (the folder too; no `__init__.py`). The header holds what every later task uses: the fixtures, `_snapshot`, the `JOIN_CASES` registry with its two tests, and `pytest_generate_tests` (it runs after the whole module is imported, so the cases later tasks append are all parametrized):

```python
"""cs_store (v9.0 lane S): the data access for the schema-v5 tables, on a real
migrated database per test (no Flask, no app import).

``cs_settings`` (lane P) is replaced by a stand-in for the two calls that use
it (``fake_cs_settings``): cs_store imports it on use, and its rules are tested
in lane P. Every write is also run inside a caller's ``store.write_txn(conn)``
(``JOIN_CASES``, one per write; ``test_every_write_has_a_join_case`` finds the
writes in cs_store's source): it must change rows on that connection, roll
back with the caller, and commit with it.

No ``__init__.py`` in this folder (like tests/instruments_admin): pytest puts
the folder on ``sys.path``, so module names here must be unique under tests/
and must not shadow a hub module.
"""
from __future__ import annotations

import ast
import json
import sqlite3
import subprocess
import sys
import types
from pathlib import Path

import pytest

import cs_store
import store

ROOT = Path(__file__).resolve().parents[2]
T0 = "2026-11-01T10:00:00.000000+00:00"
T1 = "2026-11-01T10:01:00.000000+00:00"
T2 = "2026-11-01T10:02:00.000000+00:00"
T3 = "2026-11-01T10:03:00.000000+00:00"
T5 = "2026-11-01T10:05:00.000000+00:00"
SNAPSHOT_TABLES = ("instruments", "agents", "cs_checklist", "cs_timeline", "cs_inventory",
                   "cs_requests", "sequences", "sequence_runs", "qc_verdicts", "alert_outbox")
# "namespace.function" -> case(db) that sets up and returns write(conn). Each task adds its own.
JOIN_CASES: dict = {}


@pytest.fixture()
def db(tmp_path) -> Path:
    path = tmp_path / "gc.db"
    store.migrate(path)
    store.instruments.upsert({"id": "gc1", "name": "GC-1"}, db=path)
    store.instruments.upsert({"id": "gc2", "name": "GC-2", "lem_machine_uid": "lem-gc2"}, db=path)
    return path


@pytest.fixture()
def fake_cs_settings(monkeypatch):
    """A stand-in for lane P's ``cs_settings``: ``clean`` lays known keys over
    DEFAULTS and refuses others; ``from_row`` decodes, else DEFAULTS."""
    mod = types.ModuleType("cs_settings")
    mod.DEFAULTS = {"bridge_enabled": False, "tray_size": 100, "blank_vial": 1}

    class CsSettingsError(ValueError):
        def __init__(self, field, message):
            super().__init__(message)
            self.field = field

    def clean(raw, *, base=None):
        out = dict(mod.DEFAULTS if base is None else base)
        for key, value in dict(raw or {}).items():
            if key not in mod.DEFAULTS:
                raise CsSettingsError("_", f"unknown setting {key!r}")
            out[key] = value
        return out

    def from_row(text):
        try:
            return clean(json.loads(text)) if text else dict(mod.DEFAULTS)
        except (TypeError, ValueError):
            return dict(mod.DEFAULTS)

    mod.CsSettingsError, mod.clean, mod.from_row = CsSettingsError, clean, from_row
    monkeypatch.setitem(sys.modules, "cs_settings", mod)
    return mod


def _sample(db, lab_id="AF26", dt="2026-12-01 09:00:00", instrument="gc2") -> int:
    return store.samples.insert_received(instrument, lab_id, dt, "cdf",
                                         cdf_sha256=f"sha-{instrument}-{lab_id}-{dt}",
                                         cdf_path=f"cdf/{instrument}/{lab_id}.CDF",
                                         method_name="SIMDISB.M", db=db)


def _snapshot(src) -> dict:
    """Every row of the tables cs_store writes, read on ``src`` (a path, or the
    caller's connection to see its uncommitted change)."""
    conn = src if isinstance(src, sqlite3.Connection) else sqlite3.connect(str(src))
    try:
        return {t: sorted((tuple(r) for r in conn.execute(f'SELECT * FROM "{t}"')), key=repr)
                for t in SNAPSHOT_TABLES}
    finally:
        if conn is not src:
            conn.close()


def _writers() -> set:
    """``{"namespace.function"}`` for every function in cs_store.py that calls
    ``store._writing``."""
    tree = ast.parse(Path(cs_store.__file__).read_text(encoding="utf-8"))
    out = set()
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef):
            for fn in cls.body:
                if isinstance(fn, ast.FunctionDef) and any(
                        isinstance(n, ast.Attribute) and n.attr == "_writing"
                        for n in ast.walk(fn)):
                    out.add(f"{cls.name}.{fn.name}")
    return out


def pytest_generate_tests(metafunc):
    # runs after the whole module is imported, so every task's JOIN_CASES are in
    if "join_case" in metafunc.fixturenames:
        metafunc.parametrize("join_case", sorted(JOIN_CASES))


def test_every_write_has_a_join_case():
    assert _writers() == set(JOIN_CASES)


def test_every_write_joins_the_callers_transaction(db, fake_cs_settings, join_case):
    write = JOIN_CASES[join_case](db)
    before = _snapshot(db)
    with store.connection(db) as conn:
        with pytest.raises(RuntimeError, match="the caller's change failed"):
            with store.write_txn(conn):
                write(conn)
                assert _snapshot(conn) != before, "the write changed nothing"
                raise RuntimeError("the caller's change failed")
    assert _snapshot(db) == before, "the write outlived the caller's rollback"
    with store.connection(db) as conn:
        with store.write_txn(conn):
            write(conn)
            inside = _snapshot(conn)
    assert inside != before and _snapshot(db) == inside, "the write did not commit with the caller"


def test_cs_store_imports_without_numpy_or_netcdf():
    """cs_store stays stdlib + store: cs_settings (which imports distill) is imported on use."""
    code = ("import sys\n"
            "for m in ('numpy', 'netCDF4', 'scipy', 'plotly', 'distill', 'cs_settings'):\n"
            "    sys.modules[m] = None\n"
            "import cs_store\n"
            "print('ok')\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr


def test_the_contract_constants():
    assert cs_store.SEQ_STATES == ("draft", "starting", "running", "paused", "finished",
                                   "cancelled")
    assert cs_store.ACTIVE == ("starting", "running", "paused")
    assert cs_store.RUN_STATES == ("waiting", "starting", "running", "ended", "failed",
                                   "refused", "unknown", "removed", "skipped")
    assert cs_store.REQUEST_OPS == ("wake", "load-method", "abort")
    assert cs_store.REQUEST_STATES == ("pending", "delivered", "accepted", "done", "refused",
                                       "failed", "expired", "cancelled")
    assert cs_store.OUTBOX_STATES == ("pending", "sent", "failed")
    assert cs_store.VERDICT_OUTCOMES == ("pass", "fail", "no-verdict")
    assert cs_store.RUN_ROW_KEYS == {"name", "kind", "vial", "vial_pinned", "method",
                                     "batch_id", "added_in_qc_only", "note"}


# ── agent_cs ────────────────────────────────────────────────────────────────

def test_agent_cs_record_and_get(db):
    assert cs_store.agent_cs.get("gc2", db=db) == (None, None)
    block = {"bridge": "ok", "cp_status": "READY", "run": {"id": 4, "state": "running"}}
    cs_store.agent_cs.record("gc2", block, T0, db=db)
    assert cs_store.agent_cs.get("gc2", db=db) == (block, T0)
    cs_store.agent_cs.record("gc2", None, "2026-11-01T10:01:00Z", db=db)
    assert cs_store.agent_cs.get("gc2", db=db) == (None, T1)


def test_agent_cs_keeps_the_heartbeat_columns(db):
    with store.connection(db) as conn:
        conn.execute("INSERT INTO agents(instrument_id, version, last_seen) VALUES ('gc2', '9.0.0', ?)",
                     (T0,))
    cs_store.agent_cs.record("gc2", {"bridge": "ok"}, T1, db=db)
    with store.connection(db) as conn:
        row = conn.execute("SELECT version, last_seen, cs_seen FROM agents WHERE instrument_id='gc2'"
                           ).fetchone()
    assert tuple(row) == ("9.0.0", T0, T1)


def test_agent_cs_refusals(db):
    with pytest.raises(sqlite3.IntegrityError):                 # agents -> instruments
        cs_store.agent_cs.record("gc9", {"bridge": "ok"}, T0, db=db)
    with pytest.raises(ValueError):
        cs_store.agent_cs.record("gc2", {"bridge": "ok"}, "2026-11-01T10:00:00", db=db)   # naive
    assert cs_store.agent_cs.get("gc2", db=db) == (None, None)


def _case_agent_cs_record(db):
    return lambda conn: cs_store.agent_cs.record("gc2", {"bridge": "ok"}, T1, db=conn)


JOIN_CASES["agent_cs.record"] = _case_agent_cs_record
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL: 1 error during collection, `ModuleNotFoundError: No module named 'cs_store'`.

- [ ] **Step 3: Write minimal implementation**

Create `cs_store.py`:

```python
"""cs_store.py: every read and write of the schema-v5 tables and columns (v9.0,
the ChemStation bridge; spec ``docs/superpowers/specs/2026-12-01-chemstation-
bridge-sequences-qc-design.md`` §6, contracts in the v9 master plan §4).

``store.py`` owns the schema (its ``MIGRATIONS`` step v5); this module is the
data access for what that step added, in ``store``'s style: namespaces of
static methods and a keyword-only ``db`` (``store.Db``: None for the hub's
database, a path for a short-lived connection, or an open connection). Every
write goes through ``store._writing(db)``: inside ``store.write_txn(conn)``
pass ``db=conn`` and the write commits or rolls back with the caller's change.
Stdlib and ``store`` only. ``cs_settings`` is imported on use (in
``cs_instrument.get``/``set_settings``) because it imports ``distill``, and with
it numpy and netCDF4.

Conventions
===========

* **Rows are plain dicts.** JSON columns are decoded: ``agents.chemstation``,
  ``cs_requests.args``/``detail``/``status_after`` and
  ``qc_verdicts.cuts``/``limits`` are stored as ``json.dumps(value,
  sort_keys=True)`` (``None`` as NULL) and read back as the value given (an
  undecodable cell reads as ``None``). ``cs_timeline.detail`` is the agent's
  text, stored as given. ``instruments.cs_settings`` goes in through
  ``cs_settings.clean`` and comes out through ``cs_settings.from_row``. 0/1
  columns read back as stored (ints), except in ``cs_instrument.get``.
* **Two time domains, normalised on the way in**, so the SQL's string
  comparisons hold whatever form a caller uses:
  - *hub stamps* (UTC, ``store._ts``: ``YYYY-MM-DDTHH:MM:SS.ffffff+00:00``):
    the ``at``, ``now``, ``seen``, ``seen_at``, ``received_at``, ``until``,
    ``expires_at``, ``next_try_at`` and ``older_than`` arguments,
    ``requests.last_by_op``'s ``since``, and the request and verdict stamps
    given to ``update``. A naive time raises ``ValueError``.
  - *instrument-clock times* (naive local, ``store.local_dt``:
    ``YYYY-MM-DD HH:MM:SS``, the form of ``samples.injection_dt``):
    ``cs_timeline.at``, ``qc_verdicts.injection_dt``, ``timeline.list_for``'s
    ``since`` and ``verdicts``' ``since_local``/``before_local``. ``T`` or a
    space may be passed; an aware time raises ``ValueError``.
  Other ``**fields`` values (``sequences``, ``sequence_runs``) are stored as
  given: the caller owns their domain.
* **Refusals.** A state, op or outcome outside the tuples below, an unknown
  column in ``**fields`` or a run row, or a malformed timeline event:
  ``ValueError``. A write naming a row or an instrument that does not exist:
  ``KeyError``. The schema's unique indexes (one draft and one
  starting/running/paused sequence per instrument, one run per data file, one
  verdict per sample revision) raise ``sqlite3.IntegrityError``; a timeline
  seq already stored is ignored and a dedupe key already used answers None.

API (master plan §4)::

    cs_instrument.get(iid) -> dict | None
        # {id, name, enabled, lem_machine_uid, settings (cs_settings.from_row),
        #  settings_saved, control_enabled, trial_until, trial_by,
        #  qc_only: {since, by, reason} | None, qc_only_ended_at}
    cs_instrument.set_settings(iid, settings) / set_control(iid, on) / set_trial(iid, until, by)
    cs_instrument.start_qc_only(iid, *, by, reason, at) -> bool     # False if already on
    cs_instrument.end_qc_only(iid, *, at) -> bool                    # False if not on
    agent_cs.record(iid, block, seen) / agent_cs.get(iid) -> (block, cs_seen)
    sequences.create(iid, *, state, by, method, carrier=False, at) -> int
    sequences.get(seq_id) / draft_for(iid) / active_for(iid) / list_for(iid, *, states, limit)
    sequences.update(seq_id, **fields) / delete_draft(seq_id) -> bool
    runs.list_for(seq_id) / get(run_id) / by_data_file(name) / used_vials(seq_id) -> set
    runs.replace_all(seq_id, rows) -> [ids]                # drafts only
    runs.insert(seq_id, rows, *, at_position) -> [ids] / move(seq_id, order) / update(run_id, **fields)
    runs.link_candidates(iid, lab_id) -> [runs]
    verdicts.add(*, sample_id, revision, ...) -> int / update(verdict_id, **fields)
    verdicts.first_for_sample / first_for_run / for_sample
    verdicts.latest_first(iid, *, since_local=None) / last_pass(iid, *, before_local)
    verdicts.no_verdict_in_active() -> [verdicts]
    requests.add(*, iid, op, args, by, at, expires_at) -> dict / get(rid)
    requests.take_next(iid, *, now) / update(rid, **fields) / expire(*, now) -> [requests]
    requests.cancel_undelivered(iid, *, except_id) -> int / list_for(iid) / last_by_op(iid)
    timeline.add_many(iid, events, *, received_at) -> int / list_for / stats / prune
    inventory.replace(iid, names, *, seen_at) / names(iid) -> set
    checklist.set(iid, item, *, done, by, at, note=None) / get(iid) -> {item: tick}
    outbox.add(...) -> int | None / due(*, now, limit=20) / sent / retry / failed
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any, Iterable, Optional, Sequence

import store

SEQ_STATES: tuple[str, ...] = ("draft", "starting", "running", "paused", "finished", "cancelled")
ACTIVE: tuple[str, ...] = ("starting", "running", "paused")
RUN_STATES: tuple[str, ...] = ("waiting", "starting", "running", "ended", "failed", "refused",
                               "unknown", "removed", "skipped")
REQUEST_OPS: tuple[str, ...] = ("wake", "load-method", "abort")
REQUEST_STATES: tuple[str, ...] = ("pending", "delivered", "accepted", "done", "refused",
                                   "failed", "expired", "cancelled")
OUTBOX_STATES: tuple[str, ...] = ("pending", "sent", "failed")
VERDICT_OUTCOMES: tuple[str, ...] = ("pass", "fail", "no-verdict")
# What a run row given to runs.replace_all / runs.insert may carry (name and kind required).
RUN_ROW_KEYS = frozenset({"name", "kind", "vial", "vial_pinned", "method", "batch_id",
                          "added_in_qc_only", "note"})

_ACTIVE_SQL = "(" + ", ".join(f"'{s}'" for s in ACTIVE) + ")"


# ── helpers ─────────────────────────────────────────────────────────────────

def _utc(value: Any) -> Optional[str]:
    """A hub stamp in the store's canonical UTC form; None stays None."""
    return store._ts(value)


def _local(value: Any) -> Optional[str]:
    """An instrument-clock time in ``samples.injection_dt``'s form; None stays None."""
    return None if value is None else store.local_dt(value)


def _dump(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, sort_keys=True)


def _load(text: Any) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _decoded(row: Optional[dict], cols: Sequence[str]) -> Optional[dict]:
    if row is not None:
        for c in cols:
            row[c] = _load(row.get(c))
    return row


def _check(value: Any, allowed: Sequence[str], what: str) -> None:
    if value not in allowed:
        raise ValueError(f"unknown {what} {value!r}")


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _limit(limit: Any, most: int) -> int:
    return max(1, min(int(limit), most))


def _require_instrument(conn: sqlite3.Connection, iid: str) -> None:
    if conn.execute("SELECT 1 FROM instruments WHERE id=?", (iid,)).fetchone() is None:
        raise KeyError(f"instrument {iid!r} is missing")


def _assignments(fields: dict, allowed: frozenset, json_cols: Sequence[str],
                 what: str) -> tuple[str, list]:
    """``("a"=?, "b"=?, [values])`` for an UPDATE; ``ValueError`` on another column."""
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"cannot update {what} columns: {sorted(bad)}")
    cols = sorted(fields)
    return (", ".join(f'"{c}"=?' for c in cols),
            [_dump(fields[c]) if c in json_cols else fields[c] for c in cols])


def _update_one(conn: sqlite3.Connection, table: str, key: Any, assignments: str, args: list,
                what: str) -> None:
    """UPDATE one row by ``id``; ``KeyError`` when there is no such row."""
    n = conn.execute(f'UPDATE "{table}" SET {assignments} WHERE id=?', [*args, key]).rowcount
    if n != 1:
        raise KeyError(f"{what} {key!r} is missing")


# ── agents (the v5 columns) ─────────────────────────────────────────────────

class agent_cs:  # noqa: N801  (a namespace, as in store.py)
    """The ChemStation status block each agent's heartbeat carries
    (``agents.chemstation``) and when it came (``cs_seen``). The heartbeat's
    own columns are ``ingest_api``'s and are never touched here."""

    @staticmethod
    def record(iid: str, block: Optional[dict], seen: Any, *, db: store.Db = None) -> None:
        seen = _utc(seen)
        with store._writing(db) as conn:
            conn.execute("INSERT INTO agents(instrument_id, chemstation, cs_seen) VALUES (?, ?, ?) "
                         "ON CONFLICT(instrument_id) DO UPDATE SET "
                         "chemstation=excluded.chemstation, cs_seen=excluded.cs_seen",
                         (iid, _dump(block), seen))

    @staticmethod
    def get(iid: str, *, db: store.Db = None) -> tuple[Optional[dict], Optional[str]]:
        """``(block, cs_seen)``; ``(None, None)`` when the agent never sent one."""
        with store.connection(db) as conn:
            r = conn.execute("SELECT chemstation, cs_seen FROM agents WHERE instrument_id=?",
                             (iid,)).fetchone()
        return (None, None) if r is None else (_load(r[0]), r[1])
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store skeleton and the agents' ChemStation block" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task S6: `cs_instrument`: settings, control switch, trial window, QC only

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write). It uses the `fake_cs_settings` fixture from the file's header (Task S5).

```python
# ── cs_instrument ───────────────────────────────────────────────────────────

def test_cs_instrument_get_after_migration(db, fake_cs_settings):
    assert cs_store.cs_instrument.get("gc2", db=db) == {
        "id": "gc2", "name": "GC-2", "enabled": True, "lem_machine_uid": "lem-gc2",
        "settings": fake_cs_settings.DEFAULTS, "settings_saved": False,
        "control_enabled": False, "trial_until": None, "trial_by": None,
        "qc_only": None, "qc_only_ended_at": None}
    assert cs_store.cs_instrument.get("gc9", db=db) is None


def test_set_settings_stores_the_cleaned_settings(db, fake_cs_settings):
    cs_store.cs_instrument.set_settings("gc2", {"tray_size": 54}, db=db)
    got = cs_store.cs_instrument.get("gc2", db=db)
    assert got["settings"] == {"bridge_enabled": False, "tray_size": 54, "blank_vial": 1}
    assert got["settings_saved"] is True
    with store.connection(db) as conn:
        raw = conn.execute("SELECT cs_settings FROM instruments WHERE id='gc2'").fetchone()[0]
    assert raw == '{"blank_vial": 1, "bridge_enabled": false, "tray_size": 54}'


def test_set_settings_refusals_write_nothing(db, fake_cs_settings):
    with pytest.raises(fake_cs_settings.CsSettingsError):
        cs_store.cs_instrument.set_settings("gc2", {"tray": 54}, db=db)
    assert cs_store.cs_instrument.get("gc2", db=db)["settings_saved"] is False
    with pytest.raises(KeyError):
        cs_store.cs_instrument.set_settings("gc9", {}, db=db)


def test_control_switch_and_trial_window(db, fake_cs_settings):
    stamp = store.instruments.get("gc2", db=db)["updated_at"]
    cs_store.cs_instrument.set_control("gc2", True, db=db)
    assert store.instruments.get("gc2", db=db)["updated_at"] != stamp
    cs_store.cs_instrument.set_trial("gc2", "2026-11-01T11:00:00Z", "Ryan C (10.0.0.5)", db=db)
    got = cs_store.cs_instrument.get("gc2", db=db)
    assert got["control_enabled"] is True
    assert (got["trial_until"], got["trial_by"]) == ("2026-11-01T11:00:00.000000+00:00",
                                                     "Ryan C (10.0.0.5)")
    cs_store.cs_instrument.set_control("gc2", False, db=db)
    cs_store.cs_instrument.set_trial("gc2", None, "Ryan C (10.0.0.5)", db=db)
    got = cs_store.cs_instrument.get("gc2", db=db)
    assert (got["control_enabled"], got["trial_until"], got["trial_by"]) == (False, None, None)
    with pytest.raises(ValueError):
        cs_store.cs_instrument.set_trial("gc2", "2026-11-01T11:00:00", "x", db=db)    # naive
    with pytest.raises(KeyError):
        cs_store.cs_instrument.set_control("gc9", True, db=db)
    with pytest.raises(KeyError):
        cs_store.cs_instrument.set_trial("gc9", None, None, db=db)


def test_qc_only_starts_once_and_ends_once(db, fake_cs_settings):
    qc = cs_store.cs_instrument
    assert qc.start_qc_only("gc2", by="QC check", reason="AF26 failed", at=T0, db=db) is True
    assert qc.start_qc_only("gc2", by="Ryan C", reason="again", at=T1, db=db) is False
    assert qc.get("gc2", db=db)["qc_only"] == {"since": T0, "by": "QC check",
                                               "reason": "AF26 failed"}
    assert qc.end_qc_only("gc2", at=T2, db=db) is True
    assert qc.end_qc_only("gc2", at=T5, db=db) is False
    got = qc.get("gc2", db=db)
    assert got["qc_only"] is None and got["qc_only_ended_at"] == T2
    assert qc.start_qc_only("gc2", by="Ryan C", reason="by hand", at=T3, db=db) is True
    assert qc.get("gc2", db=db)["qc_only"] == {"since": T3, "by": "Ryan C", "reason": "by hand"}
    with pytest.raises(KeyError):
        qc.start_qc_only("gc9", by="x", reason="y", at=T0, db=db)
    with pytest.raises(KeyError):
        qc.end_qc_only("gc9", at=T0, db=db)


def _case_set_settings(db):
    return lambda conn: cs_store.cs_instrument.set_settings("gc2", {"tray_size": 54}, db=conn)


def _case_set_control(db):
    return lambda conn: cs_store.cs_instrument.set_control("gc2", True, db=conn)


def _case_set_trial(db):
    return lambda conn: cs_store.cs_instrument.set_trial("gc2", T5, "Ryan C", db=conn)


def _case_start_qc_only(db):
    return lambda conn: cs_store.cs_instrument.start_qc_only("gc2", by="QC check",
                                                             reason="AF26 failed", at=T1, db=conn)


def _case_end_qc_only(db):
    cs_store.cs_instrument.start_qc_only("gc2", by="QC check", reason="AF26 failed", at=T0, db=db)
    return lambda conn: cs_store.cs_instrument.end_qc_only("gc2", at=T1, db=conn)


JOIN_CASES.update({
    "cs_instrument.set_settings": _case_set_settings,
    "cs_instrument.set_control": _case_set_control,
    "cs_instrument.set_trial": _case_set_trial,
    "cs_instrument.start_qc_only": _case_start_qc_only,
    "cs_instrument.end_qc_only": _case_end_qc_only,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 11 tests: `AttributeError: module 'cs_store' has no attribute 'cs_instrument'` in each new test, and `test_every_write_has_a_join_case` (the five new cases name writes `cs_store` lacks).

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, two blank lines after what is there:

```python
# ── instruments (the v5 columns) ────────────────────────────────────────────

class cs_instrument:  # noqa: N801
    """The v5 columns of ``instruments``: the bridge settings, the control
    switch, the supervised trial window and QC only. Every write also sets
    ``updated_at`` (as ``store.instruments.upsert`` does)."""

    @staticmethod
    def get(iid: str, *, db: store.Db = None) -> Optional[dict]:
        """The instrument's bridge view; ``settings_saved`` is False while
        ``cs_settings`` was never saved (``settings`` is then the defaults)."""
        import cs_settings  # on use: it imports distill (numpy, netCDF4)
        with store.connection(db) as conn:
            r = store._row(conn.execute("SELECT * FROM instruments WHERE id=?", (iid,)).fetchone())
        if r is None:
            return None
        since = r["qc_only_since"]
        return {
            "id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]),
            "lem_machine_uid": r["lem_machine_uid"],
            "settings": cs_settings.from_row(r["cs_settings"]),
            "settings_saved": r["cs_settings"] is not None,
            "control_enabled": bool(r["cs_control_enabled"]),
            "trial_until": r["cs_trial_until"], "trial_by": r["cs_trial_by"],
            "qc_only": None if since is None else {
                "since": since, "by": r["qc_only_by"], "reason": r["qc_only_reason"]},
            "qc_only_ended_at": r["qc_only_ended_at"],
        }

    @staticmethod
    def set_settings(iid: str, settings: dict, *, db: store.Db = None) -> None:
        """Store ``cs_settings.clean(settings)`` as JSON (sorted keys).
        ``settings`` is the whole settings dict: merge a partial change into
        ``get(...)["settings"]`` first. ``clean``'s ``CsSettingsError`` is
        raised before anything is written."""
        import cs_settings  # on use: it imports distill (numpy, netCDF4)
        text = json.dumps(cs_settings.clean(settings), sort_keys=True)
        with store._writing(db) as conn:
            _update_one(conn, "instruments", iid, "cs_settings=?, updated_at=?",
                        [text, store.now_iso()], "instrument")

    @staticmethod
    def set_control(iid: str, on: bool, *, db: store.Db = None) -> None:
        """The hub-side control switch (``cs_control_enabled`` 1/0)."""
        with store._writing(db) as conn:
            _update_one(conn, "instruments", iid, "cs_control_enabled=?, updated_at=?",
                        [1 if on else 0, store.now_iso()], "instrument")

    @staticmethod
    def set_trial(iid: str, until: Any, by: Optional[str], *, db: store.Db = None) -> None:
        """Open the supervised trial window until ``until`` (UTC) by ``by``;
        ``until=None`` closes it (both columns NULL: "NULL when none")."""
        until = _utc(until)
        with store._writing(db) as conn:
            _update_one(conn, "instruments", iid,
                        "cs_trial_until=?, cs_trial_by=?, updated_at=?",
                        [until, by if until is not None else None, store.now_iso()], "instrument")

    @staticmethod
    def start_qc_only(iid: str, *, by: str, reason: str, at: Any, db: store.Db = None) -> bool:
        """Turn QC only on; ``False`` (nothing written) when it is already on."""
        at = _utc(at)
        with store._writing(db) as conn:
            n = conn.execute("UPDATE instruments SET qc_only_since=?, qc_only_by=?, "
                             "qc_only_reason=?, updated_at=? WHERE id=? AND qc_only_since IS NULL",
                             (at, by, reason, store.now_iso(), iid)).rowcount
            if n:
                return True
            _require_instrument(conn, iid)
            return False

    @staticmethod
    def end_qc_only(iid: str, *, at: Any, db: store.Db = None) -> bool:
        """Turn QC only off (``qc_only_since``/``_by``/``_reason`` NULL,
        ``qc_only_ended_at`` = ``at``); ``False`` (nothing written) when it is off."""
        at = _utc(at)
        with store._writing(db) as conn:
            n = conn.execute("UPDATE instruments SET qc_only_since=NULL, qc_only_by=NULL, "
                             "qc_only_reason=NULL, qc_only_ended_at=?, updated_at=? "
                             "WHERE id=? AND qc_only_since IS NOT NULL",
                             (at, store.now_iso(), iid)).rowcount
            if n:
                return True
            _require_instrument(conn, iid)
            return False
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (17 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.cs_instrument (settings, control, trial, QC only)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S7: `sequences`

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write).

```python
# ── sequences ───────────────────────────────────────────────────────────────

def _create(db, iid="gc2", state="draft", at=T0, **kw) -> int:
    return cs_store.sequences.create(iid, state=state, by="Ryan C (10.0.0.5)", method="SIMDISB.M",
                                     at=at, db=db, **kw)


def test_sequence_create_get_draft_and_active(db):
    d = _create(db)
    a = _create(db, state="starting", at=T1, carrier=True)
    got = cs_store.sequences.get(d, db=db)
    assert (got["instrument_id"], got["state"], got["created_by"], got["method"]) == (
        "gc2", "draft", "Ryan C (10.0.0.5)", "SIMDISB.M")
    assert got["created_at"] == got["updated_at"] == T0 and got["qc_only_carrier"] == 0
    assert got["lease_expires_at"] is None
    assert cs_store.sequences.get(a, db=db)["qc_only_carrier"] == 1
    assert cs_store.sequences.draft_for("gc2", db=db)["id"] == d
    assert cs_store.sequences.active_for("gc2", db=db)["id"] == a
    assert cs_store.sequences.draft_for("gc1", db=db) is None
    assert cs_store.sequences.active_for("gc1", db=db) is None
    assert cs_store.sequences.get(999, db=db) is None


def test_sequence_create_refusals(db):
    with pytest.raises(ValueError):
        _create(db, state="queued")
    with pytest.raises(KeyError):
        _create(db, iid="gc9")
    with pytest.raises(ValueError):
        _create(db, at="2026-11-01T10:00:00")                  # naive
    _create(db, state="running")
    with pytest.raises(sqlite3.IntegrityError):
        _create(db, state="paused")                             # one active sequence per GC
    _create(db)
    with pytest.raises(sqlite3.IntegrityError):
        _create(db)                                             # one draft per GC


def test_sequence_list_for_newest_first_and_by_state(db):
    ids = [_create(db, state=s) for s in ("finished", "cancelled", "finished", "draft")]
    lst = cs_store.sequences.list_for
    assert [s["id"] for s in lst("gc2", db=db)] == ids[::-1]
    assert [s["id"] for s in lst("gc2", states=("finished",), db=db)] == [ids[2], ids[0]]
    assert len(lst("gc2", limit=2, db=db)) == 2
    assert lst("gc2", states=(), db=db) == []
    assert lst("gc1", db=db) == []
    with pytest.raises(ValueError):
        lst("gc2", states=("nope",), db=db)


def test_sequence_update(db):
    s = _create(db, state="starting")
    cs_store.sequences.update(s, state="running", first_ask_at=T1, started_at=T1,
                              lease_expires_at=T5, db=db)
    got = cs_store.sequences.get(s, db=db)
    assert (got["state"], got["first_ask_at"], got["started_at"], got["lease_expires_at"]) == (
        "running", T1, T1, T5)
    assert got["updated_at"] not in (None, T0)
    cs_store.sequences.update(s, state="paused", paused_by="QC check", pause_reason="qc-failed",
                              updated_at=T2, db=db)
    got = cs_store.sequences.get(s, db=db)
    assert (got["state"], got["paused_by"], got["pause_reason"], got["updated_at"]) == (
        "paused", "QC check", "qc-failed", T2)
    cs_store.sequences.update(s, db=db)                         # nothing to set: nothing written
    assert cs_store.sequences.get(s, db=db) == got
    with pytest.raises(ValueError):
        cs_store.sequences.update(s, state="nope", db=db)
    with pytest.raises(ValueError):
        cs_store.sequences.update(s, instrument_id="gc1", db=db)
    with pytest.raises(KeyError):
        cs_store.sequences.update(999, state="running", db=db)


def test_delete_draft_deletes_only_a_draft_and_its_runs(db):
    d = _create(db)
    a = _create(db, state="running")
    with store.connection(db) as conn:
        for seq in (d, a):
            conn.execute("INSERT INTO sequence_runs(sequence_id, position, name, kind) "
                         "VALUES (?, 1, 'Blank', 'blank')", (seq,))
    assert cs_store.sequences.delete_draft(a, db=db) is False
    assert cs_store.sequences.delete_draft(d, db=db) is True
    assert cs_store.sequences.delete_draft(d, db=db) is False            # gone
    assert cs_store.sequences.get(d, db=db) is None
    assert cs_store.sequences.get(a, db=db) is not None
    with store.connection(db) as conn:
        assert [r[0] for r in conn.execute("SELECT sequence_id FROM sequence_runs")] == [a]


def _case_sequences_create(db):
    return lambda conn: cs_store.sequences.create("gc2", state="draft", by="R", method=None,
                                                  at=T0, db=conn)


def _case_sequences_update(db):
    s = _create(db, state="starting")
    return lambda conn: cs_store.sequences.update(s, state="running", db=conn)


def _case_sequences_delete_draft(db):
    d = _create(db)
    return lambda conn: cs_store.sequences.delete_draft(d, db=conn)


JOIN_CASES.update({
    "sequences.create": _case_sequences_create,
    "sequences.update": _case_sequences_update,
    "sequences.delete_draft": _case_sequences_delete_draft,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 9 tests: `AttributeError: module 'cs_store' has no attribute 'sequences'`, and the join-case guard.

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, two blank lines after what is there:

```python
# ── sequences ───────────────────────────────────────────────────────────────

_SEQ_FIELDS = frozenset({"state", "method", "created_by", "updated_at", "started_at", "ended_at",
                         "paused_at", "paused_by", "pause_reason", "qc_only_carrier",
                         "first_ask_at", "lease_expires_at"})


class sequences:  # noqa: N801
    """Sequences (``SEQ_STATES``). At most one ``draft`` and one ``ACTIVE``
    sequence per instrument (partial unique indexes: ``IntegrityError``)."""

    @staticmethod
    def create(iid: str, *, state: str, by: Optional[str], method: Optional[str],
               carrier: bool = False, at: Any, db: store.Db = None) -> int:
        _check(state, SEQ_STATES, "sequence state")
        at = _utc(at)
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            cur = conn.execute(
                "INSERT INTO sequences(instrument_id, state, method, created_by, created_at, "
                "updated_at, qc_only_carrier) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (iid, state, method, by, at, at, 1 if carrier else 0))
            return int(cur.lastrowid)

    @staticmethod
    def get(seq_id: int, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute("SELECT * FROM sequences WHERE id=?",
                                           (seq_id,)).fetchone())

    @staticmethod
    def draft_for(iid: str, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute(
                "SELECT * FROM sequences WHERE instrument_id=? AND state='draft'",
                (iid,)).fetchone())

    @staticmethod
    def active_for(iid: str, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute(
                f"SELECT * FROM sequences WHERE instrument_id=? AND state IN {_ACTIVE_SQL} "
                "ORDER BY id DESC LIMIT 1", (iid,)).fetchone())

    @staticmethod
    def list_for(iid: str, *, states: Optional[Sequence[str]] = None, limit: int = 20,
                 db: store.Db = None) -> list[dict]:
        """Newest first. ``states`` (each one of ``SEQ_STATES``) filters; None = all."""
        sql, args = "SELECT * FROM sequences WHERE instrument_id=?", [iid]
        if states is not None:
            states = list(states)
            for s in states:
                _check(s, SEQ_STATES, "sequence state")
            if not states:
                return []
            sql += f" AND state IN ({store._in(states)})"
            args += states
        with store.connection(db) as conn:
            return store._rows(conn.execute(sql + " ORDER BY id DESC LIMIT ?",
                                            [*args, _limit(limit, 500)]))

    @staticmethod
    def update(seq_id: int, *, db: store.Db = None, **fields: Any) -> None:
        """Set columns (any but ``id``, ``instrument_id``, ``created_at``);
        ``updated_at`` is now unless given. Nothing given: nothing written."""
        if not fields:
            return
        if "state" in fields:
            _check(fields["state"], SEQ_STATES, "sequence state")
        fields.setdefault("updated_at", store.now_iso())
        sets, args = _assignments(fields, _SEQ_FIELDS, (), "sequence")
        with store._writing(db) as conn:
            _update_one(conn, "sequences", seq_id, sets, args, "sequence")

    @staticmethod
    def delete_draft(seq_id: int, *, db: store.Db = None) -> bool:
        """Delete a ``draft`` and its runs; ``False`` (nothing deleted) for any
        other state or an unknown id."""
        with store._writing(db) as conn:
            r = conn.execute("SELECT state FROM sequences WHERE id=?", (seq_id,)).fetchone()
            if r is None or r[0] != "draft":
                return False
            conn.execute("DELETE FROM sequence_runs WHERE sequence_id=?", (seq_id,))
            conn.execute("DELETE FROM sequences WHERE id=?", (seq_id,))
            return True
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (25 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.sequences" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S8: `runs`: replace_all, update, get, list_for, used_vials, by_data_file

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write).

```python
# ── runs ────────────────────────────────────────────────────────────────────

def _draft_with(db, rows, iid="gc2"):
    seq = cs_store.sequences.create(iid, state="draft", by="R", method="SIMDISB.M", at=T0, db=db)
    return seq, cs_store.runs.replace_all(seq, rows, db=db)


def test_replace_all_numbers_the_runs_and_keeps_their_fields(db):
    seq, ids = _draft_with(db, [
        {"name": "Blank", "kind": "blank", "vial": 1, "vial_pinned": True},
        {"name": "40306", "kind": "sample", "vial": 3, "method": "SIMDISB.M", "note": "first",
         "batch_id": "b1", "added_in_qc_only": True}])
    got = cs_store.runs.list_for(seq, db=db)
    assert [r["id"] for r in got] == ids and [r["position"] for r in got] == [1, 2]
    assert (got[0]["vial"], got[0]["vial_pinned"], got[0]["kind"]) == (1, 1, "blank")
    r = got[1]
    assert (r["vial"], r["vial_pinned"], r["method"], r["note"], r["batch_id"],
            r["added_in_qc_only"]) == (3, 0, "SIMDISB.M", "first", "b1", 1)
    assert (r["state"], r["attempt"], r["data_file"], r["sample_id"], r["leased_at"],
            r["offline"]) == ("waiting", 0, None, None, None, 0)
    cs_store.runs.replace_all(seq, [{"name": n, "kind": "sample"} for n in ("A", "B", "C")], db=db)
    got = cs_store.runs.list_for(seq, db=db)
    assert [(r["name"], r["position"]) for r in got] == [("A", 1), ("B", 2), ("C", 3)]
    assert cs_store.runs.replace_all(seq, [], db=db) == []
    assert cs_store.runs.list_for(seq, db=db) == []


def test_replace_all_refusals_change_nothing(db):
    seq, _ids = _draft_with(db, [{"name": "A", "kind": "sample"}])
    before = cs_store.runs.list_for(seq, db=db)
    with pytest.raises(ValueError):
        cs_store.runs.replace_all(seq, [{"name": "X", "kind": "sample", "colour": "red"}], db=db)
    with pytest.raises(sqlite3.IntegrityError):                   # no name: rolled back whole
        cs_store.runs.replace_all(seq, [{"name": "X", "kind": "sample"}, {"kind": "sample"}],
                                  db=db)
    assert cs_store.runs.list_for(seq, db=db) == before
    cs_store.sequences.update(seq, state="starting", db=db)
    with pytest.raises(ValueError):
        cs_store.runs.replace_all(seq, [{"name": "X", "kind": "sample"}], db=db)   # not a draft
    with pytest.raises(KeyError):
        cs_store.runs.replace_all(999, [{"name": "X", "kind": "sample"}], db=db)
    assert cs_store.runs.list_for(seq, db=db) == before


def test_run_get_update_and_by_data_file(db):
    seq, ids = _draft_with(db, [{"name": "AF26", "kind": "qc", "vial": 2},
                                {"name": "40306", "kind": "sample", "vial": 3}])
    cs_store.runs.update(ids[0], state="starting", attempt=1, data_file="GC2_R000001",
                         started_at=T0, leased_at=T0, offline=1, db=db)
    got = cs_store.runs.get(ids[0], db=db)
    assert (got["state"], got["attempt"], got["data_file"], got["started_at"], got["leased_at"],
            got["offline"]) == ("starting", 1, "GC2_R000001", T0, T0, 1)
    assert got["updated_at"] is not None
    assert cs_store.runs.by_data_file("GC2_R000001", db=db)["id"] == ids[0]
    assert cs_store.runs.by_data_file("GC2_R999999", db=db) is None
    with pytest.raises(sqlite3.IntegrityError):
        cs_store.runs.update(ids[1], data_file="GC2_R000001", db=db)   # a name is used once
    with pytest.raises(ValueError):
        cs_store.runs.update(ids[0], state="done", db=db)
    with pytest.raises(ValueError):
        cs_store.runs.update(ids[0], sequence_id=seq + 1, db=db)
    with pytest.raises(KeyError):
        cs_store.runs.update(999, state="ended", db=db)
    assert cs_store.runs.get(999, db=db) is None


def test_used_vials_leave_out_removed_runs_and_runs_without_one(db):
    seq, ids = _draft_with(db, [{"name": "Blank", "kind": "blank", "vial": 1},
                                {"name": "A", "kind": "sample", "vial": 3},
                                {"name": "B", "kind": "sample", "vial": 4},
                                {"name": "Blank", "kind": "blank", "vial": 1},
                                {"name": "T", "kind": "test"}])
    cs_store.runs.update(ids[2], state="removed", db=db)
    assert cs_store.runs.used_vials(seq, db=db) == {1, 3}
    assert cs_store.runs.list_for(seq, db=db)[2]["state"] == "removed"   # still listed


def _case_runs_replace_all(db):
    seq, _ids = _draft_with(db, [{"name": "A", "kind": "sample"}])
    return lambda conn: cs_store.runs.replace_all(seq, [{"name": "B", "kind": "sample"}], db=conn)


def _case_runs_update(db):
    _seq, ids = _draft_with(db, [{"name": "A", "kind": "sample"}])
    return lambda conn: cs_store.runs.update(ids[0], state="removed", db=conn)


JOIN_CASES.update({
    "runs.replace_all": _case_runs_replace_all,
    "runs.update": _case_runs_update,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 7 tests: `AttributeError: module 'cs_store' has no attribute 'runs'`, and the join-case guard.

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, two blank lines after what is there:

```python
# ── sequence runs ───────────────────────────────────────────────────────────

_RUN_FIELDS = frozenset({"position", "vial", "vial_pinned", "name", "kind", "method", "attempt",
                         "data_file", "state", "state_detail", "batch_id", "added_in_qc_only",
                         "started_at", "ended_at", "sample_id", "resolution", "resolved_by",
                         "note", "leased_at", "offline", "updated_at"})
_RUN_INSERT = ("INSERT INTO sequence_runs(sequence_id, position, vial, vial_pinned, name, kind, "
               "method, batch_id, added_in_qc_only, note, updated_at) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")


def _run_values(seq_id: int, position: int, row: dict, now: str) -> tuple:
    bad = set(row) - RUN_ROW_KEYS
    if bad:
        raise ValueError(f"unknown run fields: {sorted(bad)}")
    return (seq_id, position, row.get("vial"), 1 if row.get("vial_pinned") else 0,
            row.get("name"), row.get("kind"), row.get("method"), row.get("batch_id"),
            1 if row.get("added_in_qc_only") else 0, row.get("note"), now)


def _require_sequence(conn: sqlite3.Connection, seq_id: int) -> str:
    """The sequence's state; ``KeyError`` when there is no such sequence."""
    r = conn.execute("SELECT state FROM sequences WHERE id=?", (seq_id,)).fetchone()
    if r is None:
        raise KeyError(f"sequence {seq_id!r} is missing")
    return r[0]


class runs:  # noqa: N801
    """A sequence's runs (``RUN_STATES``), ordered by ``position``. A row given
    to ``replace_all``/``insert`` carries only ``RUN_ROW_KEYS`` (``name`` and
    ``kind`` required: ``IntegrityError`` without them); new runs are
    ``waiting``, attempt 0. Removed runs keep their row and position."""

    @staticmethod
    def list_for(seq_id: int, *, db: store.Db = None) -> list[dict]:
        with store.connection(db) as conn:
            return store._rows(conn.execute(
                "SELECT * FROM sequence_runs WHERE sequence_id=? ORDER BY position, id",
                (seq_id,)))

    @staticmethod
    def get(run_id: int, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute("SELECT * FROM sequence_runs WHERE id=?",
                                           (run_id,)).fetchone())

    @staticmethod
    def replace_all(seq_id: int, rows: Sequence[dict], *, db: store.Db = None) -> list[int]:
        """A draft's runs become ``rows`` (positions 1..n); ``ValueError``
        unless the sequence is a draft."""
        now = store.now_iso()
        values = [_run_values(seq_id, i, row, now) for i, row in enumerate(rows, start=1)]
        with store._writing(db) as conn:
            state = _require_sequence(conn, seq_id)
            if state != "draft":
                raise ValueError(f"sequence {seq_id} is {state}, not a draft: "
                                 "its runs are edited one by one")
            conn.execute("DELETE FROM sequence_runs WHERE sequence_id=?", (seq_id,))
            return [int(conn.execute(_RUN_INSERT, v).lastrowid) for v in values]

    @staticmethod
    def update(run_id: int, *, db: store.Db = None, **fields: Any) -> None:
        """Set columns (any but ``id``, ``sequence_id``); ``updated_at`` is now
        unless given. Nothing given: nothing written."""
        if not fields:
            return
        if "state" in fields:
            _check(fields["state"], RUN_STATES, "run state")
        fields.setdefault("updated_at", store.now_iso())
        sets, args = _assignments(fields, _RUN_FIELDS, (), "run")
        with store._writing(db) as conn:
            _update_one(conn, "sequence_runs", run_id, sets, args, "run")

    @staticmethod
    def used_vials(seq_id: int, *, db: store.Db = None) -> set[int]:
        """The vials of the sequence's runs that are not ``removed``."""
        with store.connection(db) as conn:
            return {r[0] for r in conn.execute(
                "SELECT DISTINCT vial FROM sequence_runs WHERE sequence_id=? "
                "AND state<>'removed' AND vial IS NOT NULL", (seq_id,))}

    @staticmethod
    def by_data_file(data_file: str, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute("SELECT * FROM sequence_runs WHERE data_file=?",
                                           (data_file,)).fetchone())
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (31 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.runs (draft runs, updates, vials, data files)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S9: `runs`: insert, move, link_candidates

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write). It uses `_draft_with` from Task S8.

```python
def test_insert_moves_later_runs_down(db):
    seq, _ids = _draft_with(db, [{"name": n, "kind": "sample"} for n in ("A", "B", "C")])
    cs_store.sequences.update(seq, state="running", db=db)
    new = cs_store.runs.insert(seq, [
        {"name": "X", "kind": "qc", "vial": 2, "batch_id": "b7", "added_in_qc_only": True},
        {"name": "Y", "kind": "blank", "vial": 1}], at_position=2, db=db)
    got = cs_store.runs.list_for(seq, db=db)
    assert [(r["name"], r["position"]) for r in got] == [
        ("A", 1), ("X", 2), ("Y", 3), ("B", 4), ("C", 5)]
    assert [r["id"] for r in got if r["name"] in ("X", "Y")] == new
    x = cs_store.runs.get(new[0], db=db)
    assert (x["state"], x["batch_id"], x["added_in_qc_only"], x["vial"]) == ("waiting", "b7", 1, 2)
    end = cs_store.runs.insert(seq, [{"name": "Z", "kind": "test"}], at_position=99, db=db)
    got = cs_store.runs.list_for(seq, db=db)
    assert got[-1]["id"] == end[0] and [r["position"] for r in got[:5]] == [1, 2, 3, 4, 5]
    assert cs_store.runs.insert(seq, [], at_position=1, db=db) == []


def test_insert_refusals_change_nothing(db):
    seq, _ids = _draft_with(db, [{"name": "A", "kind": "sample"}])
    for bad in (0, -1, True, "2", 1.0):
        with pytest.raises(ValueError):
            cs_store.runs.insert(seq, [{"name": "X", "kind": "sample"}], at_position=bad, db=db)
    with pytest.raises(ValueError):
        cs_store.runs.insert(seq, [{"name": "X", "kind": "sample", "state": "ended"}],
                             at_position=1, db=db)
    with pytest.raises(KeyError):
        cs_store.runs.insert(999, [{"name": "X", "kind": "sample"}], at_position=1, db=db)
    assert [(r["name"], r["position"]) for r in cs_store.runs.list_for(seq, db=db)] == [("A", 1)]


def test_move_reorders_only_the_waiting_runs(db):
    seq, ids = _draft_with(db, [{"name": n, "kind": "sample"} for n in "ABCDE"])
    cs_store.runs.update(ids[0], state="ended", db=db)
    cs_store.runs.update(ids[2], state="running", db=db)
    cs_store.runs.move(seq, [ids[4], ids[1], ids[3]], db=db)            # E, B, D
    got = [(r["name"], r["position"]) for r in cs_store.runs.list_for(seq, db=db)]
    assert got == [("A", 1), ("E", 2), ("C", 3), ("B", 4), ("D", 5)]


@pytest.mark.parametrize("which", ["missing one", "a run not waiting", "twice", "not ids"])
def test_move_refuses_anything_but_every_waiting_run_once(db, which):
    seq, ids = _draft_with(db, [{"name": n, "kind": "sample"} for n in "ABCD"])
    cs_store.runs.update(ids[0], state="ended", db=db)
    order = {"missing one": [ids[1], ids[2]],
             "a run not waiting": [ids[0], ids[1], ids[2], ids[3]],
             "twice": [ids[3], ids[3], ids[1], ids[2]],
             "not ids": [str(ids[1]), ids[2], ids[3]]}[which]
    before = cs_store.runs.list_for(seq, db=db)
    with pytest.raises(ValueError):
        cs_store.runs.move(seq, order, db=db)
    assert cs_store.runs.list_for(seq, db=db) == before
    with pytest.raises(KeyError):
        cs_store.runs.move(999, [], db=db)


def test_link_candidates_match_the_lab_id_on_this_instrument(db):
    seq, ids = _draft_with(db, [{"name": "AB-40306", "kind": "sample"},
                                {"name": "ab-40306", "kind": "sample"},
                                {"name": "AB-40306", "kind": "sample"},
                                {"name": "AB-40307", "kind": "sample"}])
    cs_store.runs.update(ids[0], started_at=T0, db=db)
    cs_store.runs.update(ids[1], started_at=T1, ended_at=T2, db=db)
    cs_store.runs.update(ids[3], started_at=T1, db=db)                  # ids[2] never started
    _other, theirs = _draft_with(db, [{"name": "AB-40306", "kind": "sample"}], iid="gc1")
    cs_store.runs.update(theirs[0], started_at=T2, db=db)
    got = cs_store.runs.link_candidates("gc2", "Ab-40306", db=db)
    assert [r["id"] for r in got] == [ids[1], ids[0]]                    # newest start first
    assert got[0]["ended_at"] == T2
    assert cs_store.runs.link_candidates("gc2", "40306", db=db) == []   # never a substring


def _case_runs_insert(db):
    seq, _ids = _draft_with(db, [{"name": "A", "kind": "sample"}])
    return lambda conn: cs_store.runs.insert(seq, [{"name": "B", "kind": "sample"}],
                                             at_position=1, db=conn)


def _case_runs_move(db):
    seq, ids = _draft_with(db, [{"name": "A", "kind": "sample"}, {"name": "B", "kind": "sample"}])
    return lambda conn: cs_store.runs.move(seq, [ids[1], ids[0]], db=conn)


JOIN_CASES.update({
    "runs.insert": _case_runs_insert,
    "runs.move": _case_runs_move,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 11 tests: `AttributeError: type object 'runs' has no attribute 'insert'` (and `move`, `link_candidates`), and the join-case guard.

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, one blank line after `by_data_file`. These methods continue `class runs`, which ends the file after Task S8: keep their 4-space indent so they land inside the class.

```python
    @staticmethod
    def insert(seq_id: int, rows: Sequence[dict], *, at_position: int,
               db: store.Db = None) -> list[int]:
        """Insert ``rows`` from ``at_position`` (1-based), moving every run at
        or after it down by ``len(rows)``."""
        if not _whole(at_position) or at_position < 1:
            raise ValueError("at_position must be a whole number from 1")
        now = store.now_iso()
        values = [_run_values(seq_id, at_position + i, row, now) for i, row in enumerate(rows)]
        with store._writing(db) as conn:
            _require_sequence(conn, seq_id)
            if values:
                conn.execute("UPDATE sequence_runs SET position=position+?, updated_at=? "
                             "WHERE sequence_id=? AND position>=?",
                             (len(values), now, seq_id, at_position))
            return [int(conn.execute(_RUN_INSERT, v).lastrowid) for v in values]

    @staticmethod
    def move(seq_id: int, order: Iterable[int], *, db: store.Db = None) -> None:
        """Put the sequence's ``waiting`` runs in ``order`` (each waiting run's
        id once), in the positions the waiting runs hold now; every other run
        keeps its place. ``ValueError`` for any other list."""
        ids = list(order)
        if not all(_whole(i) for i in ids):
            raise ValueError("order must be a list of run ids")
        now = store.now_iso()
        with store._writing(db) as conn:
            _require_sequence(conn, seq_id)
            waiting = conn.execute("SELECT id, position FROM sequence_runs WHERE sequence_id=? "
                                   "AND state='waiting' ORDER BY position, id",
                                   (seq_id,)).fetchall()
            if len(ids) != len(set(ids)) or set(ids) != {r[0] for r in waiting}:
                raise ValueError("order must name every waiting run of the sequence once")
            for (_rid, position), run_id in zip(waiting, ids):
                conn.execute("UPDATE sequence_runs SET position=?, updated_at=? WHERE id=?",
                             (position, now, run_id))

    @staticmethod
    def link_candidates(iid: str, lab_id: str, *, db: store.Db = None) -> list[dict]:
        """Runs of ``iid``'s sequences named ``lab_id`` (ASCII case-insensitive,
        SQLite NOCASE) that have started, newest start first. The caller checks
        the injection time against each run's start and end."""
        with store.connection(db) as conn:
            return store._rows(conn.execute(
                "SELECT r.* FROM sequence_runs r JOIN sequences s ON s.id = r.sequence_id "
                "WHERE s.instrument_id=? AND r.name = ? COLLATE NOCASE "
                "AND r.started_at IS NOT NULL ORDER BY r.started_at DESC, r.id DESC",
                (iid, lab_id)))
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (41 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.runs insert, move and link candidates" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S10: `verdicts`

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write). It uses `_sample` (Task S5) and `_draft_with` (Task S8).

```python
# ── verdicts ────────────────────────────────────────────────────────────────

CUTS = [{"test": "90% Recovery", "column": "2887 T90", "value": 333.0, "ok": True}]


def _verdict(db, sample_id, *, revision=1, run_id=None, outcome="pass",
             injection_dt="2026-12-01 09:00:00", first=True, instrument_id="gc2") -> int:
    return cs_store.verdicts.add(
        sample_id=sample_id, revision=revision, instrument_id=instrument_id, run_id=run_id,
        qc_name="AF26", injection_dt=injection_dt, at=T0, outcome=outcome,
        reason="90% Recovery read 333.0, limits 331.5-338.3", cuts=CUTS,
        limits={"source": "lem", "fetched_at": T0}, first=first, db=db)


def test_verdict_add_and_read_back(db):
    sid = _sample(db)
    vid = _verdict(db, sid, injection_dt="2026-12-01T09:00:00")
    got = cs_store.verdicts.first_for_sample(sid, db=db)
    assert (got["id"], got["first"], got["outcome"], got["at"], got["qc_name"]) == (
        vid, 1, "pass", T0, "AF26")
    assert got["injection_dt"] == "2026-12-01 09:00:00"         # samples.injection_dt's form
    assert got["cuts"] == CUTS and got["limits"] == {"source": "lem", "fetched_at": T0}
    later = _verdict(db, sid, revision=2, outcome="fail", first=False)
    assert [v["id"] for v in cs_store.verdicts.for_sample(sid, db=db)] == [vid, later]
    assert cs_store.verdicts.for_sample(sid, db=db)[1]["cuts"] == CUTS
    assert cs_store.verdicts.first_for_sample(sid, db=db)["id"] == vid
    assert cs_store.verdicts.first_for_sample(sid + 1, db=db) is None


def test_verdict_add_refusals(db):
    sid = _sample(db)
    _verdict(db, sid)
    with pytest.raises(sqlite3.IntegrityError):
        _verdict(db, sid)                                        # one per sample revision
    with pytest.raises(ValueError):
        _verdict(db, sid, revision=2, outcome="ok")
    with pytest.raises(sqlite3.IntegrityError):
        _verdict(db, sid + 1000)                                 # no such sample
    with pytest.raises(KeyError):
        _verdict(db, sid, revision=3, instrument_id="gc9")
    with pytest.raises(ValueError):
        _verdict(db, sid, revision=4, injection_dt="2026-12-01T09:00:00+00:00")   # aware
    assert len(cs_store.verdicts.for_sample(sid, db=db)) == 1


def test_verdict_update_rejudges_in_place(db):
    sid = _sample(db)
    vid = _verdict(db, sid, outcome="no-verdict")
    cs_store.verdicts.update(vid, outcome="pass", reason="every cut within LEM's limits",
                             cuts=[{"test": "IBP", "ok": True}],
                             limits={"source": "lem", "fetched_at": T1}, at=T1, db=db)
    got = cs_store.verdicts.first_for_sample(sid, db=db)
    assert (got["id"], got["outcome"], got["at"]) == (vid, "pass", T1)
    assert got["cuts"] == [{"test": "IBP", "ok": True}] and got["limits"]["fetched_at"] == T1
    assert got["updated_at"] is not None
    cs_store.verdicts.update(vid, first=False, db=db)
    assert cs_store.verdicts.first_for_sample(sid, db=db) is None
    with pytest.raises(ValueError):
        cs_store.verdicts.update(vid, outcome="maybe", db=db)
    with pytest.raises(ValueError):
        cs_store.verdicts.update(vid, sample_id=sid, db=db)
    with pytest.raises(KeyError):
        cs_store.verdicts.update(999, outcome="pass", db=db)


def test_first_for_run_is_its_newest_first_verdict(db):
    a = _sample(db, dt="2026-12-01 09:00:00")
    b = _sample(db, dt="2026-12-01 09:30:00")
    _verdict(db, a, run_id=7)
    vb = _verdict(db, b, run_id=7)                               # a retried run's later sample
    _verdict(db, b, revision=2, run_id=7, first=False)
    assert cs_store.verdicts.first_for_run(7, db=db)["id"] == vb
    assert cs_store.verdicts.first_for_run(8, db=db) is None


def test_latest_first_and_last_pass_go_by_injection_time(db):
    def v(dt, outcome, first=True, iid="gc2"):
        return _verdict(db, _sample(db, dt=dt, instrument=iid), outcome=outcome, injection_dt=dt,
                        first=first, instrument_id=iid)
    a = v("2026-12-01 08:00:00", "pass")
    b = v("2026-12-01 12:00:00", "fail")         # recorded before c, injected after it
    c = v("2026-12-01 10:00:00", "pass")
    v("2026-12-01 13:00:00", "pass", first=False)  # not a first verdict
    v("2026-12-01 14:00:00", "pass", iid="gc1")    # another GC
    latest, last_pass = cs_store.verdicts.latest_first, cs_store.verdicts.last_pass
    assert latest("gc2", db=db)["id"] == b
    assert latest("gc2", since_local="2026-12-01T11:00:00", db=db)["id"] == b    # T or space
    assert latest("gc2", since_local="2026-12-01 12:00:00", db=db) is None       # strictly after
    assert latest("gc1", db=db)["outcome"] == "pass"
    assert latest("gc9", db=db) is None
    assert last_pass("gc2", before_local="2026-12-01 12:00:00", db=db)["id"] == c
    assert last_pass("gc2", before_local="2026-12-01T10:00:00", db=db)["id"] == a  # strictly before
    assert last_pass("gc2", before_local="2026-12-01 08:00:00", db=db) is None


def test_no_verdict_in_active_lists_first_no_verdicts_of_active_sequences(db):
    active, (qc,) = _draft_with(db, [{"name": "AF26", "kind": "qc", "vial": 2}])
    cs_store.sequences.update(active, state="running", db=db)
    done, (old_qc,) = _draft_with(db, [{"name": "AF26", "kind": "qc", "vial": 2}])
    cs_store.sequences.update(done, state="finished", db=db)
    want = _verdict(db, _sample(db, dt="2026-12-01 09:00:00"), run_id=qc, outcome="no-verdict")
    _verdict(db, _sample(db, dt="2026-12-01 10:00:00"), run_id=old_qc, outcome="no-verdict")
    _verdict(db, _sample(db, dt="2026-12-01 11:00:00"), run_id=qc, outcome="pass")
    s = _sample(db, dt="2026-12-01 12:00:00")
    _verdict(db, s, run_id=qc, outcome="pass")
    _verdict(db, s, revision=2, run_id=qc, outcome="no-verdict", first=False)   # not the first
    _verdict(db, _sample(db, dt="2026-12-01 13:00:00"), outcome="no-verdict")   # no run
    got = cs_store.verdicts.no_verdict_in_active(db=db)
    assert [x["id"] for x in got] == [want] and got[0]["cuts"] == CUTS


def _case_verdicts_add(db):
    sid = _sample(db)
    return lambda conn: _verdict(conn, sid)


def _case_verdicts_update(db):
    vid = _verdict(db, _sample(db), outcome="no-verdict")
    return lambda conn: cs_store.verdicts.update(vid, outcome="fail", db=conn)


JOIN_CASES.update({
    "verdicts.add": _case_verdicts_add,
    "verdicts.update": _case_verdicts_update,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 9 tests: `AttributeError: module 'cs_store' has no attribute 'verdicts'`, and the join-case guard.

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, two blank lines after what is there:

```python
# ── QC verdicts ─────────────────────────────────────────────────────────────

_VERDICT_FIELDS = frozenset({"run_id", "qc_name", "injection_dt", "at", "outcome", "reason",
                             "cuts", "limits", "first", "updated_at"})
_VERDICT_JSON = ("cuts", "limits")


def _verdict_one(db: store.Db, sql: str, args: Sequence[Any]) -> Optional[dict]:
    with store.connection(db) as conn:
        return _decoded(store._row(conn.execute(sql, args).fetchone()), _VERDICT_JSON)


def _verdict_all(db: store.Db, sql: str, args: Sequence[Any]) -> list[dict]:
    with store.connection(db) as conn:
        return [_decoded(r, _VERDICT_JSON) for r in store._rows(conn.execute(sql, args))]


class verdicts:  # noqa: N801
    """QC verdicts, one per (sample, revision). ``first`` = 1 marks the verdict
    of the sample's first final revision: the one the gate uses. Times by
    ``injection_dt`` (instrument clock), compared strictly."""

    @staticmethod
    def add(*, sample_id: int, revision: int, instrument_id: str, run_id: Optional[int],
            qc_name: str, injection_dt: Any, at: Any, outcome: str, reason: Optional[str],
            cuts: Any, limits: Any, first: bool, db: store.Db = None) -> int:
        _check(outcome, VERDICT_OUTCOMES, "verdict outcome")
        values = (sample_id, revision, instrument_id, run_id, qc_name, _local(injection_dt),
                  _utc(at), outcome, reason, _dump(cuts), _dump(limits), 1 if first else 0)
        with store._writing(db) as conn:
            _require_instrument(conn, instrument_id)
            cur = conn.execute(
                "INSERT INTO qc_verdicts(sample_id, revision, instrument_id, run_id, qc_name, "
                "injection_dt, at, outcome, reason, cuts, limits, first) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values)
            return int(cur.lastrowid)

    @staticmethod
    def update(verdict_id: int, *, db: store.Db = None, **fields: Any) -> None:
        """Re-judge in place: set columns (any but ``id``, ``sample_id``,
        ``revision``, ``instrument_id``); ``updated_at`` is now unless given."""
        if not fields:
            return
        if "outcome" in fields:
            _check(fields["outcome"], VERDICT_OUTCOMES, "verdict outcome")
        if "first" in fields:
            fields["first"] = 1 if fields["first"] else 0
        if "injection_dt" in fields:
            fields["injection_dt"] = _local(fields["injection_dt"])
        if "at" in fields:
            fields["at"] = _utc(fields["at"])
        fields.setdefault("updated_at", store.now_iso())
        sets, args = _assignments(fields, _VERDICT_FIELDS, _VERDICT_JSON, "qc_verdicts")
        with store._writing(db) as conn:
            _update_one(conn, "qc_verdicts", verdict_id, sets, args, "verdict")

    @staticmethod
    def first_for_sample(sample_id: int, *, db: store.Db = None) -> Optional[dict]:
        return _verdict_one(db, "SELECT * FROM qc_verdicts WHERE sample_id=? AND first=1 "
                                "ORDER BY revision, id LIMIT 1", (sample_id,))

    @staticmethod
    def first_for_run(run_id: int, *, db: store.Db = None) -> Optional[dict]:
        """The run's newest first verdict (a retried run can have had samples
        before)."""
        return _verdict_one(db, "SELECT * FROM qc_verdicts WHERE run_id=? AND first=1 "
                                "ORDER BY id DESC LIMIT 1", (run_id,))

    @staticmethod
    def for_sample(sample_id: int, *, db: store.Db = None) -> list[dict]:
        """Every revision's verdict, oldest revision first."""
        return _verdict_all(db, "SELECT * FROM qc_verdicts WHERE sample_id=? "
                                "ORDER BY revision, id", (sample_id,))

    @staticmethod
    def latest_first(iid: str, *, since_local: Any = None, db: store.Db = None) -> Optional[dict]:
        """The instrument's first verdict with the newest injection time
        (after ``since_local`` when given); never one without an injection time."""
        sql = ("SELECT * FROM qc_verdicts WHERE instrument_id=? AND first=1 "
               "AND injection_dt IS NOT NULL")
        args: list = [iid]
        if since_local is not None:
            sql += " AND injection_dt > ?"
            args.append(_local(since_local))
        return _verdict_one(db, sql + " ORDER BY injection_dt DESC, id DESC LIMIT 1", args)

    @staticmethod
    def last_pass(iid: str, *, before_local: Any, db: store.Db = None) -> Optional[dict]:
        """The instrument's newest passing first verdict injected before ``before_local``."""
        return _verdict_one(db, "SELECT * FROM qc_verdicts WHERE instrument_id=? AND first=1 "
                                "AND outcome='pass' AND injection_dt < ? "
                                "ORDER BY injection_dt DESC, id DESC LIMIT 1",
                            (iid, _local(before_local)))

    @staticmethod
    def no_verdict_in_active(*, db: store.Db = None) -> list[dict]:
        """First ``no-verdict`` verdicts whose run is in a starting, running or
        paused sequence (any instrument): the ones a fresh LEM answer re-judges."""
        return _verdict_all(db, "SELECT v.* FROM qc_verdicts v "
                                "JOIN sequence_runs r ON r.id = v.run_id "
                                "JOIN sequences s ON s.id = r.sequence_id "
                                "WHERE v.first=1 AND v.outcome='no-verdict' "
                                f"AND s.state IN {_ACTIVE_SQL} ORDER BY v.id", ())
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (49 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.verdicts" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S11: `requests`

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write).

```python
# ── requests ────────────────────────────────────────────────────────────────

def _ask(db, op="wake", *, iid="gc2", at=T0, expires_at=T5, args=None) -> dict:
    return cs_store.requests.add(iid=iid, op=op, args={} if args is None else args,
                                 by="Ryan C (10.0.0.5)", at=at, expires_at=expires_at, db=db)


def test_request_add_and_get(db):
    r = _ask(db, "load-method", args={"method": "SIMDISB.M"}, at="2026-11-01T10:00:00Z",
             expires_at=T2)
    assert r["id"].startswith("csr_") and len(r["id"]) == 20
    assert (r["instrument_id"], r["op"], r["state"], r["issued_by"]) == (
        "gc2", "load-method", "pending", "Ryan C (10.0.0.5)")
    assert (r["args"], r["issued_at"], r["expires_at"]) == ({"method": "SIMDISB.M"}, T0, T2)
    assert (r["delivered_at"], r["detail"], r["status_after"]) == (None, None, None)
    assert cs_store.requests.get(r["id"], db=db) == r
    assert cs_store.requests.get("csr_0000000000000000", db=db) is None
    assert _ask(db)["id"] != r["id"]
    with pytest.raises(ValueError):
        _ask(db, "run-macro")
    with pytest.raises(KeyError):
        _ask(db, iid="gc9")


def test_take_next_delivers_an_abort_first_then_the_oldest(db):
    wake = _ask(db, "wake", at=T0)
    load = _ask(db, "load-method", args={"method": "A.M"}, at=T1)
    stale = _ask(db, "wake", at=T0, expires_at=T2)          # expired before "now"
    edge = _ask(db, "wake", at=T0, expires_at=T3)           # expires at "now": not delivered
    other = _ask(db, "wake", iid="gc1", at=T0)
    abort = _ask(db, "abort", at=T2)
    take = cs_store.requests.take_next
    got = take("gc2", now=T3, db=db)
    assert (got["id"], got["state"], got["delivered_at"]) == (abort["id"], "delivered", T3)
    assert take("gc2", now=T3, db=db)["id"] == wake["id"]
    assert take("gc2", now=T3, db=db)["id"] == load["id"]
    assert take("gc2", now=T3, db=db) is None
    for r in (stale, edge, other):                          # expire() ends the first two
        assert cs_store.requests.get(r["id"], db=db)["state"] == "pending"


def test_expire_ends_pending_and_delivered_requests_at_their_time(db):
    delivered = _ask(db, at=T0, expires_at=T1)
    assert cs_store.requests.take_next("gc2", now=T0, db=db)["id"] == delivered["id"]
    pending = _ask(db, at=T0, expires_at=T1)
    edge = _ask(db, at=T0, expires_at=T2)
    accepted = _ask(db, at=T0, expires_at=T1)
    cs_store.requests.update(accepted["id"], state="accepted", accepted_at=T0, db=db)
    later = _ask(db, at=T0, expires_at=T5)
    got = cs_store.requests.expire(now=T2, db=db)
    assert [r["id"] for r in got] == [delivered["id"], pending["id"], edge["id"]]
    assert all(r["state"] == "expired" and r["finished_at"] == T2 for r in got)
    assert cs_store.requests.get(accepted["id"], db=db)["state"] == "accepted"
    assert cs_store.requests.get(later["id"], db=db)["state"] == "pending"
    assert cs_store.requests.expire(now=T2, db=db) == []


def test_an_abort_cancels_the_undelivered_requests(db):
    delivered = _ask(db, "wake", at=T0)
    cs_store.requests.take_next("gc2", now=T0, db=db)
    waiting = _ask(db, "load-method", args={"method": "A.M"}, at=T1)
    other_gc = _ask(db, "wake", iid="gc1", at=T1)
    abort = _ask(db, "abort", at=T2)
    assert cs_store.requests.cancel_undelivered("gc2", except_id=abort["id"], db=db) == 1
    got = cs_store.requests.get(waiting["id"], db=db)
    assert got["state"] == "cancelled" and got["finished_at"] is not None
    assert cs_store.requests.get(delivered["id"], db=db)["state"] == "delivered"
    assert cs_store.requests.get(abort["id"], db=db)["state"] == "pending"
    assert cs_store.requests.get(other_gc["id"], db=db)["state"] == "pending"
    assert cs_store.requests.cancel_undelivered("gc2", except_id=abort["id"], db=db) == 0


def test_request_update_list_for_and_last_by_op(db):
    wake = _ask(db, "wake", at=T0)
    first = _ask(db, "load-method", args={"method": "A.M"}, at=T1)
    second = _ask(db, "load-method", args={"method": "B.M"}, at=T2)
    cs_store.requests.update(second["id"], state="done", accepted_at="2026-11-01T10:02:00Z",
                             finished_at=T5, detail={"loaded": "B.M"},
                             status_after={"bridge": "ok", "method": "B.M"}, db=db)
    got = cs_store.requests.get(second["id"], db=db)
    assert (got["state"], got["accepted_at"], got["finished_at"]) == ("done", T2, T5)
    assert got["detail"] == {"loaded": "B.M"}
    assert got["status_after"] == {"bridge": "ok", "method": "B.M"}
    cs_store.requests.update(first["id"], state="refused", detail="method not on this PC",
                             error="not in the inventory", db=db)
    got = cs_store.requests.get(first["id"], db=db)
    assert (got["detail"], got["error"]) == ("method not on this PC", "not in the inventory")
    assert [r["id"] for r in cs_store.requests.list_for("gc2", db=db)] == [
        second["id"], first["id"], wake["id"]]
    assert len(cs_store.requests.list_for("gc2", limit=1, db=db)) == 1
    assert cs_store.requests.list_for("gc1", db=db) == []
    last = cs_store.requests.last_by_op("gc2", db=db)
    assert set(last) == {"wake", "load-method"} and last["load-method"]["id"] == second["id"]
    assert last["load-method"]["args"] == {"method": "B.M"}
    assert set(cs_store.requests.last_by_op("gc2", since=T1, db=db)) == {"load-method"}
    with pytest.raises(ValueError):
        cs_store.requests.update(wake["id"], state="sent", db=db)
    with pytest.raises(ValueError):
        cs_store.requests.update(wake["id"], op="abort", db=db)
    with pytest.raises(KeyError):
        cs_store.requests.update("csr_0000000000000000", state="done", db=db)


def _case_requests_add(db):
    return lambda conn: cs_store.requests.add(iid="gc2", op="wake", args={}, by="R", at=T0,
                                              expires_at=T5, db=conn)


def _case_requests_take_next(db):
    _ask(db)
    return lambda conn: cs_store.requests.take_next("gc2", now=T1, db=conn)


def _case_requests_update(db):
    rid = _ask(db)["id"]
    return lambda conn: cs_store.requests.update(rid, state="accepted", accepted_at=T1, db=conn)


def _case_requests_expire(db):
    _ask(db, expires_at=T1)
    return lambda conn: cs_store.requests.expire(now=T2, db=conn)


def _case_requests_cancel_undelivered(db):
    _ask(db)
    return lambda conn: cs_store.requests.cancel_undelivered("gc2", except_id="csr_other",
                                                             db=conn)


JOIN_CASES.update({
    "requests.add": _case_requests_add,
    "requests.take_next": _case_requests_take_next,
    "requests.update": _case_requests_update,
    "requests.expire": _case_requests_expire,
    "requests.cancel_undelivered": _case_requests_cancel_undelivered,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 11 tests: `AttributeError: module 'cs_store' has no attribute 'requests'`, and the join-case guard.

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, two blank lines after what is there:

```python
# ── control requests ────────────────────────────────────────────────────────

_REQUEST_JSON = ("args", "detail", "status_after")
_REQUEST_FIELDS = frozenset({"state", "expires_at", "delivered_at", "accepted_at",
                             "finished_at", "detail", "error", "status_after"})
_REQUEST_STAMPS = ("expires_at", "delivered_at", "accepted_at", "finished_at")


def _request(conn: sqlite3.Connection, rid: str) -> Optional[dict]:
    return _decoded(store._row(conn.execute("SELECT * FROM cs_requests WHERE id=?",
                                            (rid,)).fetchone()), _REQUEST_JSON)


class requests:  # noqa: N801
    """Control requests (``REQUEST_OPS``, ``REQUEST_STATES``): the hub issues,
    the agent's long-poll takes one (``delivered``) and reports on it."""

    @staticmethod
    def add(*, iid: str, op: str, args: Any, by: Optional[str], at: Any, expires_at: Any,
            db: store.Db = None) -> dict:
        _check(op, REQUEST_OPS, "control op")
        rid = "csr_" + secrets.token_hex(8)
        issued, expires = _utc(at), _utc(expires_at)
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            conn.execute("INSERT INTO cs_requests(id, instrument_id, op, args, state, issued_by, "
                         "issued_at, expires_at) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)",
                         (rid, iid, op, _dump(args), by, issued, expires))
            return _request(conn, rid)

    @staticmethod
    def get(rid: str, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return _request(conn, rid)

    @staticmethod
    def take_next(iid: str, *, now: Any, db: store.Db = None) -> Optional[dict]:
        """The instrument's next ``pending`` request not yet expired, marked
        ``delivered`` (``delivered_at`` = ``now``): an ``abort`` first, then the
        oldest. None when there is none."""
        now = _utc(now)
        with store._writing(db) as conn:
            r = conn.execute("SELECT id FROM cs_requests WHERE instrument_id=? AND state='pending' "
                             "AND expires_at > ? ORDER BY CASE WHEN op='abort' THEN 0 ELSE 1 END, "
                             "issued_at, rowid LIMIT 1", (iid, now)).fetchone()
            if r is None:
                return None
            conn.execute("UPDATE cs_requests SET state='delivered', delivered_at=? WHERE id=?",
                         (now, r[0]))
            return _request(conn, r[0])

    @staticmethod
    def update(rid: str, *, db: store.Db = None, **fields: Any) -> None:
        """Set ``state``, its stamps, ``detail``, ``error``, ``status_after``."""
        if not fields:
            return
        if "state" in fields:
            _check(fields["state"], REQUEST_STATES, "request state")
        for c in _REQUEST_STAMPS:
            if fields.get(c) is not None:
                fields[c] = _utc(fields[c])
        sets, args = _assignments(fields, _REQUEST_FIELDS, _REQUEST_JSON, "cs_requests")
        with store._writing(db) as conn:
            _update_one(conn, "cs_requests", rid, sets, args, "request")

    @staticmethod
    def expire(*, now: Any, db: store.Db = None) -> list[dict]:
        """Every ``pending`` or ``delivered`` request at or past ``expires_at``
        (any instrument) becomes ``expired`` (``finished_at`` = ``now``); returns them."""
        now = _utc(now)
        with store._writing(db) as conn:
            ids = [r[0] for r in conn.execute(
                "SELECT id FROM cs_requests WHERE state IN ('pending', 'delivered') "
                "AND expires_at <= ? ORDER BY issued_at, rowid", (now,))]
            for rid in ids:
                conn.execute("UPDATE cs_requests SET state='expired', finished_at=? WHERE id=?",
                             (now, rid))
            return [_request(conn, rid) for rid in ids]

    @staticmethod
    def cancel_undelivered(iid: str, *, except_id: str, db: store.Db = None) -> int:
        """An abort supersedes: the instrument's other ``pending`` requests
        become ``cancelled`` (``finished_at`` = now). Returns how many."""
        with store._writing(db) as conn:
            return conn.execute("UPDATE cs_requests SET state='cancelled', finished_at=? "
                                "WHERE instrument_id=? AND state='pending' AND id<>?",
                                (store.now_iso(), iid, except_id)).rowcount

    @staticmethod
    def list_for(iid: str, *, limit: int = 50, db: store.Db = None) -> list[dict]:
        """Newest first."""
        with store.connection(db) as conn:
            return [_decoded(r, _REQUEST_JSON) for r in store._rows(conn.execute(
                "SELECT * FROM cs_requests WHERE instrument_id=? "
                "ORDER BY issued_at DESC, rowid DESC LIMIT ?", (iid, _limit(limit, 500))))]

    @staticmethod
    def last_by_op(iid: str, *, since: Any = None, db: store.Db = None) -> dict[str, dict]:
        """``{op: newest request of that op}`` (issued at or after ``since``)."""
        sql, args = "SELECT * FROM cs_requests WHERE instrument_id=?", [iid]
        if since is not None:
            sql += " AND issued_at >= ?"
            args.append(_utc(since))
        out: dict = {}
        with store.connection(db) as conn:
            for r in store._rows(conn.execute(sql + " ORDER BY issued_at DESC, rowid DESC", args)):
                out.setdefault(r["op"], _decoded(r, _REQUEST_JSON))
        return out
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (59 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.requests (control requests: issue, deliver, expire, cancel)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S12: `timeline`

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write).

```python
# ── timeline ────────────────────────────────────────────────────────────────

def _ev(seq, at="2026-12-01T09:00:00", kind="state", frm="STANDBY", to="PRERUN", **extra) -> dict:
    return {"seq": seq, "at": at, "kind": kind, "from": frm, "to": to, **extra}


def test_add_many_stores_events_and_ignores_a_seq_it_has(db):
    add = cs_store.timeline.add_many
    assert add("gc2", [], received_at=T0, db=db) == 0
    assert add("gc2", [_ev(1), _ev(2, frm="PRERUN", to="RUN"),
                       _ev(3, frm="RUN", to="POSTRUN", method="SIMDISB.M",
                           data_file="GC2_R000001", detail="ok")], received_at=T0, db=db) == 3
    assert add("gc2", [_ev(2, kind="error"), _ev(3), _ev(4, at="2026-12-01 09:05:00")],
               received_at=T1, db=db) == 4
    rows = cs_store.timeline.list_for("gc2", db=db)
    assert [r["agent_seq"] for r in rows] == [1, 2, 3, 4]
    assert (rows[1]["kind"], rows[1]["received_at"]) == ("state", T0)    # the first copy stays
    r = rows[2]
    assert (r["from_state"], r["to_state"], r["method"], r["data_file"], r["detail"]) == (
        "RUN", "POSTRUN", "SIMDISB.M", "GC2_R000001", "ok")
    assert rows[0]["at"] == "2026-12-01 09:00:00" and rows[3]["at"] == "2026-12-01 09:05:00"
    assert add("gc2", [], received_at=T2, db=db) == 4                   # nothing new: highest stored
    assert add("gc2", [_ev(1)], received_at=T2, db=db) == 1             # a resend: its own seq
    assert add("gc1", [_ev(1)], received_at=T2, db=db) == 1             # seqs are per instrument


def test_add_many_reads_the_column_names_too(db):
    assert cs_store.timeline.add_many("gc2", [
        {"agent_seq": 5, "at": "2026-12-01T09:00:00", "kind": "state", "from_state": "RUN",
         "to_state": "POSTRUN"}], received_at=T0, db=db) == 5
    r = cs_store.timeline.list_for("gc2", db=db)[0]
    assert (r["agent_seq"], r["from_state"], r["to_state"]) == (5, "RUN", "POSTRUN")


@pytest.mark.parametrize("bad", [
    {"seq": "2", "at": "2026-12-01T09:00:00", "kind": "state"},
    {"seq": True, "at": "2026-12-01T09:00:00", "kind": "state"},
    {"seq": -1, "at": "2026-12-01T09:00:00", "kind": "state"},
    {"seq": 2, "kind": "state"},
    {"seq": 2, "at": "2026-12-01T09:00:00"},
    {"seq": 2, "at": "2026-12-01T09:00:00+00:00", "kind": "state"},
    {"seq": 2, "at": "not a time", "kind": "state"},
    {"seq": 2, "at": "2026-12-01T09:00:00", "kind": "state", "detail": {"x": 1}},
    "not an event",
])
def test_add_many_refuses_a_malformed_event_and_stores_nothing(db, bad):
    with pytest.raises(ValueError):
        cs_store.timeline.add_many("gc2", [_ev(1), bad], received_at=T0, db=db)
    assert cs_store.timeline.list_for("gc2", db=db) == []


def test_add_many_for_an_unknown_instrument(db):
    with pytest.raises(KeyError):
        cs_store.timeline.add_many("gc9", [_ev(1)], received_at=T0, db=db)


def test_timeline_list_since_and_limit(db):
    cs_store.timeline.add_many("gc2", [_ev(1, at="2026-11-28T09:00:00"),
                                       _ev(2, at="2026-11-29T09:00:00"),
                                       _ev(3, at="2026-11-30T09:00:00")], received_at=T0, db=db)
    seqs = lambda **kw: [r["agent_seq"] for r in cs_store.timeline.list_for("gc2", db=db, **kw)]  # noqa: E731
    assert seqs(since="2026-11-29T00:00:00") == [2, 3]
    assert seqs(since="2026-11-29 09:00:00") == [2, 3]
    assert seqs(limit=1) == [3]                                         # the newest, oldest first
    assert seqs(limit=2) == [2, 3]
    assert cs_store.timeline.list_for("gc1", db=db) == []


def test_timeline_stats_count_days_and_run_starts_and_ends(db):
    assert cs_store.timeline.stats("gc2", db=db) == {
        "days": 0, "runs_started": 0, "runs_ended": 0, "first_at": None, "last_at": None}
    cs_store.timeline.add_many("gc2", [
        _ev(1, at="2026-11-29T09:00:00", frm="STANDBY", to="PRERUN"),
        _ev(2, at="2026-11-29T09:01:00", frm="PRERUN", to="RUN"),
        _ev(3, at="2026-11-29T09:30:00", frm="RUN", to="POSTRUN"),
        _ev(4, at="2026-11-30T10:00:00", frm="INJECTING", to="RUN"),
        _ev(5, at="2026-11-30T10:01:00", kind="pre-run", frm=None, to=None),
        _ev(6, at="2026-11-30T10:02:00", kind="error", frm="RUN", to="ERROR"),
        _ev(7, at="2026-11-30T11:00:00", frm="run", to="standby")], received_at=T0, db=db)
    assert cs_store.timeline.stats("gc2", db=db) == {
        "days": 2, "runs_started": 2, "runs_ended": 2,
        "first_at": "2026-11-29 09:00:00", "last_at": "2026-11-30 11:00:00"}
    assert cs_store.timeline.stats("gc1", db=db)["days"] == 0


def test_prune_goes_by_when_the_hub_received_the_event(db):
    cs_store.timeline.add_many("gc2", [_ev(1)], received_at="2026-06-01T00:00:00+00:00", db=db)
    cs_store.timeline.add_many("gc2", [_ev(2)], received_at=T0, db=db)
    cs_store.timeline.add_many("gc1", [_ev(1)], received_at="2026-06-01T00:00:00+00:00", db=db)
    assert cs_store.timeline.prune(older_than="2026-06-02T00:00:00Z", db=db) == 2
    assert [r["agent_seq"] for r in cs_store.timeline.list_for("gc2", db=db)] == [2]
    assert cs_store.timeline.list_for("gc1", db=db) == []
    assert cs_store.timeline.prune(older_than="2026-06-02T00:00:00Z", db=db) == 0
    with pytest.raises(ValueError):
        cs_store.timeline.prune(older_than="2026-06-02T00:00:00", db=db)     # naive


def _case_timeline_add_many(db):
    return lambda conn: cs_store.timeline.add_many("gc2", [_ev(1)], received_at=T0, db=conn)


def _case_timeline_prune(db):
    cs_store.timeline.add_many("gc2", [_ev(1)], received_at="2026-06-01T00:00:00+00:00", db=db)
    return lambda conn: cs_store.timeline.prune(older_than=T0, db=conn)


JOIN_CASES.update({
    "timeline.add_many": _case_timeline_add_many,
    "timeline.prune": _case_timeline_prune,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 18 tests: `AttributeError: module 'cs_store' has no attribute 'timeline'`, and the join-case guard.

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, two blank lines after what is there:

```python
# ── the ChemStation timeline ────────────────────────────────────────────────

_TIMELINE_INSERT = ("INSERT OR IGNORE INTO cs_timeline(instrument_id, agent_seq, at, kind, "
                    "from_state, to_state, method, data_file, detail, received_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
_TIMELINE_TEXT = (("from", "from_state"), ("to", "to_state"), ("method", "method"),
                  ("data_file", "data_file"), ("detail", "detail"))


class timeline:  # noqa: N801
    """The agent's ChemStation events, one row per ``(instrument_id, agent_seq)``."""

    @staticmethod
    def add_many(iid: str, events: Sequence[dict], *, received_at: Any,
                 db: store.Db = None) -> int:
        """Store the agent's events (the wire's ``seq, at, kind, from, to,
        method, data_file, detail``; the column names ``agent_seq``,
        ``from_state``, ``to_state`` are read too). A seq already stored for
        ``iid`` is ignored: the first copy stays. Returns the highest seq of
        ``events`` (each one is now stored), or for no events the instrument's
        highest stored seq (0 if none). A malformed event (seq not a whole
        number >= 0; no ``at`` or ``kind``; an aware or unreadable ``at``; a
        text field that is not text) raises ``ValueError`` and nothing is stored."""
        received = _utc(received_at)
        rows = []
        for i, e in enumerate(events):
            if not isinstance(e, dict):
                raise ValueError(f"event {i} is not an object")
            seq = e["seq"] if "seq" in e else e.get("agent_seq")
            if not _whole(seq) or seq < 0:
                raise ValueError(f"event {i}: seq must be a whole number >= 0")
            kind, at = e.get("kind"), e.get("at")
            if not isinstance(kind, str) or not kind:
                raise ValueError(f"event {i}: kind is required")
            if at is None:
                raise ValueError(f"event {i}: at is required")
            texts = []
            for wire, column in _TIMELINE_TEXT:
                value = e[wire] if wire in e else e.get(column)
                if value is not None and not isinstance(value, str):
                    raise ValueError(f"event {i}: {wire} must be text")
                texts.append(value)
            rows.append((iid, seq, _local(at), kind, *texts, received))
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            conn.executemany(_TIMELINE_INSERT, rows)
            if rows:
                return max(r[1] for r in rows)
            r = conn.execute("SELECT MAX(agent_seq) FROM cs_timeline WHERE instrument_id=?",
                             (iid,)).fetchone()
            return int(r[0] or 0)

    @staticmethod
    def list_for(iid: str, *, since: Any = None, limit: int = 500,
                 db: store.Db = None) -> list[dict]:
        """The newest ``limit`` events at or after ``since`` (instrument clock),
        oldest first."""
        sql, args = "SELECT * FROM cs_timeline WHERE instrument_id=?", [iid]
        if since is not None:
            sql += " AND at >= ?"
            args.append(_local(since))
        with store.connection(db) as conn:
            rows = store._rows(conn.execute(sql + " ORDER BY at DESC, agent_seq DESC LIMIT ?",
                                            [*args, _limit(limit, 5000)]))
        rows.reverse()
        return rows

    @staticmethod
    def stats(iid: str, *, db: store.Db = None) -> dict:
        """``{"days", "runs_started", "runs_ended", "first_at", "last_at"}``:
        days = distinct dates of ``at``; a run start is a ``state`` event into
        ``RUN``, a run end a ``state`` event out of ``RUN`` (ChemStation's
        ACQSTATUS$, any case)."""
        with store.connection(db) as conn:
            r = conn.execute(
                "SELECT COUNT(DISTINCT substr(at, 1, 10)), "
                "SUM(CASE WHEN kind='state' AND upper(to_state)='RUN' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN kind='state' AND upper(from_state)='RUN' THEN 1 ELSE 0 END), "
                "MIN(at), MAX(at) FROM cs_timeline WHERE instrument_id=?", (iid,)).fetchone()
        return {"days": int(r[0] or 0), "runs_started": int(r[1] or 0),
                "runs_ended": int(r[2] or 0), "first_at": r[3], "last_at": r[4]}

    @staticmethod
    def prune(*, older_than: Any, db: store.Db = None) -> int:
        """Delete events the hub received before ``older_than`` (UTC); returns how many."""
        cutoff = _utc(older_than)
        with store._writing(db) as conn:
            return conn.execute("DELETE FROM cs_timeline WHERE received_at < ?",
                                (cutoff,)).rowcount
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (76 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.timeline" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S13: `inventory` and `checklist`

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write).

```python
# ── inventory and checklist ─────────────────────────────────────────────────

def test_inventory_replace_and_names(db):
    cs_store.inventory.replace("gc2", ["SIMDISB.M", "AF26.M", "SIMDISB.M"], seen_at=T0, db=db)
    assert cs_store.inventory.names("gc2", db=db) == {"SIMDISB.M", "AF26.M"}
    cs_store.inventory.replace("gc2", ["NEW.M"], seen_at=T1, db=db)
    assert cs_store.inventory.names("gc2", db=db) == {"NEW.M"}
    with store.connection(db) as conn:
        assert [tuple(r) for r in conn.execute(
            "SELECT instrument_id, name, seen_at FROM cs_inventory")] == [("gc2", "NEW.M", T1)]
    cs_store.inventory.replace("gc2", [], seen_at=T2, db=db)
    assert cs_store.inventory.names("gc2", db=db) == set()
    assert cs_store.inventory.names("gc1", db=db) == set()


def test_inventory_refusals_change_nothing(db):
    cs_store.inventory.replace("gc2", ["A.M"], seen_at=T0, db=db)
    with pytest.raises(ValueError):
        cs_store.inventory.replace("gc2", ["B.M", None], seen_at=T1, db=db)
    with pytest.raises(ValueError):
        cs_store.inventory.replace("gc2", ["B.M", ""], seen_at=T1, db=db)
    with pytest.raises(KeyError):
        cs_store.inventory.replace("gc9", ["B.M"], seen_at=T1, db=db)
    assert cs_store.inventory.names("gc2", db=db) == {"A.M"}


def test_checklist_ticks_and_unticks(db):
    ck = cs_store.checklist
    assert ck.get("gc2", db=db) == {}
    ck.set("gc2", 7, done=True, by="Ryan C (10.0.0.5)", at=T0, note="matches the logbook", db=db)
    ck.set("gc2", 9, done=True, by="Ryan C (10.0.0.5)", at="2026-11-01T10:01:00Z", db=db)
    assert ck.get("gc2", db=db) == {
        7: {"done_by": "Ryan C (10.0.0.5)", "done_at": T0, "note": "matches the logbook"},
        9: {"done_by": "Ryan C (10.0.0.5)", "done_at": T1, "note": None}}
    ck.set("gc2", 7, done=True, by="Sam K (10.0.0.6)", at=T2, db=db)     # ticked again: newest wins
    assert ck.get("gc2", db=db)[7] == {"done_by": "Sam K (10.0.0.6)", "done_at": T2, "note": None}
    ck.set("gc2", 9, done=False, by="Sam K (10.0.0.6)", at=T2, db=db)
    assert list(ck.get("gc2", db=db)) == [7]
    ck.set("gc2", 9, done=False, by="Sam K (10.0.0.6)", at=T2, db=db)    # already unticked: fine
    assert ck.get("gc1", db=db) == {}


@pytest.mark.parametrize("item", ["7", True, 0, 7.0])
def test_checklist_refuses_an_item_that_is_not_a_whole_number(db, item):
    with pytest.raises(ValueError):
        cs_store.checklist.set("gc2", item, done=True, by="x", at=T0, db=db)
    assert cs_store.checklist.get("gc2", db=db) == {}


def test_checklist_unknown_instrument(db):
    with pytest.raises(KeyError):
        cs_store.checklist.set("gc9", 7, done=True, by="x", at=T0, db=db)


def _case_inventory_replace(db):
    return lambda conn: cs_store.inventory.replace("gc2", ["A.M"], seen_at=T1, db=conn)


def _case_checklist_set(db):
    return lambda conn: cs_store.checklist.set("gc2", 7, done=True, by="R", at=T1, db=conn)


JOIN_CASES.update({
    "inventory.replace": _case_inventory_replace,
    "checklist.set": _case_checklist_set,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 11 tests: `AttributeError: module 'cs_store' has no attribute 'inventory'` / `'checklist'`, and the join-case guard.

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, two blank lines after what is there:

```python
# ── the PC's method list and the manual setup ticks ─────────────────────────

class inventory:  # noqa: N801
    """The method names on the GC PC, replaced whole by each upload."""

    @staticmethod
    def replace(iid: str, names: Iterable[str], *, seen_at: Any, db: store.Db = None) -> None:
        seen = _utc(seen_at)
        listed = list(names)
        if not all(isinstance(n, str) and n for n in listed):
            raise ValueError("method names must be non-empty text")
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            conn.execute("DELETE FROM cs_inventory WHERE instrument_id=?", (iid,))
            conn.executemany("INSERT OR IGNORE INTO cs_inventory(instrument_id, name, seen_at) "
                             "VALUES (?, ?, ?)", [(iid, n, seen) for n in listed])

    @staticmethod
    def names(iid: str, *, db: store.Db = None) -> set[str]:
        with store.connection(db) as conn:
            return {r[0] for r in conn.execute(
                "SELECT name FROM cs_inventory WHERE instrument_id=?", (iid,))}


class checklist:  # noqa: N801
    """The run setup items a person ticks (spec §14: 7 and 9). A ticked item
    has a row; unticking deletes it."""

    @staticmethod
    def set(iid: str, item: int, *, done: bool, by: Optional[str], at: Any,
            note: Optional[str] = None, db: store.Db = None) -> None:
        if not _whole(item) or item < 1:
            raise ValueError("item must be a whole number from 1")
        at = _utc(at)
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            if done:
                conn.execute("INSERT INTO cs_checklist(instrument_id, item, done_by, done_at, note) "
                             "VALUES (?, ?, ?, ?, ?) ON CONFLICT(instrument_id, item) DO UPDATE "
                             "SET done_by=excluded.done_by, done_at=excluded.done_at, "
                             "note=excluded.note", (iid, item, by, at, note))
            else:
                conn.execute("DELETE FROM cs_checklist WHERE instrument_id=? AND item=?",
                             (iid, item))

    @staticmethod
    def get(iid: str, *, db: store.Db = None) -> dict[int, dict]:
        """``{item: {"done_by", "done_at", "note"}}`` for the ticked items."""
        with store.connection(db) as conn:
            return {r[0]: {"done_by": r[1], "done_at": r[2], "note": r[3]}
                    for r in conn.execute("SELECT item, done_by, done_at, note FROM cs_checklist "
                                          "WHERE instrument_id=? ORDER BY item", (iid,))}
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (86 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.inventory and cs_store.checklist" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task S14: `outbox`

**Files:**
- Modify: `cs_store.py`
- Modify: `tests/chemstation/test_cs_store.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/chemstation/test_cs_store.py`, two blank lines after what is there, with its `JOIN_CASES` entries (one per write).

```python
# ── outbox ──────────────────────────────────────────────────────────────────

def _alert(db, *, at=T0, iid="gc2", event="qc-failed", dedupe_key=None):
    return cs_store.outbox.add(at=at, iid=iid, event=event, title="GC-2: QC failed, sequence held",
                               body="90% read 329.1 (limits 331.5-338.3).", priority="urgent",
                               click="https://gc.example.test/instruments/gc2/run",
                               dedupe_key=dedupe_key, db=db)


def _outbox_rows(db) -> dict:
    with store.connection(db) as conn:
        return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM alert_outbox")}


def test_outbox_add_and_due(db):
    a = _alert(db, at=T0)
    b = _alert(db, at=T1, iid=None, event="test", dedupe_key="qc-late:5")
    assert _alert(db, at=T2, dedupe_key="qc-late:5") is None             # sent at most once
    due = cs_store.outbox.due(now=T1, db=db)
    assert [r["id"] for r in due] == [a, b]
    assert (due[0]["state"], due[0]["tries"], due[0]["next_try_at"], due[0]["instrument_id"]) == (
        "pending", 0, T0, "gc2")
    assert (due[1]["instrument_id"], due[1]["dedupe_key"]) == (None, "qc-late:5")
    assert [r["id"] for r in cs_store.outbox.due(now=T0, db=db)] == [a]
    assert len(cs_store.outbox.due(now=T5, limit=1, db=db)) == 1
    assert len(_outbox_rows(db)) == 2


def test_outbox_add_refusals(db):
    with pytest.raises(KeyError):
        _alert(db, iid="gc9")
    with pytest.raises(sqlite3.IntegrityError):                           # never dropped silently
        cs_store.outbox.add(at=T0, iid="gc2", event="qc-failed", title=None, body="b",
                            priority="urgent", click=None, db=db)
    with pytest.raises(ValueError):
        _alert(db, at="2026-11-01T10:00:00")                              # naive
    assert _outbox_rows(db) == {}


def test_outbox_sent_retry_and_failed(db):
    a, b, c = _alert(db), _alert(db), _alert(db)
    cs_store.outbox.sent(a, at=T1, db=db)
    cs_store.outbox.retry(b, next_try_at=T5, error="ntfy answered 502", db=db)
    cs_store.outbox.failed(c, error="ntfy answered 401", db=db)
    rows = _outbox_rows(db)
    assert (rows[a]["state"], rows[a]["sent_at"], rows[a]["tries"]) == ("sent", T1, 0)
    assert (rows[b]["state"], rows[b]["next_try_at"], rows[b]["tries"], rows[b]["error"]) == (
        "pending", T5, 1, "ntfy answered 502")
    assert (rows[c]["state"], rows[c]["tries"], rows[c]["error"]) == ("failed", 1, "ntfy answered 401")
    assert cs_store.outbox.due(now=T2, db=db) == []
    assert [r["id"] for r in cs_store.outbox.due(now=T5, db=db)] == [b]
    cs_store.outbox.retry(b, next_try_at=T5, error="again", db=db)
    assert _outbox_rows(db)[b]["tries"] == 2
    with pytest.raises(KeyError):
        cs_store.outbox.sent(999, at=T1, db=db)
    with pytest.raises(KeyError):
        cs_store.outbox.retry(999, next_try_at=T5, error="e", db=db)
    with pytest.raises(KeyError):
        cs_store.outbox.failed(999, error="e", db=db)


def _case_outbox_add(db):
    return lambda conn: _alert(conn, dedupe_key="qc-late:9")


def _case_outbox_sent(db):
    a = _alert(db)
    return lambda conn: cs_store.outbox.sent(a, at=T1, db=conn)


def _case_outbox_retry(db):
    a = _alert(db)
    return lambda conn: cs_store.outbox.retry(a, next_try_at=T5, error="e", db=conn)


def _case_outbox_failed(db):
    a = _alert(db)
    return lambda conn: cs_store.outbox.failed(a, error="e", db=conn)


JOIN_CASES.update({
    "outbox.add": _case_outbox_add,
    "outbox.sent": _case_outbox_sent,
    "outbox.retry": _case_outbox_retry,
    "outbox.failed": _case_outbox_failed,
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: FAIL, 8 tests: `AttributeError: module 'cs_store' has no attribute 'outbox'`, and the join-case guard.

- [ ] **Step 3: Write minimal implementation**

Append to the end of `cs_store.py`, two blank lines after what is there:

```python
# ── the ntfy outbox ─────────────────────────────────────────────────────────

class outbox:  # noqa: N801
    """Alerts waiting for ntfy (``OUTBOX_STATES``). ``tries`` counts failed
    attempts: ``retry`` and ``failed`` add one, ``sent`` does not."""

    @staticmethod
    def add(*, at: Any, iid: Optional[str], event: str, title: str, body: str, priority: str,
            click: Optional[str], dedupe_key: Optional[str] = None,
            db: store.Db = None) -> Optional[int]:
        """Queue an alert, due at once; None (nothing written) when
        ``dedupe_key`` was used before. Checked in the same transaction as the
        INSERT, which is a plain one: a NULL title or body raises, never vanishes."""
        at = _utc(at)
        with store._writing(db) as conn:
            if iid is not None:
                _require_instrument(conn, iid)
            if dedupe_key is not None and conn.execute(
                    "SELECT 1 FROM alert_outbox WHERE dedupe_key=?", (dedupe_key,)).fetchone():
                return None
            cur = conn.execute(
                "INSERT INTO alert_outbox(at, instrument_id, event, title, body, priority, click, "
                "dedupe_key, state, tries, next_try_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?)",
                (at, iid, event, title, body, priority, click, dedupe_key, at))
            return int(cur.lastrowid)

    @staticmethod
    def due(*, now: Any, limit: int = 20, db: store.Db = None) -> list[dict]:
        """``pending`` alerts whose ``next_try_at`` is at or before ``now``, soonest first."""
        with store.connection(db) as conn:
            return store._rows(conn.execute(
                "SELECT * FROM alert_outbox WHERE state='pending' AND next_try_at <= ? "
                "ORDER BY next_try_at, id LIMIT ?", (_utc(now), _limit(limit, 500))))

    @staticmethod
    def sent(alert_id: int, *, at: Any, db: store.Db = None) -> None:
        at = _utc(at)
        with store._writing(db) as conn:
            _update_one(conn, "alert_outbox", alert_id, "state='sent', sent_at=?", [at], "alert")

    @staticmethod
    def retry(alert_id: int, *, next_try_at: Any, error: str, db: store.Db = None) -> None:
        nxt = _utc(next_try_at)
        with store._writing(db) as conn:
            _update_one(conn, "alert_outbox", alert_id, "tries=tries+1, next_try_at=?, error=?",
                        [nxt, error], "alert")

    @staticmethod
    def failed(alert_id: int, *, error: str, db: store.Db = None) -> None:
        with store._writing(db) as conn:
            _update_one(conn, "alert_outbox", alert_id, "state='failed', tries=tries+1, error=?",
                        [error], "alert")
```

- [ ] **Step 4: Run to verify it passes**

Run: `set -o pipefail; python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q`
Expected: PASS (93 tests).

- [ ] **Step 5: Commit**

```bash
git add cs_store.py tests/chemstation/test_cs_store.py
git commit -m "v9 S: cs_store.outbox (the ntfy alert outbox)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Lane S done when

All of these pass, each gated on pytest's own exit status:

```bash
set -o pipefail
python -m pytest -p no:cacheprovider tests/store -q
python -m pytest -p no:cacheprovider tests/chemstation/test_cs_store.py -q
python -m pytest -p no:cacheprovider tests/test_purge.py tests/test_purge_recovery.py tests/test_purge_boot.py -q
python -m pytest -p no:cacheprovider tests -q -x
git grep -n "import cs_settings" -- cs_store.py    # exactly two lines, both indented (inside cs_instrument.get and set_settings)
```

and `git status` shows nothing uncommitted. Then the lane critic (below), fixes with a test first, and the merge into `feat/chemstation-bridge`.

## Critic brief

A blind reviewer gets this lane's diff, master §2 and §4 and spec §6/§8–§11, and should try to break: (1) **the migration**: is the v5 step byte-for-byte master §2 (the lease columns included), additive only, and does a real v8.3.0-written v4 file come out identical to a fresh v5 database; can a database claiming v5 but missing a table start; (2) **the partial unique indexes**: a second draft, a second starting/running/paused sequence, a reused `data_file`, a reused `dedupe_key`, a duplicate `(instrument_id, agent_seq)` or `(sample_id, revision)`, through `cs_store` and through raw SQL; (3) **transactions**: does every write join a caller's `write_txn(conn)` and roll back with it (`JOIN_CASES` plus the AST guard; try adding a write that opens its own connection), and does any read open a second connection inside a write transaction; (4) **time strings**: mix `T`/space local forms, `Z`/`+00:00`/microsecond UTC forms and naive UTC stamps through `take_next`, `expire`, `due`, `prune`, `latest_first`, `last_pass` and `timeline.list_for`, and the `expires_at == now` boundary; (5) **ordering**: an abort jumping the queue, `move` with ended/running/removed runs, duplicates and strings, `insert` at 1, mid and past the end, `replace_all` on a non-draft; (6) **`timeline.add_many`**: dupes with different content, a malformed event mid-batch, an empty batch, an agent whose seq restarted at 1; (7) **`outbox.add`**: dedupe under concurrency (two threads, one key), a NULL title; (8) **purge**: a sample with a verdict and a linked run (run kept, `sample_id` NULL, verdict gone), a crash inside the transaction (both back), `scope=backfill` where a run names a kept sample, the counts in `preview` vs what changed, and v8.3.0's purge refusing a v5 database; (9) **the frozen store**: byte-equal to the tag, and v8.3.0's `instruments.upsert` never clobbering the v5 columns; (10) **the lazy `cs_settings` import**: `cs_store` importable with numpy and netCDF4 absent, and nothing else in it reaching for lane P.
