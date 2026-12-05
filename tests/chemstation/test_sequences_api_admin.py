"""Master §7 admin routes (bare Flask): the admin password in the JSON body,
409 {error, reason} for a refusal, 400 for a bad argument, 404 for an unknown
id, 200 with the changed object."""
from __future__ import annotations

import pytest

from lane_h_helpers import METHOD, cshub, make_sequence, set_admin_password  # noqa: F401

flask = pytest.importorskip("flask")

import alerts  # noqa: E402
import cs_store  # noqa: E402
import qc_check  # noqa: E402
import sequences_api  # noqa: E402

ADMIN = ["/api/admin/instruments/gc2/chemstation/settings", "/api/admin/instruments/gc2/run-setup/tick",
         "/api/admin/instruments/gc2/run-setup/trial", "/api/admin/instruments/gc2/draft",
         "/api/admin/instruments/gc2/run-setup/step",
         "/api/admin/instruments/gc2/draft/discard", "/api/admin/instruments/gc2/draft/start",
         "/api/admin/instruments/gc2/chemstation/abort", "/api/admin/instruments/gc2/qc-only/start",
         "/api/admin/instruments/gc2/qc-only/end", "/api/admin/instruments/gc2/qc-only/run-calibration",
         "/api/admin/instruments/gc2/qc-only/run-qc", "/api/admin/instruments/gc2/qc-only/requeue",
         "/api/admin/sequences/1/pause", "/api/admin/sequences/1/resume",
         "/api/admin/sequences/1/cancel", "/api/admin/sequences/1/runs",
         "/api/admin/sequences/1/runs/1/resolve", "/api/admin/alerts/settings"]


