"""v10.2 routes (bare Flask with sequences_api's Blueprint and a signed-in
person; the session gate and the cross-site guard are app.py's, proven by the
route-fate test and tests/test_labvision_choice_boot.py):

* ``GET/POST /api/instruments/<iid>/labvision/tests``: the GC's saved choice,
  D2887 until someone saves one; any signed-in person, JSON, 1 to 20 short
  printable names; ``by`` is ``web_auth.actor()``;
* ``GET /api/labvision/samples?date=&instrument=``: asks LabVision for exactly
  the GC's tests (D2887 without ``instrument``, as v10.1's page asks), and
  says which in ``tests``;
* ``GET /api/labvision/tests``: LabVision's own list, with the person's sign-in.
LabVision is a local stub (tests/labcore_stub.py)."""
from __future__ import annotations

import logging
from urllib.parse import parse_qsl, urlsplit

import pytest

from lane_h_helpers import cshub  # noqa: F401

flask = pytest.importorskip("flask")

import labvision  # noqa: E402
import labvision_session  # noqa: E402
import sequences_api  # noqa: E402
import store  # noqa: E402
from labcore_stub import LabCoreStub  # noqa: E402

SID = 4242
TOKEN = "ab" * 32


@pytest.fixture()
def stub(monkeypatch):
    with LabCoreStub() as s:
        s.sessions[TOKEN] = "Ryan C"
        s.samples.append({"sample_id": "26-1185", "customer": "Acme Fuels", "test": "D2887 Ext.",
                          "status": "Logged"})
        monkeypatch.setenv("LABVISION_URL", s.url)
        labvision.reset_cache()
        yield s
    labvision_session.clear()
    labvision.reset_cache()


@pytest.fixture()
def client(cshub, stub):
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    who = {"session": {"id": SID, "name": "Ryan C", "method": "password"}}

    @app.before_request
    def _signed_in():
        flask.g.web_session = who["session"]

    c = app.test_client()
    c.who = who
    labvision_session.put(SID, TOKEN, origin=stub.url, name="Ryan C")
    return c


def _samples_query(stub):
    paths = [p for p, _h in stub.gets if p.startswith("/api/samples")]
    return parse_qsl(urlsplit(paths[-1]).query)


# ── the saved choice ────────────────────────────────────────────────────────

def test_the_default_until_someone_chooses(client):
    r = client.get("/api/instruments/gc2/labvision/tests")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.get_json() == {"instrument_id": "gc2", "tests": ["D2887"], "default": ["D2887"],
                            "saved": False, "by": None, "at": None}


def test_anyone_signed_in_saves_a_choice_without_the_admin_password(client, cshub, caplog):
    caplog.set_level(logging.INFO, logger="labvision")
    r = client.post("/api/instruments/gc2/labvision/tests",
                    json={"tests": ["D2887 Ext.", "D2887"]})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["tests"] == ["D2887", "D2887 Ext."] and body["saved"] is True
    assert body["changed"] is True and body["by"] == "Ryan C (127.0.0.1)"
    assert client.get("/api/instruments/gc2/labvision/tests").get_json()["tests"] == ["D2887", "D2887 Ext."]
    assert ["LabVision tests for GC-2: D2887, D2887 Ext. (by Ryan C (127.0.0.1))"] == [
        rec.getMessage() for rec in caplog.records if "LabVision tests for" in rec.getMessage()]
    (ev,) = [e for e in store.instrument_events.list("gc2", db=cshub.db) if e["kind"] == "labvision_tests"]
    assert ev["by"] == "Ryan C (127.0.0.1)" and ev["detail"]["tests"] == ["D2887", "D2887 Ext."]


def test_one_gc_s_choice_stays_with_it(client):
    assert client.post("/api/instruments/gc2/labvision/tests", json={"tests": ["D86"]}).status_code == 200
    assert client.get("/api/instruments/gc1/labvision/tests").get_json()["tests"] == ["D2887"]
    assert client.get("/api/instruments/gc2/labvision/tests").get_json()["tests"] == ["D86"]


@pytest.mark.parametrize("body,words", [
    ({"tests": []}, "Choose at least one test."),
    ({"tests": [f"T{i}" for i in range(21)]}, "Choose 20 tests at most."),
    ({"tests": ["x" * 81]}, "A test's name is 1 to 80 printable characters."),
    ({"tests": ["D2887\r\nD86"]}, "A test's name is 1 to 80 printable characters."),
    ({"tests": "D2887"}, "tests must be a list of test names"),
    ({}, "tests must be a list of test names"),
])
def test_a_choice_the_hub_refuses(client, cshub, body, words):
    r = client.post("/api/instruments/gc2/labvision/tests", json=body)
    assert r.status_code == 400 and r.get_json()["error"] == words
    assert store.settings_kv.get("labvision_tests:gc2", db=cshub.db) is None


