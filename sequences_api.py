"""sequences_api.py: the run pages, the hub's ChemStation reads and the admin
routes (v9; contract §7). Every path here is ``session`` in
``web_auth.route_class``; admin routes also need the admin password in a JSON
body (``ingest_api._admin_body``: JSON, 64 KiB) and record
``web_auth.actor()`` as ``by``. Refusals: ``Refused`` → 409 ``{error,
reason}``, ``NotFound`` → 404, ``BadRequest``/``CsSettingsError`` → 400.
Nothing here waits on the GC; pages follow changes through ``/api/live``.

v10.2: a GC's LabVision tests (``labvision_choice``) are the one session
write here without the admin password: it narrows a read-only list, so any
signed-in person may change it (JSON only; app.py's cross-site guard)."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from flask import Blueprint, jsonify, redirect, render_template, request

import admin_auth
import alerts
import cs_control
import cs_settings
import cs_status
import cs_store
import drift
import ingest_api
import labvision
import labvision_choice
import labvision_session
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
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 6:     # "²".isdigit() is True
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
    """v9.2 (spec §25): one Setup per GC. The run setup checklist is part 2
    (and 3) of the setup page; the old address lands on part 2."""
    from urllib.parse import quote
    if cs_store.cs_instrument.get(iid, db=_db()) is None:
        return render_template("instrument_missing.html", app_version=version.APP_VERSION,
                               nav="instruments", instrument_id=iid), 404
    return redirect("/setup?instrument=" + quote(iid, safe="") + "#live", code=302)


@bp.route("/wallboard", methods=["GET"])
def wallboard_page():
    """v10.4: lab wallboard view of every GC (session-gated)."""
    return render_template("wallboard.html", app_version=version.APP_VERSION, nav="wallboard")


# ── reads (session) ─────────────────────────────────────────────────────────

@bp.route("/api/instruments/<iid>/chemstation", methods=["GET"])
def api_cs_status(iid):
    _instrument(iid)
    return _ok(cs_status.status(iid, db=_db()))


@bp.route("/api/instruments/<iid>/chemstation/methods", methods=["GET"])
def api_cs_methods(iid):
    """v9 lane U: the GC PC's method names (its latest inventory) and the
    result columns a QC test can be paired with, for the builder's method
    select and run setup items 4 and 5. Session, read-only."""
    _instrument(iid)
    return _ok({"instrument_id": iid, "methods": sorted(cs_store.inventory.names(iid, db=_db())),
                "result_columns": list(cs_settings.RESULT_COLUMNS)})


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


@bp.route("/api/instruments/<iid>/tray", methods=["GET"])
def api_tray(iid):
    """v9.6: the sampler on the Instruments cards and the GC page."""
    return _ok(sequences.tray(iid, db=_db()))


@bp.route("/api/sequences/<int:seq_id>", methods=["GET"])
def api_sequence(seq_id):
    return _ok(sequences.view(seq_id, db=_db()))


@bp.route("/api/instruments/<iid>/qc", methods=["GET"])
def api_qc(iid):
    return _ok(qc_check.view(iid, db=_db()))


@bp.route("/api/instruments/<iid>/drift", methods=["GET"])
def api_instrument_drift(iid):
    """v10.4: recent blank peak intensities and judged QC half-band drift."""
    return _ok(drift.instrument_drift(iid, db=_db()))


@bp.route("/api/instruments/<iid>/run-setup", methods=["GET"])
def api_run_setup(iid):
    _instrument(iid)
    return _ok(run_setup.checklist(iid, db=_db()))


def _labvision_sign_in() -> dict:
    """The asking person's LabVision sign-in for ``labvision``'s reads:
    ``credential`` (None: ``missing`` says why) and ``on_rejected``."""
    s = web_auth.current_user()
    sid = s["id"] if s else None
    cred = labvision_session.get(sid) if sid is not None else None
    return {"credential": cred, "missing": "admin" if s and s.get("method") == "admin" else "none",
            "on_rejected": lambda: labvision_session.forget(sid, end=False, only=cred)}


@bp.route("/api/labvision/samples", methods=["GET"])
def api_labvision_samples():
    """v9.6: fetched with the asking person's own LabVision sign-in
    (``labvision_session``); none, or one LabVision refuses, answers
    ``sign_in`` and the page offers ``POST /api/labvision/sign-in``.
    v10.2: ``?instrument=<id>`` asks for that GC's chosen tests (without it,
    as a page from before v10.2 asks: ``D2887_TESTS``); the answer names them
    in ``tests``.
    v10.5.1: accepts either ``?date=YYYY-MM-DD`` or ``?start=YYYY-MM-DD&end=YYYY-MM-DD``,
    expands LabVision's own merged test aliases (``/api/viewer-config`` +
    ``/api/catalog``), and merges pending add-on/rerun samples (``/api/reruns``)."""
    raw_start = request.args.get("start") or ""
    raw_end = request.args.get("end") or ""
    raw_date = request.args.get("date") or ""
    if raw_start or raw_end:
        try:
            start_day = date.fromisoformat(raw_start)
            end_day = date.fromisoformat(raw_end or raw_start)
        except ValueError:
            raise BadRequest("start and end must be YYYY-MM-DD") from None
    else:
        try:
            start_day = end_day = date.fromisoformat(raw_date)
        except ValueError:
            raise BadRequest("date must be YYYY-MM-DD") from None
    iid = request.args.get("instrument") or None
    db = _db()
    if iid is not None:
        _instrument(iid)
        tests = labvision_choice.tests_for(iid, db=db)
    else:
        tests = labvision.D2887_TESTS
    out = labvision.samples_for_range(start_day, end_day, db=db, tests=tests,
                                      expand_aliases=True, include_reruns=True,
                                      **_labvision_sign_in())
    return _ok(dict(out, tests=list(tests), instrument_id=iid))


@bp.route("/api/labvision/tests", methods=["GET"])
def api_labvision_tests():
    """v10.2: every test LabVision has recorded (its ``/api/test-names``), for
    the From LabVision drawer's Tests popup; with the person's own sign-in,
    as the samples are."""
    return _ok(labvision.list_tests(**_labvision_sign_in()))


@bp.route("/api/instruments/<iid>/labvision/tests", methods=["GET", "POST"])
def api_instrument_labvision_tests(iid):
    """v10.2: the tests this GC's From LabVision list asks for. GET:
    ``labvision_choice.chosen``. POST ``{tests: [...]}`` (any signed-in person,
    JSON): saves them, ``by`` = ``web_auth.actor()``; ``changed`` says whether
    anything changed."""
    inst = _instrument(iid)
    if request.method == "GET":
        return _ok(labvision_choice.chosen(iid, db=_db()))
    body, err = _json_body()
    if err:
        return err
    return _ok(labvision_choice.save(iid, body.get("tests"), by=_by(),
                                     name=inst.get("name") or iid, db=_db()))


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

# ── admin (password in the JSON body) ───────────────────────────────────────

def _admin():
    return ingest_api._admin_body()


def _confirm(inst: dict, body: dict) -> None:
    name = inst.get("name") or inst["id"]
    c = body.get("confirm")
    if not isinstance(c, str) or c.strip().casefold() != name.casefold():
        raise Refused("confirm", f"Type the GC's name ({name}) to confirm.")


@bp.route("/api/admin/instruments/<iid>/chemstation/settings", methods=["POST"])
def api_admin_cs_settings(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(run_setup.save_settings(iid, body, by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/run-setup/tick", methods=["POST"])
def api_admin_run_setup_tick(iid):
    body, err = _admin()
    if err:
        return err
    _instrument(iid)
    return _ok(run_setup.tick_item(iid, body.get("item"), done=body.get("done"), by=_by(), db=_db(),
                                   step=body.get("step"), person=body.get("person")))


@bp.route("/api/admin/instruments/<iid>/run-setup/step", methods=["POST"])
def api_admin_run_setup_step(iid):
    """v9.4 (spec §27): one phase-0 step sent to the GC's agent."""
    body, err = _admin()
    if err:
        return err
    _instrument(iid)
    return _ok(run_setup.run_step(iid, body.get("step"), by=_by(), db=_db(),
                                  person=body.get("person"), confirm=body.get("confirm"),
                                  qc_name=body.get("qc_name")))


