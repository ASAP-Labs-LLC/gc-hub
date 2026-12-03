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
import json
import logging
import threading
from datetime import timedelta
from typing import Any, Optional

import admin_auth
import cs_status
import cs_store
import live
import store
from cs_status import BadRequest, NotFound, iso, parse_iso, utc_now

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
    if by != LEM_CHECK_BY:
        _suppress(db, iid, False)                    # a person's on re-arms the LEM check
    if not on:
        return False
    log.warning("vetting on for %s by %s: %s", iid, by, words)
    _changed(iid, db)
    facts = {"instrument": name, "reason_code": code}
    if code is None:
        facts["person"] = _person(by)
    cs_status.alert(iid, "vetting-on", facts, db=db, now=now)
    return True


def turn_off(iid: str, *, by: str, db=None, now=None, only_if_none_wait: bool = False) -> bool:
    """Turn vetting off for a GC; ``False`` when it was off (or, with
    ``only_if_none_wait``, the LEM check's rule, when a result waits: checked
    in the same transaction). Approves nothing: results already held keep
    waiting for a person. A person's off sticks: the LEM check won't turn it
    back on until it has seen LEM reading the GC again."""
    db = _db(db)
    now = utc_now(now)
    name = _name(iid, db)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            waiting = len(cs_store.vetting.waiting(iid, db=conn))
            off = (False if only_if_none_wait and waiting
                   else cs_store.vetting.turn_off(iid, at=now, db=conn))
            if off:
                store.instrument_events.add(conn, iid, "vetting_off", by=by,
                                            detail={"waiting": waiting})
    if by != LEM_CHECK_BY:
        _suppress(db, iid, True)
    if not off:
        return False
    log.warning("vetting off for %s by %s (%d still waiting)", iid, by, waiting)
    _changed(iid, db)
    facts = {"instrument": name}
    if by != LEM_CHECK_BY:
        facts.update(person=_person(by), runs=waiting)
    cs_status.alert(iid, "vetting-off", facts, db=db, now=now)
    return True


# ── the LEM check (cs_ticker, every 60 s) ───────────────────────────────────

CHECK_KEY = "vetting_check"           # settings_kv: the check's own memory (survives a restart)
STALE = timedelta(minutes=30)         # last_poll older than this: LEM isn't reading the GC
UNREACHABLE = timedelta(minutes=30)   # no usable answer from LEM for this long: on
ROAD_SEEN = timedelta(hours=24)       # live: true seen this recently: live: false counts


def _load_check(db) -> dict:
    raw = store.settings_kv.get(CHECK_KEY, db=db)
    try:
        val = json.loads(raw) if raw else {}
    except ValueError:
        val = {}
    val = val if isinstance(val, dict) else {}
    for k in ("gcs", "live_seen", "last_poll"):
        if not isinstance(val.get(k), dict):
            val[k] = {}
    return val


def _save_check(db, state: dict) -> None:
    store.settings_kv.set(CHECK_KEY, json.dumps(state, sort_keys=True), db=db)


SUPPRESSED_KEY = "vetting_off_by_hand:{iid}"   # a person turned it off: the check waits


def _suppress(db, iid: str, on: bool) -> None:
    """A person's off makes the check leave the GC alone until it sees LEM
    reading it again; a person's on (or that reading) clears it. Never raises."""
    try:
        key = SUPPRESSED_KEY.format(iid=iid)
        if on:
            store.settings_kv.set(key, "1", db=db)
        elif store.settings_kv.get(key, db=db) is not None:
            store.settings_kv.delete(key, db=db)
    except Exception:  # noqa: BLE001
        log.exception("vetting: could not record the off by hand for %s", iid)


def _suppressed(db, iid: str) -> bool:
    return store.settings_kv.get(SUPPRESSED_KEY.format(iid=iid), db=db) is not None


def _default_fetch(base_url: str) -> Any:
    import lem_machines
    return lem_machines.fetch_json(base_url + lem_machines.PATH)


def _usable(payload: Any) -> bool:
    """An answer the check can judge machines by: a non-empty machine list
    (an empty or ``warming`` answer, e.g. LEM restarting with LabCore down,
    counts as no answer)."""
    return (isinstance(payload, dict) and not payload.get("warming")
            and isinstance(payload.get("machines"), list) and len(payload["machines"]) > 0)


