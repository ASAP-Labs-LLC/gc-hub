"""run_setup.py: the run setup checklist per GC (v9, spec §14).

``_facts`` gathers what ``run_setup_rules.items`` needs (master §3.8);
``checklist`` is the page's answer (it may fetch LEM); ``control_ok`` is the
gate's (``fetch=False``: no network inside the gate's transaction). Items 7
and 9 are ticked by a person (``tick_item``); the supervised trial opens a
60-minute window (``trial``); ``save_settings`` is the settings + control
switch route (Contract note 20)."""
from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any, Optional

import admin_auth
import alerts
import cs_control
import cs_rules
import cs_settings
import cs_status
import cs_store
import live
import qc_check
import run_setup_rules
import store
from cs_status import BadRequest, NotFound, Refused, iso, parse_iso, utc_now

log = logging.getLogger("run_setup")

TRIAL_MINUTES = 60
TICKABLE = (7, 9)
SWITCH_ITEMS = run_setup_rules.SWITCH_ITEMS     # v9.5.1: never Alerts
ALLOWED = frozenset({"settings", "control_enabled", "password"})
PHASE0_ITEM = 9
PHASE0_TEXT = ("Not yet: starting runs from the hub waits for the supervised test at this GC's "
               "computer, which confirms how to set the vial and stop a run.")


def phase0_open(block) -> bool:
    """Master §9: until the GC's PC confirms the vial variable and the abort
    command (its status block's ``vial_supported`` and ``abort_supported``),
    item 9, the trial and the control switch are refused and the gate holds."""
    return not (isinstance(block, dict) and block.get("vial_supported") is True
                and block.get("abort_supported") is True)


STEPS_TEXT = ("Record the four remote-control steps first (Setup, part 3), each with the "
              "person who was at the GC.")
ITEM9_STEPS_TEXT = ("The four remote-control steps are recorded only from the GC PC's own report: "
                    "run each from its button on the Setup page; this line is done when all four "
                    "worked.")
PERSON_RE = re.compile(r"[A-Za-z][A-Za-z .'\-]{1,59}")


def _refuse_phase0(iid: str, db, *, need_steps: bool = False) -> None:
    """Refuse while remote control is locked on this GC. DDE unlocked (not as
    shipped): until phase 0 confirmed the vial and abort (master §9). v9.5,
    DDE locked: until the GC Hub macro runs in ChemStation (the lock names
    the real reason), and (with ``need_steps``) until the four phase-0 steps
    are recorded."""
    if not cs_rules.BRIDGE_LOCKED:
        block, _seen = cs_store.agent_cs.get(iid, db=db)
        if phase0_open(block):
            raise Refused("phase-0", PHASE0_TEXT)
        return
    f = _facts(iid, db=db, now=utc_now(), fetch=False)
    lock = run_setup_rules.control_locked(f)
    if lock is not None:
        raise Refused("control-locked", lock)
    if need_steps and not run_setup_rules.steps_done(f):
        raise Refused("steps", STEPS_TEXT)


def control_lock(iid: str, *, db=None, now=None) -> Optional[str]:
    """v9.4/v9.5: why remote control can't run on this GC now (plain words), or None."""
    if not cs_rules.BRIDGE_LOCKED:
        return None
    f = _facts(iid, db=_db(db), now=utc_now(now), fetch=False)
    lock = run_setup_rules.control_locked(f)
    if lock is not None:
        return lock
    return None if run_setup_rules.steps_done(f) else STEPS_TEXT


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _inst(iid: str, db) -> dict:
    inst = cs_store.cs_instrument.get(iid, db=db)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    return inst


def _last_started_run(iid: str, db) -> Optional[dict]:
    best = None
    for s in cs_store.sequences.list_for(iid, states=None, limit=5, db=db):
        for r in cs_store.runs.list_for(s["id"], db=db):
            if r.get("started_at") and (best is None or r["started_at"] > best["started_at"]):
                best = r
    return best


