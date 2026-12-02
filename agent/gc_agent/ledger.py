"""``ledger.db`` (stdlib sqlite3): which CDF versions were sent, rejected or
are queued, plus a small key/value table (``results_seq``).

A file version is keyed by (path, size, mtime_ns), where the path is compared
as ``normcase(normpath(path))`` (``pkey``) so re-picking the watch folder with
another spelling (or case, on Windows) does not queue everything again. The
original spelling is kept in ``path`` for opening the file. A changed file is
a new version and is queued again; identical bytes already sent are never
uploaded twice (see ``sent_with_sha``).

Every known key is also held in memory, so a poll with no changes does no SQL.
The in-memory set changes only after a transaction commits.

Schema versions (``PRAGMA user_version``): 0/1 = the first layout (no
``pkey``; primary key on the raw path), 2 = current. Opening an older file
migrates it in one transaction; a newer one is used as is (changes are
additive).

The ChemStation bridge's tables (cs_outbox, cs_runs) are created by the same
CREATE ... IF NOT EXISTS script on every open, so an older ledger.db gains
them and an older agent ignores them.
"""
from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import threading
from collections import namedtuple

from . import util

log = logging.getLogger("gc_agent.ledger")

Entry = namedtuple("Entry", "path size mtime_ns sha256 state reason sample_id updated_at")

_FILES_TABLE = """
CREATE TABLE IF NOT EXISTS %s (
    pkey       TEXT    NOT NULL,
    path       TEXT    NOT NULL,
    size       INTEGER NOT NULL,
    mtime_ns   INTEGER NOT NULL,
    sha256     TEXT,
    state      TEXT    NOT NULL CHECK (state IN ('queued', 'sent', 'rejected')),
    reason     TEXT,
    sample_id  INTEGER,
    first_seen TEXT,
    updated_at TEXT,
    PRIMARY KEY (pkey, size, mtime_ns)
);
"""
_SCHEMA = (_FILES_TABLE % "files") + """
CREATE INDEX IF NOT EXISTS files_state ON files (state, mtime_ns);
CREATE INDEX IF NOT EXISTS files_sha ON files (sha256);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS cs_outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT    NOT NULL CHECK (kind IN ('event', 'run', 'control', 'inventory')),
    path       TEXT    NOT NULL,
    body       TEXT    NOT NULL,
    seq        INTEGER,
    created_at TEXT    NOT NULL,
    tries      INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS cs_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     INTEGER NOT NULL,
    seq_id     INTEGER NOT NULL,
    data_file  TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name       TEXT    NOT NULL,
    vial       INTEGER NOT NULL,
    method     TEXT    NOT NULL,
    kind       TEXT    NOT NULL,
    inst_name  TEXT    NOT NULL,
    phase      TEXT    NOT NULL,
    offline    INTEGER NOT NULL DEFAULT 0,
    aborted_by TEXT,
    created_ts REAL    NOT NULL,
    phase_ts   REAL    NOT NULL,
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS cs_runs_phase ON cs_runs (phase);
"""

SCHEMA_VERSION = 2
_COLS = "path, size, mtime_ns, sha256, state, reason, sample_id, updated_at"
_WHERE_KEY = "pkey=? AND size=? AND mtime_ns=?"


def norm(path):
    """The comparison form of a path (normpath; normcase on Windows)."""
    return os.path.normcase(os.path.normpath(path))


def _k(key):
    return (norm(key[0]), int(key[1]), int(key[2]))


