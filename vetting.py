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
                "lem-missing": "LEM doesn't list this GC's machine.",
                "lem-no-poll": "LEM has no check-in from this GC's machine.",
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
                _suppress(conn, iid, False)          # a person's on re-arms the LEM check
    if not on:
        return False
    log.warning("vetting on for %s by %s: %s", iid, by, words)
    _changed(iid, db)
    facts = {"instrument": name, "reason_code": code}
    if code is None:
        facts["person"] = _person(by)
    _alert(iid, "vetting-on", facts, db, now)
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
                _suppress(conn, iid, True)           # same transaction: never off without it
    if not off:
        return False
    log.warning("vetting off for %s by %s (%d still waiting)", iid, by, waiting)
    _changed(iid, db)
    facts = {"instrument": name}
    if by != LEM_CHECK_BY:
        facts.update(person=_person(by), runs=waiting)
    _alert(iid, "vetting-off", facts, db, now)
    return True


def _alert(iid: str, event: str, facts: dict, db, now) -> None:
    """The vetting-on/-off alert. A change of state always alerts (the phone
    never says the opposite of the hub); only a repeat of the GC's newest
    vetting alert (the same event) within ``ALERT_EVERY`` is dropped. Every
    on/off is also an ``instrument_events`` row and a live event."""
    key = f"vetting:{iid}:"
    try:
        last = cs_store.outbox.newest(key_prefix=key, db=db)
    except Exception:  # noqa: BLE001 - an alert is never worth failing the change
        log.exception("vetting: the last alert for %s could not be read", iid)
        last = None
    at = parse_iso(last["at"]) if last else None
    if last and last["event"] == event and at is not None and now - at < ALERT_EVERY:
        log.info("vetting: %s alert for %s not sent again (sent %s)", event, iid, iso(at))
        return
    cs_status.alert(iid, event, facts, dedupe_key=key + iso(now), db=db, now=now)


# ── the LEM check (cs_ticker, every 60 s) ───────────────────────────────────

CHECK_KEY = "vetting_check"           # settings_kv: the check's own memory (survives a restart)
STALE = timedelta(minutes=30)         # last_poll older than this: LEM isn't reading the GC (on)
FRESH = timedelta(minutes=5)          # last_poll at most this old: LEM reads it again (may go off)
UNREACHABLE = timedelta(minutes=30)   # LEM gave no answer, or none for this GC, this long: on
ALERT_EVERY = timedelta(minutes=30)   # a repeat of the same vetting alert for a GC: not sooner


def _load_check(db) -> dict:
    raw = store.settings_kv.get(CHECK_KEY, db=db)
    try:
        val = json.loads(raw) if raw else {}
    except ValueError:
        val = {}
    val = val if isinstance(val, dict) else {}
    for k in ("gcs", "last_poll"):
        if not isinstance(val.get(k), dict):
            val[k] = {}
    return val


def _save_check(db, state: dict) -> None:
    store.settings_kv.set(CHECK_KEY, json.dumps(state, sort_keys=True), db=db)


SUPPRESSED_KEY = "vetting_off_by_hand:{iid}"   # a person turned it off: the check waits


