"""Admin · Server > Roll back (spec D18, plan §9b): put the previous release
back from the browser. The updater on ASAPSV1 does the switch; this module
asks it (``rollback_request``) and reports what it said.

    GET  /api/admin/hub/rollback   (session)
         → {current, target, reason, busy, blocked, sequences, pending,
            outcome, last_rollback, pid}; ``busy`` also names results waiting
            for approval (a target before v9, ``held_reason``) and a v9 target
            without the ChemStation bridge lock (``bridge_lock_reason``)
    POST /api/admin/hub/rollback   {password, confirm, force?} (admin)
         → 202 {state: "requested", target}
         → 409 {error, reason}: "not-available" (with the reason in words),
           "pending", "busy"/"blocked" (with the lists, like /api/restart),
           "restarting"
         → 400 {error, reason: "confirm"}: ``confirm`` is not the target's
           version (case-insensitive, with or without the v)

A request claims this process's one restart (``app._claim_restart``), so no
admin job starts and the 3 AM restart waits while the updater decides. A
watcher thread then waits for the updater's answer: accepted →
the hub's threads are stopped and the updater kills this process as it
switches; if it is still running ``ACCEPTED_WAIT_SECONDS`` later it exits
and the updater starts it again. Refused or unanswered (withdrawn after
``rollback_request.PICKUP_SECONDS``) → the restart claim is released and the
page shows why. An active sequence does not block a rollback; the page's
confirmation names each GC running one.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Optional

from flask import Blueprint, jsonify

import admin_auth
import ingest_api
import paths
import rollback_request
import store
import version
import web_auth

LOGGER = logging.getLogger("gc.rollback")

bp = Blueprint("rollback_api", __name__)

ROLLBACK_PATH = "/api/admin/hub/rollback"
ACCEPTED_WAIT_SECONDS = 45.0        # restart_policy.ACCEPTED_WAIT_SECONDS
LAST_ROLLBACK_SHOW_SECONDS = 3600   # the updater's last_rollback is shown for an hour
ACTIVE_SEQUENCE_STATES = ("starting", "running", "paused")


def _start_thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True, name="await-rollback").start()


def _default_busy() -> list:
    import hub_control
    return hub_control.busy_reasons(export_pass=False)


def _default_held() -> int:
    """v9 lane W: how many results wait for approval (LEM-down vetting)."""
    import cs_store
    return sum(cs_store.vetting.waiting_counts(db=admin_auth.hub_db()).values())


def held_reason(n: int, target: Optional[str]) -> Optional[str]:
    """The busy reason for results waiting for approval when rolling back to
    a version without vetting (before v9): it would send them, and every new
    result, out unchecked. None when nothing waits or the target has vetting."""
    sem = rollback_request._semver(target) if target else None
    if not n or sem is None or sem[0] >= 9:
        return None
    if n == 1:
        return (f"1 result waits for approval ({target} has no vetting: it and every new "
                "result would go out unchecked)")
    return (f"{n} results wait for approval ({target} has no vetting: they and every new "
            "result would go out unchecked)")


BRIDGE_LOCK_FIRST = (9, 0, 1)      # the first release with the ChemStation bridge lock


def bridge_lock_reason(target: Optional[str]) -> Optional[str]:
    """v9.0.1: the busy reason for rolling back to a v9 release without the
    bridge lock (v9.0.0): there anyone could turn the ChemStation bridge on
    from Run setup, and reading ChemStation over DDE crashed it on GC-2. A
    busy reason, not a refusal: "Roll back anyway" stays possible in an
    emergency. None for v8.x (no bridge at all), the lock's releases and "dev"."""
    sem = rollback_request._semver(target) if target else None
    if sem is None or not (9, 0, 0) <= sem < BRIDGE_LOCK_FIRST:
        return None
    return (f"{target} has no bridge lock: anyone could turn the ChemStation bridge on from "
            "Run setup, and reading ChemStation crashed it on GC-2")


def _default_blocked() -> list:
    import hub_control
    return hub_control.blocking_reasons()


