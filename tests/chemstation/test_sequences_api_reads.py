"""Master §7 session routes (bare Flask; the session gate is app.py's and is
proven by the route-fate test and the booted test): the two pages render
run.html / run_setup.html with the instrument, and every read answers JSON."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

flask = pytest.importorskip("flask")

import alerts  # noqa: E402
import store  # noqa: E402
import sequences_api  # noqa: E402

PAGES = {"run.html": "RUN {{ instrument_id }}|{{ instrument_name }}|{{ page }}|{{ nav }}",
         "run_setup.html": "SETUP {{ instrument_id }}|{{ instrument_name }}|{{ page }}",
         "instrument_missing.html": "MISSING {{ instrument_id }}"}


@pytest.fixture()
def client(cshub, tmp_path):
    tpl = tmp_path / "templates"
    tpl.mkdir()
    for name, text in PAGES.items():
        (tpl / name).write_text(text, encoding="utf-8")
    app = flask.Flask(__name__, template_folder=str(tpl))
    app.register_blueprint(sequences_api.bp)
    rendered = []

    def record(sender, template, context, **k):
        rendered.append((template.name, context))
    flask.template_rendered.connect(record, app, weak=False)   # a weak ref would be dropped
    c = app.test_client()
    c.rendered = rendered
    return c


def test_the_run_page(client):
    r = client.get("/instruments/gc2/run")
    assert r.status_code == 200 and r.get_data(as_text=True) == "RUN gc2|GC-2|run|instruments"
    name, ctx = client.rendered[-1]
    assert name == "run.html" and ctx["instrument_id"] == "gc2" and ctx["app_version"]


def test_the_run_setup_page(client):
    """v9.2 (spec §25): run setup is part 2 of the GC's one setup page."""
    r = client.get("/instruments/gc2/run-setup")
    assert r.status_code == 302 and r.headers["Location"] == "/setup?instrument=gc2#live"
    r = client.get("/instruments/nope/run-setup")
    assert r.status_code == 404 and r.get_data(as_text=True) == "MISSING nope"


def test_an_unknown_instrument_page_is_404(client):
    r = client.get("/instruments/nope/run")
    assert r.status_code == 404 and r.get_data(as_text=True) == "MISSING nope"


def test_the_reads(client, cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    st = client.get("/api/instruments/gc2/chemstation").get_json()
    assert st["block"]["bridge"] == "ok" and st["live"] is True
    assert client.get("/api/instruments/gc2/chemstation/timeline").get_json()["events"]
    assert client.get("/api/instruments/gc2/chemstation/requests").get_json() == {"requests": []}
    seqs = client.get("/api/instruments/gc2/sequences?state=running,paused").get_json()
    assert [s["id"] for s in seqs["sequences"]] == [seq_id] and seqs["active_id"] == seq_id
    v = client.get(f"/api/sequences/{seq_id}")
    assert v.status_code == 200 and v.headers["Cache-Control"] == "no-store"
    assert v.get_json()["gate"]["decision"] == "go"
    assert client.get("/api/instruments/gc2/qc").get_json()["instrument_id"] == "gc2"
    assert client.get("/api/instruments/gc2/run-setup").get_json()["total"] == 10


@pytest.mark.parametrize("path", ["/api/instruments/nope/chemstation", "/api/instruments/nope/qc",
                                  "/api/instruments/nope/run-setup", "/api/sequences/999999",
                                  "/api/instruments/nope/sequences"])
def test_unknown_ids_are_404(client, path):
    r = client.get(path)
    assert r.status_code == 404 and r.get_json()["error"]


@pytest.mark.parametrize("path", ["/api/instruments/gc2/sequences?state=bogus",
                                  "/api/instruments/gc2/chemstation/timeline?limit=x",
                                  "/api/labvision/samples?date=12/01/2026",
                                  "/api/labvision/samples"])
def test_bad_arguments_are_400(client, path):
    assert client.get(path).status_code == 400


def test_labvision_answers_even_when_down(client):
    body = client.get("/api/labvision/samples?date=2026-12-01").get_json()
    assert body["source"] == "unavailable" and body["error"]          # conftest's closed port


def test_check_is_session_json_without_side_effects(client, cshub):
    r = client.post("/api/sequences/check", json={"instrument_id": "gc2", "method": None,
                                                  "runs": [{"name": "Blank", "kind": "blank"}]})
    assert r.status_code == 200 and "ok" in r.get_json()
    assert client.post("/api/sequences/check", data="x").status_code == 415
    assert client.post("/api/sequences/check", json={"instrument_id": "nope", "runs": []}).status_code == 404
    assert client.post("/api/sequences/check", json={"instrument_id": "gc2", "runs": "x"}).status_code == 400


def test_alert_settings_are_the_switches_and_the_devices(client, cshub):
    """v9.3: no ntfy fields; a leftover ntfy row (kept for a rollback) never shows."""
    store.settings_kv.set("alerts_ntfy", '{"topic": "labtopic123", "token": "tk_secret_1"}',
                          db=cshub.db)
    alerts.save_settings({"events": {"qc-late": False}}, by="t", db=cshub.db)
    body = client.get("/api/alerts/settings").get_json()
    assert set(body) == {"events", "devices", "ready"} and body["events"]["qc-late"] is False
    assert "labtopic123" not in str(body) and "tk_secret_1" not in str(body)


@pytest.mark.parametrize("path", ["/api/instruments/gc2/chemstation/timeline?limit=%C2%B2",
                                  "/api/instruments/gc2/chemstation/requests?limit=%D9%A3",
                                  "/api/instruments/gc2/sequences?limit=%C2%B2"])
def test_a_non_ascii_digit_limit_is_400(client, path):
    assert client.get(path).status_code == 400
