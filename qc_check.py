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
import re
import secrets
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import admin_auth
import cs_rules
import cs_settings
import cs_status
import cs_store
import lem_machines
import live
import qc_gate
import sequences
import store
from cs_status import BadRequest, NotFound, Refused, iso, parse_iso, utc_now

log = logging.getLogger("qc_check")

LIMITS_KEY = "lem_qc:{uid}"
PAIRING_KEY = "cs_pairing:{iid}"
QC_SAMPLES_PATH = "/api/qc-samples"
CORRECTIONS_PATH = "/api/machines/{uid}/corrections"
MEMORY_SECONDS = 60.0
RETRY_AFTER_FAILURE_SECONDS = 30.0
HUB_ROW_SLACK = timedelta(seconds=60)
# v9.2: LEM's last_qc_at is when LabStation read the line, minutes (or, while
# vetting holds it, days) after the injection: the QC line is found among the
# QC sample's lines the hub wrote in the day before it, by LEM's values (``_hub_row``)
HUB_ROW_LOOKBACK = timedelta(hours=24)
HUB_ROW_CANDIDATES = 50

_lock = threading.Lock()
_memory: dict = {}        # uid -> (monotonic, QcSpecs)
_failed: dict = {}        # uid -> monotonic of the last failed fetch
_unreachable: set = set()  # v9.2: uids whose last fetch got no answer from LEM at all
_samples_cache: Optional[tuple[float, str, Any]] = None  # v10.5.3: (monotonic, base_url, /api/qc-samples)
_clock = time.monotonic


def reset_cache() -> None:
    """Tests only."""
    global _samples_cache
    with _lock:
        _memory.clear()
        _failed.clear()
        _unreachable.clear()
        _samples_cache = None


def lem_unreachable(uid: Optional[str]) -> bool:
    """v9.2: the last fetch of this machine's limits got no answer from LEM (an
    error, a timeout), as opposed to LEM answering without it."""
    with _lock:
        return bool(uid) and uid in _unreachable


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _conf() -> dict:
    import settings
    return settings.load_settings()


def _default_fetch(base_url: str) -> Any:
    return lem_machines.fetch_json(base_url + lem_machines.PATH)


def _default_fetch_qc_samples(base_url: str) -> Any:
    return lem_machines.fetch_json(base_url + QC_SAMPLES_PATH)


def _default_fetch_corrections(base_url: str, uid: str) -> Any:
    return lem_machines.fetch_json(
        base_url + CORRECTIONS_PATH.format(uid=urllib.parse.quote(uid, safe="")))


def _cached_qc_samples(base_url: str) -> Any:
    global _samples_cache
    now_m = _clock()
    with _lock:
        hit = _samples_cache
        if hit is not None and hit[1] == base_url and now_m - hit[0] <= MEMORY_SECONDS:
            return hit[2]
    data = _default_fetch_qc_samples(base_url)
    with _lock:
        _samples_cache = (_clock(), base_url, data)
    return data


def _hydrate_missing_specs(base_url: str, uid: str, entry: dict, specs: qc_gate.QcSpecs,
                           now: datetime) -> tuple[dict, qc_gate.QcSpecs]:
    """v10.5.3: when LEM's ``qc_targets`` names a standard (e.g. AJ26) whose
    limits aren't yet in bench-published ``effective_specs``, pull the standard's
    limits from ``/api/qc-samples`` and the machine's corrections from
    ``/api/machines/<uid>/corrections``."""
    missing = qc_gate.missing_target_specs(specs)
    if not missing:
        return entry, specs
    try:
        samples_payload = _cached_qc_samples(base_url)
        corrs_payload = _default_fetch_corrections(base_url, uid)
    except Exception as exc:  # noqa: BLE001 - fall back to whatever /api/machines returned
        log.warning("qc_check: LEM library fallback for %s failed (%s)", uid, type(exc).__name__)
        return entry, specs
    filled_entry = qc_gate.fill_specs_from_library(entry, samples_payload, corrs_payload)
    filled_specs = qc_gate.parse_qc_specs({"machines": [filled_entry]}, uid, now)
    if filled_specs is None:
        return entry, specs
    resolved = len(missing) - len(qc_gate.missing_target_specs(filled_specs))
    if resolved > 0:
        log.info("qc_check: filled %d missing QC spec(s) for %s from LEM /api/qc-samples",
                 resolved, uid)
    return filled_entry, filled_specs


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
        specs, payload, entry = None, None, None
        base_url = lem_machines.resolve_url(_conf())
        try:
            payload = (fetch or _default_fetch)(base_url)
            with _lock:
                _unreachable.discard(uid)
            specs = qc_gate.parse_qc_specs(payload, uid, now)
            entry = _machine_entry(payload, uid)
        except Exception as exc:  # noqa: BLE001 - LEM down: the last good answer
            log.warning("qc_check: LEM limits for %s not fetched (%s)", uid, type(exc).__name__)
            if payload is None:
                with _lock:
                    _unreachable.add(uid)
        if specs is not None and entry is not None:
            if fetch is None and qc_gate.missing_target_specs(specs):
                entry, specs = _hydrate_missing_specs(base_url, uid, entry, specs, now)
            store.settings_kv.set(LIMITS_KEY.format(uid=uid), json.dumps(
                {"machine": entry, "fetched_at": iso(now)}), db=db)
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


