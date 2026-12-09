"""Spec §15 LabVision: a day's D2887 samples, server-side and read-only, 8 s
deadline, 60 s cache, one plain error sentence; already-run Lab IDs marked;
customers never passed on. Against a local stub (LABVISION_URL).

v9.6: every fetch carries the asking person's own LabVision sign-in
(``labvision_session.Credential``, ``Authorization: Bearer``), only to the
origin that minted it; with none, LabVision is not asked and the answer says
to sign in; an unauthenticated call never fills the cache."""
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
import labvision_session
import settings as settings_mod

ROOT = Path(__file__).resolve().parent.parent.parent
BODY = {"samples": [{"lab_id": "26-1183", "tests": ["D2887"], "customer": "Acme Fuels"},
                    {"lab_id": "26-1184", "tests": [{"name": "D2887"}]},
                    {"lab_id": "bad'id", "tests": ["D2887"]}, {"lab_id": "26-1183"}]}


class LabVision:
    def __init__(self):
        self.mode, self.delay, self.hits = "good", 0.0, []
        self.names = NAMES
        lv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                lv.hits.append((self.path, self.headers))
                if lv.mode == "403trickle":                 # a refusal whose body never ends in time
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "60")
                    self.end_headers()
                    for ch in b'{"error": "Sign in to LabVision to continue.", "signin": true}'[:60]:
                        self.wfile.write(bytes([ch]))
                        self.wfile.flush()
                        time.sleep(0.25)
                    return
                if lv.delay:
                    time.sleep(lv.delay)
                names = self.path.startswith("/api/test-names")      # v10.2: LabCore's list of tests
                code, data, ctype = {
                    "good": (200, json.dumps(lv.names if names else BODY).encode(), "application/json"),
                    "real": (200, json.dumps(REAL).encode(), "application/json"),
                    "401": (401, b'{"error": "Sign in to LabVision to continue.", "signin": true}',
                            "application/json"),
                    "403json": (403, b'{"error": "Access denied."}', "application/json"),
                    "403signin": (403, b'{"error": "Sign in to LabVision to continue.", "signin": true}',
                                  "application/json"),
                    "cf-1010": (403, b"error code: 1010", "text/plain; charset=UTF-8"),
                    "500": (500, b"boom", "application/json"),
                    "notjson": (200, b"<html>", "application/json")}[lv.mode]
                self.send_response(code)
                self.send_header("Content-Type", ctype)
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


# LabCore's real /api/samples rows: one per sample and test (LabCore.py query_database)
REAL = {"samples": [{"sample_id": "26-1190", "customer": "Acme Fuels", "test": "D2887"},
                    {"sample_id": "26-1190", "customer": "Acme Fuels", "test": "D2887 (repeat)"},
                    {"sample_id": "26-1191", "customer": "Bay", "test": "D2887"}],
        "options": {}, "matrix": {}, "meta": {"count": 3}}
TOKEN = "5e" * 32
# LabCore's GET /api/test-names: {"tests": [SELECT DISTINCT test_name ... ORDER BY test_name]}
NAMES = {"tests": ["D2887", "D86", "D2887 Ext.", "", "  ", "D2887", 7, "x" * 81, "two\nlines",
                   " D445 ", "d86"]}


@pytest.fixture()
def lv(monkeypatch):
    s = LabVision()
    monkeypatch.setenv("LABVISION_URL", s.url)
    labvision.reset_cache()
    yield s
    s.close()


def cred_for(url, token=TOKEN):
    return labvision_session.Credential(token, url, "Ryan C", 0.0)


@pytest.fixture()
def cred(lv):
    return cred_for(lv.url)


DAY = date(2026, 12, 1)


def test_a_days_samples(cshub, lv, cred):
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    assert out["source"] == "live" and "error" not in out
    assert out["samples"] == [{"lab_id": "26-1183", "tests": ["D2887"], "already_run": None},
                              {"lab_id": "26-1184", "tests": ["D2887"], "already_run": None}]
    assert "Acme" not in json.dumps(out)
    path, headers = lv.hits[0]
    assert path == "/api/samples?start=2026-12-01&end=2026-12-01&test=D2887"
    assert headers["User-Agent"].startswith("gc-hub/")
    assert headers["Authorization"] == "Bearer " + TOKEN