def _tries(iid: str, db) -> dict:
    """Item 9's list: the last try of each control (``{op: {at, state, error}|None}``)."""
    out: dict = {}
    for op, r in cs_store.requests.last_by_op(iid, db=db).items():
        out[op] = {"at": r.get("finished_at") or r.get("issued_at"), "state": r.get("state"),
                   "error": r.get("error")}
    run = _last_started_run(iid, db)
    out["run-vial"] = ({"at": run["started_at"], "state": run["state"],
                        "error": run.get("state_detail")} if run else None)
    paused = store.instrument_events.latest_by_kind(iid, db=db).get("sequence_paused")
    out["pause"] = {"at": paused["at"], "state": "done", "error": None} if paused else None
    loaded = _method_loaded_in_trial(iid, db)
    if loaded is not None and (out.get("load-method") is None
                               or loaded["at"] > (out["load-method"].get("at") or "")):
        out["load-method"] = loaded
    return out


def _trial_window(iid: str, db) -> Optional[tuple]:
    """The newest supervised trial's ``(start, end)`` (UTC datetimes): opened
    for ``TRIAL_MINUTES``, ended early by a later "ended" event."""
    end_early = None
    for e in store.instrument_events.list(iid, limit=200, db=db):
        if e["kind"] != "cs_trial":
            continue
        detail = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        if detail.get("until"):
            until = parse_iso(detail["until"])
            if until is None:
                return None
            end = min(until, end_early) if end_early is not None else until
            return until - timedelta(minutes=TRIAL_MINUTES), end
        if detail.get("ended") and end_early is None:
            end_early = parse_iso(e.get("at"))
    return None


def _method_loaded_in_trial(iid: str, db) -> Optional[dict]:
    """Item 9's load-method try from the agent's own doing: the newest
    ``method-loaded`` timeline event inside the trial window (the agent loads
    the method when it runs a vial)."""
    window = _trial_window(iid, db)
    if window is None:
        return None
    start, end = (cs_status.to_local(t) for t in window)
    hits = [e for e in cs_store.timeline.list_for(iid, since=start, limit=500, db=db)
            if e["kind"] == "method-loaded" and e["at"] <= end]
    if not hits:
        return None
    at = cs_status.agent_local_to_utc(hits[-1]["at"])
    return {"at": iso(at) if at else hits[-1]["at"], "state": "done", "error": None}


def _lem_title(uid) -> Optional[str]:
    """The LEM machine's title from the cached list (never a fetch), or None."""
    if not uid:
        return None
    try:
        import setup_state
        return setup_state._lem_title(qc_check._conf(), uid)
    except Exception:  # noqa: BLE001 - a title is a nicety
        return None


