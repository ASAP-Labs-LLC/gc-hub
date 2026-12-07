"""v9.5 stage 2 (spec §28): installing the GC Hub macro from the hub's Setup
page. "Install on GC-x" asks the GC's agent to check (the dry run: what it
found, what installing would change) and then to install; its own words
come back to the page, ending with "Restart ChemStation once". The hub sends
an op only (no paths, no text).

Stage-2 review: installing is off until an admin allows it for this GC
(``macro_install_allowed``), and the hub sends ``install`` only after a
check of its own that came back installable within the last 15 minutes
(the agent then asks the person at the PC, test_cs_v95_wiring.py)."""
from __future__ import annotations

import pytest

from lane_h_helpers import OK_BLOCK, cshub, set_admin_password, utcnow  # noqa: F401

import cs_control
import cs_rules
import cs_store
import run_setup
from cs_status import BadRequest, Refused

flask = pytest.importorskip("flask")

BLOCK = dict(OK_BLOCK, service="log", cp_status=None, inst_name="D7096", detail=None,
             abort_supported=True, vial_supported=False, control_enabled=True,
             macro="not-installed", macro_detail=None, macro_version=None)
LINES = ["ChemStation: C:\\Chem32 (from ChemStation.ini)", "",
         "Installing would add 3 lines to C:\\Chem32\\CORE\\user.mac"]


@pytest.fixture()
def hub(cshub, monkeypatch):                   # noqa: F811
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    run_setup.BRIEFS.clear()
    cshub.save_settings("gc2", bridge_enabled=False, log_bridge=True, cs_inst_name="D7096",
                        macro_install_allowed=True)
    cshub.heartbeat("gc2", block=BLOCK)
    return cshub


def _checked(h, installable=True, minutes_ago=0):
    """A check sent and answered: what installing would change."""
    from datetime import timedelta
    import store
    req = run_setup.macro_request("gc2", "check", by="Ryan", db=h.db)["request"]
    _report(h, req["id"], "accepted")
    _report(h, req["id"], "done", detail="\n".join(LINES),
            result={"lines": LINES, "installable": installable})
    if minutes_ago:
        runs = run_setup._step_runs("gc2", h.db)
        runs["macro"]["finished_at"] = store._ts(utcnow() - timedelta(minutes=minutes_ago))
        run_setup._save_step_runs("gc2", runs, h.db)


def _report(h, rid, state, **body):
    return cs_control.report("gc2", rid, dict(body, state=state), db=h.db)


def test_the_ops_are_control_requests_with_no_arguments():
    assert {"macro-check", "install-macro"} <= set(cs_store.REQUEST_OPS)
    for op in ("macro-check", "install-macro"):
        assert cs_control._clean_args(op, None) == {} and cs_control._clean_args(op, {}) == {}
        with pytest.raises(BadRequest):
            cs_control._clean_args(op, {"path": "C:\\Chem32"})


def test_check_then_install_shows_the_agents_words(hub):
    out = run_setup.macro_request("gc2", "check", by="Ryan", db=hub.db)
    req = out["request"]
    assert (req["op"], req["args"]) == ("macro-check", {})
    v = run_setup.checklist("gc2", db=hub.db, now=utcnow())["view"]["macro_setup"]
    assert v["action"] == "check" and v["state"] == "pending" and v["issued_by"] == "Ryan"
    _report(hub, req["id"], "accepted")
    _report(hub, req["id"], "done", detail="\n".join(LINES),
            result={"lines": LINES, "installable": True})
    v = run_setup.checklist("gc2", db=hub.db, now=utcnow())["view"]["macro_setup"]
    assert v["state"] == "done" and v["lines"] == LINES and v["installable"] is True
    req = run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)["request"]
    assert (req["op"], req["args"]) == ("install-macro", {})
    _report(hub, req["id"], "accepted")
    done = LINES + ["Restart ChemStation once: it starts the GC Hub macro from then on."]
    _report(hub, req["id"], "done", result={"lines": done, "installed": True})
    v = run_setup.checklist("gc2", db=hub.db, now=utcnow())["view"]["macro_setup"]
    assert v["action"] == "install" and v["installed"] is True and v["lines"][-1] == done[-1]


def test_a_failed_install_says_why(hub):
    _checked(hub)
    req = run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)["request"]
    _report(hub, req["id"], "accepted")
    _report(hub, req["id"], "failed",
            error="the GC Hub macro wasn't installed: ChemStation wasn't found on this PC")
    v = run_setup.checklist("gc2", db=hub.db, now=utcnow())["view"]["macro_setup"]
    assert v["state"] == "failed" and "wasn't found" in v["error"]
    nine = run_setup.checklist("gc2", db=hub.db, now=utcnow())["items"][8]
    assert nine["done"] is False                       # nothing is ticked by an install