def test_already_run_is_marked(cshub, lv, cred):
    cshub.final_sample("gc1", "26-1183", "2026-11-30 10:00:00")
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    assert out["samples"][0]["already_run"].startswith("Ran on ")
    assert out["samples"][1]["already_run"] is None


def test_cached_for_60_seconds(cshub, lv, monkeypatch, cred):
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    assert len(lv.hits) == 1
    clock[0] += 61
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    assert len(lv.hits) == 2


def test_a_failure_keeps_the_last_answer(cshub, lv, monkeypatch, cred):
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    lv.mode, clock[0] = "500", clock[0] + 61
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    assert out["source"] == "cached" and len(out["samples"]) == 2
    assert out["error"] == labvision.ERR_UNREACHABLE


@pytest.mark.parametrize("mode,error", [("500", "ERR_UNREACHABLE"), ("cf-1010", "ERR_UNREACHABLE"),
                                        ("notjson", "ERR_UNREADABLE")])
def test_the_error_sentence(cshub, lv, cred, mode, error):
    lv.mode = mode
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    assert out == {"samples": [], "source": "unavailable", "error": getattr(labvision, error)}
    assert "127.0.0.1" not in out["error"]


def test_the_deadline(cshub, lv, monkeypatch, cred):
    monkeypatch.setattr(labvision, "TIMEOUT_SECONDS", 0.5)
    lv.delay = 3.0
    t0 = time.monotonic()
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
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


def test_a_failure_pauses_asking_for_30_seconds(cshub, lv, monkeypatch, cred):
    """Lane H review: like LEM's list, a failed LabVision is not asked again
    for 30 s (each open builder page would otherwise wait 8 s on it)."""
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    lv.mode = "500"
    first = labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    assert first["error"] == labvision.ERR_UNREACHABLE and len(lv.hits) == 1
    clock[0] += 10
    again = labvision.samples_for_date(date(2026, 12, 2), db=cshub.db, credential=cred)
    assert again == {"samples": [], "source": "unavailable", "error": labvision.ERR_UNREACHABLE}
    assert len(lv.hits) == 1
    lv.mode = "good"
    clock[0] += 21
    assert labvision.samples_for_date(DAY, db=cshub.db, credential=cred)["source"] == "live" and len(lv.hits) == 2


def test_the_cache_keeps_14_days_at_most(cshub, lv, cred):
    for d in range(1, 21):
        labvision.samples_for_date(date(2026, 11, d), db=cshub.db, credential=cred)
    assert len(labvision._cache) <= labvision.CACHE_DAYS == 14
    assert (labvision.resolve_url({}), "2026-11-20", ("D2887",)) in labvision._cache


# ── v9.6: the person's own sign-in ──────────────────────────────────────────

@pytest.mark.parametrize("missing", ["none", "admin"])
def test_no_sign_in_never_asks_labvision(cshub, lv, missing):
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=None, missing=missing)
    assert lv.hits == []
    assert out["samples"] == [] and out["sign_in"] == {"reason": missing, "can_sign_in": True}
    assert out["error"] == labvision.SIGN_IN_WORDS[missing]
    assert labvision._cache == {}


@pytest.mark.parametrize("mode,why", [("401", "401"), ("403signin", "a 403 that says sign in")])
def test_labvision_refusing_the_sign_in_asks_for_a_new_one(cshub, lv, cred, mode, why):
    lv.mode = mode
    dropped = []
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred,
                                     on_rejected=lambda: dropped.append(True))
    assert dropped == [True], why
    assert out["sign_in"] == {"reason": "expired", "can_sign_in": True}
    assert out["error"] == labvision.SIGN_IN_WORDS["expired"] and out["samples"] == []
    assert labvision._cache == {} and labvision._failed == {}
    # one person's ended sign-in never holds back the next person's list
    lv.mode = "good"
    again = labvision.samples_for_date(DAY, db=cshub.db, credential=cred_for(lv.url, "77" * 32))
    assert again["source"] == "live" and len(again["samples"]) == 2


def test_the_token_only_goes_back_where_it_came_from(cshub, lv):
    other = cred_for("https://labvision.asaplabs.net")
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=other)
    assert lv.hits == []
    assert out["sign_in"] == {"reason": "elsewhere", "can_sign_in": False}
    assert out["error"] == labvision.SIGN_IN_WORDS["elsewhere"]