class Ledger:
    def __init__(self, path):
        self.path = str(path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        with self._lock:
            self._migrate()
        self._known = set(self._db.execute("SELECT pkey, size, mtime_ns FROM files").fetchall())

    def _migrate(self):
        db = self._db
        version = db.execute("PRAGMA user_version").fetchone()[0]
        cols = [r[1] for r in db.execute("PRAGMA table_info(files)")]
        if cols and "pkey" not in cols:
            log.info("migrating ledger.db from schema %d to %d", version, SCHEMA_VERSION)
            db.create_function("gc_norm", 1, norm)
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(_FILES_TABLE % "files_v2")
                db.execute(
                    "INSERT OR IGNORE INTO files_v2 (pkey, path, size, mtime_ns, sha256, state,"
                    " reason, sample_id, first_seen, updated_at)"
                    " SELECT gc_norm(path), path, size, mtime_ns, sha256, state, reason,"
                    " sample_id, first_seen, updated_at FROM files")
                db.execute("DROP TABLE files")
                db.execute("ALTER TABLE files_v2 RENAME TO files")
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        with db:
            db.executescript(_SCHEMA)
        if version < SCHEMA_VERSION:
            db.execute("PRAGMA user_version = %d" % SCHEMA_VERSION)
            db.commit()

    def close(self):
        with self._lock:
            self._db.close()

    def _one(self, sql, args=()):
        with self._lock:
            row = self._db.execute(sql, args).fetchone()
        return Entry(*row) if row else None

    def _all(self, sql, args=()):
        with self._lock:
            return [Entry(*r) for r in self._db.execute(sql, args).fetchall()]

    def _exec(self, sql, args=()):
        with self._lock, self._db:
            return self._db.execute(sql, args).rowcount

    @contextlib.contextmanager
    def txn(self):
        """The connection under the ledger's lock, inside one transaction
        (committed on success, rolled back on an exception). Used by the
        ChemStation outbox and runs."""
        with self._lock:
            with self._db:
                yield self._db

    # ── files ────────────────────────────────────────────────────────────
    def known(self, path, size, mtime_ns):
        """In memory only: no SQL per file."""
        return _k((path, size, mtime_ns)) in self._known

    def add_queued(self, path, size, mtime_ns, sha256):
        self.add_queued_many([(path, size, mtime_ns, sha256)])

    def add_queued_many(self, items):
        """Queue several file versions in one transaction, dropping queued
        rows each one supersedes (same path, other size/mtime)."""
        if not items:
            return
        now = util.local_iso()
        added, dropped = [], []
        with self._lock:
            with self._db:
                for path, size, mtime_ns, sha in items:
                    k = _k((path, size, mtime_ns))
                    self._db.execute(
                        "INSERT OR IGNORE INTO files (pkey, path, size, mtime_ns, sha256, state,"
                        " first_seen, updated_at) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)",
                        (k[0], path, size, mtime_ns, sha, now, now))
                    stale = self._db.execute(
                        "SELECT pkey, size, mtime_ns FROM files WHERE pkey=? AND state='queued'"
                        " AND NOT (size=? AND mtime_ns=?)", k).fetchall()
                    for s in stale:
                        self._db.execute("DELETE FROM files WHERE " + _WHERE_KEY, s)
                        dropped.append(tuple(s))
                    added.append(k)
            # committed: only now does the in-memory set follow
            for s in dropped:
                self._known.discard(s)
            self._known.update(added)

    def drop_queued_for_path(self, path, keep):
        k = _k(keep)
        with self._lock:
            with self._db:
                stale = self._db.execute(
                    "SELECT pkey, size, mtime_ns FROM files WHERE pkey=? AND state='queued'"
                    " AND NOT (size=? AND mtime_ns=?)", (norm(path), k[1], k[2])).fetchall()
                for s in stale:
                    self._db.execute("DELETE FROM files WHERE " + _WHERE_KEY, s)
            for s in stale:
                self._known.discard(tuple(s))

    def forget(self, key):
        k = _k(key)
        with self._lock:
            self._exec("DELETE FROM files WHERE " + _WHERE_KEY, k)
            self._known.discard(k)

    def next_queued(self):
        return self._one("SELECT %s FROM files WHERE state='queued'"
                         " ORDER BY mtime_ns, path LIMIT 1" % _COLS)

    def sent_with_sha(self, sha256):
        if not sha256:
            return None
        return self._one("SELECT %s FROM files WHERE sha256=? AND state='sent' LIMIT 1" % _COLS,
                         (sha256,))

    def mark_sent(self, key, sample_id=None):
        self._exec("UPDATE files SET state='sent', reason=NULL, sample_id=?, updated_at=?"
                   " WHERE " + _WHERE_KEY, (sample_id, util.local_iso()) + _k(key))

    def mark_rejected(self, key, reason):
        self._exec("UPDATE files SET state='rejected', reason=?, updated_at=?"
                   " WHERE " + _WHERE_KEY, (str(reason), util.local_iso()) + _k(key))

    def requeue_rejected(self):
        return self._exec("UPDATE files SET state='queued', reason=NULL, updated_at=?"
                          " WHERE state='rejected'", (util.local_iso(),))

    def rejected(self):
        return self._all("SELECT %s FROM files WHERE state='rejected' ORDER BY mtime_ns" % _COLS)

    def last_sent(self):
        return self._one("SELECT %s FROM files WHERE state='sent'"
                         " ORDER BY updated_at DESC, rowid DESC LIMIT 1" % _COLS)

    def counts(self):
        out = {"queued": 0, "sent": 0, "rejected": 0}
        with self._lock:
            for state, n in self._db.execute("SELECT state, COUNT(*) FROM files GROUP BY state"):
                out[state] = n
        return out

    # ── kv ───────────────────────────────────────────────────────────────
    def get_kv(self, key, default=None):
        with self._lock:
            row = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_kv(self, key, value):
        self._exec("INSERT INTO kv (key, value) VALUES (?, ?)"
                   " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def results_seq(self):
        try:
            return int(self.get_kv("results_seq", "0"))
        except ValueError:
            return 0

    def set_results_seq(self, seq):
        self.set_kv("results_seq", int(seq))