def test_it_needs_allow_remote_control_at_the_pc(hub):
    hub.heartbeat("gc2", block=dict(BLOCK, control_enabled=False))
    with pytest.raises(Refused) as exc:
        run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)
    assert "Allow remote control is off" in exc.value.message
    assert "tray" in exc.value.message


@pytest.mark.parametrize("block,words", [
    (None, "hasn't reported for a while"),
    ({k: v for k, v in BLOCK.items() if not k.startswith("macro")}, "older than v9.5")])
def test_it_needs_a_v95_agent_that_reports(hub, block, words):
    if block is None:                                     # its last word is long ago
        hub.heartbeat("gc2", block=BLOCK, at=utcnow().replace(year=2025))
    else:
        hub.heartbeat("gc2", block=block)
    with pytest.raises(Refused) as exc:
        run_setup.macro_request("gc2", "check", by="Ryan", db=hub.db)
    assert words in exc.value.message


def test_one_at_a_time_and_a_known_action(hub):
    run_setup.macro_request("gc2", "check", by="Ryan", db=hub.db)
    with pytest.raises(Refused) as exc:
        run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)
    assert exc.value.reason == "busy"
    with pytest.raises(BadRequest):
        run_setup.macro_request("gc2", "remove", by="Ryan", db=hub.db)


def test_installing_again_while_it_runs_is_allowed(hub):
    """A newer agent brings a newer gchub.mac: installing again updates it."""
    hub.heartbeat("gc2", block=dict(BLOCK, macro="ok", macro_version="9.4.9"))
    _checked(hub)
    req = run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)["request"]
    assert req["op"] == "install-macro"


def test_the_route(hub, monkeypatch):
    import sequences_api
    pw = set_admin_password(hub.db, monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    c = app.test_client()
    path = "/api/admin/instruments/gc2/run-setup/macro"
    assert c.post(path, json={"action": "check"}).status_code in (401, 403)
    r = c.post(path, json={"action": "check", "password": pw})
    assert r.status_code == 200 and r.get_json()["request"]["op"] == "macro-check"
    r = c.post(path, json={"action": "nonsense", "password": pw})
    assert r.status_code == 400


# ── stage-2 review: a fresh check first, and only where an admin allowed it ─
def test_install_needs_a_check_from_the_last_15_minutes_that_said_installable(hub):
    with pytest.raises(Refused) as exc:                      # no check at all
        run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)
    assert exc.value.reason == "check-first" and "Check GC-2 first" in exc.value.message
    _checked(hub, installable=False)                         # a check that says it can't
    with pytest.raises(Refused) as exc:
        run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)
    assert exc.value.reason == "check-first" and "can't" in exc.value.message
    _checked(hub, minutes_ago=16)                            # too old
    with pytest.raises(Refused) as exc:
        run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)
    assert exc.value.reason == "check-first" and "15 minutes" in exc.value.message
    _checked(hub)
    req = run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)["request"]
    assert req["op"] == "install-macro"


def test_install_is_off_until_an_admin_allows_it_for_this_gc(hub):
    hub.save_settings("gc2", bridge_enabled=False, log_bridge=True, cs_inst_name="D7096")
    _checked(hub)                                            # a check reads only: allowed
    with pytest.raises(Refused) as exc:
        run_setup.macro_request("gc2", "install", by="Ryan", db=hub.db)
    assert exc.value.reason == "install-off"
    assert "Allow installing the GC Hub macro on GC-2" in exc.value.message
    import cs_status
    assert cs_status.heartbeat_answer("gc2", db=hub.db)["cs_config"]["macro_install_allowed"] \
        is False


def test_the_install_switch_is_in_the_gcs_event_history(hub):
    """The re-review: who turned it on or off, and when, beside the GC's other
    events (not only a log line)."""
    import store
    by = "Ryan C (10.0.0.5)"

    def switch_events():
        return [(e["by"], json_detail(e)) for e in store.instrument_events.list(
            instrument_id="gc2", db=hub.db) if e["kind"] == "cs_settings_saved"
            and "macro_install_allowed" in json_detail(e)]
    run_setup.save_settings("gc2", {"settings": {"macro_install_allowed": False}}, by=by,
                            db=hub.db)
    run_setup.save_settings("gc2", {"settings": {"macro_install_allowed": True}}, by=by,
                            db=hub.db)                                    # unchanged: no event
    run_setup.save_settings("gc2", {"settings": {"stuck_minutes": 12}}, by=by, db=hub.db)
    got = switch_events()                                  # two changes (the fixture had it on)
    assert sorted(got, key=lambda x: x[1]["macro_install_allowed"]) == [
        (by, {"macro_install_allowed": False}), (by, {"macro_install_allowed": True})]
    assert all(e["at"] for e in store.instrument_events.list(instrument_id="gc2", db=hub.db))


def json_detail(e):
    import json
    d = e.get("detail")
    return json.loads(d) if isinstance(d, str) else (d or {})