def test_a_fresh_list_is_shared_but_never_filled_without_a_sign_in(cshub, lv, cred, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    # the list isn't per-person: a fresh one serves someone with no sign-in
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=None, missing="admin")
    assert out["source"] == "live" and len(out["samples"]) == 2 and "sign_in" not in out
    assert len(lv.hits) == 1
    # once it is old, the same person is asked to sign in, and sees the old list meanwhile
    clock[0] += 61
    stale = labvision.samples_for_date(DAY, db=cshub.db, credential=None, missing="admin")
    assert len(lv.hits) == 1
    assert stale["source"] == "cached" and len(stale["samples"]) == 2
    assert stale["sign_in"]["reason"] == "admin"


def test_labcores_real_rows(cshub, lv, cred):
    lv.mode = "real"
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred)
    assert out["samples"] == [
        {"lab_id": "26-1190", "tests": ["D2887", "D2887 (repeat)"], "already_run": None},
        {"lab_id": "26-1191", "tests": ["D2887"], "already_run": None}]
    assert "Acme" not in json.dumps(out) and "Bay" not in json.dumps(out)


def test_the_sign_in_words_are_plain():
    for key, text in labvision.SIGN_IN_WORDS.items():
        assert len(text) <= 160 and "token" not in text.lower() and "401" not in text, key


def test_a_403_that_is_not_about_the_sign_in_keeps_it(cshub, lv, cred):
    """Review fix: only a 401 (or a body with signin: true) ends a sign-in; a JSON 403
    from Cloudflare or a proxy is "couldn't reach", and the person's token is kept."""
    lv.mode = "403json"
    dropped = []
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred, on_rejected=lambda: dropped.append(1))
    assert dropped == [] and "sign_in" not in out
    assert out["error"] == labvision.ERR_UNREACHABLE


def test_a_refusal_s_body_is_read_inside_the_deadline(cshub, lv, cred, monkeypatch):
    """v10.1 (review nit): the 403's body that decides "sign in" or "couldn't reach" is
    read on the fetch's own thread, inside its hard deadline: a body that trickles never
    holds the list (or the page) past it."""
    monkeypatch.setattr(labvision, "TIMEOUT_SECONDS", 0.6)
    lv.mode = "403trickle"
    dropped = []
    t0 = time.monotonic()
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred, on_rejected=lambda: dropped.append(1))
    assert time.monotonic() - t0 < 2.0
    assert out["error"] == labvision.ERR_UNREACHABLE and dropped == []


# ── v10.2: the tests a GC's list asks for, and LabVision's own list of tests ─

def _query(path):
    from urllib.parse import parse_qsl, urlsplit
    return urlsplit(path).path, parse_qsl(urlsplit(path).query)


def test_the_query_lists_exactly_the_chosen_tests(cshub, lv, cred):
    out = labvision.samples_for_date(DAY, db=cshub.db, credential=cred,
                                     tests=("D2887", "D2887 Ext."))
    assert out["source"] == "live"
    assert _query(lv.hits[0][0]) == ("/api/samples", [
        ("start", "2026-12-01"), ("end", "2026-12-01"), ("test", "D2887"), ("test", "D2887 Ext.")])


def test_no_choice_asks_for_d2887_as_before(cshub, lv, cred):
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred, tests=None)
    assert _query(lv.hits[0][0])[1] == [("start", "2026-12-01"), ("end", "2026-12-01"),
                                        ("test", "D2887")]
    assert labvision.D2887_TESTS == ("D2887",)


def test_each_choice_is_cached_on_its_own(cshub, lv, cred, monkeypatch):
    """GC-1 and GC-2 may ask for different tests on the same day: one's list
    never answers the other's."""
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred, tests=("D2887",))
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred, tests=("D86",))
    assert len(lv.hits) == 2 and _query(lv.hits[1][0])[1][-1] == ("test", "D86")
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred, tests=("D2887",))
    labvision.samples_for_date(DAY, db=cshub.db, credential=cred, tests=("D86",))
    assert len(lv.hits) == 2


def test_labvision_s_tests(cshub, lv, cred):
    out = labvision.list_tests(credential=cred)
    assert out == {"tests": ["D2887", "D2887 Ext.", "D445", "D86", "d86"], "source": "live"}
    path, headers = lv.hits[0]
    assert path == "/api/test-names"
    assert headers["Authorization"] == "Bearer " + TOKEN
    assert headers["User-Agent"].startswith("gc-hub/")


