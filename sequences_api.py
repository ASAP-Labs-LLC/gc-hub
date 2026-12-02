"""sequences_api.py: the run pages, the hub's ChemStation reads and the admin
routes (v9; contract §7). Every path here is ``session`` in
``web_auth.route_class``; admin routes also need the admin password in a JSON
body (``ingest_api._admin_body``: JSON, 64 KiB) and record
``web_auth.actor()`` as ``by``. Refusals: ``Refused`` → 409 ``{error,
reason}``, ``NotFound`` → 404, ``BadRequest``/``CsSettingsError`` → 400.
Nothing here waits on the GC; pages follow changes through ``/api/live``."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from flask import Blueprint, jsonify, render_template, request

import admin_auth
import alerts
import cs_control
import cs_settings
import cs_status
import cs_store
import ingest_api
import labvision
import qc_check
import run_setup
import sequences
import version
import web_auth
from cs_status import BadRequest, NotFound, Refused

log = logging.getLogger("sequences_api")
bp = Blueprint("sequences_api", __name__)


def _db():
    return admin_auth.hub_db()


def _by() -> str:
    return web_auth.actor()


def _ok(body: Any, status: int = 200):
    resp = jsonify(body)
    resp.headers["Cache-Control"] = "no-store"
    return resp, status


@bp.errorhandler(Refused)
def _refused(exc):
    return _ok({"error": exc.message, "reason": exc.reason}, 409)


@bp.errorhandler(NotFound)
def _not_found(exc):
    return _ok({"error": str(exc) or "not found"}, 404)


@bp.errorhandler(BadRequest)
def _bad(exc):
    return _ok({"error": str(exc)}, 400)


@bp.errorhandler(cs_settings.CsSettingsError)
def _bad_setting(exc):
    return _ok({"error": getattr(exc, "message", None) or str(exc),
                "field": getattr(exc, "field", None)}, 400)


@bp.errorhandler(admin_auth.NoStore)
def _no_store(exc):
    return _ok({"error": str(exc)}, 503)


def _instrument(iid: str) -> dict:
    inst = cs_store.cs_instrument.get(iid, db=_db())
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    return inst


def _limit(default: int, cap: int) -> int:
    raw = request.args.get("limit")
    if raw is None or raw == "":
        return default
    if not raw.isdigit() or len(raw) > 6:
        raise BadRequest(f"limit must be a whole number from 1 to {cap}")
    return max(1, min(int(raw), cap))


def _json_body():
    """A session route's JSON object body (64 KiB)."""
    admin_auth.limit_json_body()
    if not request.is_json:
        return None, _ok({"error": "Expected Content-Type: application/json"}, 415)
    body = admin_auth.get_json_object()
    if not isinstance(body, dict):
        return None, _ok({"error": "Expected a JSON object"}, 400)
    return body, None


# ── pages ───────────────────────────────────────────────────────────────────

def _page(template: str, iid: str, page: str):
    inst = cs_store.cs_instrument.get(iid, db=_db())
    if inst is None:
        return render_template("instrument_missing.html", app_version=version.APP_VERSION,
                               nav="instruments", instrument_id=iid), 404
    return render_template(template, app_version=version.APP_VERSION, nav="instruments",
                           instrument_id=iid, instrument_name=inst.get("name") or iid, page=page)


@bp.route("/instruments/<iid>/run", methods=["GET"])
def run_page(iid):
    return _page("run.html", iid, "run")


@bp.route("/instruments/<iid>/run-setup", methods=["GET"])
def run_setup_page(iid):
    return _page("run_setup.html", iid, "run-setup")


# ── reads (session) ─────────────────────────────────────────────────────────

@bp.route("/api/instruments/<iid>/chemstation", methods=["GET"])
def api_cs_status(iid):
    _instrument(iid)
    return _ok(cs_status.status(iid, db=_db()))


@bp.route("/api/instruments/<iid>/chemstation/timeline", methods=["GET"])
def api_cs_timeline(iid):
    _instrument(iid)
    raw = request.args.get("since")
    since = cs_status.local_text(raw) if raw else None
    if raw and since is None:
        raise BadRequest("since must be a local time YYYY-MM-DDTHH:MM:SS")
    return _ok({"events": cs_store.timeline.list_for(iid, since=since, limit=_limit(500, 500),
                                                     db=_db())})


@bp.route("/api/instruments/<iid>/chemstation/requests", methods=["GET"])
def api_cs_requests(iid):
    _instrument(iid)
    return _ok({"requests": cs_store.requests.list_for(iid, limit=_limit(50, 200), db=_db())})


@bp.route("/api/instruments/<iid>/sequences", methods=["GET"])
def api_sequences(iid):
    _instrument(iid)
    raw = request.args.get("state")
    states = tuple(s for s in raw.split(",") if s) if raw else None
    if states and any(s not in cs_store.SEQ_STATES for s in states):
        raise BadRequest(f"state must be among {', '.join(cs_store.SEQ_STATES)}")
    db = _db()
    draft = cs_store.sequences.draft_for(iid, db=db)
    active = cs_store.sequences.active_for(iid, db=db)
    return _ok({"sequences": cs_store.sequences.list_for(iid, states=states,
                                                         limit=_limit(20, 200), db=db),
                "draft_id": draft["id"] if draft else None,
                "active_id": active["id"] if active else None})


@bp.route("/api/sequences/<int:seq_id>", methods=["GET"])
def api_sequence(seq_id):
    return _ok(sequences.view(seq_id, db=_db()))


@bp.route("/api/instruments/<iid>/qc", methods=["GET"])
def api_qc(iid):
    return _ok(qc_check.view(iid, db=_db()))


@bp.route("/api/instruments/<iid>/run-setup", methods=["GET"])
def api_run_setup(iid):
    _instrument(iid)
    return _ok(run_setup.checklist(iid, db=_db()))


@bp.route("/api/labvision/samples", methods=["GET"])
def api_labvision_samples():
    raw = request.args.get("date") or ""
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        raise BadRequest("date must be YYYY-MM-DD") from None
    return _ok(labvision.samples_for_date(day, db=_db()))


@bp.route("/api/sequences/check", methods=["POST"])
def api_sequences_check():
    body, err = _json_body()
    if err:
        return err
    iid = body.get("instrument_id")
    if not isinstance(iid, str) or not iid:
        raise BadRequest("instrument_id is required")
    return _ok(sequences.check(iid, runs=body.get("runs"), method=body.get("method"), db=_db()))


@bp.route("/api/alerts/settings", methods=["GET"])
def api_alerts_settings():
    return _ok(alerts.settings(db=_db()))
