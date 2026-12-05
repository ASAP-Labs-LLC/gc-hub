"""v9 lane U: the hub answers every field the run pages read (lane J's four
adapters; lane U contract notes 1-3), on a booted hub with the run fixture.
A name lane H changed fails here first: fix the adapter in run_view.js /
run_setup_logic.js and its node test, never the page."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

import cs_rules  # noqa: E402
import run_setup_rules  # noqa: E402
import run_ui_demo  # noqa: E402
from bootapp import booted, get, post  # noqa: E402
from hub_boot import SIMDIS  # noqa: E402


def test_the_hub_answers_the_fields_the_pages_read(tmp_path):
    demo = run_ui_demo.build(tmp_path)
    with booted(tmp_path) as (port, _proc, _data, _home):
        # the GC's sequences: which is active, which is the draft
        code, seqs = get(port, "/api/instruments/gc2/sequences")
        assert code == 200, seqs
        assert seqs["active_id"] == demo.seq["gc2"] and seqs["draft_id"] is None
        assert isinstance(seqs["sequences"], list)

        # GET /api/sequences/<id> (GCRunView.fromSequenceView)
        code, v = get(port, f"/api/sequences/{demo.seq['gc2']}")
        assert code == 200, v
        for k in ("sequence", "runs", "gate", "eta", "rack", "agent_live", "lease"):
            assert k in v, k
        assert v["sequence"]["instrument_name"] == "GC-2"
        for k in ("id", "instrument_id", "state", "paused_at", "paused_by", "pause_reason", "started_at", "ended_at"):
            assert k in v["sequence"], k
        assert len(v["runs"]) == 40
        for k in ("id", "position", "vial", "vial_pinned", "name", "kind", "state", "state_detail", "batch_id",
                  "added_in_qc_only", "started_at", "ended_at", "sample_id", "resolution", "resolved_by",
                  "offline", "verdict"):
            assert k in v["runs"][0], k
        qc = v["runs"][1]
        assert qc["kind"] == "qc" and qc["verdict"]["outcome"] == "pass"
        assert {"outcome", "reason", "cuts"} <= set(qc["verdict"])
        assert {"test", "value", "low", "high", "ok"} <= set(qc["verdict"]["cuts"][0])
        assert {"decision", "reason", "run_id", "item", "late"} <= set(v["gate"])
        assert {"finish_at", "minutes_left", "on_hold", "was_due_at"} <= set(v["eta"])
        assert set(v["rack"]) == {"tray_size", "blank_vial", "qc_vial", "cal_vial"}

        # GET /api/instruments/<id>/qc (GCRunView.fromQcView), QC only on GC-3
        code, q = get(port, "/api/instruments/gc3/qc")
        assert code == 200, q
        assert q["qc_only"] and q["qc_only"]["by"] == "QC check"
        failed = q.get("failed") or q.get("trigger")
        assert failed["outcome"] == "fail" and any(c["ok"] is False for c in failed["cuts"])
        assert failed.get("qc_name") == "AF26" or q["verdicts"][0]["qc_name"] == "AF26"
        before = q.get("samples_before_fail", q.get("samples_before"))
        assert sorted(s["lab_id"] for s in before) == [f"26-{1183 + i}" for i in range(9)]
        assert "batch" in q and "cal_runs" in q and "calibration" in q
        batch = q["batch"]["runs"] if isinstance(q["batch"], dict) else q["batch"]
        # lane H names a batch or CAL run's id run_id (no page reads it); the batch rows'
        # time column reads started_at, the CAL rows' "calibration now" calibration.sample_id
        assert [r["run_id"] for r in batch] == demo.runs["gc3"][14:17]
        assert all("state" in r and "started_at" in r for r in batch) and batch[0]["started_at"]
        assert batch[0]["verdict"]["outcome"] == "pass"
        assert any(c["test"] == "90% Recovery" for c in batch[0]["verdict"]["cuts"])
        assert [r["run_id"] for r in q["cal_runs"]] == demo.runs["gc3"][12:14]
        assert all({"state", "started_at", "sample_id"} <= set(r) for r in q["cal_runs"])
        assert {"sample_id", "saved_by", "saved_at"} <= set(q["calibration"])
        assert sorted(s["sample_id"] for s in before) == sorted(demo.samples[f"gc3-before-{i}"] for i in range(9))

        # the QC name the builder gives a QC row: LEM's current QC sample (lane U review)
        code, q1 = get(port, "/api/instruments/gc1/qc")
        assert code == 200 and q1["limits"]["qc_name"] == "AF26"

        # GET /api/instruments/<id>/chemstation (GCRunView.fromChemstation)
        code, cs = get(port, "/api/instruments/gc1/chemstation")
        assert code == 200, cs
        for k in ("block", "age_s", "live", "state", "since", "time_in_state_s", "bridge_locked"):
            assert k in cs, k
        assert cs["bridge_locked"] == (cs_rules.BRIDGE_LOCKED_TEXT if cs_rules.BRIDGE_LOCKED else None)
        assert cs["block"]["acq_status"] == "STANDBY"

        # GET /api/instruments/<id>/run-setup (GCRunSetupLogic.fromChecklist)
        code, rs = get(port, "/api/instruments/gc2/run-setup")
        assert code == 200, rs
        assert {"items", "done", "total", "trial", "trial_allowed", "control_enabled", "settings",
                "bridge_locked"} <= set(rs)
        assert rs["total"] == 10 and [i["item"] for i in rs["items"]] == list(range(1, 11))
        assert {"item", "title", "done", "detail", "who", "blocked_by"} <= set(rs["items"][0])
        assert rs["settings"]["default_method"] == SIMDIS
        assert "cs_inst_name" in rs["settings"]
        code, rs3 = get(port, "/api/instruments/gc3/run-setup")
        assert code == 200 and rs3["items"][1]["item"] == 2
        if cs_rules.BRIDGE_LOCKED:
            # v9.0.1: the demo's rows were saved on (v9.0.0); the hub reads them off, item 1
            # gives the lock's reason and item 2 waits for it, so there is nothing to offer
            assert rs["bridge_locked"] == cs_rules.BRIDGE_LOCKED_TEXT
            assert rs["settings"]["bridge_enabled"] is False and rs["settings"]["dde_service"] is None
            # v9.1: item 1 is "Read ChemStation's log" while locked; the reason is on item 9
            assert (rs["items"][0]["done"], rs["items"][0]["detail"]) == (False, run_setup_rules.LOG_OFF_TEXT)
            assert rs["items"][8]["detail"].startswith(    # v9.4: the command line, not DDE
                "Remote control needs ChemStation's command line")
            assert rs["control_locked"] == rs["items"][8]["detail"]
            assert (rs3["items"][1]["action"], rs3["items"][1]["blocked_by"]) == (None, 1)
        else:
            assert rs["bridge_locked"] is None
            assert rs3["items"][1].get("action") == "use-cs-name"
            assert rs["items"][1].get("action") != "use-cs-name"      # GC-2's ChemStation says "GC-2"

        # GET /api/alerts/settings (alerts_settings.js)
        code, al = get(port, "/api/alerts/settings")
        assert code == 200
        assert set(al) == {"events", "devices", "ready"}         # v9.3: Web Push, no ntfy fields
        assert al["devices"] == 0 and al["ready"] is False      # no device in a test hub

        # POST /api/sequences/check: {instrument_id, runs, method}; no side effects
        code, ck = post(port, "/api/sequences/check", {
            "instrument_id": "gc1", "method": SIMDIS,
            "runs": [{"name": "Blank", "kind": "blank", "vial": None}, {"name": "26-1", "kind": "sample", "vial": None}]})
        assert code == 200, ck
        assert {"ok", "errors", "notes", "vials"} <= set(ck)
        assert get(port, "/api/instruments/gc1/sequences")[1]["draft_id"] is None

        # lane U's read route (contract note 2)
        code, m = get(port, "/api/instruments/gc1/chemstation/methods")
        assert code == 200, m
        assert m["instrument_id"] == "gc1"
        assert m["methods"] == ["D7096.M", SIMDIS]
        assert "2887 T90" in m["result_columns"] and len(m["result_columns"]) == 26
        assert get(port, "/api/instruments/nope/chemstation/methods")[0] == 404
        assert get(port, "/api/instruments/gc1/chemstation/methods", auth=False)[0] == 401
