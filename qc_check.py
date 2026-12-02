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
import sequences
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


def _limits_record(specs) -> dict:
    if specs is None:
        return {"source": None}
    return {"source": "lem", "uid": specs.uid, "fetched_at": iso(specs.fetched_at),
            "specs": [{"test": t, "low": sp.low, "high": sp.high, "expected": sp.expected,
                       "correction": sp.correction} for (_n, t), sp in specs.specs.items()]}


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
    import pipeline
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
    note = NOTE.format(when=str(s["injection_dt"])[:16])
    noted = []
    for x in samples_before_fail(iid, {"injection_dt": s["injection_dt"]}, db=conn):
        current = store.samples.get(x["sample_id"], db=conn).get("review_note")
        if current and note in current:
            continue
        combined = "; ".join(p for p in (current, note) if p)
        store.samples.update(x["sample_id"], review_note=pipeline._review_note(
            conn, x["sample_id"], combined), db=conn)
        noted.append(x["sample_id"])
    return {"paused": paused, "vial": vial, "noted": noted, "qc_only_started": started}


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
                cuts=[dict(c) for c in verdict.cuts], limits=_limits_record(specs), first=first,
                db=conn)
            store.instrument_events.add(conn, iid, "qc_verdict", by=QC_BY, detail={
                "sample_id": s["id"], "revision": rev_no, "outcome": verdict.outcome,
                "first": first, "run_id": run["id"] if run else None})
            if first and verdict.outcome == "fail":
                fail = _fail_in(conn, inst, s, verdict, now)
    _after_verdict(db, now, inst, s, verdict, first, fail)
    return {"verdict_id": vid, "outcome": verdict.outcome, "first": first,
            "noted": (fail or {}).get("noted", [])}


def on_final(sample_id: int, *, db=None, now=None) -> Optional[dict]:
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
        known = limits(iid, db=db, now=now, fetch=False) or limits(iid, db=db, now=now)
        if known is None or lab.casefold() not in known.targets:
            return None
    specs = limits(iid, db=db, now=now)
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
                                     limits=_limits_record(specs), updated_at=iso(now), db=conn)
            store.instrument_events.add(conn, iid, "qc_verdict", by=QC_BY, detail={
                "sample_id": v["sample_id"], "revision": v["revision"],
                "outcome": verdict.outcome, "rejudged": True})
            if verdict.outcome == "fail":
                fail = _fail_in(conn, inst, s, verdict, now)
    _after_verdict(db, now, inst, s, verdict, False, fail)
    return True


def rejudge_pending(*, db=None, now=None) -> int:
    """Re-judge, in place, every first ``no-verdict`` of a run in an active
    sequence (the ticker calls it every 60 s); how many changed."""
    db = _db(db)
    now = utc_now(now)
    n = 0
    for v in cs_store.verdicts.no_verdict_in_active(db=db):
        try:
            if _rejudge(db, now, v):
                n += 1
        except Exception:  # noqa: BLE001 - one bad verdict never stops the others
            log.exception("qc_check: re-judging verdict %s failed", v.get("id"))
    return n
