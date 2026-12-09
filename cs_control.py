"""cs_control.py: control requests for a GC's agent (v9; spec §15, contract §5, §6).

``issue`` records a request (``wake``, ``load-method``, ``abort``) and wakes
that GC's long-poll; an ``abort`` cancels every undelivered request first.
``wait_for`` is the agent's ``GET /control?wait=`` (at most 25 s, a
``threading.Condition`` per instrument, so a request issued mid-wait comes
back at once). ``report`` takes the agent's outcome; a cancelled or expired
request answers 409 ("do not run it"). A request not accepted within 2 minutes
expires (``expire_due``, called by the ticker, and at report time); one
accepted but not finished within its op's time (``ACCEPTED_FOR``: an agent
that restarted, a step that never came back) ends as failed, "unknown: ...",
so the Setup page's steps never stay greyed out (v9.4 round 3)."""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import timedelta
from typing import Any, Callable, Optional

import admin_auth
import cs_rules
import cs_status
import cs_store
import live
import store
from cs_status import BadRequest, NotFound, iso, parse_iso, utc_now

log = logging.getLogger("cs_control")

EXPIRES_AFTER = timedelta(minutes=2)
WAIT_MAX = 25.0
POLL_SECONDS = 5.0           # the store is read again this often (issue() wakes waiters at once)
REPORT_STATES = ("accepted", "done", "refused", "failed")
ENDED = ("done", "refused", "failed")
DEAD = ("cancelled", "expired")
TEXT_MAX = 500
PUBLIC = ("id", "op", "args", "issued_by", "issued_at", "expires_at")
# v9.4 (spec §27): phase 0's steps, from the Setup page (run_setup.run_step)
STEP_ARGS = {"read-table": (), "write-test-table": ("qc_name", "method", "inst_name"),
             "run-test": ("qc_name", "inst_name"), "abort-test": ("qc_name", "inst_name"),
             "restore-table": ("inst_name",), "clear-kept-table": (),
             "macro-check": (), "install-macro": (),          # v9.5: an op only
             # v9.5.2: someone's table emptied (a copy kept) and put back (cs_table)
             "empty-table": ("inst_name", "count", "first"), "put-table-back": ("inst_name",),
             # v10.5: "Send table to ChemStation": the agent fetches the block itself
             # (/sequences/<seq_id>/table) and writes it; nothing starts (sequences.send_table)
             "write-table": ("seq_id", "rev")}
RESULT_MAX = 64 * 1024
# v9.4 round 3: how long an accepted request may run before the hub gives up on
# it (the agent's own limits plus margin: run-test 3 h, abort-test 1 h)
ACCEPTED_FOR = {"run-test": timedelta(hours=4), "abort-test": timedelta(hours=2),
                "read-table": timedelta(minutes=30), "write-test-table": timedelta(minutes=30),
                "restore-table": timedelta(minutes=30),
                "clear-kept-table": timedelta(minutes=10),
                "macro-check": timedelta(minutes=10), "install-macro": timedelta(minutes=10),
                "empty-table": timedelta(minutes=30), "put-table-back": timedelta(minutes=30),
                "write-table": timedelta(minutes=30)}
ACCEPTED_DEFAULT = timedelta(minutes=15)
GAVE_UP = ("unknown: no word from the GC PC %s after it took this request (its agent may have "
           "restarted); check ChemStation at the PC")

_conds_lock = threading.Lock()
_conds: dict = {}          # iid -> Condition
_gen: dict = {}            # iid -> how many requests were issued (guarded by its Condition)


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _cond_for(iid: str) -> threading.Condition:
    with _conds_lock:
        c = _conds.get(iid)
        if c is None:
            c = _conds[iid] = threading.Condition()
        return c


def _wake(iid: str) -> None:
    cond = _cond_for(iid)
    with cond:
        _gen[iid] = _gen.get(iid, 0) + 1
        cond.notify_all()


def _names_ok(xs: Any) -> bool:
    """v9.5.2: the first rows' sample names as ChemStation holds them (compared, never
    typed): up to three texts of at most 100 characters, no control characters."""
    return isinstance(xs, list) and len(xs) <= 3 and all(
        isinstance(x, str) and len(x) <= 100 and not any(ord(c) < 32 for c in x) for x in xs)