def _read_at_utc(text: str) -> Optional[str]:
    """LEM's ``last_qc_at`` (the bench's local time, naive; or with an offset) as
    the store's UTC timestamp form, or None."""
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.astimezone()                  # naive: the bench's (this hub's) local time
    return store._ts(when.astimezone(timezone.utc))


def _lem_read_it(check: list) -> bool:
    """``qc_gate.pairing_check``'s entries for a line: does it hold LEM's last value
    for every test that has one (in its paired column, or another result column),
    and for at least one? A test with no LEM value is left out."""
    valued = [e for e in check if e.get("lem_value") is not None]
    return bool(valued) and all(
        e.get("state") == "matches" or (e.get("state") == "differs" and e.get("matching_column"))
        for e in valued)


def _hub_row(iid: str, specs: qc_gate.QcSpecs, qc_cf: str, db,
             columns: Optional[dict] = None) -> Optional[dict]:
    """The hub's result row for the QC line LEM last read, or None.

    LEM's ``last_qc_at`` is when LabStation's module READ the line from the
    results CSV, not the injection (production rows carry no instrument time;
    GC-2, 2026-12-04: injected 11:55:22, written 20:19:43Z, read 12:19:53
    local). So the candidates are this GC's lines in the export ledger
    (``export_rows``) of the QC sample (``lab_id`` = LEM's QC name, any case)
    written (``hub_appended_at``) from ``HUB_ROW_LOOKBACK`` before
    ``last_qc_at`` to ``HUB_ROW_SLACK`` after it: the lines LabStation could
    have read (a held or never-written run drops out), newest first, each
    compared as written (its own revision). The first that holds LEM's last
    values (``_lem_read_it``) is the one; none: None ("unknown"), never an
    arbitrary newer run."""
    stamps = [sp.last_qc_at for (n, _t), sp in specs.specs.items() if n == qc_cf and sp.last_qc_at]
    read_at = _read_at_utc(max(stamps)) if stamps else None
    if read_at is None:
        return None
    at = datetime.fromisoformat(read_at)
    lo, hi = store._ts(at - HUB_ROW_LOOKBACK), store._ts(at + HUB_ROW_SLACK)
    name = specs.names.get(qc_cf, qc_cf)
    with store.connection(db) as conn:
        found = conn.execute(
            "SELECT r.results FROM export_rows e JOIN samples s ON s.id=e.sample_id "
            "JOIN sample_results r ON r.sample_id=e.sample_id AND r.revision=e.revision "
            "WHERE e.instrument_id=? AND s.instrument_id=? AND s.lab_id=? COLLATE NOCASE "
            "AND e.hub_appended_at IS NOT NULL AND e.hub_appended_at BETWEEN ? AND ? "
            "ORDER BY e.hub_appended_at DESC, e.seq DESC LIMIT ?",
            (iid, iid, name, lo, hi, HUB_ROW_CANDIDATES)).fetchall()
    for f in found:
        row = _results_of(f[0])
        if row is not None and _lem_read_it(qc_gate.pairing_check(specs, name, columns or {}, row)):
            return row
    return None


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
                                   _hub_row(iid, specs, qc_cf, db, columns))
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

# ── verdicts (spec §9) ──────────────────────────────────────────────────────

NOTE = "ran before a failed QC ({when})"


def _results(rev: Optional[dict]) -> dict:
    return (_results_of(rev.get("results")) or {}) if rev else {}


def _cut_label(test: Any) -> Optional[str]:
    """LEM's test name ending as alerts_text's cut label ("90%", "IBP")."""
    end = str(test or "").rsplit(",", 1)[-1].strip()
    m = re.fullmatch(r"(\d{1,2})%\s*Recovery", end, re.IGNORECASE)
    if m:
        return f"{int(m.group(1))}%"
    return end.upper() if end.upper() in ("IBP", "FBP") else None