def _facts(iid: str, *, db, now, fetch) -> dict:
    inst = _inst(iid, db)
    raw = store.instruments.get(iid, db=db) or {}
    settings = inst["settings"]
    block, seen = cs_store.agent_cs.get(iid, db=db)
    seen_dt = parse_iso(seen)
    stats = cs_store.timeline.stats(iid, db=db)
    specs = qc_check.limits(iid, db=db, now=now, fetch=fetch)
    qc_cf = next(iter(specs.targets), None) if specs else None
    tests = list(specs.targets[qc_cf]) if qc_cf else []
    trial_until = parse_iso(inst.get("trial_until"))
    locked = cs_rules.BRIDGE_LOCKED
    return {
        "bridge_locked": cs_rules.BRIDGE_LOCKED_TEXT if locked else None,
        "bridge_enabled": bool(settings.get("bridge_enabled")) and not locked,
        "log_bridge": bool(settings.get("log_bridge")),         # v9.1: item 1 while locked
        "block": block,
        "block_age_s": (now - seen_dt).total_seconds() if seen_dt else None,
        "inst_name": cs_status.cs_name(inst),           # what a go sends (Contract note 10)
        "cs_inst_name": (block or {}).get("inst_name"),
        "timeline_starts": stats.get("runs_started", 0),
        "timeline_ends": stats.get("runs_ended", 0),
        "timeline_days": stats.get("days", 0),
        "settings_complete": bool(raw.get("cs_settings")) and bool(settings.get("cal_name"))
        and bool(settings.get("default_method")),
        "lem_uid": inst.get("lem_machine_uid"),
        # v9.2: item 5's dead ends, said plainly: LEM doesn't read this GC's results (the
        # hub-only results file), or LEM can't be reached and nothing of it is kept
        "hub_only": not (raw.get("export_path") or "").strip()
        and "export_hub_only" in store.instrument_events.latest_by_kind(iid, db=db),
        "lem_unreachable": specs is None and qc_check.lem_unreachable(inst.get("lem_machine_uid")),
        "lem_title": _lem_title(inst.get("lem_machine_uid")),      # v9.2: the page names it
        "qc_name": specs.names.get(qc_cf) if qc_cf else None,
        "targets": tests,
        "pairing": qc_check.pairing(iid, db=db, now=now, fetch=fetch) if specs else [],
        "ever_matched": qc_check.ever_matched(iid, tests, db=db),
        "alerts_ready": alerts.ready(db=db),
        "ticks": cs_store.checklist.get(iid, db=db),
        "consent": block.get("control_enabled") if block else None,
        "trial": ({"until": inst["trial_until"], "by": inst.get("trial_by")}
                  if trial_until is not None and trial_until > now else None),
        "tries": _tries(iid, db),
        "control_enabled": bool(inst.get("control_enabled")),
        "step_runs": _step_runs(iid, db),            # v9.4: the steps sent from Setup part 3
        "now_iso": iso(now),                         # v9.5.1: a step's time so far
        # stage-2 review: the steps hold with phase 0's settings as they are now
        "phase0_settings": {k: settings.get(k, cs_settings.DEFAULTS[k])
                            for k in cs_settings.PHASE0_SETTINGS},
    }


def _checklist(iid: str, *, db, now, fetch) -> dict:
    f = _facts(iid, db=db, now=now, fetch=fetch)
    items = run_setup_rules.items(f)
    return {"instrument_id": iid, "items": items, "done": sum(1 for i in items if i["done"]),
            "total": len(run_setup_rules.ITEMS), "trial": f["trial"],
            "trial_allowed": run_setup_rules.trial_allowed(items),
            "control_enabled": f["control_enabled"], "settings": _inst(iid, db)["settings"],
            "bridge_locked": f["bridge_locked"],
            "control_locked": run_setup_rules.control_locked(f),     # v9.4: part 3's lock
            "control_lock": run_setup_rules.control_lock(f),         # v9.5: + reason, Help
            "view": run_setup_rules.view(f, items)}            # v9.2: the page's plain facts


def checklist(iid: str, *, db=None, now=None) -> dict:
    """``GET /api/instruments/<id>/run-setup`` (may fetch LEM for item 5)."""
    return _checklist(iid, db=_db(db), now=utc_now(now), fetch=None)


def _brief(iid: str, *, db, now) -> dict:
    f = _facts(iid, db=db, now=now, fetch=False)
    items = run_setup_rules.items(f)
    view = run_setup_rules.view(f, items)
    for s in view["steps"]:
        s["result"] = None                         # the table read back: the setup page's only
    if view.get("restore"):
        view["restore"] = dict(view["restore"], result=None)
    return {"items": [{"item": i["item"], "done": i["done"]} for i in items],
            "bridge_locked": f["bridge_locked"],
            "control_locked": run_setup_rules.control_locked(f),      # v9.4: part 3's lock
            "control_lock": run_setup_rules.control_lock(f),          # v9.5: + reason, Help
            "view": view}


