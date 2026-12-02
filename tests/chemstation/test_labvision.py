"""Spec §15 LabVision: a day's D2887 samples, server-side and read-only, 8 s
deadline, 60 s cache, one plain error sentence; already-run Lab IDs marked;
customers never passed on. Against a local stub (LABVISION_URL)."""
from __future__ import annotations

import json
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lane_h_helpers import cshub  # noqa: F401

import labvision
import settings as settings_mod

ROOT = Path(__file__).resolve().parent.parent.parent
BODY = {"samples": [{"lab_id": "26-1183", "tests": ["D2887"], "customer": "Acme Fuels"},
                    {"lab_id": "26-1184", "tests": [{"name": "D2887"}]},
                    {"lab_id": "bad'id", "tests": ["D2887"]}, {"lab_id": "26-1183"}]}


class LabVision:
    def __init__(self):
        self.mode, self.delay, self.hits = "good", 0.0, []
        lv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                lv.hits.append((self.path, self.headers))
                if lv.delay:
                    time.sleep(lv.delay)
                code, data = {"good": (200, json.dumps(BODY).encode()),
                              "401": (401, b'{"error": "sign in"}'),
                              "500": (500, b"boom"), "notjson": (200, b"<html>")}[lv.mode]
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def lv(monkeypatch):
    s = LabVision()
    monkeypatch.setenv("LABVISION_URL", s.url)
    labvision.reset_cache()
    yield s
    s.close()


DAY = date(2026, 12, 1)


def test_a_days_samples(cshub, lv):
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert out["source"] == "live" and "error" not in out
    assert out["samples"] == [{"lab_id": "26-1183", "tests": ["D2887"], "already_run": None},
                              {"lab_id": "26-1184", "tests": ["D2887"], "already_run": None}]
    assert "Acme" not in json.dumps(out)
    path, headers = lv.hits[0]
    assert path == "/api/samples?start=2026-12-01&end=2026-12-01&test=D2887"
    assert headers["User-Agent"].startswith("gc-hub/")


def test_already_run_is_marked(cshub, lv):
    cshub.final_sample("gc1", "26-1183", "2026-11-30 10:00:00")
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert out["samples"][0]["already_run"].startswith("Ran on ")
    assert out["samples"][1]["already_run"] is None


def test_cached_for_60_seconds(cshub, lv, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.samples_for_date(DAY, db=cshub.db)
    labvision.samples_for_date(DAY, db=cshub.db)
    assert len(lv.hits) == 1
    clock[0] += 61
    labvision.samples_for_date(DAY, db=cshub.db)
    assert len(lv.hits) == 2


def test_a_failure_keeps_the_last_answer(cshub, lv, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.samples_for_date(DAY, db=cshub.db)
    lv.mode, clock[0] = "500", clock[0] + 61
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert out["source"] == "cached" and len(out["samples"]) == 2
    assert out["error"] == labvision.ERR_UNREACHABLE


@pytest.mark.parametrize("mode,error", [("401", "ERR_SIGN_IN"), ("500", "ERR_UNREACHABLE"),
                                        ("notjson", "ERR_UNREADABLE")])
def test_the_error_sentence(cshub, lv, mode, error):
    lv.mode = mode
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert out == {"samples": [], "source": "unavailable", "error": getattr(labvision, error)}
    assert "127.0.0.1" not in out["error"]


def test_the_deadline(cshub, lv, monkeypatch):
    monkeypatch.setattr(labvision, "TIMEOUT_SECONDS", 0.5)
    lv.delay = 3.0
    t0 = time.monotonic()
    out = labvision.samples_for_date(DAY, db=cshub.db)
    assert time.monotonic() - t0 < 2.0 and out["error"] == labvision.ERR_UNREACHABLE


def test_resolve_url():
    assert labvision.resolve_url({}, env={"LABVISION_URL": "http://lv.lab:8080"}) == "http://lv.lab:8080"
    assert labvision.resolve_url({"labvision_url": "http://127.0.0.1:1"}, env={}) == labvision.DEFAULT_URL
    assert labvision.resolve_url({"labvision_url": "https://lv2.example"}, env={}) == "https://lv2.example"


def test_the_setting():
    assert settings_mod.DEFAULTS["labvision_url"] == "https://labvision.asaplabs.net"
    assert "labvision_url" in settings_mod.ADMIN_KEYS
    assert "labvision_url" not in settings_mod.OPERATOR_KEYS
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '"labvision_url" in changed and not lem_machines.valid_setting_url' in src


def test_a_failure_pauses_asking_for_30_seconds(cshub, lv, monkeypatch):
    """Lane H review: like LEM's list, a failed LabVision is not asked again
    for 30 s (each open builder page would otherwise wait 8 s on it)."""
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    lv.mode = "500"
    first = labvision.samples_for_date(DAY, db=cshub.db)
    assert first["error"] == labvision.ERR_UNREACHABLE and len(lv.hits) == 1
    clock[0] += 10
    again = labvision.samples_for_date(date(2026, 12, 2), db=cshub.db)
    assert again == {"samples": [], "source": "unavailable", "error": labvision.ERR_UNREACHABLE}
    assert len(lv.hits) == 1
    lv.mode = "good"
    clock[0] += 21
    assert labvision.samples_for_date(DAY, db=cshub.db)["source"] == "live" and len(lv.hits) == 2


def test_the_cache_keeps_14_days_at_most(cshub, lv):
    for d in range(1, 21):
        labvision.samples_for_date(date(2026, 11, d), db=cshub.db)
    assert len(labvision._cache) <= labvision.CACHE_DAYS == 14
    assert (labvision.resolve_url({}), "2026-11-20") in labvision._cache