def _first_failed_cut(verdict) -> dict:
    for c in verdict.cuts:
        if not c.get("ok"):
            return {"cut": _cut_label(c.get("test")), "value": c.get("value"),
                    "low": c.get("low"), "high": c.get("high")}
    return {}


def _limits_record(specs, qc_name: Optional[str] = None) -> dict:
    if specs is None:
        return {"source": None}
    items = list(specs.specs.items())
    if qc_name:
        key = qc_name.strip().casefold()
        matched = [pair for pair in items if pair[0][0] == key]
        if matched:
            items = matched
    return {"source": "lem", "uid": specs.uid, "fetched_at": iso(specs.fetched_at),
            "specs": [{"test": t, "low": sp.low, "high": sp.high, "expected": sp.expected,
                       "correction": sp.correction} for (_n, t), sp in items]}


def _skip_names(conn, inst: dict) -> set:
    """Lab IDs that are not customer samples: the CAL name and QC names."""
    names = set()
    if inst["settings"].get("cal_name"):
        names.add(inst["settings"]["cal_name"].strip().casefold())
    for v in cs_store.verdicts.list_for(inst["id"], limit=200, db=conn):
        names.add(str(v["qc_name"]).strip().casefold())
    specs = limits(inst["id"], db=conn, fetch=False)
    if specs is not None:
        names |= set(specs.targets)
    return names


def samples_before_fail(iid: str, verdict: dict, *, db=None) -> list:
    """This GC's samples other than blanks, CAL and QC, injected after the
    latest of (the last passing QC, the end of the last QC only, 24 h before)
    and before the failed QC (spec §9; bounds from qc_gate)."""
    with store.connection(_db(db)) as conn:
        inst = cs_store.cs_instrument.get(iid, db=conn)
        failed = store.local_dt(verdict["injection_dt"])
        last_pass = cs_store.verdicts.last_pass(iid, before_local=failed, db=conn)
        ended = cs_status.to_local(inst["qc_only_ended_at"]) if inst.get("qc_only_ended_at") else None
        start, end = qc_gate.samples_before_bounds(
            failed, store.local_dt(last_pass["injection_dt"]) if last_pass else None, ended)
        start, end = store.local_dt(start), store.local_dt(end)
        skip = _skip_names(conn, inst)
        out = []
        for r in conn.execute("SELECT id, lab_id, injection_dt, status FROM samples "
                              "WHERE instrument_id=? AND injection_dt > ? AND injection_dt < ? "
                              "AND is_blank=0 ORDER BY injection_dt, id", (iid, start, end)):
            if (r["lab_id"] or "").strip().casefold() in skip:
                continue
            run = cs_store.runs.by_sample(r["id"], db=conn)
            if run is not None and run["kind"] in ("blank", "cal", "qc"):
                continue
            out.append({"sample_id": r["id"], "lab_id": r["lab_id"],
                        "injection_dt": r["injection_dt"], "status": r["status"]})
    return out


def _fail_in(conn, inst: dict, s: dict, verdict, now: datetime) -> dict:
    """A failed first verdict's effects, inside the verdict's transaction:
    QC only on, the active sequence paused, the review notes (spec §9)."""
    iid = inst["id"]
    started = start_qc_only(iid, by=QC_BY, reason=f"QC failed: {verdict.reason}"[:200], conn=conn)
    store.instrument_events.add(conn, iid, "qc_failed", by=QC_BY,
                                detail={"sample_id": s["id"], "reason": verdict.reason})
    seq = cs_store.sequences.active_for(iid, db=conn)
    paused = vial = None
    if seq is not None:
        vial = sequences.current_vial(conn, seq)
        if seq["state"] in ("starting", "running"):
            sequences.pause(seq["id"], by=QC_BY, reason="qc-failed", conn=conn)
            paused = seq["id"]
    noted = note_samples_before(conn, iid, s["injection_dt"])
    return {"paused": paused, "vial": vial, "noted": noted, "qc_only_started": started}


def note_samples_before(conn, iid: str, injection_dt: str) -> list:
    """Inside a failed QC's transaction (a judged fail, or a QC treated as
    failed): "ran before a failed QC (<when>)" on each sample
    ``samples_before_fail`` names; the sample ids noted."""
    import pipeline
    note = NOTE.format(when=store.local_dt(injection_dt)[:16])
    noted = []
    for x in samples_before_fail(iid, {"injection_dt": injection_dt}, db=conn):
        current = store.samples.get(x["sample_id"], db=conn).get("review_note")
        if current and note in current:
            continue
        combined = "; ".join(p for p in (current, note) if p)
        store.samples.update(x["sample_id"], review_note=pipeline._review_note(
            conn, x["sample_id"], combined), db=conn)
        noted.append(x["sample_id"])
    return noted