class BriefCache:
    """v9.2 (spec §25): ``brief`` per instrument, reused for ``ttl`` seconds
    (every page's ``/api/instruments`` asks for every instrument). Recomputed
    at once when the instrument's newest event (a setting saved, a tick, the
    trial) or its last ChemStation report changes; a new timeline run or an
    alerts change shows within ``ttl``. Never fetches LEM."""

    def __init__(self, ttl: float = 5.0, clock=None):
        import threading
        import time
        self.ttl = ttl
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._items: dict = {}

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def get(self, iid: str, *, db=None, now=None) -> dict:
        db = _db(db)
        with store.connection(db) as conn:
            last_event = conn.execute("SELECT MAX(id) FROM instrument_events WHERE instrument_id=?",
                                      (iid,)).fetchone()[0]
        _block, seen = cs_store.agent_cs.get(iid, db=db)
        key, mark, clock = (str(db), iid), (last_event, seen), self._clock()
        with self._lock:
            hit = self._items.get(key)
            if hit and hit[0] == mark and clock - hit[1] <= self.ttl:
                return hit[2]
        out = _brief(iid, db=db, now=utc_now(now))
        with self._lock:
            self._items[key] = (mark, clock, out)
        return out


BRIEFS = BriefCache()


def brief(iid: str, *, db=None, now=None) -> dict:
    """v9.2: what an ``/api/instruments`` row carries as ``run_setup``: each
    item's ``done``, ``bridge_locked`` and the page's ``view`` (cached, never
    fetches LEM)."""
    return BRIEFS.get(iid, db=db, now=now)


def control_ok(iid: str, *, db=None, now=None) -> tuple:
    """``(ok, first failing item)`` for the gate's row 2; never fetches."""
    f = _facts(iid, db=_db(db), now=utc_now(now), fetch=False)
    ok, item = run_setup_rules.control_gate(run_setup_rules.items(f), f["control_enabled"])
    if cs_rules.BRIDGE_LOCKED:
        # v9.5: DDE stays locked; control runs through the GC Hub macro once it runs
        # in ChemStation and the four steps are recorded (v9.4's command line: no more)
        locked = not (run_setup_rules.macro_running(f) and run_setup_rules.steps_done(f))
    else:
        locked = phase0_open(f["block"])
    if locked and (ok or item is None):
        return False, PHASE0_ITEM            # locked: nothing runs by remote control
    return ok, item


def _person(step: Any, person: Any) -> Optional[str]:
    """Who was at the GC: required for steps 3 and 4, checked when given."""
    if person is None and step not in run_setup_rules.PERSON_STEPS:
        return None
    name = person.strip() if isinstance(person, str) else ""
    if not PERSON_RE.fullmatch(name):
        raise BadRequest("person must be the name of who was at the GC (2 to 60 letters)")
    return name


def tick_item(iid: str, item: Any, *, done: Any, by: str, db=None, step: Any = None,
              person: Any = None) -> dict:
    """Tick or untick item 7 or 9. v9.4/v9.5, while DDE is locked: item 9 is
    the four phase-0 steps, recorded only from the GC PC's own reports
    (``step_reported``); it is never ticked here (``step``/``person`` are
    refused with it)."""
    if isinstance(item, bool) or item not in TICKABLE:
        raise BadRequest(f"Only {run_setup_rules.lines_text(TICKABLE)} are ticked by a person.")
    if not isinstance(done, bool):
        raise BadRequest("done must be true or false")
    if item == PHASE0_ITEM and cs_rules.BRIDGE_LOCKED:
        # review fix 9: the four steps are recorded only from the GC PC's own report
        raise Refused("steps", ITEM9_STEPS_TEXT)
    row = item
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            _inst(iid, conn)
            if item == PHASE0_ITEM and done:
                _refuse_phase0(iid, conn)
            cs_store.checklist.set(iid, row, done=done, by=by if done else None, at=iso(now),
                                   db=conn)
            store.instrument_events.add(conn, iid, "cs_setup_ticked", by=by,
                                        detail={"item": item, "done": done})
    live.publish("instrument", {"instrument_id": iid})
    return _checklist(iid, db=db, now=now, fetch=False)


