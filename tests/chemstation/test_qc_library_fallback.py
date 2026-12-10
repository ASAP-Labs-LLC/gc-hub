"""v10.5.3: LEM QC standard changeover fallback (/api/qc-samples +
/api/machines/<uid>/corrections) when qc_targets names a standard (e.g. AJ26)
that has not yet been republished in bench-side effective_specs."""
from __future__ import annotations

import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from lane_h_helpers import UID2, cshub, lem_payload, make_sequence, utcnow  # noqa: F401

import cs_settings
import cs_status
import cs_store
import qc_check
import qc_gate
import sequences
import store

T = "ASTM D2887/D86 - Distillation in Petroleum Products, "
TESTS = (T + "IBP", T + "10% Recovery", T + "50% Recovery", T + "90% Recovery", T + "FBP")

AJ26_TESTS = [
    {"name": T + "IBP", "expected": 157.34, "low": 150.76, "high": 163.92,
     "std_dev": 3.29, "k": 2.0, "units": "C"},
    {"name": T + "10% Recovery", "expected": 199.83, "low": 196.83, "high": 202.83,
     "std_dev": 1.5, "k": 2.0, "units": "C"},
    {"name": T + "50% Recovery", "expected": 265.42, "low": 263.60, "high": 267.24,
     "std_dev": 0.91, "k": 2.0, "units": "C"},
    {"name": T + "90% Recovery", "expected": 331.32, "low": 327.96, "high": 334.68,
     "std_dev": 1.68, "k": 2.0, "units": "C"},
    {"name": T + "FBP", "expected": 363.49, "low": 357.99, "high": 368.99,
     "std_dev": 2.75, "k": 2.0, "units": "C"},
]

D86_COLS = {
    T + "IBP": "D86 IBP",
    T + "10% Recovery": "D86 T10",
    T + "50% Recovery": "D86 T50",
    T + "90% Recovery": "D86 T90",
    T + "FBP": "D86 FBP",
}

AJ26_ROW_PASS = {
    "Lab ID": "AJ26",
    "D86 IBP": 159.70,
    "D86 T10": 200.76,
    "D86 T50": 263.88,
    "D86 T90": 332.81,
    "D86 FBP": 360.11,
}

AJ26_LIBRARY = {"samples": [{"name": "AJ26", "sample_id_val": "AJ26", "tests": AJ26_TESTS}]}
NO_CORRECTIONS = {"corrections": [], "methods": list(TESTS), "history": 0}


def _stale_af26_machine(uid=UID2):
    """LEM /api/machines entry where qc_targets switched to AJ26 while
    bench-published effective_specs still holds AF26."""
    m = next(dict(x) for x in lem_payload()["machines"] if x["machine_uid"] == uid)
    m["qc_targets"] = [{"sample": "AJ26", "test": t} for t in TESTS]
    return m


class _MultiLemStub:
    """Local HTTP stub serving /api/machines, /api/qc-samples, and /api/machines/<uid>/corrections."""
    def __init__(self, routes: dict):
        self.routes = routes
        self.paths: list[str] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parent.paths.append(self.path)
                spec = parent.routes.get(self.path)
                if spec is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                code, body = spec if isinstance(spec, tuple) else (200, spec)
                raw = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self._srv = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._srv.server_address[1]}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def close(self):
        self._srv.shutdown()
        self._srv.server_close()


# ── pure qc_gate tests ───────────────────────────────────────────────────────

def test_fill_specs_from_library_resolves_aj26_without_clobbering_af26():
    now = utcnow()
    m = _stale_af26_machine()
    raw_specs = qc_gate.parse_qc_specs({"machines": [m]}, UID2, now)
    assert len(qc_gate.missing_target_specs(raw_specs)) == 5

    filled = qc_gate.fill_specs_from_library(m, AJ26_LIBRARY, NO_CORRECTIONS)
    specs = qc_gate.parse_qc_specs({"machines": [filled]}, UID2, now)
    assert qc_gate.missing_target_specs(specs) == ()
    # Existing AF26 bench entries preserved alongside hydrated AJ26 entries
    assert ("af26", T + "10% Recovery") in specs.specs
    assert ("aj26", T + "10% Recovery") in specs.specs
    assert specs.specs[("aj26", T + "10% Recovery")].low == pytest.approx(196.83)
    assert specs.specs[("aj26", T + "10% Recovery")].high == pytest.approx(202.83)
    assert specs.specs[("aj26", T + "10% Recovery")].correction == 0.0

    cols = cs_settings.qc_columns_for({"qc_columns": D86_COLS}, TESTS)
    verdict = qc_gate.judge(AJ26_ROW_PASS, "AJ26", specs, cols, {}, now)
    assert verdict.outcome == "pass"
    assert len(verdict.cuts) == 5


