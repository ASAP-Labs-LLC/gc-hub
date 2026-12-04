"""v9.3 (spec §26): the push routes. ``GET /api/push/key``, ``POST
/api/push/subscribe|unsubscribe|test|label``, ``GET /api/push/devices`` (your
own) and the admin list/remove (admin password in the JSON body). Every one
needs a session and JSON (64 KiB); the cross-site guard covers the POSTs (the
booted app, at the end)."""
from __future__ import annotations

import json

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("http_ece")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

import admin_auth  # noqa: E402
import push  # noqa: E402
import push_api  # noqa: E402
import push_devices  # noqa: E402
import store  # noqa: E402

PW = "correct horse battery staple"


def _sub(n=1):
    k = ec.generate_private_key(ec.SECP256R1())
    pub = k.public_key().public_bytes(serialization.Encoding.X962,
                                      serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": f"https://fcm.googleapis.com/fcm/send/test-dev-{n}",  # GC_PUSH_OFFLINE: never sent
            "keys": {"p256dh": push.b64url(pub), "auth": push.b64url(b"0123456789abcdef")},
            "expirationTime": None}


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db = tmp_path / "gc.db"
    store.migrate(db)
    monkeypatch.setattr(admin_auth, "hub_db", lambda: db)
    monkeypatch.setattr(push_devices, "LIMITER", push_devices.TestLimiter())
    monkeypatch.setattr(admin_auth, "ITERATIONS", 1000)
    store.settings_kv.set(admin_auth.KEY, admin_auth._encode(PW), db=db)
    admin_auth.reset_throttle()
    app = flask.Flask(__name__)
    who = {"name": "Ryan C"}

    @app.before_request
    def _session():
        flask.g.web_session = {"name": who["name"]} if who["name"] else None
    app.register_blueprint(push_api.bp)
    client = app.test_client()

    class H:
        pass
    h = H()
    h.db, h.client, h.who = db, client, who

    def post(path, body=None, **kw):
        r = client.post(path, json=body if body is not None else {}, **kw)
        return r.status_code, r.get_json()

    def get(path):
        r = client.get(path)
        return r.status_code, r.get_json(), r
    h.post, h.get = post, get
    return h


def test_the_public_key(hub):
    code, body, resp = hub.get("/api/push/key")
    assert code == 200 and set(body) == {"public_key"}
    assert len(push.unb64url(body["public_key"])) == 65
    assert resp.headers["Cache-Control"] == "no-store"
    raw = store.settings_kv.get(push.VAPID_KEY, db=hub.db)
    assert raw not in resp.get_data(as_text=True)


def test_subscribe_list_label_test_unsubscribe(hub, monkeypatch):
    code, dev = hub.post("/api/push/subscribe", _sub(1),
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/131.0"})
    assert code == 200 and dev["label"] == "Chrome on Windows" and dev["user_name"] == "Ryan C"
    assert "endpoint" not in dev and "keys" not in dev
    hub.who["name"] = "Sam P"
    hub.post("/api/push/subscribe", _sub(2))
    code, body, _r = hub.get("/api/push/devices")
    assert code == 200 and [d["user_name"] for d in body["devices"]] == ["Sam P"]
    assert body["me"] == "Sam P" and body["here"] is None
    # this browser's endpoint key: the hub says it is on and who turned it on
    code, body, _r = hub.get("/api/push/devices?here=" + dev["endpoint_key"])
    assert body["here"]["on"] is True and body["here"]["user_name"] == "Ryan C"
    assert body["here"]["mine"] is False
    assert hub.get("/api/push/devices?here=nothex")[0] == 400
    code, body = hub.post("/api/push/subscribe", _sub(1))
    assert code == 409 and body["reason"] == "owned" and "Ryan C" in body["error"]
    hub.who["name"] = "Ryan C"
    code, body = hub.post("/api/push/label", {"id": dev["id"], "label": "Lab PC"})
    assert code == 200 and body["label"] == "Lab PC"
    monkeypatch.setattr(push, "deliver", lambda *a, **k: push.Outcome("ok", 201, None))
    code, body = hub.post("/api/push/test", {"id": dev["id"]})
    assert code == 200 and body["ok"] is True and body["device"]["test_ok_at"]
    r = hub.client.post("/api/push/test", json={"id": dev["id"]})        # again at once
    assert r.status_code == 429 and r.get_json()["retry_after"] >= 14
    assert r.headers["Retry-After"] == str(r.get_json()["retry_after"])
    assert "before sending this device another test" in r.get_json()["error"]
    code, body = hub.post("/api/push/unsubscribe", {"id": dev["id"]})
    assert code == 200 and body == {"removed": True}


def test_refusals_are_json(hub):
    assert hub.post("/api/push/subscribe", {"endpoint": "https://10.0.0.5/x"})[0] == 400
    assert hub.post("/api/push/label", {"id": 999, "label": "x"})[0] == 404
    assert hub.post("/api/push/test", {"id": 999})[0] == 404
    assert hub.post("/api/push/unsubscribe", {"id": "1"})[0] == 400
    r = hub.client.post("/api/push/subscribe", data="x", content_type="text/plain")
    assert r.status_code == 415 and r.get_json()["error"]
    r = hub.client.post("/api/push/subscribe", data=json.dumps({"label": "x" * 70000}),
                        content_type="application/json")
    assert r.status_code == 413
    for n in range(push_devices.MAX_PER_PERSON):
        hub.post("/api/push/subscribe", _sub(n))
    code, body = hub.post("/api/push/subscribe", _sub(99))
    assert code == 409 and body["reason"] == "too-many-devices"


def test_no_session_no_device(hub):
    hub.who["name"] = None
    code, body = hub.post("/api/push/subscribe", _sub(1))
    assert code == 403 and body["error"]
    assert push_devices.list_all(db=hub.db) == []


def test_admin_sees_and_removes_every_device(hub):
    _c, a = hub.post("/api/push/subscribe", _sub(1))
    hub.who["name"] = "Sam P"
    hub.post("/api/push/subscribe", _sub(2))
    assert hub.post("/api/admin/push/devices", {"password": "wrong"})[0] == 403
    code, body = hub.post("/api/admin/push/devices", {"password": PW})
    assert code == 200 and {d["user_name"] for d in body["devices"]} == {"Ryan C", "Sam P"}
    assert all("endpoint" not in d for d in body["devices"])
    assert hub.post(f"/api/admin/push/devices/{a['id']}/remove", {"password": "no"})[0] == 403
    code, body = hub.post(f"/api/admin/push/devices/{a['id']}/remove", {"password": PW})
    assert code == 200 and body == {"removed": True}
    assert [d["user_name"] for d in push_devices.list_all(db=hub.db)] == ["Sam P"]


# ── the booted app: the gate and the cross-site guard ───────────────────────

def test_booted_routes_need_a_session_and_refuse_cross_site(tmp_path):
    from bootapp import booted, get, post
    with booted(tmp_path) as (port, _proc, _data, _home):
        code, _b = get(port, "/api/push/key", auth=False)
        assert code == 401
        code, _b = post(port, "/api/push/subscribe", _sub(1), auth=False)
        assert code == 401
        code, body = post(port, "/api/push/subscribe", _sub(1),
                          headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        assert code == 403
        code, body = post(port, "/api/push/subscribe", _sub(1))
        assert code == 200 and body["user_name"] == "Test Operator"
        code, body = get(port, "/api/push/devices")
        assert code == 200 and len(body["devices"]) == 1
        code, body = get(port, "/api/push/key")
        assert code == 200 and len(push.unb64url(body["public_key"])) == 65