def trial(iid: str, *, confirm: Any, end: bool, by: str, db=None, now=None) -> dict:
    """Open (typed GC name, items 1-8 done) or end the 60-minute supervised trial."""
    db = _db(db)
    now = utc_now(now)
    inst = _inst(iid, db)
    name = inst.get("name") or iid
    if end:
        with store.connection(db) as conn:
            with store.write_txn(conn):
                cs_store.cs_instrument.set_trial(iid, None, None, db=conn)
                store.instrument_events.add(conn, iid, "cs_trial", by=by, detail={"ended": True})
    else:
        if not isinstance(confirm, str) or confirm.strip().casefold() != name.casefold():
            raise Refused("confirm", f"Type the GC's name ({name}) to start the trial.")
        cl = _checklist(iid, db=db, now=now, fetch=False)
        if not cl["trial_allowed"]:
            missing = [i["item"] for i in cl["items"]
                       if i["item"] in run_setup_rules.TRIAL_ITEMS and not i["done"]]
            raise Refused("trial-not-allowed", "The trial needs these setup lines done first: "
                                               f"{run_setup_rules.lines_text(missing)}.")
        _refuse_phase0(iid, db)
        until = iso(now + timedelta(minutes=TRIAL_MINUTES))
        with store.connection(db) as conn:
            with store.write_txn(conn):
                cs_store.cs_instrument.set_trial(iid, until, by, db=conn)
                store.instrument_events.add(conn, iid, "cs_trial", by=by, detail={"until": until})
    log.warning("run setup trial on %s %s by %s", iid, "ended" if end else "opened", by)
    live.publish("instrument", {"instrument_id": iid})
    return _checklist(iid, db=db, now=now, fetch=False)


def save_settings(iid: str, body: Any, *, by: str, db=None) -> dict:
    """``POST /api/admin/instruments/<id>/chemstation/settings``: ``settings``
    (merged into the saved ones, ``cs_settings.clean``) and ``control_enabled``
    (on only when ``SWITCH_ITEMS`` are done; off always)."""
    if not isinstance(body, dict):
        raise BadRequest("expected a JSON object")
    unknown = set(body) - ALLOWED
    if unknown:
        raise BadRequest(f"unknown fields: {', '.join(sorted(unknown))}")
    db = _db(db)
    now = utc_now()
    inst = _inst(iid, db)
    if "control_enabled" in body and not isinstance(body["control_enabled"], bool):
        raise BadRequest("control_enabled must be true or false")
    if "settings" in body and not isinstance(body["settings"], dict):
        raise BadRequest("settings must be an object")
    with store.connection(db) as conn:
        with store.write_txn(conn):
            if "settings" in body:
                clean = cs_settings.clean(body["settings"], base=inst["settings"])
                cs_store.cs_instrument.set_settings(iid, clean, db=conn)
                store.instrument_events.add(conn, iid, "cs_settings_saved", by=by,
                                            detail={"keys": sorted(body["settings"])})
                if clean["macro_install_allowed"] != (
                        inst["settings"].get("macro_install_allowed") is True):
                    # the re-review: who turned installing on or off, and when, in the GC's
                    # history (an event of its own, a kind older versions know)
                    store.instrument_events.add(
                        conn, iid, "cs_settings_saved", by=by,
                        detail={"macro_install_allowed": clean["macro_install_allowed"]})
                    log.warning("installing the GC Hub macro on %s turned %s by %s", iid,
                                "on" if clean["macro_install_allowed"] else "off", by)
            if "control_enabled" in body:
                on = body["control_enabled"]
                if on and not inst["control_enabled"]:
                    items = run_setup_rules.items(_facts(iid, db=conn, now=now, fetch=False))
                    missing = [i["item"] for i in items
                               if i["item"] in SWITCH_ITEMS and not i["done"]]
                    if missing:
                        raise Refused("checklist", "Finish these setup lines first: "
                                                   f"{run_setup_rules.lines_text(missing)}.")
                    _refuse_phase0(iid, conn, need_steps=True)
                if on != bool(inst["control_enabled"]):
                    cs_store.cs_instrument.set_control(iid, on, db=conn)
                    store.instrument_events.add(conn, iid, "cs_control_changed", by=by,
                                                detail={"on": on})
    log.warning("ChemStation settings of %s saved by %s", iid, by)
    live.publish("instrument", {"instrument_id": iid})
    out = _checklist(iid, db=db, now=now, fetch=False)
    return {"settings": out["settings"], "control_enabled": out["control_enabled"],
            "checklist": out}


