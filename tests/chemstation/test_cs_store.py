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
                   "cs_requests", "sequences", "sequence_runs", "qc_verdicts", "alert_outbox",
                   "vetting_approvals")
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
    assert cs_store.REQUEST_OPS == ("wake", "load-method", "abort", "read-table",
                                    "write-test-table", "run-test", "abort-test",
                                    "restore-table", "clear-kept-table",  # v9.4/v10.2.1: phase 0 from the hub
                                    "macro-check", "install-macro",    # v9.5: the macro
                                    "empty-table", "put-table-back",   # v9.5.2: someone's table
                                    "write-table")                     # v10.5: send table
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
    cs_store.outbox.retry(b, next_try_at=T5, error="the push service answered HTTP 502", db=db)
    cs_store.outbox.failed(c, error="the push service answered HTTP 401", db=db)
    rows = _outbox_rows(db)
    assert (rows[a]["state"], rows[a]["sent_at"], rows[a]["tries"]) == ("sent", T1, 0)
    assert (rows[b]["state"], rows[b]["next_try_at"], rows[b]["tries"], rows[b]["error"]) == (
        "pending", T5, 1, "the push service answered HTTP 502")
    assert (rows[c]["state"], rows[c]["tries"], rows[c]["error"]) == (
        "failed", 1, "the push service answered HTTP 401")
    assert {rows[x]["devices"] for x in (a, b, c)} == {None}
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


def test_outbox_keeps_each_devices_outcome(db):
    """v9.3: ``devices`` (each device's outcome for the alert) is written by
    ``sent``/``retry``/``failed`` when given, and left alone when not."""
    a, b, c = _alert(db), _alert(db), _alert(db)
    cs_store.outbox.retry(a, next_try_at=T5, error="e", devices={"1": "retry", "2": "sent"}, db=db)
    cs_store.outbox.sent(a, at=T1, devices={"1": "sent", "2": "sent"}, db=db)
    cs_store.outbox.failed(b, error="e", devices={"3": "gone"}, db=db)
    cs_store.outbox.retry(c, next_try_at=T5, error="e", devices={"4": "retry"}, db=db)
    cs_store.outbox.retry(c, next_try_at=T5, error="e", db=db)
    rows = _outbox_rows(db)
    assert json.loads(rows[a]["devices"]) == {"1": "sent", "2": "sent"}
    assert json.loads(rows[b]["devices"]) == {"3": "gone"}
    assert json.loads(rows[c]["devices"]) == {"4": "retry"}
    assert cs_store.outbox.devices(rows[a]) == {"1": "sent", "2": "sent"}
    cs_store.outbox.set_devices(c, {"4": "sent"}, db=db)          # mid-row: nothing else changes
    row = _outbox_rows(db)[c]
    assert json.loads(row["devices"]) == {"4": "sent"} and (row["state"], row["tries"]) == ("pending", 2)
    with pytest.raises(KeyError):
        cs_store.outbox.set_devices(999, {}, db=db)
    assert cs_store.outbox.devices({"devices": None}) is None
    assert cs_store.outbox.devices({"devices": "not json"}) is None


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


def _case_outbox_set_devices(db):
    a = _alert(db)
    return lambda conn: cs_store.outbox.set_devices(a, {"1": "sent"}, db=conn)


JOIN_CASES.update({
    "outbox.add": _case_outbox_add,
    "outbox.sent": _case_outbox_sent,
    "outbox.retry": _case_outbox_retry,
    "outbox.failed": _case_outbox_failed,
    "outbox.set_devices": _case_outbox_set_devices,
})


# ── review fixes: a missing stamp raises, never stores nothing ──────────────

def test_timeline_add_many_without_received_at_raises_and_stores_nothing(db):
    ev = [{"seq": 1, "at": "2026-11-01 09:00:00", "kind": "state"}]
    with pytest.raises(ValueError):
        cs_store.timeline.add_many("gc2", ev, received_at=None, db=db)
    with pytest.raises(ValueError):
        cs_store.timeline.add_many("gc2", [], received_at=None, db=db)
    assert cs_store.timeline.list_for("gc2", db=db) == []


