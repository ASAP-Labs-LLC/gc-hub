"""push_api.py: the Web Push routes (v9.3, spec §26).

Every ``/api/`` path here is ``session`` in ``web_auth.route_class`` (``/sw.js``
and ``/manifest.webmanifest`` are open, below): a person turns
alerts on for the device they are using and manages their own devices; the
admin list and removal also need the admin password in the JSON body
(``ingest_api._admin_body``). POSTs take JSON (64 KiB) and pass the hub's
cross-site guard (``app._refuse_cross_site_writes``). Refusals:
``BadRequest`` → 400, ``NotFound`` → 404, ``Refused`` → 409 ``{error,
reason}``, ``TooSoon`` (Send test) → 429 ``{error, retry_after}`` with
``Retry-After``; no session → 403. Nothing here returns an endpoint, a device's
keys or the hub's private key."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, jsonify, request

import admin_auth
import ingest_api
import push
import push_devices
import web_auth
from cs_status import BadRequest, NotFound, Refused

log = logging.getLogger("push_api")
bp = Blueprint("push_api", __name__)


SW_FILE = Path(__file__).resolve().parent / "static" / "js" / "sw.js"
MANIFEST = {
    "name": "GC Hub", "short_name": "GC Hub", "id": "/", "start_url": "/", "scope": "/",
    "display": "standalone", "background_color": "#0d1117", "theme_color": "#0d1117",
    "icons": [
        {"src": "/static/icons/gc-hub-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/static/icons/gc-hub-512.png", "sizes": "512x512", "type": "image/png"},
        {"src": "/static/favicon.svg", "sizes": "any", "type": "image/svg+xml"}],
}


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


@bp.errorhandler(push_devices.TooSoon)
def _too_soon(exc):
    resp, status = _ok({"error": str(exc), "retry_after": exc.retry_after}, 429)
    resp.headers["Retry-After"] = str(exc.retry_after)
    return resp, status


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
    """Your devices; with ``?here=<endpoint_key>`` also whether this
    browser's subscription is on and who turned it on (a shared PC)."""
    me = _me()
    key = request.args.get("here")
    here = push_devices.here(key, user=me, db=_db()) if key is not None else None
    return _ok({"devices": push_devices.list_for(me, db=_db()), "me": me, "here": here})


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


# ── open: the service worker and the web app manifest ───────────────────────

@bp.route("/sw.js", methods=["GET"])
def service_worker():
    """The service worker at the root, so its scope can be the whole hub.
    Revalidated on every check (``no-cache``) so a release's worker is
    picked up at once; the worker itself caches nothing."""
    resp = Response(SW_FILE.read_bytes(), mimetype="text/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/manifest.webmanifest", methods=["GET"])
def manifest():
    """The web app manifest: an iPhone gets Web Push only for a Home Screen app."""
    resp = Response(json.dumps(MANIFEST, indent=1), mimetype="application/manifest+json")
    resp.headers["Cache-Control"] = "no-cache"
    return resp