# ── v9.4 (spec §27): phase 0's steps sent from Setup part 3 ────────────────────
STEP_OPS = {1: "read-table", 2: "write-test-table", 3: "run-test", 4: "abort-test",
            "restore": "restore-table", "clear-kept": "clear-kept-table"}
STEPS_KEY = "cs_steps:{iid}"
STEP_LIVE = ("pending", "delivered", "accepted")
USUAL_S = run_setup_rules.USUAL_S       # v9.5.1: a step's usual time, until done on the GC
STEP_WORDS = {"1": "reading the sequence table", "2": "writing the test table",
              "3": "running the test table", "4": "running it again and aborting it",
              "restore": "putting the lab's table back",
              "clear-kept": "clearing the pending table restore"}
CONFIRM_TEXT = ("Confirm that someone is at the GC with vials 1 and 2 loaded (Blank and the QC "
                "sample).")


def _step_runs(iid: str, db) -> dict:
    import json
    try:
        data = json.loads(store.settings_kv.get(STEPS_KEY.format(iid=iid), db=db) or "{}")
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def _save_step_runs(iid: str, data: dict, db) -> None:
    import json
    store.settings_kv.set(STEPS_KEY.format(iid=iid), json.dumps(data, sort_keys=True), db=db)


def run_step(iid: str, step: Any, *, by: str, db=None, person: Any = None, confirm: Any = None,
             qc_name: Any = None, now=None) -> dict:
    """Send one phase-0 step (1-4, or "restore": put the lab's table back) to
    the GC's agent as a control request (fields only). Steps 3 and 4 name
    who is at the GC and confirm the vials; one step at a time; no step that
    changes ChemStation while a hub sequence is on this GC. The agent's
    report finishes it (``step_reported``)."""
    if isinstance(step, bool) or step not in STEP_OPS:
        raise BadRequest('step must be 1, 2, 3, 4, "restore" or "clear-kept"')
    db = _db(db)
    now = utc_now(now)
    inst = _inst(iid, db)
    if not cs_rules.BRIDGE_LOCKED:
        raise Refused("not-macro", "These steps are for the GC Hub macro (DDE is locked).")
    f = _facts(iid, db=db, now=now, fetch=False)
    lock = run_setup_rules.control_locked(f)
    if lock is not None:
        raise Refused("control-locked", lock)
    name = None
    if step in run_setup_rules.PERSON_STEPS:
        name = _person(step, person)
        if confirm is not True:
            raise BadRequest(CONFIRM_TEXT)
    runs = f["step_runs"]
    for key, rec in runs.items():
        req = cs_store.requests.get(rec.get("request_id"), db=db) if rec.get("request_id") else None
        if req is not None and req["state"] in STEP_LIVE:
            raise Refused("busy", f"The GC PC is still {STEP_WORDS.get(key, 'on a step')}.")
    if cs_store.sequences.active_for(iid, db=db) is not None:        # reads too (fix 8)
        raise Refused("sequence-active", "A sequence is on for this GC in the hub: finish or "
                                         "cancel it first.")
    qc = qc_name if qc_name is not None else ((runs.get("2") or {}).get("qc_name")
                                              if step in (3, 4) else None) or f["qc_name"]
    args: dict = {}
    if step in (2, 3, 4):
        if not cs_rules.valid_sample_name(qc):
            raise BadRequest("Name the QC sample (LEM names none for this GC yet).")
        args["qc_name"] = qc
    if step == 2:
        method = inst["settings"].get("default_method")
        if not cs_rules.valid_method(method):
            raise Refused("method", "Choose the GC's default method first (Tray and vials).")
        args["method"] = method
    if step not in (1, "clear-kept"):  # the agent checks ChemStation's window is this GC's (review fix 5)
        cs_name = cs_status.cs_name(inst)
        if not cs_rules.valid_sample_name(cs_name):
            raise Refused("name", "The GC's ChemStation name isn't one ChemStation accepts: set "
                                  "it in Tray and vials.")
        args["inst_name"] = cs_name
    req = cs_control.issue(iid, STEP_OPS[step], args, by=by, db=db, now=now)
    run_key = "restore" if step == "clear-kept" else str(step)
    prev = runs.get(run_key) if isinstance(runs.get(run_key), dict) else {}
    usual = prev.get("took_s") or prev.get("usual_s")      # v9.5.1: the last time it took
    runs[run_key] = {"request_id": req["id"], "op": STEP_OPS[step], "issued_by": by,
                       "usual_s": usual if isinstance(usual, (int, float)) else None,
                       "issued_at": iso(now), "person": name, "qc_name": args.get("qc_name"),
                       "state": "pending", "detail": None, "error": None, "result": None,
                       "finished_at": None,
                       # the settings the agent has for this run, and those the step was last
                       # done with (kept until this run is done)
                       "settings": dict(f["phase0_settings"]),
                       "done_settings": prev.get("done_settings")}
    _save_step_runs(iid, runs, db)
    log.warning("phase-0 step %s (%s) sent to %s by %s", step, STEP_OPS[step], iid, by)
    live.publish("instrument", {"instrument_id": iid})
    return {"request": cs_control.public(req), "checklist": _checklist(iid, db=db, now=now,
                                                                        fetch=False)}