def test_timeline_add_many_ignores_only_the_duplicate_seq(db):
    ev = {"seq": 1, "at": "2026-11-01 09:00:00", "kind": "state"}
    cs_store.timeline.add_many("gc2", [ev], received_at=T0, db=db)
    again = dict(ev, kind="other")
    assert cs_store.timeline.add_many("gc2", [again, dict(ev, seq=2)], received_at=T1, db=db) == 2
    assert [(e["agent_seq"], e["kind"]) for e in cs_store.timeline.list_for("gc2", db=db)] \
        == [(1, "state"), (2, "state")]
    assert "OR IGNORE" not in cs_store._TIMELINE_INSERT.upper()


def test_inventory_replace_without_seen_at_raises_and_keeps_the_list(db):
    cs_store.inventory.replace("gc2", ["A.M"], seen_at=T0, db=db)
    with pytest.raises(ValueError):
        cs_store.inventory.replace("gc2", ["B.M"], seen_at=None, db=db)
    assert cs_store.inventory.names("gc2", db=db) == {"A.M"}


def test_inventory_replace_refuses_a_bare_string(db):
    cs_store.inventory.replace("gc2", ["A.M"], seen_at=T0, db=db)
    with pytest.raises(ValueError):
        cs_store.inventory.replace("gc2", "SIMDISB.M", seen_at=T1, db=db)   # not its letters
    assert cs_store.inventory.names("gc2", db=db) == {"A.M"}


def test_runs_refuse_a_kind_outside_run_kinds(db):
    assert cs_store.RUN_KINDS == ("sample", "test", "qc", "blank", "cal")
    seq, _ = _draft_with(db, [{"name": "B", "kind": "blank"}])
    with pytest.raises(ValueError):
        cs_store.runs.insert(seq, [{"name": "X", "kind": "bogus"}], at_position=1, db=db)
    with pytest.raises(ValueError):
        cs_store.runs.replace_all(seq, [{"name": "X", "kind": "bogus"}], db=db)
    assert [r["name"] for r in cs_store.runs.list_for(seq, db=db)] == ["B"]
    for kind in cs_store.RUN_KINDS:
        cs_store.runs.insert(seq, [{"name": kind, "kind": kind}], at_position=1, db=db)


def test_outbox_add_dedupes_in_the_insert_itself(db):
    import inspect
    src = inspect.getsource(cs_store.outbox.add)
    assert "ON CONFLICT(dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING" in src
    first = _alert(db, dedupe_key="k1")
    assert first is not None and _alert(db, dedupe_key="k1") is None
    assert _alert(db) is not None and _alert(db) is not None          # no key: never deduped
    assert len(_outbox_rows(db)) == 3
    with pytest.raises(sqlite3.IntegrityError):                       # a bad row still raises
        cs_store.outbox.add(at=T0, iid="gc2", event="e", title="t", body=None,
                            priority="urgent", click=None, dedupe_key="k2", db=db)


def test_sequence_and_run_updates_normalise_every_at_field(db):
    from datetime import datetime, timedelta, timezone
    seq, ids = _draft_with(db, [{"name": "B", "kind": "blank"}])
    plus2 = timezone(timedelta(hours=2))
    cs_store.sequences.update(seq, started_at="2026-11-01T12:00:00+02:00",
                              ended_at=datetime(2026, 11, 1, 12, 5, tzinfo=plus2),
                              paused_at="2026-11-01T10:00:00Z", first_ask_at=None,
                              lease_expires_at="2026-11-01T10:06:00+00:00",
                              updated_at="2026-11-01T10:07:00Z", db=db)
    s = cs_store.sequences.get(seq, db=db)
    assert (s["started_at"], s["ended_at"], s["paused_at"], s["first_ask_at"],
            s["lease_expires_at"], s["updated_at"]) == (
        T0, "2026-11-01T10:05:00.000000+00:00", T0, None, T0[:15] + "6:00.000000+00:00",
        "2026-11-01T10:07:00.000000+00:00")
    cs_store.runs.update(ids[0], started_at="2026-11-01T12:00:00+02:00",
                         ended_at=datetime(2026, 11, 1, 10, 1, tzinfo=timezone.utc),
                         leased_at="2026-11-01T10:02:00Z", updated_at="2026-11-01T10:03:00Z",
                         db=db)
    r = cs_store.runs.get(ids[0], db=db)
    assert (r["started_at"], r["ended_at"], r["leased_at"], r["updated_at"]) == (T0, T1, T2, T3)
    for bad in ("2026-11-01T10:00:00", datetime(2026, 11, 1, 10), "not a time"):   # never as given
        with pytest.raises(ValueError):
            cs_store.sequences.update(seq, started_at=bad, db=db)
        with pytest.raises(ValueError):
            cs_store.runs.update(ids[0], ended_at=bad, db=db)
    assert cs_store.runs.get(ids[0], db=db)["ended_at"] == T1