def _suppress(db, iid: str, on: bool) -> None:
    """A person's off makes the check leave the GC alone until it sees LEM
    reading it again; a person's on (or that reading) clears it. ``db`` may
    be the caller's connection inside ``write_txn`` (turn_on/turn_off write it
    in their own transaction); raises on failure."""
    key = SUPPRESSED_KEY.format(iid=iid)
    if on:
        store.settings_kv.set(key, "1", db=db)
    elif store.settings_kv.get(key, db=db) is not None:
        store.settings_kv.delete(key, db=db)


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

    Only ``last_poll`` counts (with hysteresis): more than 30 min old turns
    vetting on at once; at most 5 min old is "reading again" (the check may
    turn its own vetting off); in between nothing changes. (``last_poll`` is
    the bench PC's local wall time, read as hub-local: same zone, but the
    hour repeated when daylight saving ends can read an hour off;
    ``lem_machines._stamp``.) LEM's ``live`` flag is not read: it is false on
    every machine while LEM's live road is dark, and a flag that comes and
    goes would turn vetting on and off with it (the review's probe). A stale
    ``last_poll`` turns vetting on at once (``since`` = that poll). No usable
    answer from LEM, a list without the GC's machine, or the machine with no
    ``last_poll`` gets 30 minutes' grace (per GC, kept in the store) before
    vetting turns on. Off: only a vetting the check itself turned on, only
    while reading, and only when nothing of the GC waits. A person's off
    sticks until the check sees the GC read again."""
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
    for row in gcs:
        iid, uid = row["id"], row["lem_machine_uid"]
        gc = state["gcs"].setdefault(iid, {})
        try:
            r = (lem_machines.reading(payload, uid) if reachable
                 else {"found": False, "live": None, "last_poll": None})
            if r["last_poll"] is not None:
                state["last_poll"][uid] = iso(r["last_poll"])
            gc.pop("problem_since", None)                # v9.0.0-dev's key: no longer used
            if r["found"] and r["last_poll"] is not None:
                gc.pop("unknown_since", None)
                age = now - r["last_poll"]
                if FRESH < age <= STALE:
                    continue        # between: no change either way (hysteresis, no flapping)
                if age <= FRESH:
                    if _suppressed(db, iid):
                        _suppress(db, iid, False)        # seen reading: the check re-arms
                    cur = cs_store.vetting.get(iid, db=db)
                    if (cur["on"] and cur["by"] == LEM_CHECK_BY
                            and turn_off(iid, by=LEM_CHECK_BY, db=db, now=now,
                                         only_if_none_wait=True)):
                        out["off"].append(iid)
                    continue
                code, since = "lem-stopped", r["last_poll"]
            else:
                # unknown: no answer, the machine not listed, or listed with no
                # check-in: 30 minutes' grace (a poll that comes and goes never flaps)
                if not gc.get("unknown_since"):
                    gc["unknown_since"] = iso(now)
                unknown = parse_iso(gc["unknown_since"]) or now
                if now - unknown < UNREACHABLE:
                    continue                             # the grace: not long enough yet
                code = ("lem-unreachable" if not reachable else
                        "lem-no-poll" if r["found"] else "lem-missing")
                since = parse_iso(state["last_poll"].get(uid)) or unknown
            if _suppressed(db, iid) or cs_store.vetting.get(iid, db=db)["on"]:
                continue
            if turn_on(iid, by=LEM_CHECK_BY, reason=code, since=since, db=db, now=now):
                out["on"].append(iid)
        except Exception:  # noqa: BLE001 - one GC never stops the others
            log.exception("vetting: the LEM check failed for %s", iid)
            out["errors"].append(iid)
    state.pop("unreachable_since", None)        # v9.0.0-dev's global clock: now per GC
    state.pop("live_seen", None)
    try:
        if json.dumps(state, sort_keys=True) != before:   # only this thread writes it
            _save_check(db, state)
    except Exception:  # noqa: BLE001
        log.exception("vetting: the LEM check's state could not be saved")
    return out


# ── the hold ────────────────────────────────────────────────────────────────

def hold_on_final(conn, sample: dict) -> bool:
    """Inside the transaction that makes ``sample`` final (``conn`` in
    ``write_txn``; ``pipeline.Worker._write_final`` calls it after the new
    revision and status, before the export decision; the history import too):
    while vetting is on for its GC (``vetting_since`` is set only then, so a
    result injected at or after it is covered), hold it. An approved sample
    made final again (a reprocess, a conflict Replace) is held again: its
    values changed, so a person looks again (the approval record stays as
    history). With vetting off a held sample keeps its hold, and an approved
    one its approval. True when it is held (again) just now."""
    if sample is None:
        return False
    st = cs_store.vetting.get(sample["instrument_id"], db=conn)
    on = st is not None and st["since"] is not None
    if not on:
        return False
    if sample.get("vetting_hold"):
        return cs_store.vetting.rehold(sample["id"], db=conn)
    cs_store.vetting.hold(sample["id"], db=conn)
    return True


# ── batches ─────────────────────────────────────────────────────────────────

NO_VERDICT = "The hub has no verdict for this QC."
LONG_AGO = timedelta(days=3650)       # "last known limits": however old (shown with their age)


def _key(row: dict) -> tuple:
    return (row["injection_dt"] or "", row["id"])


def _qc_names(iid: str, db) -> set:
    """QC names for this GC: every name the hub judged, and LEM's last known
    QC targets (never fetched here)."""
    import qc_check
    names = set(cs_store.vetting.qc_names(iid, db=db))
    specs = qc_check.limits(iid, db=db, fetch=False)
    if specs is not None:
        names |= set(specs.targets) | {n.casefold() for n in specs.names.values()}
    return names


def _qcs_for(iid: str, waiting: list, db) -> list:
    """The QC samples that can cover ``waiting`` (oldest first): the newest
    one at or before the first, and every one up to the last."""
    names = _qc_names(iid, db)
    first, last = waiting[0]["injection_dt"], waiting[-1]["injection_dt"]
    rows = (cs_store.vetting.qc_candidates(iid, names, upto=first, newest=1, db=db)
            + cs_store.vetting.qc_candidates(iid, names, upto=last, after=first, db=db))
    seen, out = set(), []
    for r in rows:
        if r["id"] in seen or r["run_kind"] not in (None, "qc"):
            continue        # a run of another kind named like the QC is not a QC
        if r["run_kind"] is None and str(r["lab_id"] or "").strip().casefold() not in names \
                and not cs_store.verdicts.for_sample(r["id"], db=db):
            continue
        seen.add(r["id"])
        out.append(r)
    return sorted(out, key=_key)


def _short(test: str) -> str:
    import qc_gate
    return qc_gate.short_test(str(test or ""))


def _cut_rows(cuts) -> list:
    out = []
    for c in cuts or ():
        if isinstance(c, dict):
            out.append({"test": c.get("test"), "short": _short(c.get("test")),
                        "value": c.get("value"), "low": c.get("low"), "high": c.get("high"),
                        "ok": bool(c.get("ok"))})
    return out


def _results(rev: Optional[dict]) -> dict:
    val = rev.get("results") if rev else None
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except ValueError:
            val = None
    return val if isinstance(val, dict) else {}


def _last_known_cuts(iid: str, qc: dict, db, now) -> tuple:
    """``(cuts, fetched_at)`` of the QC's result against LEM's last known
    limits, however old; ``([], None)`` when there are none to compare."""
    import cs_settings
    import qc_check
    import qc_gate
    specs = qc_check.limits(iid, db=db, fetch=False)
    if specs is None or qc.get("status") != "final":
        return [], None
    name = str(qc["lab_id"] or "").strip()
    tests = specs.targets.get(name.casefold(), ())
    inst = cs_store.cs_instrument.get(iid, db=db)
    verdict = qc_gate.judge(_results(store.get_revision(qc["id"], db=db)), name, specs,
                            cs_settings.qc_columns_for(inst["settings"], tests),
                            qc_check.forms_for(iid, db=db), max(now, specs.fetched_at),
                            max_age=LONG_AGO)
    return _cut_rows(verdict.cuts), (iso(specs.fetched_at) if verdict.cuts else None)


def _qc_view(iid: str, qc: dict, db, now) -> dict:
    verdicts = cs_store.verdicts.for_sample(qc["id"], db=db)
    v = next((x for x in verdicts if x["revision"] == qc["current_revision"]),
             verdicts[-1] if verdicts else None)
    outcome = v["outcome"] if v else None
    if v is not None:
        reason = v.get("reason") or ""
    elif qc.get("status") != "final":
        reason = f"The QC result is {qc.get('status')}, not final."
    else:
        reason = NO_VERDICT
    cuts, source, fetched = [], None, None
    if v is not None and v.get("cuts"):
        cuts, source = _cut_rows(v["cuts"]), "verdict"
        fetched = (v.get("limits") or {}).get("fetched_at")
    else:
        cuts, fetched = _last_known_cuts(iid, qc, db, now)
        source = "last-known" if cuts else None
    return {"sample_id": qc["id"], "lab_id": qc["lab_id"], "injection_dt": qc["injection_dt"],
            "status": qc["status"], "held": bool(qc.get("vetting_hold")),
            "approved": bool(qc.get("vetted_at")), "outcome": outcome, "reason": reason,
            "verdict_at": v.get("at") if v else None, "cuts": cuts, "limits_source": source,
            "limits_fetched_at": fetched, "open_url": f"/samples/{qc['id']}"}


def _flag_names(raw) -> list:
    out = []
    for f in raw if isinstance(raw, list) else ():
        name = (f.get("name") or f.get("label")) if isinstance(f, dict) else f
        if isinstance(name, str) and name.strip():
            out.append(name.strip()[:60])
    return out


QC_COVERS = timedelta(hours=24)       # a QC vouches for results injected this long after it


def _qc_problem(qc: dict, samples: list, calibrated_local: Optional[str]) -> Optional[dict]:
    """Why a batch's QC counts as no QC (review ruling 5): it ran more than
    24 h before one of the batch's results, or the GC's calibration was saved
    after it. None when it still vouches for them."""
    from datetime import datetime as _dt
    try:
        ran = _dt.fromisoformat(str(qc["injection_dt"]))
        latest = max(_dt.fromisoformat(str(x["injection_dt"])) for x in samples)
    except (TypeError, ValueError):
        return None
    if latest - ran > QC_COVERS:
        return {"code": "old", "text": "This QC ran more than 24 hours before some of these results."}
    if calibrated_local and calibrated_local > str(qc["injection_dt"]):
        return {"code": "calibrated", "text": "The calibration was saved after this QC ran."}
    return None


def _calibrated_local(iid: str, db) -> Optional[str]:
    """When the GC's calibration was last saved, as hub-local naive time."""
    ev = store.instrument_events.latest_by_kind(iid, db=db).get("calibration_saved")
    return cs_status.to_local(ev["at"]) if ev and ev.get("at") else None


def _sequence(seq_id: Optional[int]) -> Optional[dict]:
    return {"id": seq_id, "name": f"Hub sequence {seq_id}"} if seq_id else None


def batches(iid: str, *, db=None, now=None) -> list:
    db = _db(db)
    with store.connection(db) as conn:              # one connection for the whole read
        return _batches(iid, conn, utc_now(now))


def _batches(iid: str, db, now) -> list:
    """The GC's held, unapproved results in injection order, grouped by the QC
    that covers them: the nearest QC sample injected before them on this GC
    (a sample linked to a ``qc`` run, judged as a QC, or named like LEM's QC
    sample), linked to a hub sequence or run by hand. A held QC is in its own
    batch. Each ``{key, qc: {..., outcome, reason, cuts, limits_source} |
    None, qc_problem: {code, text} | None, needs_override, sequence: {id,
    name} | None, samples: [...]}``; ``needs_override`` unless the QC's
    verdict is ``pass`` and it still vouches for them (``qc_problem``: it ran
    more than 24 h before one of them, or a calibration was saved after it:
    the batch then counts as having no QC)."""
    waiting = cs_store.vetting.waiting(iid, db=db)
    if not waiting:
        return []
    qcs = _qcs_for(iid, waiting, db)
    qc_ids = {q["id"] for q in qcs}
    links = cs_store.vetting.run_links([w["id"] for w in waiting], db=db)
    flags = cs_store.vetting.flags_for([w["id"] for w in waiting], db=db)
    groups: dict = {}
    order: list = []
    for w in waiting:
        cover = None
        for q in qcs:
            if _key(q) <= _key(w):
                cover = q
            else:
                break
        k = cover["id"] if cover else None
        if k not in groups:
            groups[k] = {"qc": cover, "samples": []}
            order.append(k)
        groups[k]["samples"].append(w)
    calibrated = _calibrated_local(iid, db)
    out = []
    for k in order:
        g = groups[k]
        qc = _qc_view(iid, g["qc"], db, now) if g["qc"] else None
        problem = _qc_problem(g["qc"], g["samples"], calibrated) if g["qc"] else None
        seq_id = (g["qc"] or {}).get("sequence_id") or next(
            (links[s["id"]]["sequence_id"] for s in g["samples"] if s["id"] in links), None)
        items = []
        for s in g["samples"]:
            kind = links.get(s["id"], {}).get("kind")
            kind = ("qc" if s["id"] in qc_ids else "blank" if s.get("is_blank") or kind == "blank"
                    else kind if kind in ("cal", "test") else "sample")
            items.append({"sample_id": s["id"], "lab_id": s["lab_id"],
                          "injection_dt": s["injection_dt"], "status": s["status"], "kind": kind,
                          "flags": _flag_names(flags.get(s["id"])),
                          "review_note": s.get("review_note"),
                          "open_url": f"/samples/{s['id']}"})
        out.append({"key": f"qc:{k}" if k is not None else "no-qc", "qc": qc,
                    "qc_problem": problem,
                    "needs_override": qc is None or qc["outcome"] != "pass" or problem is not None,
                    "sequence": _sequence(seq_id), "samples": items})
    return out


def sent_before(iid: str, *, db=None, limit: int = 200) -> dict:
    """``{total, samples}``: while vetting is on, the GC's results injected at
    or after ``since`` that went out before the hub noticed (not held, with an
    export row), the newest ``limit`` first. They can't be pulled back; the
    page lists them."""
    db = _db(db)
    st = cs_store.vetting.get(iid, db=db)
    if st is None or st["since"] is None:
        return {"total": 0, "samples": []}
    total, rows = cs_store.vetting.sent_since(iid, since_local=cs_status.to_local(st["since"]),
                                              limit=limit, db=db)
    return {"total": total, "samples": [
        {"sample_id": r["id"], "lab_id": r["lab_id"], "injection_dt": r["injection_dt"],
         "status": r["status"], "open_url": f"/samples/{r['id']}"} for r in rows]}


def overview(*, db=None, now=None) -> dict:
    """``GET /api/vetting``: ``{instruments: [status + batches + sent_before],
    waiting}`` for every enabled GC and any GC with vetting on or results
    waiting; one connection and a bounded number of queries (flags and run
    links in one query each), however many results wait."""
    db = _db(db)
    now = utc_now(now)
    out, total = [], 0
    with store.connection(db) as conn:
        on = cs_store.vetting.on_ids(db=conn)
        counts = cs_store.vetting.waiting_counts(db=conn)
        for row in store.instruments.list(db=conn):
            iid = row["id"]
            if not (row.get("enabled") or iid in on or counts.get(iid)):
                continue
            st = dict(cs_store.vetting.get(iid, db=conn), instrument_id=iid,
                      name=row.get("name") or iid, waiting=int(counts.get(iid, 0)))
            st["batches"] = _batches(iid, conn, now) if st["waiting"] else []
            st["sent_before"] = sent_before(iid, db=conn)
            st["lem_machine_uid"] = row.get("lem_machine_uid")
            total += st["waiting"]
            out.append(st)
    return {"instruments": out, "waiting": total}


# ── approval ────────────────────────────────────────────────────────────────

COMMENT_MIN, COMMENT_MAX = 3, 500
APPROVE_MAX = 500
# The admin break-glass sign-in (web_auth's session method "admin", one of
# store.WEB_SESSION_METHODS) is a shared session, not a person: it can't approve.
BREAK_GLASS_METHOD = "admin"          # pinned to web_auth by tests/chemstation/test_vetting_approve.py


def can_approve(name: Any, method: Any) -> bool:
    """A named person signed in with their own account (never the break-glass
    session, whatever its name)."""
    return isinstance(name, str) and bool(name.strip()) and method != BREAK_GLASS_METHOD


class NoPerson(Exception):
    """No named person is signed in (none, or the admin break-glass session):
    403, "sign in with your own account"."""


def _ids(sample_ids: Any) -> list:
    if (not isinstance(sample_ids, list) or not sample_ids or len(sample_ids) > APPROVE_MAX
            or not all(isinstance(i, int) and not isinstance(i, bool) and i > 0
                       for i in sample_ids)):
        raise BadRequest(f"sample_ids must be a list of 1 to {APPROVE_MAX} sample ids")
    return list(dict.fromkeys(sample_ids))


def comment_problem(comment: Any) -> Optional[str]:
    """Why ``comment`` can't be an approval's explanation (None when it can)."""
    if not isinstance(comment, str) or len(comment.strip()) < COMMENT_MIN:
        return f"Write why these results can go out ({COMMENT_MIN} to {COMMENT_MAX} characters)."
    if len(comment.strip()) > COMMENT_MAX:
        return f"Keep the comment to {COMMENT_MAX} characters."
    return None


def approve(sample_ids: Any, *, by: Optional[str], comment: Any, override_qc: Any = False,
            method: Optional[str] = None, actor: Optional[str] = None, db=None, now=None,
            notifier=None) -> dict:
    """Approve held results of one batch (or single samples of it): ``by`` is
    the signed-in person's name (``web_auth.current_name()``) and ``method``
    the session's sign-in method (``NoPerson`` without a name, or for the
    break-glass session: ``can_approve``), ``comment`` 3–500
    characters (``BadRequest``), ``override_qc`` exactly ``True`` when the
    batch's QC failed or wasn't judged (else ``Refused("qc")``). In one
    transaction: a ``vetting_approvals`` row, ``vetted_at``/``vetted_by``/
    ``vetting_approval_id`` on every sample, then (injection order) an export
    row for each that now passes the gate and has none for its current
    revision, and the ``vetting_approved`` event (``by`` = ``actor``). A
    sample no longer waiting (approved meanwhile, never held) refuses the
    whole call (``Refused("not-waiting")``), so a repeat writes nothing; so
    does one that is not final or has a job queued or running for it
    (``Refused("not-ready")``: approve its new result once it is in).
    Never changes a result or a verdict."""
    import pipeline
    if not can_approve(by, method):
        raise NoPerson("Approving needs a named person: sign in with your own account.")
    by = by.strip()
    ids = _ids(sample_ids)
    problem = comment_problem(comment)
    if problem:
        raise BadRequest(problem)
    comment = comment.strip()
    db = _db(db)
    now = utc_now(now)
    rows = [store.samples.get(i, db=db) for i in ids]
    missing = [i for i, r in zip(ids, rows) if r is None]
    if missing:
        raise NotFound(f"unknown sample {missing[0]}")
    iids = {r["instrument_id"] for r in rows}
    if len(iids) != 1:
        raise BadRequest("Approve the results of one GC at a time.")
    iid = iids.pop()
    _ready(rows, db)
    if not all(pipeline.waiting_for_approval(r) for r in rows):
        n = sum(1 for r in rows if not pipeline.waiting_for_approval(r))
        raise _not_waiting(n)
    batch_of = {s["sample_id"]: b for b in batches(iid, db=db, now=now) for s in b["samples"]}
    keys = {batch_of[i]["key"] for i in ids if i in batch_of}
    if len(keys) != 1 or any(i not in batch_of for i in ids):
        raise BadRequest("Approve one batch at a time (the results covered by one QC).")
    batch = batch_of[ids[0]]
    qc = batch["qc"]
    if batch["needs_override"] and override_qc is not True:
        problem = batch.get("qc_problem")
        what = ("there is no QC before them" if qc is None else
                "their QC failed" if qc["outcome"] == "fail" else
                "there is no valid QC before them (" + problem["text"][:1].lower()
                + problem["text"][1:].rstrip(".") + ")"
                if problem else "their QC wasn't judged")
        raise cs_status.Refused("qc", f"These results can't be approved as they are: {what}. "
                                      "Tick that you have checked them to approve them anyway.")
    overridden = bool(batch["needs_override"])
    ordered = [s["sample_id"] for s in batch["samples"] if s["sample_id"] in set(ids)]
    messages, exported = [], 0
    with store.connection(db) as conn:
        with store.write_txn(conn):
            aid = cs_store.vetting.add_approval(
                iid=iid, at=now, by=by, comment=comment, sample_ids=ordered,
                qc_sample_id=qc["sample_id"] if qc else None,
                qc_outcome=qc["outcome"] if qc else None, qc_overridden=overridden, db=conn)
            _ready([store.samples.get(i, db=conn) for i in ordered], conn)
            n = cs_store.vetting.mark_vetted(ordered, at=now, by=by, approval_id=aid, db=conn)
            if n != len(ordered):
                raise _not_waiting(len(ordered) - n)
            for sid in ordered:
                if not store.samples.is_gated(sid, db=conn):
                    continue                    # e.g. backfill not yet released: its release writes it
                s = store.samples.get(sid, db=conn)
                cur = store.get_revision(sid, db=conn)
                if cur is None or conn.execute(
                        "SELECT 1 FROM export_rows WHERE sample_id=? AND revision=?",
                        (sid, cur["revision"])).fetchone():
                    continue                    # never a second row for a revision
                _seq, msg = pipeline._append_export_row(conn, iid, sid, cur["revision"],
                                                        pipeline._line_for(s, cur, None))
                exported += 1
                if msg:
                    messages.append(msg)
            store.instrument_events.add(conn, iid, "vetting_approved", by=actor or by, detail={
                "approval_id": aid, "count": len(ordered),
                "qc_sample_id": qc["sample_id"] if qc else None,
                "qc_outcome": qc["outcome"] if qc else None, "qc_overridden": overridden})
    log.warning("vetting: %d result(s) of %s approved by %s (approval %s%s)", len(ordered), iid,
                actor or by, aid, ", QC overridden" if overridden else "")
    live.publish_samples(ordered)
    _changed(iid, db)
    for msg in messages:
        pipeline._notify(notifier, "warning", msg)
    return {"approval_id": aid, "instrument_id": iid, "approved": len(ordered),
            "exported": exported, "qc_outcome": qc["outcome"] if qc else None,
            "qc_overridden": overridden}


def _ready(rows: list, db) -> None:
    """Only a final result with no job queued or running for it can be
    approved (review ruling 3): else ``Refused("not-ready")``, naming it."""
    for r in rows:
        if r is not None and r.get("status") != "final":
            raise cs_status.Refused("not-ready", f"{r['lab_id']} is not final ({r['status']}): "
                                                 "approve it once it has a result.")
    busy = cs_store.vetting.busy([r["id"] for r in rows if r is not None], db=db)
    for r in rows:
        if r is not None and r["id"] in busy:
            raise cs_status.Refused("not-ready", f"{r['lab_id']} is being processed again: "
                                                 "approve it once its new result is in.")


def _not_waiting(n: int) -> cs_status.Refused:
    return cs_status.Refused("not-waiting", (
        "1 of these results is" if n == 1 else f"{n} of these results are")
        + " not waiting for approval (approved already, or never held). Reload the page.")


def for_sample(sample_id: int, *, db=None) -> dict:
    """A sample's vetting for its page: ``{held, waiting, approval: {id,
    approved_by, approved_at, comment, qc_sample_id, qc_outcome,
    qc_overridden, count} | None}``."""
    import pipeline
    db = _db(db)
    s = store.samples.get(sample_id, db=db)
    if s is None:
        raise NotFound(f"unknown sample {sample_id}")
    ap = None
    if s.get("vetting_approval_id"):
        row = cs_store.vetting.approval(s["vetting_approval_id"], db=db)
        if row is not None:
            ap = {"id": row["id"], "approved_by": row["approved_by"],
                  "approved_at": row["approved_at"], "comment": row["comment"],
                  "qc_sample_id": row["qc_sample_id"], "qc_outcome": row["qc_outcome"],
                  "qc_overridden": bool(row["qc_overridden"]),
                  "count": len(row["sample_ids"] or [])}
    return {"held": bool(s.get("vetting_hold")), "waiting": pipeline.waiting_for_approval(s),
            "approval": ap}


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
