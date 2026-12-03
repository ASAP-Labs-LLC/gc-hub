"""vetting.py: LEM down, results wait for approval in batches (v9 lane W;
spec D19, §23; master plan §9c).

While LEM isn't reading a GC, the hub keeps ingesting and processing its CDFs
as normal, but each result made final is **held** (``samples.vetting_hold``)
and stays out of the results file and QBench until a signed-in person
approves it, a batch at a time (the samples covered by one QC run). The hold
is one clause of the one export gate (``store.GATE_SQL``).

* **On and off, per GC** (``turn_on``/``turn_off``; an ``instrument_events``
  row, an alert and a live event each). A person turns it on with a reason
  or off; ``check_lem`` (the ticker, every 60 s) turns it on when LEM stops
  reading the GC and off when LEM reads it again **and** nothing of that GC
  waits. Turning it off never approves anything already held.
* **The hold** (``hold_on_final``) is set inside the transaction that makes a
  sample final (``pipeline.Worker._write_final``), before its export
  decision: there is never a moment it could be exported first. A held
  sample stays held through a reprocess; an approved one stays approved.
* **Batches** (``batches``): a GC's held samples in injection order, grouped
  by the QC that covers them (the nearest QC sample before them), however
  the GC ran (a hub sequence or a run started at ChemStation).
* **Approval** (``approve``): the signed-in person, a required comment, one
  ``vetting_approvals`` row, ``vetted_at``/``vetted_by``/``vetting_approval_id``
  on each sample and their export rows, in one transaction. A batch whose QC
  failed or wasn't judged needs ``override_qc``. Approval never changes a
  result or a verdict.

Every read and write of the vetting columns is ``cs_store.vetting``.
"""
from __future__ import annotations

import copy
import logging
import threading
from datetime import datetime
from typing import Any, Optional

import admin_auth
import cs_status
import cs_store
import live
import store
from cs_status import BadRequest, NotFound, iso, utc_now

log = logging.getLogger("vetting")

LEM_CHECK_BY = "LEM check"
# The LEM check's reasons: the stored words, and the alert's reason code.
AUTO_REASONS = {"lem-stopped": "LEM stopped reading this GC.",
                "lem-unreachable": "LEM can't be reached."}
REASON_MAX = 200


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _person(by: str) -> str:
    """``'Ryan C (10.0.0.5)'`` → ``'Ryan C'`` (an alert names the person only)."""
    return by.rsplit(" (", 1)[0] if isinstance(by, str) and by.endswith(")") else by


def _name(iid: str, db) -> Optional[str]:
    row = store.instruments.get(iid, db=db)
    if row is None:
        raise NotFound(f"unknown instrument {iid!r}")
    return row.get("name") or iid


# ── on and off ──────────────────────────────────────────────────────────────

def status(iid: str, *, db=None) -> dict:
    """``{instrument_id, name, on, since, by, reason, ended_at, waiting}``."""
    db = _db(db)
    name = _name(iid, db)
    st = cs_store.vetting.get(iid, db=db)
    return dict(st, instrument_id=iid, name=name,
                waiting=len(cs_store.vetting.waiting(iid, db=db)))


def turn_on(iid: str, *, by: str, reason: Any, since: Any = None, db=None, now=None) -> bool:
    """Turn vetting on for a GC; ``False`` (nothing written) when it was on.
    ``by`` = ``LEM_CHECK_BY`` for the LEM check (``reason`` then one of
    ``AUTO_REASONS``' codes), else a person (``web_auth.actor()``), who must
    give a reason (1–200 characters). ``since`` (UTC) defaults to now: a
    result injected at or after it is held."""
    db = _db(db)
    now = utc_now(now)
    code = None
    if by == LEM_CHECK_BY:
        if reason not in AUTO_REASONS:
            raise BadRequest(f"unknown LEM check reason {reason!r}")
        code, words = reason, AUTO_REASONS[reason]
    else:
        if not isinstance(reason, str) or not reason.strip() or len(reason) > REASON_MAX:
            raise BadRequest(f"give a reason (at most {REASON_MAX} characters)")
        words = reason.strip()
    name = _name(iid, db)
    since = since if since is not None else now
    with store.connection(db) as conn:
        with store.write_txn(conn):
            on = cs_store.vetting.turn_on(iid, since=since, by=by, reason=words, db=conn)
            if on:
                store.instrument_events.add(conn, iid, "vetting_on", by=by, detail={
                    "reason": words, "since": cs_store.vetting.get(iid, db=conn)["since"]})
    if not on:
        return False
    log.warning("vetting on for %s by %s: %s", iid, by, words)
    _changed(iid, db)
    facts = {"instrument": name, "reason_code": code}
    if code is None:
        facts["person"] = _person(by)
    cs_status.alert(iid, "vetting-on", facts, db=db, now=now)
    return True