def _after_verdict(db, now, inst: dict, s: dict, verdict, first: bool,
                   fail: Optional[dict]) -> None:
    """After the commit: live updates and the alert (never inside the transaction)."""
    iid = inst["id"]
    live.publish("qc", {"instrument_id": iid})
    if fail is not None:
        live.publish_samples(fail["noted"])
        cs_status.note_live(iid, qc_only=True)
        if fail["paused"]:
            live.publish("sequence", {"instrument_id": iid})
        cs_status.alert(iid, "qc-failed", dict({"instrument": inst.get("name") or iid,
                                                "vial": fail["vial"]}, **_first_failed_cut(verdict)),
                        dedupe_key=f"qc-failed:{s['id']}", db=db, now=now)
    elif first and verdict.outcome == "no-verdict":
        cs_status.alert(iid, "qc-no-limits", {"instrument": inst.get("name") or iid},
                        dedupe_key=f"qc-no-limits:{s['id']}", db=db, now=now)


def _record(db, now, inst: dict, s: dict, rev_no: int, run: Optional[dict], qc_name: str,
            verdict, specs) -> dict:
    iid = inst["id"]
    fail = None
    with store.connection(db) as conn:
        with store.write_txn(conn):
            first = cs_store.verdicts.first_for_sample(s["id"], db=conn) is None
            vid = cs_store.verdicts.add(
                sample_id=s["id"], revision=rev_no, instrument_id=iid,
                run_id=run["id"] if run else None, qc_name=qc_name, injection_dt=s["injection_dt"],
                at=iso(now), outcome=verdict.outcome, reason=verdict.reason,
                cuts=[dict(c) for c in verdict.cuts], limits=_limits_record(specs, qc_name), first=first,
                db=conn)
            store.instrument_events.add(conn, iid, "qc_verdict", by=QC_BY, detail={
                "sample_id": s["id"], "revision": rev_no, "outcome": verdict.outcome,
                "first": first, "run_id": run["id"] if run else None})
            if first and verdict.outcome == "fail":
                fail = _fail_in(conn, inst, s, verdict, now)
    _after_verdict(db, now, inst, s, verdict, first, fail)
    return {"verdict_id": vid, "outcome": verdict.outcome, "first": first,
            "noted": (fail or {}).get("noted", [])}


def on_final(sample_id: int, *, db=None, now=None, fetch=None) -> Optional[dict]:
    """Judge a sample whose revision just became final, if it is a QC: linked
    to a ``qc`` run, or unlinked and named like a QC sample LEM lists for this
    GC (spec §9 "Which samples"). Each revision is judged once."""
    db = _db(db)
    now = utc_now(now)
    s = store.samples.get(sample_id, db=db)
    if s is None or s.get("status") != "final" or s.get("current_revision") is None:
        return None
    rev_no = s["current_revision"]
    if any(v.get("revision") == rev_no for v in cs_store.verdicts.for_sample(sample_id, db=db)):
        return None
    iid = s["instrument_id"]
    run = cs_store.runs.by_sample(sample_id, db=db)
    if run is not None and run["kind"] != "qc":
        return None
    lab = (s.get("lab_id") or "").strip()
    if run is None:
        known = limits(iid, db=db, now=now, fetch=False) or (
            None if fetch is False else limits(iid, db=db, now=now, fetch=fetch))
        if known is None or lab.casefold() not in known.targets:
            return None
    specs = limits(iid, db=db, now=now, fetch=fetch)
    qc_name = (run["name"] if run else lab).strip()
    inst = cs_store.cs_instrument.get(iid, db=db)
    tests = specs.targets.get(qc_name.casefold(), ()) if specs else ()
    columns = cs_settings.qc_columns_for(inst["settings"], tests)
    verdict = qc_gate.judge(_results(store.get_revision(sample_id, rev_no, db=db)), qc_name,
                            specs, columns, forms_for(iid, db=db), now)
    return _record(db, now, inst, s, rev_no, run, qc_name, verdict, specs)