def _clean_args(op: Any, args: Any) -> dict:
    if op not in cs_store.REQUEST_OPS:
        raise BadRequest(f"op must be one of {', '.join(cs_store.REQUEST_OPS)}")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise BadRequest("args must be an object")
    if op == "load-method":
        if set(args) != {"method"} or not cs_rules.valid_method(args.get("method")):
            raise BadRequest('load-method needs {"method": "<NAME>.M"}')
        return {"method": args["method"]}
    if op in STEP_ARGS:                      # v9.4: fields only, checked like a run's
        keys = STEP_ARGS[op]
        if set(args) != set(keys):
            raise BadRequest(f"{op} takes {', '.join(keys) or 'no arguments'}")
        for key in ("qc_name", "inst_name"):
            if key in args and not cs_rules.valid_sample_name(args[key]):
                raise BadRequest(f"{key} is not a name ChemStation accepts")
        if "method" in args and not cs_rules.valid_method(args["method"]):
            raise BadRequest("method must be <NAME>.M")
        if "count" in args and (not isinstance(args["count"], int) or isinstance(args["count"], bool)
                                or not 0 <= args["count"] <= 10000):
            raise BadRequest("count must be a whole number of rows")
        if "first" in args and not _names_ok(args["first"]):
            raise BadRequest("first must be up to three sample names")
        if "seq_id" in args and (not isinstance(args["seq_id"], int)
                                 or isinstance(args["seq_id"], bool) or args["seq_id"] < 1):
            raise BadRequest("seq_id must be a sequence id")
        if "rev" in args and not (isinstance(args["rev"], str) and 0 < len(args["rev"]) <= 64
                                  and args["rev"].isascii() and args["rev"].isalnum()):
            raise BadRequest("rev must be the sequence's revision")
        return {k: args[k] for k in keys}
    if args:
        raise BadRequest(f"{op} takes no arguments")
    return {}


def public(req: dict) -> dict:
    return {k: req.get(k) for k in PUBLIC}


def issue(iid: str, op: str, args: Any, *, by: str, db=None, now=None) -> dict:
    """Record a request for ``iid``'s agent and wake its long-poll."""
    clean = _clean_args(op, args)
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            if store.instruments.get(iid, db=conn) is None:
                raise NotFound(f"unknown instrument {iid!r}")
            req = cs_store.requests.add(iid=iid, op=op, args=clean, by=by, at=iso(now),
                                        expires_at=iso(now + EXPIRES_AFTER), db=conn)
            superseded = (cs_store.requests.cancel_undelivered(iid, except_id=req["id"], db=conn)
                          if op == "abort" else 0)
            store.instrument_events.add(conn, iid, "cs_request", by=by, detail={
                "id": req["id"], "op": op, "args": clean, "superseded": superseded})
    log.info("control request %s (%s) for %s by %s", req["id"], op, iid, by)
    _wake(iid)
    live.publish("instrument", {"instrument_id": iid})
    return req


def wait_for(iid: str, *, wait_s: float, db=None,
             clock: Callable[[], float] = time.monotonic) -> Optional[dict]:
    """The oldest pending request (an abort first), marked delivered, or None
    after ``wait_s`` (0..25) seconds."""
    db = _db(db)
    deadline = clock() + max(0.0, min(float(wait_s), WAIT_MAX))
    cond = _cond_for(iid)
    while True:
        with cond:
            gen = _gen.get(iid, 0)
        req = _take(iid, db)
        if req is not None:
            live.publish("instrument", {"instrument_id": iid})
            return public(req)
        left = deadline - clock()
        if left <= 0:
            return None
        with cond:
            if _gen.get(iid, 0) == gen:
                cond.wait(min(left, POLL_SECONDS))


def _take(iid: str, db) -> Optional[dict]:
    """The next request, marked delivered; a plain read first, so an idle poll
    never takes the write lock. A busy store ("database is locked") is just
    another empty poll, never an error for the agent."""
    now = store.now_iso()
    try:
        if not cs_store.requests.has_pending(iid, now=now, db=db):
            return None
        return cs_store.requests.take_next(iid, now=now, db=db)
    except sqlite3.OperationalError as exc:
        log.warning("cs_control: the store was busy for %s's poll (%s); polling again", iid, exc)
        return None


def _text(v: Any) -> Optional[str]:
    return v[:TEXT_MAX] if isinstance(v, str) and v else None


