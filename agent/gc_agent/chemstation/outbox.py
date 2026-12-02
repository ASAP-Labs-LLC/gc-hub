"""Durable reports (spec §4 outbox, master §5) and the runs the agent
started (cs_runs).

Outbox: events, run reports, control reports and the method inventory go
into ledger.db first and are sent oldest first (consecutive events in one
POST of at most 500). Answers: 2xx delivered; 409 dropped (a stale attempt,
or a control request cancelled or expired); 400, 404 and 413 dropped with an
error logged (the hub will never take it; its run stays unsettled there,
which holds the gate); 401, 403, 429, any 5xx, a timeout, a network error or
a Cloudflare block keep the item for a retry (5 s doubling to 300 s).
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
    """'unreachable' (5xx, Cloudflare block), 'delivered' (2xx) or 'answered'."""
    if unreachable(resp):
        return "unreachable"
    if 200 <= resp.status < 300:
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