def _rejudge(db, now: datetime, v: dict) -> bool:
    iid = v["instrument_id"]
    specs = limits(iid, db=db, now=now)
    if specs is None:
        return False
    s = store.samples.get(v["sample_id"], db=db)
    rev = store.get_revision(v["sample_id"], v["revision"], db=db)
    if s is None or rev is None:
        return False
    inst = cs_store.cs_instrument.get(iid, db=db)
    tests = specs.targets.get(str(v["qc_name"]).casefold(), ())
    verdict = qc_gate.judge(_results(rev), v["qc_name"], specs,
                            cs_settings.qc_columns_for(inst["settings"], tests),
                            forms_for(iid, db=db), now)
    if verdict.outcome == "no-verdict":
        return False
    fail = None
    with store.connection(db) as conn:
        with store.write_txn(conn):
            cur = cs_store.verdicts.first_for_sample(v["sample_id"], db=conn)
            if cur is None or cur["id"] != v["id"] or cur["outcome"] != "no-verdict":
                return False
            cs_store.verdicts.update(v["id"], outcome=verdict.outcome, reason=verdict.reason,
                                     cuts=[dict(c) for c in verdict.cuts],
                                     limits=_limits_record(specs, v["qc_name"]),
                                     updated_at=iso(now), db=conn)
            store.instrument_events.add(conn, iid, "qc_verdict", by=QC_BY, detail={
                "sample_id": v["sample_id"], "revision": v["revision"],
                "outcome": verdict.outcome, "rejudged": True})
            if verdict.outcome == "fail":
                fail = _fail_in(conn, inst, s, verdict, now)
            active_running = (verdict.outcome == "pass"
                              and (cs_store.sequences.active_for(iid, db=conn) or {}).get("state") == "running")
    _after_verdict(db, now, inst, s, verdict, False, fail)
    if verdict.outcome == "pass":
        live.publish("sequence", {"instrument_id": iid})
        if active_running:
            sequences.wake_agent(iid, QC_BY, db)
    return True


def _missed(db) -> list:
    """Final samples linked to a ``qc`` run of an active sequence whose current
    revision has no verdict (a judgement that failed midway rolled back)."""
    active = ", ".join("?" for _ in cs_store.ACTIVE)
    with store.connection(db) as conn:
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT x.id FROM sequence_runs r "
            "JOIN sequences q ON q.id = r.sequence_id JOIN samples x ON x.id = r.sample_id "
            f"WHERE r.kind='qc' AND q.state IN ({active}) AND x.status='final' "
            "AND x.current_revision IS NOT NULL AND NOT EXISTS (SELECT 1 FROM qc_verdicts v "
            "WHERE v.sample_id = x.id AND v.revision = x.current_revision) ORDER BY x.id",
            tuple(cs_store.ACTIVE))]


def refresh_limits(*, db=None, now=None) -> int:
    """Fetch LEM's limits for every GC with a LEM machine (60 s in memory, the
    last good kept), so the Worker's judgements (stored limits only) stay
    fresh; how many GCs have limits now."""
    db = _db(db)
    n = 0
    for row in store.instruments.list(db=db):
        if row.get("lem_machine_uid"):
            try:
                n += limits(row["id"], db=db, now=now) is not None
            except Exception:  # noqa: BLE001 - LEM is never worth failing the ticker
                log.exception("qc_check: refreshing LEM's limits for %s failed", row["id"])
    return n


def rejudge_pending(*, db=None, now=None) -> int:
    """The ticker's QC pass (every 60 s); how many verdicts changed or were
    added: re-judge, in place, every first ``no-verdict`` of a run in an
    active sequence, and judge a linked QC whose judgement failed midway."""
    db = _db(db)
    now = utc_now(now)
    refresh_limits(db=db, now=now)
    n = 0
    for v in cs_store.verdicts.no_verdict_in_active(db=db):
        try:
            if _rejudge(db, now, v):
                n += 1
        except Exception:  # noqa: BLE001 - one bad verdict never stops the others
            log.exception("qc_check: re-judging verdict %s failed", v.get("id"))
    for sid in _missed(db):
        try:
            if on_final(sid, db=db, now=now) is not None:
                n += 1
        except Exception:  # noqa: BLE001
            log.exception("qc_check: judging sample %s again failed", sid)
    return n


# ── QC-only actions (spec §11) ──────────────────────────────────────────────

def _on_inst(conn, iid: str) -> dict:
    inst = cs_store.cs_instrument.get(iid, db=conn)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    if inst.get("qc_only") is None:
        raise Refused("not-on", f"QC only is not on for {inst.get('name') or iid}.")
    return inst