def test_an_empty_list_of_tests_is_an_answer(cshub, lv, cred):
    lv.names = {"tests": []}
    assert labvision.list_tests(credential=cred) == {"tests": [], "source": "live"}


@pytest.mark.parametrize("missing", ["none", "admin"])
def test_the_tests_need_a_sign_in_and_never_ask_without_one(cshub, lv, missing):
    out = labvision.list_tests(credential=None, missing=missing)
    assert lv.hits == [] and out["tests"] == [] and out["source"] == "unavailable"
    assert out["sign_in"] == {"reason": missing, "can_sign_in": True}
    assert out["error"] == labvision.NAMES_SIGN_IN_WORDS[missing]


def test_the_tests_ask_only_where_the_sign_in_came_from(cshub, lv):
    out = labvision.list_tests(credential=cred_for("https://labvision.asaplabs.net"))
    assert lv.hits == [] and out["sign_in"] == {"reason": "elsewhere", "can_sign_in": False}


@pytest.mark.parametrize("mode", ["401", "403signin"])
def test_labvision_refusing_the_sign_in_for_its_tests(cshub, lv, cred, mode):
    lv.mode = mode
    dropped = []
    out = labvision.list_tests(credential=cred, on_rejected=lambda: dropped.append(1))
    assert dropped == [1] and out["sign_in"] == {"reason": "expired", "can_sign_in": True}
    assert out["error"] == labvision.NAMES_SIGN_IN_WORDS["expired"]
    assert labvision._names == {} and labvision._failed == {}


@pytest.mark.parametrize("mode,error", [("500", "ERR_UNREACHABLE"), ("cf-1010", "ERR_UNREACHABLE"),
                                        ("403json", "ERR_UNREACHABLE"), ("notjson", "ERR_UNREADABLE")])
def test_the_tests_when_labvision_fails(cshub, lv, cred, mode, error):
    lv.mode = mode
    dropped = []
    out = labvision.list_tests(credential=cred, on_rejected=lambda: dropped.append(1))
    assert out == {"tests": [], "source": "unavailable", "error": getattr(labvision, error)}
    assert dropped == []