# ── vetting (lane W, spec §23) ──────────────────────────────────────────────

def _case_vetting_turn_on(db):
    return lambda conn: cs_store.vetting.turn_on("gc2", since=T0, by="LEM check",
                                                 reason="LEM stopped reading this GC.", db=conn)


def _case_vetting_turn_off(db):
    cs_store.vetting.turn_on("gc2", since=T0, by="Ryan C", reason="down", db=db)
    return lambda conn: cs_store.vetting.turn_off("gc2", at=T1, db=conn)


def _case_vetting_add_approval(db):
    return lambda conn: cs_store.vetting.add_approval(
        iid="gc2", at=T1, by="Ryan C", comment="checked", sample_ids=[1], qc_sample_id=None,
        qc_outcome=None, qc_overridden=False, db=conn)


JOIN_CASES.update({
    "vetting.turn_on": _case_vetting_turn_on,
    "vetting.turn_off": _case_vetting_turn_off,
    "vetting.add_approval": _case_vetting_add_approval,
})


def test_vetting_on_and_off(db):
    assert cs_store.vetting.get("gc2", db=db)["on"] is False
    assert cs_store.vetting.turn_on("gc2", since="2026-11-01T10:00:00Z", by="Ryan C",
                                    reason="down", db=db) is True
    assert cs_store.vetting.get("gc2", db=db) == {"on": True, "since": T0, "by": "Ryan C",
                                                  "reason": "down", "ended_at": None}
    assert cs_store.vetting.turn_on("gc2", since=T1, by="x", reason="y", db=db) is False
    assert cs_store.vetting.on_ids(db=db) == {"gc2"}
    assert cs_store.vetting.turn_off("gc2", at=T2, db=db) is True
    assert cs_store.vetting.get("gc2", db=db) == {"on": False, "since": None, "by": None,
                                                  "reason": None, "ended_at": T2}
    assert cs_store.vetting.turn_off("gc2", at=T3, db=db) is False
    assert cs_store.vetting.get("gc9", db=db) is None
    with pytest.raises(KeyError):
        cs_store.vetting.turn_on("gc9", since=T0, by="x", reason="y", db=db)
    with pytest.raises(ValueError):                                     # naive: refused
        cs_store.vetting.turn_on("gc2", since="2026-11-01T10:00:00", by="x", reason="y", db=db)


def test_mark_vetted_touches_only_held_unapproved_samples(db):
    held, plain, done = _sample(db, "A"), _sample(db, "B"), _sample(db, "C")
    with store.connection(db) as conn:
        with store.write_txn(conn):
            cs_store.vetting.hold(held, db=conn)
            cs_store.vetting.hold(done, db=conn)
            assert cs_store.vetting.mark_vetted([done], at=T0, by="Ann", approval_id=1,
                                                db=conn) == 1
            assert cs_store.vetting.mark_vetted([held, plain, done], at=T1, by="Ryan C",
                                                approval_id=2, db=conn) == 1
    rows = {s: store.samples.get(s, db=db) for s in (held, plain, done)}
    assert (rows[held]["vetted_by"], rows[held]["vetting_approval_id"]) == ("Ryan C", 2)
    assert rows[plain]["vetted_at"] is None and rows[plain]["vetting_hold"] == 0
    assert (rows[done]["vetted_by"], rows[done]["vetted_at"]) == ("Ann", T0)
    with store.connection(db) as conn:
        with pytest.raises(RuntimeError):
            cs_store.vetting.mark_vetted([held], at=T1, by="x", approval_id=3, db=conn)
