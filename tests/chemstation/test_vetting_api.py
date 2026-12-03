"""Lane W routes (master §9c; bare Flask with the Blueprint: the session
gate and the cross-site guard are app.py's, proven by the route-fate test and
tests/test_vetting_booted.py): the page, ``GET /api/vetting``, the admin
on/off and ``POST /api/vetting/approve`` (a named person, no password)."""
from __future__ import annotations

import pytest
from lane_h_helpers import cshub, qc_row, set_admin_password  # noqa: F401

flask = pytest.importorskip("flask")

import cs_store  # noqa: E402
import qc_check  # noqa: E402
import store  # noqa: E402
import vetting  # noqa: E402
import vetting_api  # noqa: E402

COMMENT = "Checked against the chart"


@pytest.fixture()
def no_lem(monkeypatch):
    def down(url):
        raise TimeoutError("LEM is down in tests")
    monkeypatch.setattr(qc_check, "_default_fetch", down)


@pytest.fixture()
def app(cshub, tmp_path, monkeypatch, no_lem):
    pw = set_admin_password(cshub.db, monkeypatch)
    tpl = tmp_path / "templates"
    tpl.mkdir()
    (tpl / "vetting.html").write_text("VETTING {{ nav }}|{{ app_version }}", encoding="utf-8")
    a = flask.Flask(__name__, template_folder=str(tpl))
    a.register_blueprint(vetting_api.bp)
    who = {"session": {"name": "Ryan C", "method": "password"}}

    @a.before_request
    def _session():
        flask.g.web_session = who["session"]

    a.who, a.pw = who, pw
    return a


def _held_batch(cshub):
    cshub.seed_limits()
    q = cshub.final_sample("gc2", "AF26", "2026-12-03 08:00:00", qc_row())
    qc_check.on_final(q, db=cshub.db)
    a = cshub.final_sample("gc2", "26-1180", "2026-12-03 08:30:00")
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            for sid in (q, a):
                cs_store.vetting.hold(sid, db=conn)
    return q, a


def test_the_page(app):
    r = app.test_client().get("/vetting")
    assert r.status_code == 200 and r.get_data(as_text=True).startswith("VETTING vetting|")


def test_the_overview(app, cshub):
    q, a = _held_batch(cshub)
    r = app.test_client().get("/api/vetting")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    body = r.get_json()
    assert body["waiting"] == 2
    gc2 = next(g for g in body["instruments"] if g["instrument_id"] == "gc2")
    assert [s["sample_id"] for s in gc2["batches"][0]["samples"]] == [q, a]
    assert body["me"] == {"name": "Ryan C", "can_approve": True}


def test_the_overview_says_when_the_session_cannot_approve(app, cshub):
    app.who["session"] = {"name": "Admin (break-glass)", "method": "admin"}
    assert app.test_client().get("/api/vetting").get_json()["me"] == {
        "name": "Admin (break-glass)", "can_approve": False}
    app.who["session"] = {"name": "Someone", "method": "admin"}
    assert app.test_client().get("/api/vetting").get_json()["me"]["can_approve"] is False


def test_admin_on_and_off(app, cshub):
    c = app.test_client()
    path = "/api/admin/instruments/gc2/vetting"
    assert c.post(path, json={"password": "wrong", "on": True, "reason": "x"}).status_code == 403
    assert c.post(path, data="x").status_code == 415
    r = c.post(path, json={"password": app.pw, "on": True})
    assert r.status_code == 400 and r.get_json()["error"]
    r = c.post(path, json={"password": app.pw, "on": "yes", "reason": "x"})
    assert r.status_code == 400
    r = c.post(path, json={"password": app.pw, "on": True, "reason": "LEM module stopped"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["changed"] is True and body["status"]["on"] is True
    assert body["status"]["by"].startswith("Ryan C (")
    r = c.post(path, json={"password": app.pw, "on": False})
    assert r.status_code == 200 and r.get_json()["status"]["on"] is False
    assert c.post("/api/admin/instruments/nope/vetting",
                  json={"password": app.pw, "on": False}).status_code == 404


def test_approve(app, cshub):
    q, a = _held_batch(cshub)
    c = app.test_client()
    r = c.post("/api/vetting/approve", json={"sample_ids": [q, a], "comment": COMMENT})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["approved"] == 2 and body["exported"] == 2
    ap = cs_store.vetting.approval(body["approval_id"], db=cshub.db)
    assert ap["approved_by"] == "Ryan C"                    # the session's name, not the address
    ev = [e for e in store.instrument_events.list(instrument_id="gc2", db=cshub.db)
          if e["kind"] == "vetting_approved"]
    assert ev[0]["by"].startswith("Ryan C (")
    r = c.post("/api/vetting/approve", json={"sample_ids": [q, a], "comment": COMMENT})
    assert (r.status_code, r.get_json()["reason"]) == (409, "not-waiting")


def test_approve_needs_no_password_but_a_named_person(app, cshub):
    q, a = _held_batch(cshub)
    c = app.test_client()
    for session in (None, {"name": "Admin (break-glass)", "method": "admin"},
                    {"name": "Ryan C", "method": "admin"}):      # the sign-in method decides
        app.who["session"] = session
        r = c.post("/api/vetting/approve", json={"sample_ids": [q, a], "comment": COMMENT})
        assert r.status_code == 403, session
        assert r.get_json()["reason"] == "named-person"
        assert "own account" in r.get_json()["error"]
    assert store.samples.get(a, db=cshub.db)["vetted_at"] is None


def test_approve_refusals(app, cshub):
    a = cshub.final_sample("gc2", "26-1180", "2026-12-03 08:30:00")
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            cs_store.vetting.hold(a, db=conn)
    c = app.test_client()
    r = c.post("/api/vetting/approve", json={"sample_ids": [a], "comment": "no"})
    assert r.status_code == 400 and "characters" in r.get_json()["error"]
    r = c.post("/api/vetting/approve", json={"sample_ids": [a], "comment": COMMENT})
    assert (r.status_code, r.get_json()["reason"]) == (409, "qc")          # no QC before it
    r = c.post("/api/vetting/approve", json={"sample_ids": [a], "comment": COMMENT,
                                              "override_qc": True})
    assert r.status_code == 200
    assert c.post("/api/vetting/approve", json={"sample_ids": [999999],
                                                "comment": COMMENT}).status_code == 404
    assert c.post("/api/vetting/approve", data="x").status_code == 415
    assert c.post("/api/vetting/approve", json=[1]).status_code == 400
    assert c.post("/api/vetting/approve", json={"comment": COMMENT}).status_code == 400


def test_a_sample_s_vetting(app, cshub):
    q, a = _held_batch(cshub)
    c = app.test_client()
    assert c.get(f"/api/samples/{a}/vetting").get_json() == {"held": True, "waiting": True,
                                                             "approval": None}
    c.post("/api/vetting/approve", json={"sample_ids": [q, a], "comment": COMMENT})
    got = c.get(f"/api/samples/{a}/vetting").get_json()
    assert got["approval"]["approved_by"] == "Ryan C" and got["approval"]["comment"] == COMMENT
    assert c.get("/api/samples/999999/vetting").status_code == 404


def test_vetting_status_survives_in_live(app, cshub):
    vetting.reset_live()
    q, a = _held_batch(cshub)
    vetting.refresh_live(db=cshub.db)
    assert vetting.live_summary() == {"gc2": {"on": False, "waiting": 2}}