def _qc_only_target(conn, inst: dict, by: str, now: datetime) -> tuple:
    """The active sequence, or a new QC-only carrier started the normal way."""
    seq = cs_store.sequences.active_for(inst["id"], db=conn)
    if seq is not None:
        return seq, False
    seq_id = cs_store.sequences.create(inst["id"], state="starting", by=by,
                                       method=inst["settings"].get("default_method"), carrier=True,
                                       at=iso(now), db=conn)
    cs_store.sequences.update(seq_id, started_at=iso(now), db=conn)
    store.instrument_events.add(conn, inst["id"], "sequence_started", by=by,
                                detail={"sequence_id": seq_id, "carrier": True})
    return cs_store.sequences.get(seq_id, db=conn), True


def _qc_only_insert(iid: str, *, by: str, db, build, detail: dict) -> dict:
    """Insert ``build(conn, inst)``'s rows at the QC-only place (Contract
    note 13) of the active sequence or a new carrier, in one transaction."""
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            inst = _on_inst(conn, iid)
            plan = build(conn, inst)
            seq, created = _qc_only_target(conn, inst, by, now)
            rows_now = cs_store.runs.list_for(seq["id"], db=conn)
            ids = sequences.insert_rows(conn, seq, inst, plan["rows"],
                                        position=sequences.qc_only_position(rows_now),
                                        added_in_qc_only=plan["qc_only_runs"],
                                        reuse_same_name=plan["reuse"])
            try:                                             # plan §3.9 (rolls back)
                sequences.check_qc_first(rows_now, cs_store.runs.list_for(seq["id"], db=conn))
            except Refused as exc:
                if exc.reason == "qc-first" and plan.get("qc_first_text"):
                    raise Refused("qc-first", plan["qc_first_text"]) from None
                raise
            store.instrument_events.add(conn, iid, "sequence_edited", by=by,
                                        detail=dict(detail, sequence_id=seq["id"], inserted=ids))
    if created:
        sequences.wake_agent(iid, by, db)
    live.publish("sequence", {"instrument_id": iid})
    live.publish("qc", {"instrument_id": iid})
    return sequences.view(seq["id"], db=db, now=now)


def run_calibration(iid: str, *, blank_first: Any, by: str, db=None) -> dict:
    """A Blank (if ``blank_first``) and a CAL run on ``cal_vial`` named ``cal_name``."""
    if not isinstance(blank_first, bool):
        raise BadRequest("blank_first must be true or false")

    def build(conn, inst):
        cal = inst["settings"].get("cal_name")
        if not cal:
            raise Refused("no-cal-name", "Set the CAL name in Setup (Run from the hub: Tray and vials) first.")
        rows = ([{"name": "Blank", "kind": "blank", "vial": None}] if blank_first else [])
        rows.append({"name": cal, "kind": "cal", "vial": None})
        return {"rows": rows, "qc_only_runs": True, "reuse": False}
    return _qc_only_insert(iid, by=by, db=db, build=build,
                           detail={"qc_only": "calibration", "blank_first": blank_first})


def run_qc(iid: str, *, count: Any, by: str, db=None) -> dict:
    """``count`` (1-10) QC runs of LEM's QC sample, one new ``batch_id``."""
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 10:
        raise BadRequest("count must be a whole number from 1 to 10")
    batch = secrets.token_hex(6)

    def build(conn, inst):
        specs = limits(iid, db=conn, fetch=False)
        if specs is None or not specs.targets:
            raise Refused("no-qc-name", "LEM names no QC sample for this GC yet; check its LEM "
                                        "machine on the instrument page.")
        name = specs.names.get(next(iter(specs.targets)))
        return {"rows": [{"name": name, "kind": "qc", "vial": None, "batch_id": batch}
                         for _ in range(count)], "qc_only_runs": True, "reuse": False}
    return _qc_only_insert(iid, by=by, db=db, build=build,
                           detail={"qc_only": "qc-batch", "count": count, "batch_id": batch})


def _latest_fail(conn, iid: str) -> Optional[dict]:
    return next((v for v in cs_store.verdicts.list_for(iid, limit=50, db=conn)
                 if v.get("first") and v["outcome"] == "fail"), None)


REQUEUE_QC_FIRST = "Run a QC batch first: the samples go back after it."


