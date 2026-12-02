"""Durable reports (spec §4 outbox, master §5) and the runs the agent
started (cs_runs).

Outbox: events, run reports, control reports and the method inventory go
into ledger.db first and are sent oldest first (consecutive events in one
POST of at most 500). Answers: HTTP 200 with a JSON object delivered (any
other 2xx, or a redirect to a sign-in page, is not the hub taking it: kept
for a retry); 409 dropped (a stale attempt, or a control request cancelled
or expired); 400, 404 and 413 dropped with an error logged (the hub will
never take it; its run stays unsettled there, which holds the gate); 401,
403, 429, any 5xx, a timeout, a network error or a Cloudflare block keep the
item for a retry (5 s doubling to 300 s).
``on_try`` hears each attempt's class: "delivered", "unreachable" (network,
timeout, 5xx, Cloudflare block) or "answered" (any other status), which the
runner's offline lease needs (spec D17).

RunStore: one row per run started or held as a go, keyed by data_file: the
run in flight, and data_file -> run_id for X-GC-Run."""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse

from .. import util
from ..client import NetworkError, unreachable

log = logging.getLogger("gc_agent.chemstation.outbox")

PREFIX = "/api/agent/chemstation/"
EVENTS_PATH = PREFIX + "events"
INVENTORY_PATH = PREFIX + "inventory"
SEQ_KEY = "cs_event_seq"
EVENT_BATCH = 500
MAX_EVENT_ROWS = 10000
MAX_TEXT = 200
BACKOFF_START = 5
BACKOFF_MAX = 300
DROP_STATUSES = (400, 404, 409, 413)
EVENT_FIELDS = ("from", "to", "method", "data_file", "detail")


def _cap(v):
    return v[:MAX_TEXT] if isinstance(v, str) else v


def classify(resp):
    """'unreachable' (5xx, Cloudflare block), 'delivered' (HTTP 200 with a
    JSON object: the hub's own answer) or 'answered' (anything else)."""
    if unreachable(resp):
        return "unreachable"
    if resp.status == 200 and isinstance(resp.json, dict):
        return "delivered"
    return "answered"


