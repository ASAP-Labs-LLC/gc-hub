"""v10.2 end to end on a booted hub (tests/bootapp.py): a GC's LabVision
tests. LabCore/LabVision is tests/labcore_stub.py.

* signed out: 401 (the session gate), nothing saved;
* another site's page can't change it (the cross-site write guard), the
  hub's own page can, with no admin password;
* the change is in app.log and the Activity feed, by the signed-in name;
* the From LabVision list then asks LabVision for exactly that GC's tests,
  another GC's list for its own;
* the Tests popup's list is LabVision's /api/test-names, with the person's
  own LabVision sign-in.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

from bootapp import booted, get, post, send  # noqa: E402
from labcore_stub import LabCoreStub  # noqa: E402

PATH = "/api/instruments/gc1/labvision/tests"


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("lv-tests-boot")
    accounts = {"test operator": ("labpass-3", "Test Operator")}
    with LabCoreStub(accounts=accounts) as stub:
        stub.samples.append({"sample_id": "26-1185", "customer": "Acme Fuels",
                             "test": "D2887 Ext.", "status": "Logged"})
        env = {"LABCORE_URL": stub.url, "LABVISION_URL": stub.url}
        with booted(tmp, extra_env=env) as (port, _proc, data, _home):
            import store
            store.instruments.upsert({"id": "gc2", "name": "GC-2"}, db=data / store.DB_FILENAME)
            yield {"port": port, "stub": stub, "data": data}


def _json(body: dict) -> bytes:
    return json.dumps(body).encode()


def test_signed_out_is_refused(hub):
    port = hub["port"]
    assert get(port, PATH, auth=False)[0] == 401
    assert get(port, "/api/labvision/tests", auth=False)[0] == 401
    code, _ = post(port, PATH, {"tests": ["D86"]}, auth=False)
    assert code == 401
    assert get(port, PATH)[1]["saved"] is False


@pytest.mark.parametrize("headers", [
    {"Origin": "http://evil.example"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-site", "Origin": "http://evil.example"},
])
def test_another_site_cannot_change_it(hub, headers):
    port = hub["port"]
    code, body = send(port, PATH, _json({"tests": ["D86"]}),
                      dict({"Content-Type": "application/json"}, **headers))
    assert code == 403, body
    assert get(port, PATH)[1]["tests"] == ["D2887"]


def test_the_hub_s_own_page_changes_it_without_a_password(hub):
    port = hub["port"]
    code, body = send(port, PATH, _json({"tests": ["D2887", "D2887 Ext."]}),
                      {"Content-Type": "application/json", "Sec-Fetch-Site": "same-origin",
                       "Origin": f"http://127.0.0.1:{port}"})
    assert code == 200, body
    assert body["tests"] == ["D2887", "D2887 Ext."] and body["by"].startswith("Test Operator (")
    assert get(port, PATH)[1]["tests"] == ["D2887", "D2887 Ext."]
    assert get(port, "/api/instruments/gc2/labvision/tests")[1]["tests"] == ["D2887"]
    log = (hub["data"] / "app.log").read_text(encoding="utf-8")
    assert "LabVision tests for GC-1: D2887, D2887 Ext. (by Test Operator (127.0.0.1))" in log
    _, feed = get(port, "/api/instruments/activity?limit=50")
    (ev,) = [e for e in feed["entries"] if e["kind"] == "labvision_tests"]
    assert ev["instrument_name"] == "GC-1" and ev["detail"]["tests"] == ["D2887", "D2887 Ext."]
    assert ev["by"].startswith("Test Operator")


def test_the_list_asks_for_each_gc_s_own_tests(hub):
    port, stub = hub["port"], hub["stub"]
    code, body = post(port, "/api/labvision/sign-in", {"username": "test operator", "password": "labpass-3"})
    assert code == 200, body
    _, body = get(port, "/api/labvision/samples?date=2026-12-01&instrument=gc1", timeout=15)
    (path,) = [p for p, _h in stub.gets if p.startswith("/api/samples")][-1:]
    assert parse_qsl(urlsplit(path).query)[2:] == [("test", "D2887"), ("test", "D2887 Ext.")]
    assert [s["lab_id"] for s in body["samples"]] == ["26-1183", "26-1184", "26-1185"]
    assert body["tests"] == ["D2887", "D2887 Ext."]
    _, body = get(port, "/api/labvision/samples?date=2026-12-01&instrument=gc2", timeout=15)
    (path,) = [p for p, _h in stub.gets if p.startswith("/api/samples")][-1:]
    assert parse_qsl(urlsplit(path).query)[2:] == [("test", "D2887")]
    assert [s["lab_id"] for s in body["samples"]] == ["26-1183", "26-1184"]


def test_labvision_s_list_of_tests(hub):
    port, stub = hub["port"], hub["stub"]
    stub.more_tests = ["D445", "D93"]
    _, body = get(port, "/api/labvision/tests", timeout=15)
    assert body == {"tests": ["D2887", "D2887 Ext.", "D445", "D86", "D93"], "source": "live"}
    path, headers = stub.gets[-1]
    assert path == "/api/test-names" and headers["Authorization"].startswith("Bearer ")
    assert headers["Authorization"][7:] in stub.sessions
