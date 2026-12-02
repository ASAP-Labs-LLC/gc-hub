"""qc_check.py: QC verdicts against LEM's limits, and QC only (v9; spec §9, §11).

Limits (``limits``): LEM's ``effective_specs`` for the instrument's
``lem_machine_uid``, fetched server-side and read-only through
``lem_machines.fetch_json`` (8 s, 1 MB, gc-hub User-Agent, no proxy), 60 s in
memory, 30 s back-off after a failure, the last good answer per machine in
``settings_kv["lem_qc:<uid>"]`` (survives a restart; ``qc_gate.judge``
refuses limits older than 24 h). ``fetch=False`` never touches the network:
the gate's path, which runs inside a transaction (Contract note 6).

Pairing (``pairing``): ``qc_gate.pairing_check`` of LEM's ``last_qc_value``
against the hub's own result for that injection; every test that matches is
recorded in ``settings_kv[PAIRING_KEY]`` (never removed), and ``judge`` takes
its forms from there (a test never matched: "corrected")."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Optional

import admin_auth
import cs_settings
import cs_status
import cs_store
import lem_machines
import live
import qc_gate
import store
from cs_status import BadRequest, NotFound, Refused, iso, parse_iso, utc_now

log = logging.getLogger("qc_check")

LIMITS_KEY = "lem_qc:{uid}"
PAIRING_KEY = "cs_pairing:{iid}"
MEMORY_SECONDS = 60.0
RETRY_AFTER_FAILURE_SECONDS = 30.0
HUB_ROW_SLACK = timedelta(seconds=60)

_lock = threading.Lock()
_memory: dict = {}        # uid -> (monotonic, QcSpecs)
_failed: dict = {}        # uid -> monotonic of the last failed fetch
_clock = time.monotonic


def reset_cache() -> None:
    """Tests only."""
    with _lock:
        _memory.clear()
        _failed.clear()


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _conf() -> dict:
    import settings
    return settings.load_settings()


def _default_fetch(base_url: str) -> Any:
    return lem_machines.fetch_json(base_url + lem_machines.PATH)


def _machine_entry(payload: Any, uid: str) -> Optional[dict]:
    machines = payload.get("machines") if isinstance(payload, dict) else None
    for m in machines or []:
        if isinstance(m, dict) and m.get("machine_uid") == uid:
            return m
    return None


def _last_good(uid: str, db) -> Optional[qc_gate.QcSpecs]:
    raw = store.settings_kv.get(LIMITS_KEY.format(uid=uid), db=db)
    try:
        val = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(val, dict) or not isinstance(val.get("machine"), dict):
        return None
    at = parse_iso(val.get("fetched_at"))
    if at is None:
        return None
    return qc_gate.parse_qc_specs({"machines": [val["machine"]]}, uid, at)


def limits(iid: str, *, db=None, now=None, fetch=None) -> Optional[qc_gate.QcSpecs]:
    """LEM's QC specs for this GC's machine. ``fetch``: None = LEM over the
    network, a callable ``(base_url) -> payload`` (tests), False = memory and
    the last good answer only."""
    db = _db(db)
    now = utc_now(now)
    row = store.instruments.get(iid, db=db)
    uid = (row or {}).get("lem_machine_uid")
    if not uid:
        return None
    with _lock:
        hit = _memory.get(uid)
        if hit is not None and _clock() - hit[0] <= MEMORY_SECONDS:
            return hit[1]
        failed_at = _failed.get(uid)
    if fetch is not False and (failed_at is None
                               or _clock() - failed_at >= RETRY_AFTER_FAILURE_SECONDS):
        specs, payload = None, None
        try:
            payload = (fetch or _default_fetch)(lem_machines.resolve_url(_conf()))
            specs = qc_gate.parse_qc_specs(payload, uid, now)
        except Exception as exc:  # noqa: BLE001 - LEM down: the last good answer
            log.warning("qc_check: LEM limits for %s not fetched (%s)", uid, type(exc).__name__)
        if specs is not None:
            store.settings_kv.set(LIMITS_KEY.format(uid=uid), json.dumps(
                {"machine": _machine_entry(payload, uid), "fetched_at": iso(now)}), db=db)
            with _lock:
                _memory[uid] = (_clock(), specs)
                _failed.pop(uid, None)
            return specs
        with _lock:
            _failed[uid] = _clock()
    return _last_good(uid, db)


# ── the pairing record ──────────────────────────────────────────────────────

def _pairing_record(iid: str, db) -> dict:
    raw = store.settings_kv.get(PAIRING_KEY.format(iid=iid), db=db)
    try:
        val = json.loads(raw) if raw else {}
    except ValueError:
        val = {}
    if not isinstance(val, dict):
        return {}
    return {k: v for k, v in val.items()
            if isinstance(k, str) and isinstance(v, dict) and v.get("form") in ("raw", "corrected")}


def forms_for(iid: str, *, db=None) -> dict:
    """``{test: "raw"|"corrected"}`` for ``qc_gate.judge`` (only tests that matched)."""
    return {t: r["form"] for t, r in _pairing_record(iid, _db(db)).items()}


def ever_matched(iid: str, tests, *, db=None) -> dict:
    rec = _pairing_record(iid, _db(db))
    return {t: t in rec for t in tests}


def _results_of(text: Any) -> Optional[dict]:
    if isinstance(text, dict):
        return text
    try:
        val = json.loads(text) if text else None
    except ValueError:
        return None
    return val if isinstance(val, dict) else None


def _hub_row(iid: str, specs: qc_gate.QcSpecs, qc_cf: str, db) -> Optional[dict]:
    """The hub's result row for LEM's ``last_qc_at`` injection (± 60 s), or None."""
    stamps = [sp.last_qc_at for (n, _t), sp in specs.specs.items() if n == qc_cf and sp.last_qc_at]
    if not stamps:
        return None
    try:
        when = datetime.fromisoformat(max(stamps).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is not None:
        when = when.astimezone().replace(tzinfo=None)
    when = when.replace(microsecond=0)
    lo, hi = store.local_dt(when - HUB_ROW_SLACK), store.local_dt(when + HUB_ROW_SLACK)
    with store.connection(db) as conn:
        r = conn.execute(
            "SELECT r.results FROM samples s JOIN sample_results r "
            "ON r.sample_id=s.id AND r.revision=s.current_revision "
            "WHERE s.instrument_id=? AND s.lab_id=? COLLATE NOCASE AND s.status='final' "
            "AND s.injection_dt BETWEEN ? AND ? ORDER BY s.injection_dt DESC LIMIT 1",
            (iid, specs.names.get(qc_cf, qc_cf), lo, hi)).fetchone()
    return _results_of(r[0]) if r else None


def _record_matches(iid: str, result: list, now: datetime, db) -> None:
    rec = _pairing_record(iid, db)
    changed = False
    for e in result:
        if e.get("state") != "matches" or e.get("form") not in ("raw", "corrected"):
            continue
        cur = rec.get(e["test"])
        if cur and cur.get("form") == e["form"] and cur.get("column") == e.get("column"):
            continue
        rec[e["test"]] = {"at": iso(now), "form": e["form"], "column": e.get("column")}
        changed = True
    if changed:
        store.settings_kv.set(PAIRING_KEY.format(iid=iid), json.dumps(rec, sort_keys=True), db=db)


def pairing(iid: str, *, db=None, now=None, fetch=None) -> list:
    """``qc_gate.pairing_check`` for this GC's QC sample (LEM's first), with
    every match recorded in ``PAIRING_KEY``; ``[]`` when LEM has no answer."""
    db = _db(db)
    now = utc_now(now)
    specs = limits(iid, db=db, now=now, fetch=fetch)
    if specs is None or not specs.targets:
        return []
    qc_cf = next(iter(specs.targets))
    inst = cs_store.cs_instrument.get(iid, db=db)
    columns = cs_settings.qc_columns_for(inst["settings"], specs.targets[qc_cf])
    result = qc_gate.pairing_check(specs, specs.names.get(qc_cf, qc_cf), columns,
                                   _hub_row(iid, specs, qc_cf, db))
    _record_matches(iid, result, now, db)
    return result

# ── QC only (spec §11) ──────────────────────────────────────────────────────

QC_BY = "QC check"


def start_qc_only(iid: str, *, by: str, reason: Any, db=None, conn=None) -> bool:
    """Turn QC only on (a person, or the verdict's transaction with ``conn``);
    False when it was already on. With ``conn`` the caller commits and publishes."""
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 200:
        raise BadRequest("give a reason (at most 200 characters)")
    now = utc_now()

    def apply(c) -> bool:
        if cs_store.cs_instrument.get(iid, db=c) is None:
            raise NotFound(f"unknown instrument {iid!r}")
        on = cs_store.cs_instrument.start_qc_only(iid, by=by, reason=reason.strip(), at=iso(now),
                                                 db=c)
        if on:
            store.instrument_events.add(c, iid, "qc_only_started", by=by,
                                        detail={"reason": reason.strip()})
        return on

    if conn is not None:
        return apply(conn)
    with store.connection(_db(db)) as c:
        with store.write_txn(c):
            on = apply(c)
    if on:
        live.publish("qc", {"instrument_id": iid})
        cs_status.note_live(iid, qc_only=True)
    return on