class Outbox:
    def __init__(self, ledger, clock=time.time, on_try=None):
        self.ledger = ledger
        self.clock = clock
        self.on_try = on_try
        self.backoff = 0
        self.backoff_until = 0.0
        self.last_error = None
        self.last_try = None          # the class of deliver()'s latest try (None: no try)

    # ── queueing ──────────────────────────────────────────────────────────
    def add_events(self, events, db=None):
        """Number *events* (``at`` in clock seconds) and queue them, in one
        transaction (the caller's *db*, or a new one). Returns their seqs."""
        if not events:
            return []
        if db is None:
            with self.ledger.txn() as conn:
                return self._add_events(conn, events)
        return self._add_events(db, events)

    def _add_events(self, db, events):
        now = util.local_iso(self.clock())
        row = db.execute("SELECT value FROM kv WHERE key=?", (SEQ_KEY,)).fetchone()
        try:
            seq = int(row[0]) if row else 0
        except ValueError:
            seq = 0
        seqs = []
        for e in events:
            seq += 1
            body = {"seq": seq, "at": util.local_iso(e["at"]), "kind": e["kind"]}
            for k in EVENT_FIELDS:
                body[k] = _cap(e.get(k))
            db.execute("INSERT INTO cs_outbox (kind, path, body, seq, created_at)"
                       " VALUES ('event', ?, ?, ?, ?)", (EVENTS_PATH, json.dumps(body), seq, now))
            seqs.append(seq)
        db.execute("INSERT INTO kv (key, value) VALUES (?, ?)"
                   " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (SEQ_KEY, str(seq)))
        n = db.execute("SELECT COUNT(*) FROM cs_outbox WHERE kind='event'").fetchone()[0]
        if n > MAX_EVENT_ROWS:
            db.execute("DELETE FROM cs_outbox WHERE id IN (SELECT id FROM cs_outbox"
                       " WHERE kind='event' ORDER BY id LIMIT ?)", (n - MAX_EVENT_ROWS,))
            log.warning("ChemStation outbox over %d events: dropped the %d oldest",
                        MAX_EVENT_ROWS, n - MAX_EVENT_ROWS)
        return seqs

    def add_run_report(self, run_id, body, db=None):
        self._add("run", PREFIX + "runs/%d" % int(run_id), body, db)

    def add_control_report(self, request_id, body, db=None):
        self._add("control", PREFIX + "control/" + urllib.parse.quote(request_id, safe=""),
                  body, db)

    def add_inventory(self, methods):
        with self.ledger.txn() as db:
            db.execute("DELETE FROM cs_outbox WHERE kind='inventory'")
            self._insert(db, "inventory", INVENTORY_PATH, {"methods": list(methods)})

    def _add(self, kind, path, body, db):
        if db is None:
            with self.ledger.txn() as conn:
                self._insert(conn, kind, path, body)
        else:
            self._insert(db, kind, path, body)

    def _insert(self, db, kind, path, body):
        db.execute("INSERT INTO cs_outbox (kind, path, body, created_at) VALUES (?, ?, ?, ?)",
                   (kind, path, json.dumps(body), util.local_iso(self.clock())))

    def pending(self):
        with self.ledger.txn() as db:
            return db.execute("SELECT COUNT(*) FROM cs_outbox").fetchone()[0]

    def items(self):
        """[(kind, path, body)] oldest first (tests, the tray)."""
        with self.ledger.txn() as db:
            rows = db.execute("SELECT kind, path, body FROM cs_outbox ORDER BY id").fetchall()
        return [(k, p, json.loads(b)) for k, p, b in rows]

    # ── delivery ──────────────────────────────────────────────────────────
    def deliver(self, client, max_items=600, force=False):
        """Send queued items oldest first until none is left, one is kept for
        a retry, or *max_items* were tried. Returns how many are still queued.
        *force* skips the retry wait (the runner's offline lease checks the
        hub now)."""
        self.last_try = None
        if client is None:
            return self.pending()
        if not force and self.backoff and self.clock() < self.backoff_until:
            return self.pending()
        tried = 0
        while tried < max_items:
            batch = self._head()
            if not batch:
                break
            kind, path = batch[0][1], batch[0][2]
            body = {"events": [b for _i, _k, _p, b in batch]} if kind == "event" else batch[0][3]
            tried += len(batch)
            try:
                r = client.cs_post(path, body)
            except NetworkError as exc:
                self._note("unreachable")
                self._keep(batch, "network error: %s" % exc)
                break
            cls = classify(r)
            self._note(cls)
            if cls == "delivered" or r.status in DROP_STATUSES:
                if cls != "delivered":
                    level = logging.WARNING if r.status == 409 else logging.ERROR
                    log.log(level, "dropped the %s item for %s: HTTP %d %s", kind, path, r.status,
                            r.error_text())
                self._delete(batch)
                self.backoff = 0
                self.backoff_until = 0.0
                self.last_error = None
                continue
            self._keep(batch, "HTTP %d: %s" % (r.status, r.error_text()))
            break
        return self.pending()

    def _note(self, cls):
        self.last_try = cls
        if self.on_try is not None:
            try:
                self.on_try(cls)
            except Exception:
                log.exception("outbox on_try failed")

    def _head(self):
        with self.ledger.txn() as db:
            first = db.execute("SELECT id, kind, path, body FROM cs_outbox ORDER BY id LIMIT 1"
                               ).fetchone()
            if first is None:
                return []
            if first[1] != "event":
                return [(first[0], first[1], first[2], json.loads(first[3]))]
            rows = db.execute("SELECT id, kind, path, body FROM cs_outbox WHERE id >= ?"
                              " ORDER BY id LIMIT ?", (first[0], EVENT_BATCH)).fetchall()
        out = []
        for i, k, p, b in rows:
            if k != "event":
                break
            out.append((i, k, p, json.loads(b)))
        return out

    def _keep(self, batch, why):
        with self.ledger.txn() as db:
            db.executemany("UPDATE cs_outbox SET tries=tries+1, last_error=? WHERE id=?",
                           [(why[:200], b[0]) for b in batch])
        self.backoff = BACKOFF_START if not self.backoff else min(self.backoff * 2, BACKOFF_MAX)
        self.backoff_until = self.clock() + self.backoff
        if why != self.last_error:
            log.warning("the hub did not take the ChemStation reports (%s); retrying in %d s",
                        why, self.backoff)
        self.last_error = why

    def _delete(self, batch):
        with self.ledger.txn() as db:
            db.executemany("DELETE FROM cs_outbox WHERE id=?", [(b[0],) for b in batch])


IN_FLIGHT = ("go", "loading", "sending", "sent", "started", "running")
DONE = ("ended", "failed", "refused", "unknown")
KEEP_DAYS = 30
_RUN_COLS = ("id", "run_id", "seq_id", "data_file", "name", "vial", "method", "kind",
             "inst_name", "phase", "offline", "aborted_by", "created_ts", "phase_ts")


class RunStore:
    """cs_runs: every run this agent held a go for or started. Phases:
    go (held, waiting for ready), loading, sending (written right before the
    run command, so a crash after it is never taken for a run started at the
    PC), sent (run command sent), started (left STANDBY), running (RUN), then
    ended|failed|refused|unknown."""

    def __init__(self, ledger, clock=time.time):
        self.ledger = ledger
        self.clock = clock

    def begin(self, run, seq_id, offline=False):
        now = self.clock()
        stamp = util.local_iso(now)
        with self.ledger.txn() as db:
            db.execute("INSERT INTO cs_runs (run_id, seq_id, data_file, name, vial, method, kind,"
                       " inst_name, phase, offline, created_ts, phase_ts, created_at, updated_at)"
                       " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'go', ?, ?, ?, ?, ?)",
                       (run["id"], seq_id, run["data_file"], run["name"], run["vial"],
                        run["method"], run["kind"], run["instrument_name"], 1 if offline else 0,
                        now, now, stamp, stamp))

    def in_flight(self):
        marks = ",".join("?" * len(IN_FLIGHT))
        with self.ledger.txn() as db:
            row = db.execute("SELECT %s FROM cs_runs WHERE phase IN (%s) ORDER BY id DESC LIMIT 1"
                             % (", ".join(_RUN_COLS), marks), IN_FLIGHT).fetchone()
        if row is None:
            return None
        d = dict(zip(_RUN_COLS, row))
        d["offline"] = bool(d["offline"])
        return d

    def set_phase(self, data_file, phase, db=None):
        if phase not in IN_FLIGHT + DONE:
            raise ValueError("bad phase %r" % (phase,))
        now = self.clock()
        args = (phase, now, util.local_iso(now), data_file)
        sql = "UPDATE cs_runs SET phase=?, phase_ts=?, updated_at=? WHERE data_file=?"
        if db is None:
            with self.ledger.txn() as conn:
                conn.execute(sql, args)
        else:
            db.execute(sql, args)

    def mark_aborted(self, data_file, by):
        with self.ledger.txn() as db:
            db.execute("UPDATE cs_runs SET aborted_by=? WHERE data_file=?",
                       (str(by)[:100], data_file))

    def known_data_file(self, data_file):
        with self.ledger.txn() as db:
            return db.execute("SELECT 1 FROM cs_runs WHERE data_file=?",
                              (data_file,)).fetchone() is not None

    def run_for_cdf(self, path):
        """(run_id, folder) when the CDF's stem is a run's data file (folder
        None), or it sits in ``<data_file>.D`` (folder = that name); else None."""
        stem = os.path.splitext(os.path.basename(path))[0]
        parent = os.path.basename(os.path.dirname(path))
        cands = [(stem, None)]
        if len(parent) > 2 and parent[-2:].lower() == ".d":
            cands.append((parent[:-2], parent))
        with self.ledger.txn() as db:
            for name, folder in cands:
                row = db.execute("SELECT run_id FROM cs_runs WHERE data_file=?",
                                 (name,)).fetchone()
                if row is not None:
                    return row[0], folder
        return None

    def prune(self):
        """Forget finished runs older than KEEP_DAYS. Returns how many."""
        cutoff = self.clock() - KEEP_DAYS * 86400
        marks = ",".join("?" * len(DONE))
        with self.ledger.txn() as db:
            return db.execute("DELETE FROM cs_runs WHERE phase IN (%s) AND created_ts < ?" % marks,
                              DONE + (cutoff,)).rowcount
