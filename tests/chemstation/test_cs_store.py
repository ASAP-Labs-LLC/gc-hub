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