def check_lem(*, db=None, now=None, fetch=None) -> dict:
    """The LEM check (spec §23 "On and off"), for every enabled GC with a LEM
    machine. Never raises. ``fetch``: None = LEM (``lem_machines`` rules),
    else a callable ``(base_url) -> payload`` (tests). Returns ``{"on": [iid],
    "off": [iid], "errors": [iid], "reachable": bool}``.

    *Not reading*: the machine isn't in LEM's list, its ``last_poll`` is
    missing or older than 30 min, or ``live`` is false while the hub has seen
    it ``live: true`` within 24 h (LEM marks every machine ``live: false``
    while its live road is dark, so ``live`` alone only counts where the road
    is known to work). *Reading*: the opposite. LEM giving no usable answer
    for 30 min turns every GC on. On: ``since`` = LEM's ``last_poll`` when
    known, else when the hub first saw the problem. Off: only a vetting the
    check itself turned on, only while reading, and only when nothing of the
    GC waits. A person's off sticks until the check sees the GC read again."""
    import lem_machines
    db = _db(db)
    now = utc_now(now)
    out: dict = {"on": [], "off": [], "errors": [], "reachable": False}
    try:
        gcs = [r for r in store.instruments.list(enabled_only=True, db=db)
               if r.get("lem_machine_uid")]
        state = _load_check(db)
        before = json.dumps(state, sort_keys=True)
    except Exception:  # noqa: BLE001
        log.exception("vetting: the LEM check could not read the store")
        return out
    payload = None
    try:
        import settings
        payload = (fetch or _default_fetch)(lem_machines.resolve_url(settings.load_settings()))
    except Exception as exc:  # noqa: BLE001 - LEM down is what this check is for
        log.info("vetting: LEM not reached (%s)", type(exc).__name__)
    reachable = _usable(payload)
    out["reachable"] = reachable
    if reachable:
        state.pop("unreachable_since", None)
    elif not state.get("unreachable_since"):
        state["unreachable_since"] = iso(now)
    down_since = parse_iso(state.get("unreachable_since"))
    for row in gcs:
        iid, uid = row["id"], row["lem_machine_uid"]
        gc = state["gcs"].setdefault(iid, {})
        try:
            if reachable:
                r = lem_machines.reading(payload, uid)
                if r["live"] is True:
                    state["live_seen"][uid] = iso(now)
                if r["last_poll"] is not None:
                    state["last_poll"][uid] = iso(r["last_poll"])
                road = parse_iso(state["live_seen"].get(uid))
                road_ok = road is not None and now - road <= ROAD_SEEN
                fresh = r["last_poll"] is not None and now - r["last_poll"] <= STALE
                is_reading = r["found"] and fresh and (r["live"] is True or not road_ok)
                code, since = "lem-stopped", r["last_poll"]
            else:
                is_reading = None              # unknown: no answer
                code = "lem-unreachable"
                since = parse_iso(state["last_poll"].get(uid))
            if is_reading:
                gc.pop("problem_since", None)
                _suppress(db, iid, False)
                cur = cs_store.vetting.get(iid, db=db)
                if (cur["on"] and cur["by"] == LEM_CHECK_BY
                        and turn_off(iid, by=LEM_CHECK_BY, db=db, now=now,
                                     only_if_none_wait=True)):
                    out["off"].append(iid)
                continue
            if is_reading is None and (down_since is None or now - down_since < UNREACHABLE):
                continue                       # not long enough without LEM
            if not gc.get("problem_since"):
                gc["problem_since"] = iso(now if is_reading is False else down_since)
            if _suppressed(db, iid) or cs_store.vetting.get(iid, db=db)["on"]:
                continue
            since = since or parse_iso(gc["problem_since"]) or now
            if turn_on(iid, by=LEM_CHECK_BY, reason=code, since=since, db=db, now=now):
                out["on"].append(iid)
        except Exception:  # noqa: BLE001 - one GC never stops the others
            log.exception("vetting: the LEM check failed for %s", iid)
            out["errors"].append(iid)
    try:
        if json.dumps(state, sort_keys=True) != before:   # only this thread writes it
            _save_check(db, state)
    except Exception:  # noqa: BLE001
        log.exception("vetting: the LEM check's state could not be saved")
    return out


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