def report(iid: str, rid: Any, body: Any, *, db=None, now=None) -> tuple:
    """The agent's outcome for request ``rid``: ``(status, answer)``."""
    if not isinstance(body, dict):
        return 400, {"error": "expected a JSON object"}
    state = body.get("state")
    if state not in REPORT_STATES:
        return 400, {"error": "state must be accepted, done, refused or failed"}
    raw_after = body.get("status_after")
    after = cs_status.clean_block(raw_after) if raw_after is not None else None
    result = _result(body.get("result"))
    # v9.5.1: what the GC's PC is doing, while it does it (a step accepted, words only)
    progress = _text(body.get("progress")) if state == "accepted" else None
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            req = (cs_store.requests.get(rid, db=conn)
                   if isinstance(rid, str) and 0 < len(rid) <= 64 else None)
            if req is None or req["instrument_id"] != iid:
                return 404, {"error": "unknown request"}
            cur = req["state"]
            expires = parse_iso(req.get("expires_at"))
            if cur in ("pending", "delivered") and expires is not None and now >= expires:
                cs_store.requests.update(rid, state="expired", db=conn)
                cur = "expired"
            if cur in DEAD:
                return 409, {"error": f"the request was {cur}; do not run it", "state": cur}
            if cur == state:
                if progress is not None and req["op"] in STEP_ARGS:
                    import run_setup
                    run_setup.step_progress(iid, rid, progress, db=conn, now=now)
                    live.publish("instrument", {"instrument_id": iid})
                elif progress is not None and req["op"] == "abort":
                    import sequences         # v9.5.2: an abort waiting for the autosampler
                    sequences.note_abort_words(iid, rid, progress, now)
                    live.publish("instrument", {"instrument_id": iid})
                return 200, {"ok": True}
            if cur in ENDED:
                return 409, {"error": f"the request already ended ({cur})", "state": cur}
            fields: dict = {"state": state}
            for key in ("detail", "error"):
                if _text(body.get(key)) is not None:
                    fields[key] = _text(body.get(key))
            if after is not None:
                fields["status_after"] = after
            fields["accepted_at" if state == "accepted" else "finished_at"] = iso(now)
            cs_store.requests.update(rid, db=conn, **fields)
            if state in ENDED:
                store.instrument_events.add(conn, iid, "cs_request", by="agent", detail={
                    "id": rid, "op": req["op"], "state": state, "error": fields.get("error")})
    if after is not None:
        cs_status.record_block(iid, after, db=db, now=now)
    if req["op"] in STEP_ARGS:
        import run_setup                     # v9.4: the Setup page's step records
        run_setup.step_reported(iid, rid, state, detail=fields.get("detail"),
                                error=fields.get("error"), result=result, db=db, now=now)
    if req["op"] in ("empty-table", "put-table-back"):
        import cs_table                      # v9.5.2: who emptied it; the sequence resumes
        cs_table.reported(iid, req, state, result, db=db, now=now)
    elif req["op"] == "write-table":
        import cs_table                      # v10.5: the table sent (or refused, and why)
        cs_table.sent_reported(iid, req, state, result, error=fields.get("error"),
                               detail=fields.get("detail"), db=db, now=now)
    live.publish("instrument", {"instrument_id": iid})
    return 200, {"ok": True}


def _result(raw: Any) -> Optional[dict]:
    """A phase-0 step's result (the table read back): an object of at most
    ``RESULT_MAX`` bytes as JSON, else nothing."""
    import json
    if not isinstance(raw, dict):
        return None
    try:
        return raw if len(json.dumps(raw)) <= RESULT_MAX else None
    except (TypeError, ValueError):
        return None


def expire_due(*, db=None, now=None) -> int:
    """Pending/delivered requests past their 2 minutes become ``expired``; an
    accepted one past its op's ``ACCEPTED_FOR`` ends as failed ("unknown")."""
    db = _db(db)
    now = utc_now(now)
    rows = cs_store.requests.expire(now=iso(now), db=db)
    gave_up = _give_up_on_accepted(db, now)
    for iid in {r["instrument_id"] for r in rows + gave_up}:
        live.publish("instrument", {"instrument_id": iid})
    return len(rows) + len(gave_up)


def _words(td: timedelta) -> str:
    mins = int(td.total_seconds() // 60)
    return f"{mins // 60} h" if mins % 60 == 0 and mins >= 60 else f"{mins} min"


def _give_up_on_accepted(db, now) -> list:
    out = []
    for req in cs_store.requests.accepted(db=db):
        limit = ACCEPTED_FOR.get(req["op"], ACCEPTED_DEFAULT)
        since = parse_iso(req.get("accepted_at"))
        if since is None or now - since < limit:
            continue
        error = GAVE_UP % _words(limit)
        with store.connection(db) as conn:
            with store.write_txn(conn):
                cur = cs_store.requests.get(req["id"], db=conn)
                if cur is None or cur["state"] != "accepted":
                    continue
                cs_store.requests.update(req["id"], state="failed", error=error,
                                         finished_at=iso(now), db=conn)
                store.instrument_events.add(conn, req["instrument_id"], "cs_request", by="hub",
                                            detail={"id": req["id"], "op": req["op"],
                                                    "state": "failed", "error": error})
        log.warning("control request %s (%s) on %s: accepted %s ago and never finished; "
                    "ended as unknown", req["id"], req["op"], req["instrument_id"], _words(limit))
        if req["op"] in STEP_ARGS:
            import run_setup
            run_setup.step_reported(req["instrument_id"], req["id"], "failed", error=error,
                                    db=db, now=now)
        out.append(req)
    return out