def active_sequences(db=None) -> Optional[list]:
    """``[{instrument, name, state}]`` for every sequence that is starting,
    running or paused (schema v5), ``[]`` before v5 (no table), None when
    the store can't be read (the page then says it could not check)."""
    try:
        with store.connection(db if db is not None else admin_auth.hub_db()) as conn:
            rows = conn.execute(
                "SELECT s.instrument_id, COALESCE(i.name, s.instrument_id), s.state "
                "FROM sequences s LEFT JOIN instruments i ON i.id = s.instrument_id "
                "WHERE s.state IN (?, ?, ?) ORDER BY s.instrument_id",
                ACTIVE_SEQUENCE_STATES).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        LOGGER.warning("Could not read the active sequences: %s", exc)
        return None
    except Exception:  # noqa: BLE001 - the page says it could not check
        LOGGER.exception("Could not read the active sequences")
        return None
    return [{"instrument": r[0], "name": r[1], "state": r[2]} for r in rows]


_DEFAULTS = {
    "claim_restart": lambda: True,
    "release_restart": lambda: None,
    "on_taken": lambda: None,
    "restart": lambda reason: None,
    "busy": _default_busy,
    "blocked": _default_blocked,
    "held": _default_held,
    "sequences": active_sequences,
    "start_thread": _start_thread,
    "sleep": time.sleep,
}
_hooks: dict = dict(_DEFAULTS)
_lock = threading.Lock()
_state: dict = {"active": False, "target": None, "at": None, "outcome": None}


def configure(**hooks: Any) -> None:
    """``app.py`` wires: ``claim_restart`` (→ bool), ``release_restart``,
    ``on_taken`` (stop the hub's threads), ``restart(reason)`` (exit so the
    updater relaunches), ``busy``/``blocked`` (→ lists, hub_control's), and
    tests also ``sequences``, ``held`` (→ results waiting for approval: a busy
    reason for a target before v9, lane W), ``start_thread(fn)``, ``sleep``."""
    unknown = set(hooks) - set(_DEFAULTS)
    if unknown:
        raise TypeError(f"unknown hooks: {sorted(unknown)}")
    _hooks.update({k: v for k, v in hooks.items() if v is not None})


def reset() -> None:
    """Tests: default hooks and no request."""
    _hooks.clear()
    _hooks.update(_DEFAULTS)
    with _lock:
        _state.update(active=False, target=None, at=None, outcome=None)


def _call(name: str, *args):
    try:
        return _hooks[name](*args)
    except Exception:  # noqa: BLE001 - a hook never breaks the route or the watcher
        LOGGER.exception("rollback hook %s failed", name)
        return None


def _list(name: str) -> list:
    got = _call(name)
    return [str(x) for x in got] if isinstance(got, list) else []


def _last_rollback(rel: Optional[dict], now: float) -> Optional[dict]:
    last = (rel or {}).get("last_rollback")
    if not isinstance(last, dict):
        return None
    at = last.get("at")
    if not isinstance(at, (int, float)) or isinstance(at, bool) or \
            not 0 <= now - at <= LAST_ROLLBACK_SHOW_SECONDS:
        return None
    return {"from": str(last.get("from") or ""), "to": str(last.get("to") or ""),
            "ok": last.get("ok") is True}


def view(*, now: Optional[float] = None) -> dict:
    """What Admin · Server shows (the GET's answer)."""
    now = time.time() if now is None else now
    data = paths.data_dir()
    rel = rollback_request.releases(data, now=now)
    current = version.APP_VERSION
    target, reason = rollback_request.rollback_available(rel, current, now=now)
    if data is not None and rollback_request.stray_request(data):
        target, reason = None, rollback_request.STRAY_REQUEST
    with _lock:
        pending = bool(_state["active"]) or (
            data is not None and rollback_request.rollback_pending(data))
        outcome = dict(_state["outcome"]) if _state["outcome"] else None
    held = _call("held")
    held = held_reason(held if isinstance(held, int) and not isinstance(held, bool) else 0, target)
    lock = bridge_lock_reason(target)
    return {"current": current, "target": target, "reason": reason,
            "busy": _list("busy") + ([held] if held else []) + ([lock] if lock else []),
            "blocked": _list("blocked"),
            "sequences": _call("sequences"), "pending": pending, "outcome": outcome,
            "last_rollback": _last_rollback(rel, now), "pid": os.getpid()}


