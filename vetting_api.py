"""vetting_api.py: the Vetting page and its routes (v9 lane W; spec D19, §23;
master plan §9c). Every path is ``session`` in ``web_auth.route_class``; the
app's cross-site guard covers the POSTs.

* ``GET /vetting``: the page (``templates/vetting.html``).
* ``GET /api/vetting``: ``vetting.overview()`` (every GC: on/off, batches,
  sent before) plus ``me: {name, can_approve}``.
* ``GET /api/samples/<id>/vetting``: a sample's hold and approval (its page).
* ``POST /api/admin/instruments/<iid>/vetting`` ``{password, on, reason}``:
  an admin turns vetting on (with a reason) or off.
* ``POST /api/vetting/approve`` ``{sample_ids, comment, override_qc?}``: the
  signed-in person approves a batch. **No admin password**: the owner is
  the session's own account (``web_auth.current_name()``); a session with
  no named person, or the break-glass admin (sign-in method ``admin``), is
  403 ``named-person``.

Refusals: ``Refused`` → 409 ``{error, reason}``, ``NotFound`` → 404,
``BadRequest`` → 400.
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, render_template, request

import admin_auth
import ingest_api
import version
import vetting
import web_auth
from cs_status import BadRequest, NotFound, Refused

log = logging.getLogger("vetting_api")
bp = Blueprint("vetting_api", __name__)


def _db():
    return admin_auth.hub_db()


def _ok(body, status: int = 200):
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


@bp.errorhandler(vetting.NoPerson)
def _no_person(exc):
    return _ok({"error": str(exc), "reason": "named-person"}, 403)


@bp.errorhandler(admin_auth.NoStore)
def _no_store(exc):
    return _ok({"error": str(exc)}, 503)


def _method():
    s = web_auth.current_user()
    return s.get("method") if isinstance(s, dict) else None


def _me() -> dict:
    name = web_auth.current_name()
    return {"name": name, "can_approve": vetting.can_approve(name, _method())}


def _wake_exports() -> None:
    """Export rows were written outside the Worker: ask the exporter for a pass now."""
    try:
        import hub
        rt = hub.running()
        if rt is not None:
            rt.wake_exports()
    except Exception:  # noqa: BLE001 - the rows are durable; the next pass sends them
        log.exception("vetting_api: could not wake the exporter")


def _notify(level: str, message: str) -> None:
    try:
        import notifications
        notifications.get_store().add(level, message)
    except Exception:  # noqa: BLE001
        log.exception("vetting_api: the notification panel is unavailable")


@bp.route("/vetting", methods=["GET"])
def vetting_page():
    return render_template("vetting.html", app_version=version.APP_VERSION, nav="vetting")


@bp.route("/api/vetting", methods=["GET"])
def api_vetting():
    return _ok(dict(vetting.overview(db=_db()), me=_me()))


@bp.route("/api/samples/<int:sample_id>/vetting", methods=["GET"])
def api_sample_vetting(sample_id: int):
    return _ok(vetting.for_sample(sample_id, db=_db()))


@bp.route("/api/admin/instruments/<iid>/vetting", methods=["POST"])
def api_admin_vetting(iid):
    body, err = ingest_api._admin_body()
    if err:
        return err
    on = body.get("on")
    if not isinstance(on, bool):
        raise BadRequest("on must be true or false")
    by = web_auth.actor()
    if on:
        changed = vetting.turn_on(iid, by=by, reason=body.get("reason"), db=_db())
    else:
        changed = vetting.turn_off(iid, by=by, db=_db())
    return _ok({"changed": changed, "status": vetting.status(iid, db=_db())})


@bp.route("/api/vetting/approve", methods=["POST"])
def api_vetting_approve():
    admin_auth.limit_json_body()
    if not request.is_json:
        return _ok({"error": "Expected Content-Type: application/json"}, 415)
    body = admin_auth.get_json_object()
    if not isinstance(body, dict):
        return _ok({"error": "Expected a JSON object"}, 400)
    out = vetting.approve(body.get("sample_ids"), by=web_auth.current_name(), method=_method(),
                          comment=body.get("comment"), override_qc=body.get("override_qc", False),
                          actor=web_auth.actor(), db=_db(), notifier=_notify)
    if out["exported"]:
        _wake_exports()
    return _ok(out)
