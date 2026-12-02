import sqlite3

import pytest

from gc_agent.ledger import SCHEMA_VERSION, Ledger


def _tables(db):
    return {r[0] for r in sqlite3.connect(str(db)).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def test_new_tables_and_schema_version_unchanged(tmp_path):
    db = tmp_path / "ledger.db"
    Ledger(db).close()
    assert {"files", "kv", "cs_outbox", "cs_runs"} <= _tables(db)
    cols = [r[1] for r in sqlite3.connect(str(db)).execute("PRAGMA table_info(cs_runs)")]
    assert cols == ["id", "run_id", "seq_id", "data_file", "name", "vial", "method", "kind",
                    "inst_name", "phase", "offline", "aborted_by", "created_ts", "phase_ts",
                    "created_at", "updated_at"]
    assert SCHEMA_VERSION == 2


def test_a_v8_ledger_gains_the_tables_and_keeps_its_rows(tmp_path):
    db = tmp_path / "ledger.db"
    lg = Ledger(db)
    lg.add_queued("a", 1, 1, "s")
    lg.close()
    con = sqlite3.connect(str(db))
    con.execute("DROP TABLE cs_outbox")
    con.execute("DROP TABLE cs_runs")
    con.commit()
    con.close()
    lg2 = Ledger(db)
    assert lg2.known("a", 1, 1)
    assert {"cs_outbox", "cs_runs"} <= _tables(db)


def test_txn_commits_and_rolls_back(tmp_path):
    lg = Ledger(tmp_path / "l.db")
    with lg.txn() as db:
        db.execute("INSERT INTO kv (key, value) VALUES ('a', '1')")
    assert lg.get_kv("a") == "1"
    with pytest.raises(RuntimeError):
        with lg.txn() as db:
            db.execute("INSERT INTO kv (key, value) VALUES ('b', '2')")
            raise RuntimeError("boom")
    assert lg.get_kv("b") is None


def test_data_file_is_unique_ignoring_case(tmp_path):
    lg = Ledger(tmp_path / "l.db")
    row = (1, 1, "GC2_R000001", "n", 1, "A.M", "sample", "GC2", "go", 0, 1.0, 1.0, "t", "t")
    sql = ("INSERT INTO cs_runs (run_id, seq_id, data_file, name, vial, method, kind, inst_name,"
           " phase, offline, created_ts, phase_ts, created_at, updated_at)"
           " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)")
    with lg.txn() as db:
        db.execute(sql, row)
    with pytest.raises(sqlite3.IntegrityError):
        with lg.txn() as db:
            db.execute(sql, (2,) + row[1:2] + ("gc2_r000001",) + row[3:])