def _refuse(status: int, error: str, reason: str, **extra):
    return jsonify({"error": error, "reason": reason, **extra}), status


@bp.route(ROLLBACK_PATH, methods=["GET"])
def rollback_status():
    resp = jsonify(view())
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route(ROLLBACK_PATH, methods=["POST"])
def rollback_start():
    body, err = ingest_api._admin_body()
    if err is not None:
        return err
    now = time.time()
    v = view(now=now)
    target = v["target"]
    if target is None:
        return _refuse(409, v["reason"], "not-available")
    if v["pending"]:
        return _refuse(409, "A rollback is already waiting for the server's updater.", "pending")
    if not rollback_request.confirm_matches(body.get("confirm"), target):
        return _refuse(400, f"Type {target} to confirm.", "confirm")
    busy, blocked = v["busy"], v["blocked"]
    if blocked:
        return _refuse(409, "Roll back is not possible now: " + "; ".join(blocked) + ".",
                       "blocked", busy=busy, blocked=blocked)
    if busy and body.get("force") is not True:
        return _refuse(409, "The hub is busy: " + "; ".join(busy) + ". Roll back anyway "
                       "(force), or wait.", "busy", busy=busy, blocked=[])
    data = paths.data_dir()
    by = web_auth.actor()
    with _lock:
        if _state["active"] or rollback_request.rollback_pending(data):
            return _refuse(409, "A rollback is already waiting for the server's updater.",
                           "pending")
        if _call("claim_restart") is not True:
            return _refuse(409, "The hub is already restarting; try again when it is back.",
                           "restarting")
        # Once the claim is held no admin job can start (hub_admin.job_refusal),
        # but a purge may have started since the check above: look again.
        blocked = _list("blocked")
        if blocked:
            _call("release_restart")
            return _refuse(409, "Roll back is not possible now: " + "; ".join(blocked) + ".",
                           "blocked", busy=busy, blocked=blocked)
        if not rollback_request.write_rollback_request(data, from_tag=v["current"], to_tag=target,
                                                       by=by, now=now):
            _call("release_restart")
            return _refuse(409, "A rollback is already waiting for the server's updater.",
                           "pending")
        _state.update(active=True, target=target, at=now, outcome=None)
    if busy:
        LOGGER.warning("Rollback to %s forced by %s while: %s", target, by, "; ".join(busy))
    _hooks["start_thread"](lambda: watch(data, now, target))
    return jsonify({"state": "requested", "target": target}), 202


def watch(data_dir, at: float, target: str) -> str:
    """The watcher thread: wait for the updater's answer and act on it.
    Returns the verdict (for tests)."""
    try:
        verdict, outcome = rollback_request.await_rollback(data_dir, at, sleep=_hooks["sleep"])
    except Exception:  # noqa: BLE001 - decide from what is on disk
        LOGGER.exception("The rollback watcher failed")
        try:
            outcome = rollback_request.read_rollback_outcome(data_dir, at=at)
        except Exception:  # noqa: BLE001
            outcome = None
        if outcome is not None:
            verdict = outcome["state"]
        else:       # no answer: never acted on as if accepted
            rollback_request.withdraw_rollback_request(data_dir)
            verdict = "unanswered"
    public = {"state": verdict, "to": target}
    if verdict == "refused":
        public["why"] = str((outcome or {}).get("why") or "no reason given")[:300]
    accepted = verdict == "accepted"
    with _lock:
        _state.update(active=accepted, outcome=public)
    if not accepted:
        LOGGER.warning("Rollback to %s not done: %s%s", target, verdict,
                       f" ({public['why']})" if "why" in public else "")
        _call("release_restart")
        return verdict
    LOGGER.warning("The server's updater took the rollback to %s; stopping the hub", target)
    _call("on_taken")
    _hooks["sleep"](ACCEPTED_WAIT_SECONDS)
    LOGGER.error("Still running %.0f s after the updater took the rollback to %s; exiting so "
                 "the updater starts the hub again", ACCEPTED_WAIT_SECONDS, target)
    _call("restart", f"rollback to {target} not carried out")
    return verdict