MACRO_ACTIONS = {"check": "macro-check", "install": "install-macro"}
MACRO_WORDS = {"check": "checking the GC Hub macro", "install": "installing the GC Hub macro"}
# what must be true before the GC's agent is asked to check or install the macro: a v9.5
# agent reporting (anything else about the macro is what installing fixes)
MACRO_NEEDS = ("not-reporting", "agent-old", "log-off")
MACRO_CONSENT_TEXT = ("Allow remote control is off at the GC PC: someone at the PC turns it on "
                      "in the agent's tray, then tries again (installing changes ChemStation's "
                      "files, so a person must be there).")
# stage-2 review: an install follows a check of the hub's own, this recent, that said it can
CHECK_FRESH = timedelta(minutes=15)
INSTALL_OFF_TEXT = ("Installing the GC Hub macro is off for {name}: an admin turns on \"Allow "
                    "installing the GC Hub macro on {name}\" beside the button first.")


def _check_first(runs, name: str, now) -> Optional[str]:
    """Why an install can't follow the last check (None: it can): a check of this
    GC's, answered done and installable, within ``CHECK_FRESH``."""
    rec = runs.get("macro") if isinstance(runs, dict) else None
    first = f"Check {name} first: installing follows a check that shows what it would change"
    if not isinstance(rec, dict) or rec.get("action") != "check" or rec.get("state") != "done":
        return first + "."
    result = rec.get("result") if isinstance(rec.get("result"), dict) else {}
    if result.get("installable") is not True:
        return f"{name}'s last check says it can't install: check again once that is fixed."
    done = parse_iso(rec.get("finished_at"))
    if done is None or now - done > CHECK_FRESH:
        return first + " (the last one is more than 15 minutes old)."
    return None


