"""v9.4 (spec §27; Ryan 2026-12-04, "do you need homelink?"): the four
phase-0 steps run FROM THE HUB. Setup part 3 sends each as an allowlisted
control request (fields only; admin password; steps 3 and 4 name who is at
the GC); the agent runs it and reports; the outcome (with the table read
back) shows on the page, and a step done records who and when. Control
unlocks only after all four. The lab's table can be put back on request.
v9.5 (spec §28): the GC's agent runs them over the GC Hub macro (its block
says ``macro`` "ok"), no longer over ChemStation's command line."""
from __future__ import annotations

import pytest

from lane_h_helpers import METHOD, OK_BLOCK, cshub, make_sequence, set_admin_password, utcnow  # noqa: F401,E501

import cs_control
import cs_rules
import cs_store
import run_setup
import run_setup_rules as rsr
from cs_status import BadRequest, Refused

BLOCK = dict(OK_BLOCK, service="log", cp_status=None, inst_name="D7096", detail=None,
             abort_supported=True, vial_supported=False, control_enabled=True, macro="ok",
             macro_detail=None, macro_version="9.5.0")
ROWS = [{"Vial": "1", "SampleName": "Blank", "Method": "SIMDISTB"},
        {"Vial": "2", "SampleName": "AF26", "Method": "SIMDISTB"}]


@pytest.fixture()
def hub(cshub, monkeypatch):     # noqa: F811
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    h = cshub
    h.save_settings("gc2", bridge_enabled=False, log_bridge=True, cs_inst_name="D7096")
    h.heartbeat("gc2", block=BLOCK)
    h.seed_limits()
    return h


def _req(h, rid):
    return cs_store.requests.get(rid, db=h.db)


def _finish(h, req, state="done", **body):
    assert cs_control.report("gc2", req["id"], {"state": "accepted"}, db=h.db)[0] == 200
    return cs_control.report("gc2", req["id"], dict(body, state=state), db=h.db)


def _view(h):
    return run_setup.checklist("gc2", db=h.db, now=utcnow())["view"]


def test_step_1_sends_read_table(hub):
    out = run_setup.run_step("gc2", 1, by="Ryan", db=hub.db)
    req = _req(hub, out["request"]["id"])
    assert (req["op"], req["args"], req["issued_by"]) == ("read-table", {}, "Ryan")
    assert _view(hub)["steps"][0]["state"] == "pending"


def test_a_done_step_records_who_and_when_and_shows_the_table(hub):
    req = run_setup.run_step("gc2", 1, by="Ryan", db=hub.db)["request"]
    code, _ = _finish(hub, req, detail="ChemStation's sequence table holds 2 rows.",
                      result={"rows": ROWS, "count": 2, "columns": {"Vial": "number"},
                              "missing_columns": []})
    assert code == 200
    s1 = _view(hub)["steps"][0]
    assert s1["done"] is True and s1["by"] == "Ryan" and s1["at"]
    assert s1["state"] == "done" and "2 rows" in s1["detail"]
    assert s1["result"]["rows"][1]["SampleName"] == "AF26"


def test_a_refused_step_records_nothing_and_says_why(hub):
    req = run_setup.run_step("gc2", 1, by="Ryan", db=hub.db)["request"]
    _finish(hub, req, state="refused", error="remote control is off at this PC")
    s1 = _view(hub)["steps"][0]
    assert s1["done"] is False and s1["state"] == "refused" and "off at this PC" in s1["error"]


def test_step_2_sends_the_qc_name_and_the_default_method(hub):
    req = run_setup.run_step("gc2", 2, by="Ryan", db=hub.db)["request"]
    assert req["op"] == "write-test-table"
    assert req["args"] == {"qc_name": "AF26", "method": METHOD, "inst_name": "D7096"}


