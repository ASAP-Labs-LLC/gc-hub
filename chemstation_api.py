"""chemstation_api.py: the agent's ChemStation routes (v9; contract §5, §7).

Every route is under ``/api/agent/chemstation/``: ``web_auth.route_class``
treats that prefix as open (no session) and each handler checks the agent's
bearer token itself (``ingest_api._authenticate``; a disabled instrument gets
403). The instrument is always the token's, so another GC's sequence, run or
request is 404. JSON object bodies of at most 64 KiB (``/events`` 256 KiB);
errors are ``{"error": ...}``; every answer is ``Cache-Control: no-store``."""
from __future__ import annotations

import json
import logging
from typing import Any

from flask import Blueprint, Response, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

import admin_auth
import cs_control
import cs_status
import ingest_api
import sequences
from cs_status import BadRequest

log = logging.getLogger("chemstation_api")
bp = Blueprint("chemstation_api", __name__)

MAX_BODY = 64 * 1024
MAX_EVENTS_BODY = 256 * 1024
WAIT_MAX = 25


def _answer(body: Any, status: int = 200):
    resp = jsonify(body)
    resp.headers["Cache-Control"] = "no-store"
    return resp, status


def _err(message: str, status: int):
    return _answer({"error": message}, status)


def _auth():
    return ingest_api._authenticate(enabled_only=True)


def _body(limit: int):
    """``(dict, None)`` or ``(None, error response)``."""
    if request.content_length is not None and request.content_length > limit:
        return None, _err("the request body is too large", 413)
    try:
        request.max_content_length = limit
    except Exception:  # noqa: BLE001 - older Flask: the checks below still hold
        pass
    try:
        raw = request.get_data(cache=False)
    except RequestEntityTooLarge:
        return None, _err("the request body is too large", 413)
    if len(raw) > limit:
        return None, _err("the request body is too large", 413)
    try:
        body = json.loads(raw or b"null")
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None, _err("the body must be JSON", 400)
    if not isinstance(body, dict) or admin_auth.json_too_deep(body):
        return None, _err("the body must be a JSON object", 400)
    return body, None


@bp.route("/api/agent/chemstation/events", methods=["POST"])
def api_cs_events():
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_EVENTS_BODY)
    if err:
        return err
    try:
        return _answer({"acked_seq": cs_status.add_events(inst["id"], body.get("events"))})
    except BadRequest as exc:
        return _err(str(exc), 400)


@bp.route("/api/agent/chemstation/inventory", methods=["POST"])
def api_cs_inventory():
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_BODY)
    if err:
        return err
    try:
        return _answer({"count": cs_status.set_inventory(inst["id"], body.get("methods"))})
    except BadRequest as exc:
        return _err(str(exc), 400)


@bp.route("/api/agent/chemstation/control", methods=["GET"])
def api_cs_control_wait():
    inst, err = _auth()
    if err:
        return err
    raw = request.args.get("wait", str(WAIT_MAX))
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 4:     # "²".isdigit() is True
        return _err("wait must be a whole number of seconds (1-25)", 400)
    req = cs_control.wait_for(inst["id"], wait_s=max(1, min(int(raw), WAIT_MAX)))
    if req is None:
        return Response(status=204, headers={"Cache-Control": "no-store"})
    return _answer({"request": req})


@bp.route("/api/agent/chemstation/control/<request_id>", methods=["POST"])
def api_cs_control_report(request_id):
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_BODY)
    if err:
        return err
    code, out = cs_control.report(inst["id"], request_id, body)
    return _answer(out, code)


@bp.route("/api/agent/chemstation/sequences/<int:seq_id>/next", methods=["POST"])
def api_cs_next(seq_id):
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_BODY)
    if err:
        return err
    restarted, status = body.get("restarted", False), body.get("status")
    if not isinstance(restarted, bool):
        return _err("restarted must be true or false", 400)
    if status is not None and not isinstance(status, dict):
        return _err("status must be an object or null", 400)
    table = body.get("table", False)              # v9.4: ChemStation's own sequence table
    if not isinstance(table, bool):
        return _err("table must be true or false", 400)
    code, out = sequences.next_for_agent(inst["id"], seq_id, restarted=restarted, status=status,
                                         table=table)
    return _answer(out, code)


@bp.route("/api/agent/chemstation/sequences/<int:seq_id>/table", methods=["POST"])
def api_cs_table(seq_id):
    """v10.5: read-only fetch of the block queued by ``send-table`` (no leases, nothing started)."""
    inst, err = _auth()
    if err:
        return err
    _body_val, err = _body(MAX_BODY)
    if err:
        return err
    code, out = sequences.table_for_agent(inst["id"], seq_id)
    return _answer(out, code)


@bp.route("/api/agent/chemstation/runs/<int:run_id>", methods=["POST"])
def api_cs_run_report(run_id):
    inst, err = _auth()
    if err:
        return err
    body, err = _body(MAX_BODY)
    if err:
        return err
    code, out = sequences.report_run(inst["id"], run_id, body)
    return _answer(out, code)