def macro_request(iid: str, action: Any, *, by: str, db=None, now=None) -> dict:
    """v9.5 (spec §28): "Install on the GC" from Setup part 3. ``check`` asks
    the GC's agent what it found and what installing would change (the dry
    run); ``install`` installs (``macroinstall.install`` on the PC). The
    agent does either only with Allow remote control on at its tray; its
    words come back in the view's ``macro_setup``. An op only, no arguments."""
    if not isinstance(action, str) or action not in MACRO_ACTIONS:
        raise BadRequest('action must be "check" or "install"')
    db = _db(db)
    now = utc_now(now)
    inst = _inst(iid, db)
    if not cs_rules.BRIDGE_LOCKED:
        raise Refused("not-macro", "The GC Hub macro is for remote control while DDE is locked.")
    f = _facts(iid, db=db, now=now, fetch=False)
    lock = run_setup_rules.control_lock(f)
    if lock is not None and lock["reason"] in MACRO_NEEDS:
        raise Refused("control-locked", lock["text"])
    if (f["block"] or {}).get("control_enabled") is not True:
        raise Refused("consent", MACRO_CONSENT_TEXT)
    runs = f["step_runs"]
    for key, rec in runs.items():
        req = cs_store.requests.get(rec.get("request_id"), db=db) if rec.get("request_id") else None
        if req is not None and req["state"] in STEP_LIVE:
            words = MACRO_WORDS.get(rec.get("action")) if key == "macro" else None
            raise Refused("busy", f"The GC PC is still {words or STEP_WORDS.get(key, 'on a step')}.")
    if action == "install":
        name = inst.get("name") or iid
        if inst["settings"].get("macro_install_allowed") is not True:
            raise Refused("install-off", INSTALL_OFF_TEXT.format(name=name))
        why = _check_first(runs, name, now)
        if why is not None:
            raise Refused("check-first", why)
    op = MACRO_ACTIONS[action]
    req = cs_control.issue(iid, op, {}, by=by, db=db, now=now)
    runs["macro"] = {"request_id": req["id"], "op": op, "action": action, "issued_by": by,
                     "issued_at": iso(now), "state": "pending", "detail": None, "error": None,
                     "result": None, "finished_at": None}
    _save_step_runs(iid, runs, db)
    log.warning("GC Hub macro: %s sent to %s by %s", op, iid, by)
    live.publish("instrument", {"instrument_id": iid})
    return {"request": cs_control.public(req), "checklist": _checklist(iid, db=db, now=now,
                                                                        fetch=False)}


def step_progress(iid: str, rid: str, text: str, *, db=None, now=None) -> None:
    """v9.5.1: the agent's words on what it is doing for a step it took ("Reading
    ChemStation's table: row 23 of 60"), kept on the step's record for the page."""
    db = _db(db)
    now = utc_now(now)
    runs = _step_runs(iid, db)
    rec = next((r for r in runs.values() if isinstance(r, dict) and r.get("request_id") == rid),
               None)
    if rec is None or rec.get("state") != "accepted":
        return
    rec.update(progress=text, progress_at=iso(now))
    _save_step_runs(iid, runs, db)


def step_reported(iid: str, rid: str, state: str, *, detail=None, error=None, result=None,
                  db=None, now=None) -> None:
    """The agent's report for a step sent from Setup part 3: kept for the
    page; a step done is recorded (by who sent it, when; steps 3 and 4 with
    who was at the GC)."""
    db = _db(db)
    now = utc_now(now)
    runs = _step_runs(iid, db)
    key = next((k for k, r in runs.items() if r.get("request_id") == rid), None)
    if key is None:
        return
    rec = runs[key]
    rec["state"] = state
    if state == "accepted":
        rec.setdefault("accepted_at", iso(now))          # v9.5.1: the time so far
    else:
        rec.update(detail=detail, error=error, result=result, finished_at=iso(now))
        began = parse_iso(rec.get("accepted_at"))
        if state == "done" and began is not None:
            rec["took_s"] = round((now - began).total_seconds(), 1)
    _save_step_runs(iid, runs, db)
    if state == "done" and key.isdigit():          # not "restore", not the macro's install
        step = int(key)
        rec["done_settings"] = rec.get("settings")
        _save_step_runs(iid, runs, db)
        with store.connection(db) as conn:
            with store.write_txn(conn):
                cs_store.checklist.set(iid, run_setup_rules.STEP_ITEMS[step], done=True,
                                       by=rec.get("issued_by"), at=iso(now),
                                       note=rec.get("person"), db=conn)
                store.instrument_events.add(conn, iid, "cs_setup_ticked",
                                            by=rec.get("issued_by") or "agent",
                                            detail={"item": PHASE0_ITEM, "step": step,
                                                    "person": rec.get("person"),
                                                    "request_id": rid})
    live.publish("instrument", {"instrument_id": iid})