@pytest.mark.parametrize("step", [3, 4])
def test_steps_3_and_4_name_who_is_at_the_gc(hub, step):
    with pytest.raises(BadRequest):
        run_setup.run_step("gc2", step, by="Ryan", db=hub.db, confirm=True)
    with pytest.raises(BadRequest):
        run_setup.run_step("gc2", step, by="Ryan", db=hub.db, person="Ana")      # no confirm
    req = run_setup.run_step("gc2", step, by="Ryan", db=hub.db, person="Ana Ruiz",
                             confirm=True)["request"]
    assert req["op"] == ("run-test" if step == 3 else "abort-test")
    assert req["args"] == {"qc_name": "AF26", "inst_name": "D7096"}
    _finish(hub, req, detail="ok")
    s = _view(hub)["steps"][step - 1]
    assert s["done"] is True and s["person"] == "Ana Ruiz"


def test_one_step_at_a_time(hub):
    run_setup.run_step("gc2", 1, by="Ryan", db=hub.db)
    with pytest.raises(Refused) as exc:
        run_setup.run_step("gc2", 2, by="Ryan", db=hub.db)
    assert "still" in exc.value.message


def test_no_macro_no_steps(hub):
    hub.heartbeat("gc2", block=dict(BLOCK, macro="stopped",
                                    macro_detail="someone ran GCHubStop at the PC"))
    with pytest.raises(Refused) as exc:
        run_setup.run_step("gc2", 1, by="Ryan", db=hub.db)
    assert "someone ran GCHubStop at the PC" in exc.value.message


def test_no_step_while_a_hub_sequence_is_on(hub):
    make_sequence(hub.db, [{"name": "Blank", "kind": "blank"}], state="paused")
    for step in (1, 2, "restore"):                             # review fix 8: reads too
        with pytest.raises(Refused):
            run_setup.run_step("gc2", step, by="Ryan", db=hub.db)


def test_all_four_from_the_hub_unlock_the_steps_line(hub):
    for step in (1, 2, 3, 4):
        kw = {"person": "Ana", "confirm": True} if step >= 3 else {}
        _finish(hub, run_setup.run_step("gc2", step, by="Ryan", db=hub.db, **kw)["request"])
    nine = run_setup.checklist("gc2", db=hub.db, now=utcnow())["items"][8]
    assert nine["done"] is True
    assert rsr.steps_done({"ticks": cs_store.checklist.get("gc2", db=hub.db)}) is True


def test_put_the_labs_table_back_on_request(hub):
    req = run_setup.run_step("gc2", "restore", by="Ryan", db=hub.db)["request"]
    assert (req["op"], req["args"]) == ("restore-table", {"inst_name": "D7096"})
    _finish(hub, req, detail="Put the lab's table back: 3 rows, read back and compared.",
            result={"restored": True, "rows": 3})
    assert _view(hub)["restore"]["state"] == "done"


@pytest.mark.parametrize("op, args", [("write-test-table", {"qc_name": 'A"F', "method": METHOD}),
                                      ("write-test-table", {"qc_name": "AF26", "method": "x"}),
                                      ("run-test", {"qc_name": "AF26", "x": 1}),
                                      ("run-test", {"qc_name": "AF26", "inst_name": 'D"7'}),
                                      ("read-table", {"cmd": "RunSequence"})])
def test_control_requests_carry_fields_never_commands(hub, op, args):
    with pytest.raises(BadRequest):
        cs_control.issue("gc2", op, args, by="Ryan", db=hub.db)


def test_an_oversized_result_is_not_kept(hub):
    req = run_setup.run_step("gc2", 1, by="Ryan", db=hub.db)["request"]
    _finish(hub, req, detail="x", result={"rows": [{"SampleName": "x" * 50}] * 5000})
    assert _view(hub)["steps"][0]["result"] is None


