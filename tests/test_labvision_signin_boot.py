"""v9.6 end to end on a booted hub (tests/bootapp.py): the "From LabVision"
list uses the person's own LabVision sign-in. LabCore/LabVision is
tests/labcore_stub.py (LABCORE_URL = LABVISION_URL = the stub), which models
LabCore's real sessions: /api/samples answers 401 without one.

* sign in (password or card) → the list works, the stub saw our bearer;
* LabVision ends the session → the list asks, the inline sign-in → works;
* the break-glass → asked; the inline sign-in → works, still the break-glass;
* sign-out → dropped here and ended at LabVision;
* no token, password or card code in app.log, the console, /api/live,
  /api/session, a page, or the diagnostics bundle.
"""
from __future__ import annotations

import io
import json
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

from bootapp import booted, setup_admin  # noqa: E402
from labcore_stub import LabCoreStub  # noqa: E402

DAYS = iter(f"2026-11-{d:02d}" for d in range(1, 29))     # a fresh day per ask: no 60 s cache


def _req(port, method, path, body=None, cookie=None, timeout=15):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if cookie:
        headers["Cookie"] = f"gc_session={cookie}"
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _sign_in(port, path, body):
    code, headers, raw = _req(port, "POST", path, body)
    assert code == 200, raw
    for line in headers.get_all("Set-Cookie") or []:
        if line.startswith("gc_session="):
            return line.split(";")[0].split("=", 1)[1], raw
    raise AssertionError("no session cookie")


def _list(port, cookie):
    code, _h, raw = _req(port, "GET", f"/api/labvision/samples?date={next(DAYS)}", cookie=cookie)
    assert code == 200, raw
    return json.loads(raw), raw


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("lv-boot")
    with LabCoreStub() as stub:
        env = {"LABCORE_URL": stub.url, "LABVISION_URL": stub.url}
        with booted(tmp, extra_env=env) as (port, _proc, data, _home):
            pw = setup_admin(port, data)
            yield {"port": port, "stub": stub, "data": data, "tmp": tmp, "pw": pw,
                   "seen": []}


def test_sign_in_then_the_list_works(hub):
    port, stub = hub["port"], hub["stub"]
    cookie, raw = _sign_in(port, "/api/login", {"username": "ryan c", "password": "labpass-1"})
    hub["seen"].append(raw)
    (token,) = [t for t, u in stub.sessions.items() if u == "Ryan C"]
    body, raw = _list(port, cookie)
    hub["seen"].append(raw)
    assert body["source"] == "live" and "sign_in" not in body
    assert [s["lab_id"] for s in body["samples"]] == ["26-1183", "26-1184"]
    path, headers = stub.gets[-1]
    assert path.startswith("/api/samples?") and headers["Authorization"] == "Bearer " + token
    assert "Acme" not in raw.decode()
    hub["ryan"] = (cookie, token)


def test_ended_at_labvision_then_the_inline_sign_in(hub):
    port, stub = hub["port"], hub["stub"]
    cookie, old = hub["ryan"]
    stub.expire(old)
    body, raw = _list(port, cookie)
    assert body["sign_in"] == {"reason": "expired", "can_sign_in": True}
    assert body["error"].startswith("Your LabVision sign-in has ended")
    # asked again with nothing held: no call to LabVision at all
    n = len(stub.gets)
    assert _list(port, cookie)[0]["sign_in"]["reason"] == "none" and len(stub.gets) == n
    code, headers, raw = _req(port, "POST", "/api/labvision/sign-in",
                              {"username": "ryan c", "password": "labpass-1"}, cookie=cookie)
    assert code == 200 and json.loads(raw) == {"ok": True, "name": "Ryan C"}
    assert not any(c.startswith("gc_session") for c in headers.get_all("Set-Cookie") or [])
    hub["seen"].append(raw)
    body, raw = _list(port, cookie)
    assert body["source"] == "live" and len(body["samples"]) == 2
    (new,) = [t for t, u in stub.sessions.items() if u == "Ryan C"]
    assert new != old and stub.gets[-1][1]["Authorization"] == "Bearer " + new
    hub["ryan"] = (cookie, new)


def test_the_break_glass_is_asked_and_can_sign_in(hub):
    port = hub["port"]
    cookie, _raw = _sign_in(port, "/api/login/admin", {"password": hub["pw"]})
    body, _raw = _list(port, cookie)
    assert body["sign_in"] == {"reason": "admin", "can_sign_in": True} and body["samples"] == []
    code, _h, raw = _req(port, "POST", "/api/labvision/sign-in", {"code": "CARD-0042"},
                         cookie=cookie)
    assert code == 200 and json.loads(raw)["name"] == "Ryan C"
    assert _list(port, cookie)[0]["source"] == "live"
    code, _h, raw = _req(port, "GET", "/api/session", cookie=cookie)
    assert json.loads(raw)["name"] == "Admin (break-glass)"
    hub["admin"] = cookie


def test_nothing_secret_anywhere(hub):
    port, stub = hub["port"], hub["stub"]
    cookie, token = hub["ryan"]
    tokens = set(stub.sessions)
    assert token in tokens
    pages = []
    for path in ("/api/live", "/api/session", "/instruments/gc1/run", "/api/instruments"):
        code, _h, raw = _req(port, "GET", path, cookie=cookie)
        assert code == 200, (path, raw[:200])
        pages.append(raw)
    # the diagnostics bundle, built by this hub while it holds the sign-ins
    from test_diagnostics_boot import _download
    code, _h, data = _download(port, {"password": hub["pw"]})
    assert code == 200, data[:300]
    members = zipfile.ZipFile(io.BytesIO(data))
    blobs = [members.read(n) for n in members.namelist()]
    logs = [(hub["data"] / "app.log").read_bytes(), (hub["tmp"] / "boot.log").read_bytes()]
    for secret in tokens | {"labpass-1", "CARD-0042"}:
        needle = secret.encode()
        for blob in pages + hub["seen"] + logs + blobs:
            assert needle.lower() not in blob.lower(), secret[:6]
    assert b"LabVision sign-in of Ryan C kept" in logs[0]


def test_sign_out_drops_it_and_ends_it_at_labvision(hub):
    port, stub = hub["port"], hub["stub"]
    cookie, token = hub["ryan"]
    assert token in stub.sessions
    code, _h, _raw = _req(port, "POST", "/api/logout", {}, cookie=cookie)
    assert code == 200
    end = time.monotonic() + 5
    while token in stub.sessions and time.monotonic() < end:
        time.sleep(0.05)
    assert token not in stub.sessions
    # a new sign-in is a new session with its own LabVision sign-in
    cookie2, _raw = _sign_in(port, "/api/login", {"username": "jane doe", "password": "labpass-2"})
    assert _list(port, cookie2)[0]["source"] == "live"