def requeue(iid: str, *, sample_ids: Any, by: str, db=None) -> dict:
    """"Put back in the queue": copies of the samples that ran before the
    failed QC (or the chosen ones) after the QC-only runs; each reuses its
    original vial when no other name holds it."""
    if sample_ids is not None and (not isinstance(sample_ids, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in sample_ids)):
        raise BadRequest("sample_ids must be a list of sample ids, or null for all")

    def build(conn, inst):
        failed = _latest_fail(conn, iid)
        if failed is None:
            raise Refused("no-failed-qc", "There is no failed QC to put samples back from.")
        before = samples_before_fail(iid, failed, db=conn)
        if sample_ids is not None:
            known = {x["sample_id"] for x in before}
            if not set(sample_ids) <= known:
                raise BadRequest("only samples that ran before the failed QC can be put back")
            before = [x for x in before if x["sample_id"] in set(sample_ids)]
        rows = []
        for x in before:
            if not cs_rules.valid_sample_name(x["lab_id"]):
                continue
            run = cs_store.runs.by_sample(x["sample_id"], db=conn)
            rows.append({"name": x["lab_id"], "kind": "sample", "vial": run["vial"] if run else None,
                         "note": f"put back after a failed QC (sample {x['sample_id']})"})
        if not rows:
            raise Refused("nothing", "No sample that ran before the failed QC can be put back.")
        return {"rows": rows, "qc_only_runs": False, "reuse": True,
                "qc_first_text": REQUEUE_QC_FIRST}
    return _qc_only_insert(iid, by=by, db=db, build=build, detail={"qc_only": "requeue"})


def _newest_batch(conn, iid: str, since: Optional[str]) -> list:
    """The runs of the batch of the most recently started QC run since QC only
    began (that run alone when it has no batch), "no result" reruns left out."""
    start = parse_iso(since)
    qc_runs = []
    for s in cs_store.sequences.list_for(iid, states=None, limit=20, db=conn):
        qc_runs += [r for r in cs_store.runs.list_for(s["id"], db=conn)
                    if r["kind"] == "qc" and r["state"] != "removed"
                    and r.get("resolution") != "rerun-qc"]
    started = [r for r in qc_runs if parse_iso(r.get("started_at")) is not None
               and (start is None or parse_iso(r["started_at"]) >= start)]
    if not started:
        return []
    newest = max(started, key=lambda r: parse_iso(r["started_at"]))
    if newest.get("batch_id") is None:
        return [newest]
    return [r for r in qc_runs if r.get("batch_id") == newest["batch_id"]]


def end_qc_only(iid: str, *, by: str, resume: Any, db=None) -> dict:
    """Only a person ends QC only, and only when the newest batch has every
    run passed and none waiting or in flight (spec §11); ``resume`` resumes
    the paused sequence."""
    if not isinstance(resume, bool):
        raise BadRequest("resume must be true or false")
    db = _db(db)
    now = utc_now()
    resumed = None
    with store.connection(db) as conn:
        with store.write_txn(conn):
            inst = _on_inst(conn, iid)
            name = inst.get("name") or iid
            batch = _newest_batch(conn, iid, inst["qc_only"]["since"])
            if not batch:
                raise Refused("no-batch", f"Run a QC batch on {name} first: QC only ends only when "
                                          f"every QC in the newest batch passed.")
            bad = [r for r in batch if r["state"] != "ended" or (
                (sequences.run_verdict(conn, r) or {}).get("outcome") != "pass")]
            if bad:
                raise Refused("batch-not-passed", f"{len(bad)} QC run(s) in the newest batch have "
                                                  f"not passed yet.")
            cs_store.cs_instrument.end_qc_only(iid, at=iso(now), db=conn)
            store.instrument_events.add(conn, iid, "qc_only_ended", by=by, detail={
                "resume": resume, "batch_id": batch[0].get("batch_id")})
            seq = cs_store.sequences.active_for(iid, db=conn)
            if resume and seq is not None and seq["state"] == "paused":
                cs_store.sequences.update(seq["id"], state="running" if seq.get("first_ask_at")
                                          else "starting", paused_at=None, paused_by=None,
                                          pause_reason=None, db=conn)
                store.instrument_events.add(conn, iid, "sequence_resumed", by=by,
                                            detail={"sequence_id": seq["id"], "after": "qc-only"})
                resumed = seq["id"]
    live.publish("qc", {"instrument_id": iid})
    live.publish("sequence", {"instrument_id": iid})
    cs_status.note_live(iid, qc_only=False)
    person = by.rsplit(" (", 1)[0] if by.endswith(")") else by
    cs_status.alert(iid, "qc-only-ended", {"instrument": name, "person": person}, db=db, now=now)
    if resumed is not None:
        sequences.wake_agent(iid, by, db)
    return view(iid, db=db, now=now)


