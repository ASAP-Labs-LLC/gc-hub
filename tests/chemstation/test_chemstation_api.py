"""Contract §5 over HTTP (bare Flask): events, inventory, the long-poll, request
reports, /next and run reports; size caps; JSON only; no-store."""
from __future__ import annotations

import pytest

from lane_h_helpers import OK_BLOCK, METHOD, cshub, make_sequence  # noqa: F401

flask = pytest.importorskip("flask")

import chemstation_api  # noqa: E402
import cs_control  # noqa: E402
import cs_store  # noqa: E402

P = "/api/agent/chemstation/"


@pytest.fixture()
def api(cshub):
    app = flask.Flask(__name__)
    app.register_blueprint(chemstation_api.bp)
    client = app.test_client()
    h = {"Authorization": f"Bearer {cshub.tokens['gc2']}"}

    def post(path, body=None, data=None, **kw):
        if data is not None:
            return client.post(P + path, data=data, headers=dict(h, **{"Content-Type": "application/json"}))
        return client.post(P + path, json=body, headers=h)
    return client, post, h


def _ev(seq):
    return {"seq": seq, "at": "2026-12-01T10:00:00", "kind": "state", "from": "STANDBY",
            "to": "PRERUN", "method": METHOD, "data_file": None, "detail": None}


def test_events(api, cshub):
    _c, post, _h = api
    r = post("events", {"events": [_ev(1), _ev(2)]})
    assert r.status_code == 200 and r.get_json() == {"acked_seq": 2}
    assert r.headers["Cache-Control"] == "no-store"
    assert post("events", {"events": [_ev(i) for i in range(501)]}).status_code == 400
    assert post("events", {"events": "x"}).status_code == 400


def test_the_size_caps(api):
    _c, post, _h = api
    big = b'{"events": [], "pad": "' + b"x" * (260 * 1024) + b'"}'
    assert post("events", data=big).status_code == 413
    mid = b'{"methods": [], "pad": "' + b"x" * (70 * 1024) + b'"}'
    assert post("inventory", data=mid).status_code == 413
    assert post("events", data=b"not json").status_code == 400
    assert post("events", data=b"[1, 2]").status_code == 400


def test_inventory(api, cshub):
    _c, post, _h = api
    r = post("inventory", {"methods": [METHOD, "bad name.M"]})
    assert r.get_json() == {"count": 1}
    assert cs_store.inventory.names("gc2", db=cshub.db) == {METHOD}


def test_the_long_poll(api, cshub):
    client, post, h = api
    r = client.get(P + "control?wait=1", headers=h)
    assert r.status_code == 204 and r.data == b""
    assert client.get(P + "control?wait=abc", headers=h).status_code == 400
    req = cs_control.issue("gc2", "load-method", {"method": METHOD}, by="Ryan", db=cshub.db)
    r = client.get(P + "control?wait=99", headers=h)            # clamped to 25; returns at once
    assert r.status_code == 200 and r.get_json()["request"]["id"] == req["id"]
    assert r.get_json()["request"]["args"] == {"method": METHOD}
    assert post(f"control/{req['id']}", {"state": "accepted"}).get_json() == {"ok": True}
    assert post(f"control/{req['id']}", {"state": "bogus"}).status_code == 400


def test_next_and_run_reports(api, cshub):
    _c, post, _h = api
    cshub.ready()
    seq_id, (blank, _s) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1},
                                                   {"name": "26-1183", "kind": "sample", "vial": 3}])
    r = post(f"sequences/{seq_id}/next", {"restarted": False, "status": OK_BLOCK})
    body = r.get_json()
    assert r.status_code == 200 and body["decision"] == "go" and body["run"]["id"] == blank
    df = body["run"]["data_file"]
    r = post(f"runs/{blank}", {"state": "started", "at": "2026-12-01T10:00:00", "data_file": df})
    assert r.get_json() == {"ok": True, "run_state": "starting"}
    assert post(f"runs/{blank}", {"state": "started", "data_file": df + "_9"}).status_code == 409
    assert post(f"sequences/{seq_id}/next", {"restarted": "yes"}).status_code == 400
    assert post(f"sequences/{seq_id}/next", {"status": "ok"}).status_code == 400
    assert post("sequences/999999/next", {}).status_code == 404
    assert post("runs/abc", {}).status_code == 404


@pytest.mark.parametrize("wait", ["%C2%B2", "%D9%A3", "1%C2%B2"])
def test_a_non_ascii_digit_wait_is_400(api, wait):
    """Lane H review: '²'.isdigit() is True but int('²') fails: never a 500."""
    client, _post, h = api
    assert client.get(P + f"control?wait={wait}", headers=h).status_code == 400