def test_the_route(hub, monkeypatch):
    flask = pytest.importorskip("flask")
    import sequences_api
    pw = set_admin_password(hub.db, monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    c = app.test_client()
    path = "/api/admin/instruments/gc2/run-setup/step"
    assert c.post(path, json={"password": "wrong", "step": 1}).status_code == 403
    r = c.post(path, json={"password": pw, "step": 1})
    assert r.status_code == 200 and r.get_json()["request"]["op"] == "read-table"
    r = c.post(path, json={"password": pw, "step": 2})
    assert r.status_code == 409 and r.get_json()["reason"] == "busy"
    assert c.post(path, json={"password": pw, "step": 9}).status_code == 400


# ── round 3, B5: a step the GC PC took but never finished doesn't grey the page out ──
@pytest.mark.parametrize("step, hours", [(1, 1), (3, 5), (4, 3)])
def test_a_step_accepted_but_never_finished_ends_as_unknown(hub, step, hours):
    from datetime import timedelta
    kw = {"person": "Ana", "confirm": True} if step >= 3 else {}
    t0 = utcnow()
    req = run_setup.run_step("gc2", step, by="Ryan", db=hub.db, now=t0, **kw)["request"]
    assert cs_control.report("gc2", req["id"], {"state": "accepted"}, db=hub.db,
                             now=t0)[0] == 200
    assert cs_control.expire_due(db=hub.db, now=t0 + timedelta(minutes=10)) == 0   # still on
    with pytest.raises(Refused):
        run_setup.run_step("gc2", "restore", by="Ryan", db=hub.db, now=t0)
    assert cs_control.expire_due(db=hub.db, now=t0 + timedelta(hours=hours)) == 1
    r = _req(hub, req["id"])
    assert r["state"] == "failed" and r["error"].startswith("unknown:")
    assert _view(hub)["steps"][step - 1]["state"] == "failed"
    run_setup.run_step("gc2", "restore", by="Ryan", db=hub.db)        # no longer greyed out


def test_a_late_report_after_the_hub_gave_up_is_refused(hub):
    from datetime import timedelta
    t0 = utcnow()
    req = run_setup.run_step("gc2", 1, by="Ryan", db=hub.db, now=t0)["request"]
    cs_control.report("gc2", req["id"], {"state": "accepted"}, db=hub.db, now=t0)
    cs_control.expire_due(db=hub.db, now=t0 + timedelta(hours=2))
    code, _ = cs_control.report("gc2", req["id"], {"state": "done"}, db=hub.db,
                                now=t0 + timedelta(hours=2, minutes=1))
    assert code == 409 and _req(hub, req["id"])["state"] == "failed"


def test_an_accepted_abort_that_never_finishes_ends_too(hub):
    from datetime import timedelta
    t0 = utcnow()
    req = cs_control.issue("gc2", "abort", {}, by="Ryan", db=hub.db, now=t0)
    cs_control.report("gc2", req["id"], {"state": "accepted"}, db=hub.db, now=t0)
    assert cs_control.expire_due(db=hub.db, now=t0 + timedelta(minutes=5)) == 0
    assert cs_control.expire_due(db=hub.db, now=t0 + timedelta(minutes=16)) == 1
    assert _req(hub, req["id"])["state"] == "failed"


# ── round 3 (third review): the GC PC says when it won't put the lab's table back ──
NOTE = ("the lab's table wasn't put back: ChemStation's table has changed since the test "
        "table was written")


def test_the_pcs_note_on_the_labs_table_shows_on_the_restore_line(hub):
    hub.heartbeat("gc2", block=dict(BLOCK, table_note=NOTE))
    r = _view(hub)["restore"]
    assert r["state"] == "refused" and r["error"] == NOTE
    hub.heartbeat("gc2", block=dict(BLOCK, table_note=None))
    assert _view(hub)["restore"] is None


def test_a_restore_in_hand_shows_over_the_note(hub):
    hub.heartbeat("gc2", block=dict(BLOCK, table_note=NOTE))
    run_setup.run_step("gc2", "restore", by="Ryan", db=hub.db)
    assert _view(hub)["restore"]["state"] == "pending"


def test_old_agents_send_no_note():
    import cs_status
    assert "table_note" not in cs_status.clean_block(dict(OK_BLOCK))
    assert cs_status.clean_block(dict(BLOCK, table_note=NOTE * 3))["table_note"] == \
        (NOTE * 3)[:cs_status.TEXT_MAX]


def test_clear_kept_step_issues_control_request_on_restore_line(hub):
    req = run_setup.run_step("gc2", "clear-kept", by="Ryan", db=hub.db)["request"]
    assert req["op"] == "clear-kept-table" and req["args"] == {}
    assert _view(hub)["restore"]["state"] == "pending"
    _finish(hub, req, detail="Cleared the pending restore.", result={"cleared": True})
    assert _view(hub)["restore"]["state"] == "done"
    assert "Cleared" in _view(hub)["restore"]["detail"]