def test_json_only_and_known_gcs_only(client):
    assert client.post("/api/instruments/gc2/labvision/tests", data="tests=D86").status_code == 415
    assert client.post("/api/instruments/gc2/labvision/tests", data="[1]",
                       content_type="application/json").status_code == 400
    assert client.post("/api/instruments/nope/labvision/tests", json={"tests": ["D86"]}).status_code == 404
    assert client.get("/api/instruments/nope/labvision/tests").status_code == 404


# ── the samples asked for ───────────────────────────────────────────────────

def test_the_list_asks_for_exactly_the_gc_s_tests(client, stub):
    client.post("/api/instruments/gc2/labvision/tests", json={"tests": ["D2887", "D2887 Ext."]})
    body = client.get("/api/labvision/samples?date=2026-12-01&instrument=gc2").get_json()
    assert _samples_query(stub) == [("start", "2026-12-01"), ("end", "2026-12-01"),
                                    ("test", "D2887"), ("test", "D2887 Ext.")]
    assert body["tests"] == ["D2887", "D2887 Ext."] and body["instrument_id"] == "gc2"
    assert [s["lab_id"] for s in body["samples"]] == ["26-1183", "26-1184", "26-1185"]
    # the same day for GC-1 asks again, for its own default
    body = client.get("/api/labvision/samples?date=2026-12-01&instrument=gc1").get_json()
    assert _samples_query(stub)[2:] == [("test", "D2887")] and body["tests"] == ["D2887"]
    assert [s["lab_id"] for s in body["samples"]] == ["26-1183", "26-1184"]


def test_without_a_gc_the_list_asks_for_d2887(client, stub):
    """A page loaded before the update asks without ``instrument``: today's list."""
    client.post("/api/instruments/gc2/labvision/tests", json={"tests": ["D86"]})
    body = client.get("/api/labvision/samples?date=2026-12-01").get_json()
    assert _samples_query(stub)[2:] == [("test", "D2887")]
    assert body["tests"] == ["D2887"] and body["instrument_id"] is None


def test_an_unknown_gc_s_list_is_404(client):
    assert client.get("/api/labvision/samples?date=2026-12-01&instrument=nope").status_code == 404


def test_the_tests_are_said_even_when_a_sign_in_is_needed(client, stub):
    labvision_session.clear()
    client.post("/api/instruments/gc2/labvision/tests", json={"tests": ["D86"]})
    body = client.get("/api/labvision/samples?date=2026-12-01&instrument=gc2").get_json()
    assert body["sign_in"]["reason"] == "none" and body["tests"] == ["D86"]


# ── LabVision's own list of tests ───────────────────────────────────────────

def test_labvision_s_tests_with_the_person_s_sign_in(client, stub):
    body = client.get("/api/labvision/tests").get_json()
    assert body == {"tests": ["D2887", "D2887 Ext.", "D86"], "source": "live"}
    path, headers = stub.gets[-1]
    assert path == "/api/test-names" and headers["Authorization"] == "Bearer " + TOKEN


def test_labvision_s_tests_without_a_sign_in(client, stub):
    labvision_session.clear()
    client.who["session"] = {"id": SID, "name": "Admin (break-glass)", "method": "admin"}
    body = client.get("/api/labvision/tests").get_json()
    assert body["sign_in"] == {"reason": "admin", "can_sign_in": True} and body["tests"] == []
    assert not [p for p, _h in stub.gets if p.startswith("/api/test-names")]


def test_labvision_ending_the_sign_in_drops_it(client, stub):
    stub.expire(TOKEN)
    body = client.get("/api/labvision/tests").get_json()
    assert body["sign_in"]["reason"] == "expired"
    assert labvision_session.get(SID) is None


def test_samples_accepts_date_range_start_and_end(client, stub):
    r = client.get("/api/labvision/samples?start=2026-12-08&end=2026-12-09&instrument=gc1")
    assert r.status_code == 200
    body = r.get_json()
    assert body["range"] == {"start": "2026-12-08", "end": "2026-12-09"}
    assert _samples_query(stub)[:2] == [("start", "2026-12-08"), ("end", "2026-12-09")]
    assert client.get("/api/labvision/samples?start=2026-12-09&end=2026-12-08").status_code == 400
    assert client.get("/api/labvision/samples?start=bad").status_code == 400