@pytest.fixture()
def admin(cshub, monkeypatch):
    pw = set_admin_password(cshub.db, monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    client = app.test_client()

    def post(path, **body):
        r = client.post(path, json=dict(body, password=pw))
        return r.status_code, r.get_json()
    return post, client


@pytest.mark.parametrize("path", ADMIN)
def test_every_admin_route_needs_the_password(admin, path):
    _post, client = admin
    assert client.post(path, json={"password": "wrong"}).status_code == 403
    assert client.post(path, data="x").status_code == 415


def test_settings_tick_and_trial(admin):
    post, _c = admin
    code, body = post("/api/admin/instruments/gc2/chemstation/settings",
                      settings={"bridge_enabled": True, "default_method": METHOD})
    assert code == 200 and body["settings"]["bridge_enabled"] is True
    code, body = post("/api/admin/instruments/gc2/chemstation/settings",
                      settings={"cs_inst_name": "Instrument 2"})
    assert code == 200 and body["settings"]["cs_inst_name"] == "Instrument 2"
    assert body["settings"]["default_method"] == METHOD                      # merged, not replaced
    code, body = post("/api/admin/instruments/gc2/chemstation/settings", settings={"tray_size": 0})
    assert code == 400 and body["error"]
    code, body = post("/api/admin/instruments/gc2/chemstation/settings", control_enabled=True)
    assert (code, body["reason"]) == (409, "checklist")
    assert post("/api/admin/instruments/gc2/run-setup/tick", item=7, done=True)[0] == 200
    assert post("/api/admin/instruments/gc2/run-setup/tick", item=5, done=True)[0] == 400
    code, body = post("/api/admin/instruments/gc2/run-setup/trial", confirm="GC-9")
    assert (code, body["reason"]) == (409, "confirm")
    assert post("/api/admin/instruments/nope/chemstation/settings", settings={})[0] == 404


def test_draft_start_and_discard(admin, cshub):
    post, _c = admin
    rows = [{"name": "Blank", "kind": "blank"}, {"name": "AF26", "kind": "qc"},   # a QC first (§3.9)
            {"name": "26-1183", "kind": "sample"}]
    code, body = post("/api/admin/instruments/gc2/draft", runs=rows, method=METHOD)
    assert code == 200 and body["sequence"]["state"] == "draft"
    code, body = post("/api/admin/instruments/gc2/draft/start")
    assert code == 409 and body["reason"] and body["error"]
    cshub.ready()
    code, body = post("/api/admin/instruments/gc2/draft/start")
    assert code == 200 and body["sequence"]["state"] == "starting"
    assert post("/api/admin/instruments/gc2/draft/discard")[0] == 404
    assert post("/api/admin/instruments/gc2/draft", runs="x")[0] == 400


def test_abort_needs_the_typed_name(admin, cshub):
    post, _c = admin
    assert post("/api/admin/instruments/gc2/chemstation/abort", confirm="nope")[1]["reason"] == "confirm"
    cshub.ready()                                    # v9.4: only the hub's own run is aborted
    _seq, (rid,) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    cs_store.runs.update(rid, state="running", db=cshub.db)
    code, body = post("/api/admin/instruments/gc2/chemstation/abort", confirm="gc-2")
    assert code == 200 and body["request"]["op"] == "abort"


def test_qc_only_routes(admin, cshub):
    post, _c = admin
    cshub.ready()
    assert post("/api/admin/instruments/gc2/qc-only/start", reason="")[0] == 400
    code, body = post("/api/admin/instruments/gc2/qc-only/start", reason="drift")
    assert code == 200 and body["started"] is True and body["qc"]["qc_only"]["reason"] == "drift"
    assert post("/api/admin/instruments/gc2/qc-only/end", resume=True)[1]["reason"] == "no-batch"
    code, body = post("/api/admin/instruments/gc2/qc-only/run-calibration", blank_first=False)
    assert code == 200 and body["runs"][0]["kind"] == "cal"
    assert post("/api/admin/instruments/gc2/qc-only/run-qc", count=0)[0] == 400
    assert post("/api/admin/instruments/gc2/qc-only/run-qc", count=2)[0] == 200
    assert post("/api/admin/instruments/gc2/qc-only/requeue", sample_ids=None)[1]["reason"] == "no-failed-qc"


def test_sequence_routes(admin, cshub):
    post, _c = admin
    cshub.ready()
    seq_id, (r1, _qc) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1},
                                                 {"name": "AF26", "kind": "qc", "vial": 2}])
    base = f"/api/admin/sequences/{seq_id}"
    assert post(base + "/pause")[1]["sequence"]["state"] == "paused"
    assert post(base + "/resume")[1]["sequence"]["state"] == "running"
    code, body = post(base + "/runs", insert={"rows": [{"name": "26-1183", "kind": "sample"}]})
    assert code == 200 and len(body["runs"]) == 3
    code, body = post(base + "/runs", insert={"rows": [{"name": "26-1184", "kind": "sample"}],
                                              "front": True})
    assert (code, body["reason"]) == (409, "front")
    assert post(base + f"/runs/{r1}/resolve", action="pass-it")[0] == 400
    assert post(base + f"/runs/{r1}/resolve", action="skip")[1]["reason"] == "action"
    assert post("/api/admin/sequences/999999/pause")[0] == 404
    assert post(base + "/cancel", confirm="x")[1]["reason"] == "confirm"
    assert post(base + "/cancel", confirm="GC-2")[1]["sequence"]["state"] == "cancelled"


def test_alert_routes(admin):
    """v9.3: the switches only; ntfy's fields are refused and its test route is gone."""
    post, client = admin
    code, body = post("/api/admin/alerts/settings", events={"sequence-started": False})
    assert code == 200 and body["events"]["sequence-started"] is False
    assert set(body) == {"events", "devices", "ready"}
    for bad in ({"topic": "generate"}, {"token": "tk_1"}, {"server": "https://ntfy.sh"},
                {"colour": 1}):
        assert post("/api/admin/alerts/settings", **bad)[0] == 400
    assert post("/api/admin/alerts/test")[0] == 404