def test_the_tests_are_cached_and_kept_when_labvision_fails(cshub, lv, cred, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(labvision, "_clock", lambda: clock[0])
    labvision.list_tests(credential=cred)
    clock[0] += labvision.NAMES_CACHE_SECONDS - 1
    assert labvision.list_tests(credential=None)["source"] == "live"     # a fresh list serves anyone
    assert len(lv.hits) == 1
    lv.mode, clock[0] = "500", clock[0] + 2
    out = labvision.list_tests(credential=cred)
    assert out["source"] == "cached" and out["error"] == labvision.ERR_UNREACHABLE
    assert "D2887 Ext." in out["tests"] and len(lv.hits) == 2
    # a failed LabVision is left alone for 30 s, samples and tests alike
    assert labvision.samples_for_date(DAY, db=cshub.db, credential=cred)["error"] == labvision.ERR_UNREACHABLE
    assert len(lv.hits) == 2


def test_the_tests_deadline(cshub, lv, cred, monkeypatch):
    monkeypatch.setattr(labvision, "TIMEOUT_SECONDS", 0.5)
    lv.delay = 3.0
    t0 = time.monotonic()
    out = labvision.list_tests(credential=cred)
    assert time.monotonic() - t0 < 2.0 and out["error"] == labvision.ERR_UNREACHABLE


def test_the_tests_sign_in_words_are_plain():
    assert set(labvision.NAMES_SIGN_IN_WORDS) == set(labvision.SIGN_IN_WORDS)
    for key, text in labvision.NAMES_SIGN_IN_WORDS.items():
        assert len(text) <= 160 and "token" not in text.lower() and "401" not in text, key


def test_normalise_always_sorts_samples_low_to_high():
    """v10.2.1: LabVision returns newest-first (descending); normalise always
    sorts ascending (low to high) using natural numeric order."""
    payload = {
        "samples": [
            {"lab_id": "26-1000", "tests": ["D2887"]},
            {"lab_id": "26-100", "tests": ["D2887"]},
            {"lab_id": "26-99", "tests": ["D2887"]},
            {"lab_id": "44290", "tests": ["D2887"]},
            {"lab_id": "44288", "tests": ["D2887"]},
            {"lab_id": "44289", "tests": ["D2887"]},
            {"lab_id": "44288", "tests": ["D2887 Ext."]},
            {"lab_id": "999", "tests": ["D2887"]},
            {"lab_id": "1000", "tests": ["D2887"]},
        ]
    }
    got = labvision.normalise(payload)
    assert [r["lab_id"] for r in got] == [
        "26-99", "26-100", "26-1000",
        "999", "1000",
        "44288", "44289", "44290",
    ]
    assert next(r for r in got if r["lab_id"] == "44288")["tests"] == ["D2887", "D2887 Ext."]


# ── v10.5.1: alias expansion, pending reruns, date ranges, gzip ─────────────

def test_alias_expansion_catches_non_astm_distillation_aliases():
    """Real ASAPSV1 LabViewer config + catalog: picking ASTM D2887/D86 tests
    automatically expands to LabVision's merged non-ASTM aliases so samples
    logged under 'Distillation in Petroleum Products*' or 'Distillation in
    Biodiesel, 90% recovery' or 'IBP' are never missed."""
    vcfg = {
        "column_rules": {
            "groups": [
                {"name": "Dist - IBP", "methods": [
                    "ASTM D2887/D86 - Distillation in Petroleum Products, IBP",
                    "Distillation in Petroleum Products, IBP",
                    "IBP",
                    "Distillation in Petroleum Products",
                ]},
                {"name": "Dist - 90%", "methods": [
                    "90% Recovery",
                    "ASTM D2887/D86 - Distillation in Petroleum Products, 90% Recovery",
                    "Distillation in Biodiesel, 90% recovery",
                    "Distillation in Petroleum Products, 90% Recovery",
                ]},
            ],
            "hidden": [
                "ASTM D2887/D86 - Distillation in Petroleum Products, 20% Recovery",
                "Distillation in Petroleum Products, 20% Recovery",
            ],
        },
        "column_merges": {
            "ASTM D2887/D86 - Distillation in Petroleum Products, FBP": [
                "Distillation in Petroleum Products, FBP", "FBP",
            ],
        },
    }
    cat = {
        "legacy_names": [
            {"alias": "ASTM D2887/D86 - Distillation in Petroleum Products, 5% Recovery", "column_id": 10},
            {"alias": "Distillation in Petroleum Products, 5% Recovery", "column_id": 10},
        ],
    }
    alias_map, known = labvision.build_alias_map(vcfg, cat)
    chosen = (
        "ASTM D2887/D86 - Distillation in Petroleum Products, IBP",
        "ASTM D2887/D86 - Distillation in Petroleum Products, 5% Recovery",
        "ASTM D2887/D86 - Distillation in Petroleum Products, 20% Recovery",
        "ASTM D2887/D86 - Distillation in Petroleum Products, 90% Recovery",
        "ASTM D2887/D86 - Distillation in Petroleum Products, FBP",
        "D2887",
    )
    expanded = labvision.expand_test_aliases(chosen, alias_map, available_names=known)
    # Chosen tests stay first in original order
    assert expanded[:len(chosen)] == chosen
    for expected in (
        "Distillation in Petroleum Products",
        "Distillation in Petroleum Products, IBP",
        "IBP",
        "Distillation in Petroleum Products, 5% Recovery",
        "Distillation in Petroleum Products, 20% Recovery",
        "Distillation in Petroleum Products, 90% Recovery",
        "Distillation in Biodiesel, 90% recovery",
        "90% Recovery",
        "Distillation in Petroleum Products, FBP",
        "FBP",
    ):
        assert expected in expanded, f"missing alias {expected!r}"


def test_samples_for_range_expands_aliases_and_merges_pending_reruns(cshub, monkeypatch):
    """End-to-end against a rich stub serving /api/viewer-config, /api/catalog,
    /api/reruns, and gzipped /api/samples."""
    import gzip
    from urllib.parse import parse_qs, urlsplit

    calls = []

    class RichHandler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, obj, use_gzip=False):
            raw = json.dumps(obj).encode("utf-8")
            hdrs = {}
            if use_gzip and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                raw = gzip.compress(raw)
                hdrs["Content-Encoding"] = "gzip"
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in hdrs.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # noqa: N802
            calls.append(self.path)
            u = urlsplit(self.path)
            if u.path == "/api/viewer-config":
                return self._json(200, {
                    "column_rules": {"groups": [{"name": "Dist - IBP", "methods": [
                        "ASTM D2887/D86 - Distillation in Petroleum Products, IBP",
                        "Distillation in Petroleum Products, IBP",
                    ]}]},
                })
            if u.path == "/api/catalog":
                return self._json(200, {"legacy_names": []})
            if u.path == "/api/reruns":
                return self._json(200, {"reruns": [
                    {"lab_id": "120526-44100", "test_name": "Distillation in Petroleum Products, IBP",
                     "run_kind": "addon", "created_at": "2026-12-09 09:30:00"},
                    {"lab_id": "120526-44101", "test_name": "Flash Point",
                     "run_kind": "addon", "created_at": "2026-12-09 09:30:00"},
                ]})
            if u.path == "/api/samples":
                qs = parse_qs(u.query)
                asked = set(qs.get("test", []))
                all_rows = [
                    {"sample_id": "120826-44565", "customer": "Secret Co",
                     "test": "ASTM D2887/D86 - Distillation in Petroleum Products, IBP",
                     "received_at": "2026-12-08 10:00:00", "status": "Pending", "result": ""},
                    {"sample_id": "120826-44569", "customer": "Other Co",
                     "test": "Distillation in Petroleum Products, IBP",
                     "received_at": "2026-12-08 11:00:00", "status": "Pending", "result": ""},
                    {"sample_id": "120826-44570", "customer": "Other Co",
                     "test": "Distillation in Petroleum Products, IBP",
                     "received_at": "2026-12-08 11:05:00", "status": "Resulted", "result": "155.2"},
                ]
                rows = [r for r in all_rows if r["test"] in asked]
                return self._json(200, {"samples": rows}, use_gzip=True)
            return self._json(404, {"error": "not found"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RichHandler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    try:
        monkeypatch.setenv("LABVISION_URL", url)
        labvision.reset_cache()
        out = labvision.samples_for_range(
            date(2026, 12, 8), date(2026, 12, 9),
            db=cshub.db, credential=cred_for(url),
            tests=("ASTM D2887/D86 - Distillation in Petroleum Products, IBP",),
        )
        assert out["source"] == "live"
        assert out["range"] == {"start": "2026-12-08", "end": "2026-12-09"}
        assert "Distillation in Petroleum Products, IBP" in out["expanded_tests"]
        ids = [s["lab_id"] for s in out["samples"]]
        # Includes primary ASTM sample, non-ASTM alias samples (44569, 44570), and matching rerun (44100), NOT Flash Point rerun (44101)
        assert ids == ["120526-44100", "120826-44565", "120826-44569", "120826-44570"]
        assert "Secret Co" not in json.dumps(out)
        by_id = {s["lab_id"]: s for s in out["samples"]}
        assert by_id["120526-44100"].get("rerun") is True
        assert by_id["120826-44569"].get("logged_at") == "2026-12-08 11:00:00"
        assert by_id["120826-44569"].get("resulted") is None
        assert by_id["120826-44570"].get("resulted") is True
        # /api/samples is the final GET (preserves signin_boot ordering invariant)
        assert calls[-1].startswith("/api/samples?")
    finally:
        srv.shutdown()
        srv.server_close()


def test_samples_for_range_rejects_bad_span(cshub, lv, cred):
    from cs_status import BadRequest
    with pytest.raises(BadRequest):
        labvision.samples_for_range(date(2026, 12, 10), date(2026, 12, 8), db=cshub.db, credential=cred)
    with pytest.raises(BadRequest):
        labvision.samples_for_range(date(2026, 11, 1), date(2026, 12, 5), db=cshub.db, credential=cred)


def test_gzip_decompression_respects_max_bytes():
    import gzip
    import lem_machines

    big = b'{"samples": "' + b"A" * 50000 + b'"}'
    gz = gzip.compress(big)

    class GzHandler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(gz)))
            self.end_headers()
            self.wfile.write(gz)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), GzHandler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{srv.server_address[1]}/big"
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    try:
        # Small max_bytes catches decompressed size even when compressed payload is tiny
        assert len(gz) < 2000
        with pytest.raises(lem_machines.Unreadable):
            lem_machines.fetch_json(url, max_bytes=4096, headers={"Accept-Encoding": "gzip"})
        got = lem_machines.fetch_json(url, max_bytes=100000, headers={"Accept-Encoding": "gzip"})
        assert len(got["samples"]) == 50000
    finally:
        srv.shutdown()
        srv.server_close()

