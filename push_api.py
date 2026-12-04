"""push_api.py: the Web Push routes (v9.3, spec §26).

Every path here is ``session`` in ``web_auth.route_class``: a person turns
alerts on for the device they are using and manages their own devices; the
admin list and removal also need the admin password in the JSON body
(``ingest_api._admin_body``). POSTs take JSON (64 KiB) and pass the hub's
cross-site guard (``app._refuse_cross_site_writes``). Refusals:
``BadRequest`` → 400, ``NotFound`` → 404, ``Refused`` → 409 ``{error,
reason}``; no session → 403. Nothing here returns an endpoint, a device's
keys or the hub's private key."""
from __future__ import annotations

import logging
from typing import Any

from flask import Blueprint, jsonify, request

import admin_auth
import ingest_api
import push
import push_devices
import web_auth
from cs_status import BadRequest, NotFound, Refused

log = logging.getLogger("push_api")
bp = Blueprint("push_api", __name__)


def _db():
    return admin_auth.hub_db()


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
    return _ok({"error": str(exc) or "bad request"}, 400)


class _NoName(Exception):
    pass


@bp.errorhandler(_NoName)
def _no_name(_exc):
    return _ok({"error": "Sign in to turn alerts on for a device."}, 403)


def _me() -> str:
    name = web_auth.current_name()
    if not name:
        raise _NoName()
    return name


def _body():
    """A session route's JSON object body (64 KiB)."""
    admin_auth.limit_json_body()
    if not request.is_json:
        return None, _ok({"error": "Expected Content-Type: application/json"}, 415)
    body = admin_auth.get_json_object()
    if not isinstance(body, dict):
        return None, _ok({"error": "Expected a JSON object"}, 400)
    return body, None


@bp.route("/api/push/key", methods=["GET"])
def api_push_key():
    """The hub's VAPID public key (the browser's ``applicationServerKey``)."""
    return _ok({"public_key": push.public_key(db=_db())})


@bp.route("/api/push/devices", methods=["GET"])
def api_push_devices():
    me = _me()
    return _ok({"devices": push_devices.list_for(me, db=_db()), "me": me})


@bp.route("/api/push/subscribe", methods=["POST"])
def api_push_subscribe():
    body, err = _body()
    if err:
        return err
    return _ok(push_devices.subscribe(body, user=_me(), db=_db(),
                                      user_agent=request.headers.get("User-Agent")))


@bp.route("/api/push/unsubscribe", methods=["POST"])
def api_push_unsubscribe():
    body, err = _body()
    if err:
        return err
    return _ok(push_devices.unsubscribe(body, user=_me(), db=_db()))


@bp.route("/api/push/label", methods=["POST"])
def api_push_label():
    body, err = _body()
    if err:
        return err
    return _ok(push_devices.rename(body, user=_me(), db=_db()))


@bp.route("/api/push/test", methods=["POST"])
def api_push_test():
    body, err = _body()
    if err:
        return err
    return _ok(push_devices.send_test(body, user=_me(), db=_db(), deliver=push.deliver))


@bp.route("/api/admin/push/devices", methods=["POST"])
def api_admin_push_devices():
    _body_, err = ingest_api._admin_body()
    if err:
        return err
    return _ok({"devices": push_devices.list_all(db=_db())})


@bp.route("/api/admin/push/devices/<int:sub_id>/remove", methods=["POST"])
def api_admin_push_remove(sub_id):
    _body_, err = ingest_api._admin_body()
    if err:
        return err
    return _ok(push_devices.remove(sub_id, by=web_auth.actor(), db=_db()))