def test_fill_specs_applies_machine_corrections_and_never_guesses_on_missing_corrections():
    now = utcnow()
    m = _stale_af26_machine()
    # ISO 17025 safety: missing/invalid corrections payload must NOT fill with guessed 0.0
    for bad_corrs in (None, {}, {"corrections": "bad"}, {"error": "labcore offline"}):
        unchanged = qc_gate.fill_specs_from_library(m, AJ26_LIBRARY, bad_corrs)
        specs = qc_gate.parse_qc_specs({"machines": [unchanged]}, UID2, now)
        assert len(qc_gate.missing_target_specs(specs)) == 5

    # Corrupted correction value for one test skips ONLY that test (never assumes 0.0)
    corrupted = {"corrections": [{"test_name": T + "50% Recovery", "correction": "nope"}]}
    partial = qc_gate.fill_specs_from_library(m, AJ26_LIBRARY, corrupted)
    specs = qc_gate.parse_qc_specs({"machines": [partial]}, UID2, now)
    assert qc_gate.missing_target_specs(specs) == (("aj26", T + "50% Recovery"),)

    # Valid non-zero correction IS applied to the judged value
    corrs = {"corrections": [{"test_name": T + "50% Recovery", "correction": -5.0}]}
    filled = qc_gate.fill_specs_from_library(m, AJ26_LIBRARY, corrs)
    specs = qc_gate.parse_qc_specs({"machines": [filled]}, UID2, now)
    cols = cs_settings.qc_columns_for({"qc_columns": D86_COLS}, TESTS)
    # 263.88 + (-5.0) = 258.88 < low 263.60 -> fails 50% Recovery
    verdict = qc_gate.judge(AJ26_ROW_PASS, "AJ26", specs, cols, {}, now)
    assert verdict.outcome == "fail"
    assert "50% Recovery" in verdict.reason


def test_fill_specs_computes_band_from_std_dev_and_matches_sample_id_val():
    now = utcnow()
    m = {
        "machine_uid": UID2,
        "qc_targets": [{"sample": "CP", "test": "Cloud Point"}],
        "effective_specs": [],
    }
    lib = {"samples": [{"name": "Cloud CRM", "sample_id_val": "CP",
                        "tests": [{"name": "Cloud Point", "expected": -10.0,
                                   "std_dev": 1.5, "k": 2.0, "units": "C"}]}]}
    filled = qc_gate.fill_specs_from_library(m, lib, NO_CORRECTIONS)
    specs = qc_gate.parse_qc_specs({"machines": [filled]}, UID2, now)
    sp = specs.specs[("cp", "Cloud Point")]
    assert sp.low == pytest.approx(-13.0) and sp.high == pytest.approx(-7.0)


# ── end-to-end qc_check integration tests ────────────────────────────────────