def turn_off(iid: str, *, by: str, db=None, now=None) -> bool:
    """Turn vetting off for a GC; ``False`` when it was off. Approves nothing:
    results already held keep waiting for a person."""
    db = _db(db)
    now = utc_now(now)
    name = _name(iid, db)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            off = cs_store.vetting.turn_off(iid, at=now, db=conn)
            waiting = len(cs_store.vetting.waiting(iid, db=conn))
            if off:
                store.instrument_events.add(conn, iid, "vetting_off", by=by,
                                            detail={"waiting": waiting})
    if not off:
        return False
    log.warning("vetting off for %s by %s (%d still waiting)", iid, by, waiting)
    _changed(iid, db)
    facts = {"instrument": name}
    if by != LEM_CHECK_BY:
        facts.update(person=_person(by), runs=waiting)
    cs_status.alert(iid, "vetting-off", facts, db=db, now=now)
    return True


# ── the hold ────────────────────────────────────────────────────────────────

def hold_on_final(conn, sample: dict) -> bool:
    """Inside the transaction that makes ``sample`` final (``conn`` in
    ``write_txn``; ``pipeline.Worker._write_final`` calls it after the
    revision and status, before the export decision): hold it when vetting is
    on for its GC, or its injection time is at or after ``vetting_since``.
    A sample already held keeps its hold and its approval (a reprocess or a
    Replace never clears either). True when it was held just now."""
    if sample is None or sample.get("vetting_hold"):
        return False
    st = cs_store.vetting.get(sample["instrument_id"], db=conn)
    if st is None or st["since"] is None:
        return False
    # vetting is on (since is set only while on): every result made final now waits,
    # whatever its injection time (the "at or after since" rule is part of it)
    cs_store.vetting.hold(sample["id"], db=conn)
    return True


# ── live (memory only: /api/live never reads SQLite) ────────────────────────

_live_lock = threading.Lock()
_LIVE: dict = {}


def refresh_live(*, db=None) -> dict:
    """Re-read ``{iid: {on, waiting}}`` for every GC with vetting on or
    anything waiting; publish a ``vetting`` live event for each GC whose
    entry changed. Never raises (logs)."""
    try:
        db = _db(db)
        on = cs_store.vetting.on_ids(db=db)
        counts = cs_store.vetting.waiting_counts(db=db)
        fresh = {iid: {"on": iid in on, "waiting": int(counts.get(iid, 0))}
                 for iid in sorted(on | set(counts))}
        with _live_lock:
            changed = {i for i in set(fresh) | set(_LIVE) if fresh.get(i) != _LIVE.get(i)}
            _LIVE.clear()
            _LIVE.update(fresh)
        for iid in sorted(changed):
            live.publish("vetting", {"instrument_id": iid})
        return copy.deepcopy(fresh)
    except Exception:  # noqa: BLE001 - live is never worth failing a caller
        log.exception("vetting: the live summary could not be refreshed")
        return live_summary()


def live_summary() -> dict:
    """``/api/live``'s ``vetting``: ``{iid: {on, waiting}}`` from memory."""
    with _live_lock:
        return copy.deepcopy(_LIVE)


def reset_live() -> None:
    """Tests only."""
    with _live_lock:
        _LIVE.clear()


def _changed(iid: str, db) -> None:
    live.publish("vetting", {"instrument_id": iid})
    refresh_live(db=db)