@bp.route("/api/admin/instruments/<iid>/run-setup/macro", methods=["POST"])
def api_admin_run_setup_macro(iid):
    """v9.5 (spec §28): check or install the GC Hub macro on the GC's PC."""
    body, err = _admin()
    if err:
        return err
    _instrument(iid)
    return _ok(run_setup.macro_request(iid, body.get("action"), by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/chemstation/empty-table", methods=["POST"])
def api_admin_empty_table(iid):
    """v9.5.2: keep a copy of someone's table in ChemStation and empty it, on the GC's PC
    (``{expect: {count}}``: the rows the person was shown)."""
    import cs_table
    body, err = _admin()
    if err:
        return err
    _confirm(_instrument(iid), body)              # the review: a typed confirm, as Abort's
    req = cs_table.empty(iid, by=_by(), expect=body.get("expect"), db=_db())
    return _ok({"request": cs_control.public(req)})


@bp.route("/api/admin/instruments/<iid>/chemstation/put-table-back", methods=["POST"])
def api_admin_put_table_back(iid):
    """v9.5.2: put the copy kept when the table was emptied back into an empty table."""
    import cs_table
    body, err = _admin()
    if err:
        return err
    _confirm(_instrument(iid), body)
    return _ok({"request": cs_control.public(cs_table.put_back(iid, by=_by(), db=_db()))})


@bp.route("/api/admin/instruments/<iid>/run-setup/trial", methods=["POST"])
def api_admin_run_setup_trial(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(run_setup.trial(iid, confirm=body.get("confirm"), end=body.get("end") is True,
                               by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/draft", methods=["POST"])
def api_admin_draft(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(sequences.save_draft(iid, runs=body.get("runs"), method=body.get("method"),
                                    by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/draft/discard", methods=["POST"])
def api_admin_draft_discard(iid):
    _body, err = _admin()
    if err:
        return err
    sequences.discard_draft(iid, by=_by(), db=_db())
    return _ok({"ok": True})


@bp.route("/api/admin/instruments/<iid>/draft/start", methods=["POST"])
def api_admin_draft_start(iid):
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.start(iid, by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/chemstation/abort", methods=["POST"])
def api_admin_cs_abort(iid):
    body, err = _admin()
    if err:
        return err
    _confirm(_instrument(iid), body)
    sequences.abort_refusal(iid, db=_db())        # v9.4: only the hub's own run (409 otherwise)
    req = cs_control.issue(iid, "abort", {}, by=_by(), db=_db())
    return _ok({"request": cs_control.public(req)})


@bp.route("/api/admin/instruments/<iid>/qc-only/start", methods=["POST"])
def api_admin_qc_only_start(iid):
    body, err = _admin()
    if err:
        return err
    started = qc_check.start_qc_only(iid, by=_by(), reason=body.get("reason"), db=_db())
    return _ok({"started": started, "qc": qc_check.view(iid, db=_db())})


@bp.route("/api/admin/instruments/<iid>/qc-only/end", methods=["POST"])
def api_admin_qc_only_end(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(qc_check.end_qc_only(iid, by=_by(), resume=body.get("resume"), db=_db()))


@bp.route("/api/admin/instruments/<iid>/qc-only/run-calibration", methods=["POST"])
def api_admin_qc_only_calibration(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(qc_check.run_calibration(iid, blank_first=body.get("blank_first", True), by=_by(),
                                        db=_db()))


@bp.route("/api/admin/instruments/<iid>/qc-only/run-qc", methods=["POST"])
def api_admin_qc_only_run_qc(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(qc_check.run_qc(iid, count=body.get("count"), by=_by(), db=_db()))


@bp.route("/api/admin/instruments/<iid>/qc-only/requeue", methods=["POST"])
def api_admin_qc_only_requeue(iid):
    body, err = _admin()
    if err:
        return err
    return _ok(qc_check.requeue(iid, sample_ids=body.get("sample_ids"), by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/pause", methods=["POST"])
def api_admin_sequence_pause(seq_id):
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.pause(seq_id, by=_by(), reason="person", db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/resume", methods=["POST"])
def api_admin_sequence_resume(seq_id):
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.resume(seq_id, by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/send-table", methods=["POST"])
def api_admin_sequence_send_table(seq_id):
    """v10.5: write the paused sequence's next block to ChemStation without starting."""
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.send_table(seq_id, by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/resend-table", methods=["POST"])
def api_admin_sequence_resend_table(seq_id):
    """v10.5: retry refused/failed runs, void leases, resume, and wake the agent to re-send."""
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.resend_table(seq_id, by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/cancel", methods=["POST"])
def api_admin_sequence_cancel(seq_id):
    body, err = _admin()
    if err:
        return err
    return _ok(sequences.cancel(seq_id, by=_by(), confirm=body.get("confirm"), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/runs", methods=["POST"])
def api_admin_sequence_runs(seq_id):
    body, err = _admin()
    if err:
        return err
    op = {k: v for k, v in body.items() if k != "password"}
    return _ok(sequences.edit_runs(seq_id, op, by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/reconcile", methods=["POST"])
def api_admin_sequence_reconcile(seq_id):
    """v10.4: reconcile waiting/failed/unknown runs against completed CDFs."""
    _body, err = _admin()
    if err:
        return err
    return _ok(sequences.reconcile(seq_id, by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/skip-runs", methods=["POST"])
def api_admin_sequence_skip_runs(seq_id):
    """v10.4: bulk-skip waiting runs (including in-table runs when online)."""
    body, err = _admin()
    if err:
        return err
    return _ok(sequences.skip_runs(seq_id, body.get("run_ids"), by=_by(), db=_db()))


@bp.route("/api/admin/sequences/<int:seq_id>/runs/<int:run_id>/resolve", methods=["POST"])
def api_admin_run_resolve(seq_id, run_id):
    body, err = _admin()
    if err:
        return err
    return _ok(sequences.resolve_run(seq_id, run_id, action=body.get("action"), by=_by(), db=_db()))


@bp.route("/api/admin/alerts/settings", methods=["POST"])
def api_admin_alerts_settings():
    body, err = _admin()
    if err:
        return err
    return _ok(alerts.save_settings(body, by=_by(), db=_db()))