def test_limits_hydrates_aj26_and_rejudge_unblocks_sequence_and_wakes_agent(cshub, monkeypatch):
    """Exact reproduction of live GC-1 AJ26 hold: /api/machines has qc_targets=AJ26
    with stale AF26 effective_specs. Hydrating from /api/qc-samples + corrections
    persists across fetch=False, flips no-verdict -> pass, unblocks the gate, and
    queues a wake request for the agent."""
    cshub.ready()
    cshub.save_settings("gc2", qc_columns=D86_COLS)
    stale_m = _stale_af26_machine(UID2)
    store.settings_kv.set(
        qc_check.LIMITS_KEY.format(uid=UID2),
        json.dumps({"machine": stale_m, "fetched_at": cs_status.iso(utcnow())}),
        db=cshub.db,
    )
    qc_check.reset_cache()
    seq_id, (qc_run, sample_run) = make_sequence(cshub.db, [
        {"name": "AJ26", "kind": "qc", "vial": 2},
        {"name": "112326-43688", "kind": "sample", "vial": 3},
    ])
    sid = cshub.final_sample("gc2", "AJ26", "2026-12-09 17:29:54", AJ26_ROW_PASS)
    cs_store.runs.update(qc_run, state="ended", attempt=1, data_file="GC2_R000233",
                         sample_id=sid, ended_at=store.now_iso(), db=cshub.db)
    # Initial worker judgement (fetch=False) hits no-verdict on the stale AF26 snapshot
    first = qc_check.on_final(sid, db=cshub.db, fetch=False)
    assert first["outcome"] == "no-verdict"
    assert sequences.view(seq_id, db=cshub.db)["gate"]["reason"] == "no-limits"

    # Now LEM serves /api/machines (stale effective_specs) + /api/qc-samples (AJ26) + /corrections
    stub = _MultiLemStub({
        "/api/machines": {"machines": [stale_m]},
        "/api/qc-samples": AJ26_LIBRARY,
        f"/api/machines/{UID2}/corrections": NO_CORRECTIONS,
    })
    try:
        monkeypatch.setenv("LEM_URL", stub.url)
        qc_check.reset_cache()
        assert qc_check.rejudge_pending(db=cshub.db) == 1
        assert "/api/machines" in stub.paths
        assert "/api/qc-samples" in stub.paths
        assert f"/api/machines/{UID2}/corrections" in stub.paths

        verdict = cs_store.verdicts.first_for_sample(sid, db=cshub.db)
        assert verdict["outcome"] == "pass"
        assert len(verdict["cuts"]) == 5
        # Verdict's recorded limits contain ONLY AJ26's 5 cuts (not stale AF26)
        assert len(verdict["limits"]["specs"]) == 5
        assert {round(sp["expected"], 2) for sp in verdict["limits"]["specs"]} == {
            157.34, 199.83, 265.42, 331.32, 363.49
        }
        # Persisted to settings_kv so fetch=False (worker / restart) sees AJ26 too
        qc_check.reset_cache()
        stored_specs = qc_check.limits("gc2", db=cshub.db, fetch=False)
        assert qc_gate.missing_target_specs(stored_specs) == ()
        # Gate now says go for vial 3, and a wake request was queued for the agent!
        assert sequences.view(seq_id, db=cshub.db)["gate"]["decision"] == "go"
        assert sequences.view(seq_id, db=cshub.db)["gate"]["run_id"] == sample_run
        reqs = cs_store.requests.list_for("gc2", db=cshub.db)
        assert any(r["op"] == "wake" for r in reqs)
    finally:
        stub.close()


def test_corrections_503_blocks_library_fallback(cshub, monkeypatch):
    """If LEM's corrections endpoint returns 503 (LabCore unreadable), GC Hub
    refuses to guess 0.0 correction and keeps AJ26 unjudged (no-verdict)."""
    cshub.ready()
    stale_m = _stale_af26_machine(UID2)
    stub = _MultiLemStub({
        "/api/machines": {"machines": [stale_m]},
        "/api/qc-samples": AJ26_LIBRARY,
        f"/api/machines/{UID2}/corrections": (503, {"error": "LabCore unreachable"}),
    })
    try:
        monkeypatch.setenv("LEM_URL", stub.url)
        qc_check.reset_cache()
        specs = qc_check.limits("gc2", db=cshub.db)
        assert len(qc_gate.missing_target_specs(specs)) == 5
    finally:
        stub.close()


def test_complete_effective_specs_skips_library_fetches(cshub, monkeypatch):
    """When /api/machines already has effective_specs for every qc_target,
    neither /api/qc-samples nor /corrections is called."""
    stub = _MultiLemStub({"/api/machines": lem_payload()})
    try:
        monkeypatch.setenv("LEM_URL", stub.url)
        qc_check.reset_cache()
        specs = qc_check.limits("gc2", db=cshub.db)
        assert specs is not None and qc_gate.missing_target_specs(specs) == ()
        assert stub.paths == ["/api/machines"]
    finally:
        stub.close()