# ── the QC view (GET /api/instruments/<id>/qc) ──────────────────────────────

def _brief(v: Optional[dict]) -> Optional[dict]:
    if not v:
        return None
    return {"id": v["id"], "sample_id": v["sample_id"], "revision": v["revision"],
            "run_id": v.get("run_id"), "qc_name": v["qc_name"], "injection_dt": v["injection_dt"],
            "outcome": v["outcome"], "reason": v.get("reason"), "cuts": v.get("cuts"),
            "first": bool(v.get("first")), "at": v.get("at")}


def _batch_view(conn, iid: str, since: Optional[str]) -> list:
    out = []
    for r in _newest_batch(conn, iid, since):
        rev = store.get_revision(r["sample_id"], db=conn) if r.get("sample_id") else None
        cal = _results_of(rev.get("calibration_used")) if rev else None
        out.append({"run_id": r["id"], "state": r["state"], "vial": r["vial"],
                    "batch_id": r.get("batch_id"), "started_at": r.get("started_at"),
                    "verdict": _brief(sequences.run_verdict(conn, r)),
                    "calibration": Path(str(cal["cdf"])).name if cal and cal.get("cdf") else None,
                    "corrections": _results_of(rev.get("corrections_used")) if rev else None})
    return out


def _cal_runs(conn, iid: str, since: Optional[str]) -> list:
    start = parse_iso(since)
    out = []
    for s in cs_store.sequences.list_for(iid, states=None, limit=20, db=conn):
        for r in cs_store.runs.list_for(s["id"], db=conn):
            began = parse_iso(r.get("started_at"))
            if r["kind"] != "cal" or not r.get("added_in_qc_only") or r["state"] == "removed":
                continue
            if began is not None and start is not None and began < start:
                continue
            sid = r.get("sample_id")
            out.append({"run_id": r["id"], "state": r["state"], "started_at": r.get("started_at"),
                        "sample_id": sid, "open_url": (f"/calibration?instrument={iid}&sample={sid}"
                                                       if sid else None)})
    return out


def view(iid: str, *, db=None, now=None) -> dict:
    db = _db(db)
    now = utc_now(now)
    inst = cs_store.cs_instrument.get(iid, db=db)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    specs = limits(iid, db=db, now=now)
    pairs = pairing(iid, db=db, now=now)
    qc_cf = next(iter(specs.targets), None) if specs is not None and specs.targets else None
    tests = list(specs.targets[qc_cf]) if qc_cf else []
    on = inst.get("qc_only")
    with store.connection(db) as conn:
        failed = _latest_fail(conn, iid) if on else None
        before = samples_before_fail(iid, failed, db=conn) if failed else []
        batch = _batch_view(conn, iid, on["since"]) if on else []
        cal_runs = _cal_runs(conn, iid, on["since"]) if on else []
    events = store.instrument_events.latest_by_kind(iid, db=db)
    saved = events.get("calibration_saved")
    row = store.instruments.get(iid, db=db) or {}
    cdf_name = Path(str(row["calibration_cdf"])).name if row.get("calibration_cdf") else None
    # v9 lane U: the run the calibration CDF came from (the run page's CAL rows, the
    # Calibration page's ?sample=): the newest calibration_cdf event, when it names this file
    cdf_event = (events.get("calibration_cdf") or {}).get("detail")
    cdf_event = cdf_event if isinstance(cdf_event, dict) else {}
    cal_sid = cdf_event.get("sample_id") if cdf_name and cdf_event.get("file") == cdf_name else None
    return {
        "instrument_id": iid, "instrument_name": inst.get("name") or iid, "qc_only": on,
        "qc_only_ended_at": inst.get("qc_only_ended_at"),
        "verdicts": [_brief(v) for v in cs_store.verdicts.list_for(iid, limit=20, db=db)],
        "failed": _brief(failed), "samples_before_fail": before, "pairing": pairs,
        "ever_matched": ever_matched(iid, tests, db=db),
        "limits": None if specs is None else {
            "uid": specs.uid, "fetched_at": iso(specs.fetched_at),
            "age_minutes": round((now - specs.fetched_at).total_seconds() / 60, 1),
            "qc_name": specs.names.get(qc_cf) if qc_cf else None, "tests": tests},
        "batch": batch, "cal_runs": cal_runs,
        "calibration": {"cdf": cdf_name, "sample_id": cal_sid if isinstance(cal_sid, int) else None,
                        "saved_by": (saved or {}).get("by"), "saved_at": (saved or {}).get("at")},
    }
