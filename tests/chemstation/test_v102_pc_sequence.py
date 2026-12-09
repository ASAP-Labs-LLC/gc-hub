"""v10.2 (Ryan: "it says paused but a local sequence is running, so add it in there too"):
the hub cleans, stores and serves the agent's ``pc_run`` / ``pc_data_file`` fields on
``/api/instruments/<id>/chemstation`` and ``/api/live``'s ChemStation summary, keeps older
agents (missing fields) working without false claims, respects v10.1.1's one-clock age rule,
and points Start's gc-busy refusal at the running PC sequence."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from lane_h_helpers import METHOD, OK_BLOCK, cshub  # noqa: F401

flask = pytest.importorskip("flask")

import cs_status  # noqa: E402
import cs_store  # noqa: E402
import ingest_api  # noqa: E402
import sequences  # noqa: E402

FMT = "%Y-%m-%dT%H:%M:%S"

PC_BLOCK = dict(OK_BLOCK, service="log", acq_status="RUN", sequence_on=1, method_on=1,
                stage="Data capture", run_time_min=6.3, run_time_at="2026-12-08T09:44:17",
                polled_at="2026-12-08T09:44:18", expected_run_min=11.6, vial=39, seq_line=1,
                pc_run="sequence", pc_data_file="GC2_R000099")


@pytest.fixture()
def client(cshub, monkeypatch):
    monkeypatch.setattr(ingest_api, "agent_package", lambda version=None: (b"", "0" * 64))
    cs_status.reset_live()
    app = flask.Flask(__name__)
    app.register_blueprint(ingest_api.bp)
    yield app.test_client()
    cs_status.reset_live()


def test_clean_block_keeps_valid_pc_run_and_data_file():
    b = cs_status.clean_block(PC_BLOCK)
    assert (b["pc_run"], b["pc_data_file"]) == ("sequence", "GC2_R000099")
    # long data file capped at TEXT_MAX
    long_b = cs_status.clean_block(dict(PC_BLOCK, pc_data_file="X" * 300))
    assert len(long_b["pc_data_file"]) == cs_status.TEXT_MAX
    # unknown pc_run values become None and drop pc_data_file
    for bad in ("manual", "other", True, 1, None):
        cleaned = cs_status.clean_block(dict(PC_BLOCK, pc_run=bad, pc_data_file="GC2_R000099"))
        assert (cleaned["pc_run"], cleaned["pc_data_file"]) == (None, None), bad
    # empty or non-string pc_data_file becomes None
    for bad_file in ("", 123, None):
        cleaned = cs_status.clean_block(dict(PC_BLOCK, pc_data_file=bad_file))
        assert (cleaned["pc_run"], cleaned["pc_data_file"]) == ("sequence", None), bad_file


def test_older_agent_block_has_neither_key():
    b = cs_status.clean_block({"bridge": "ok", "service": "log", "acq_status": "RUN",
                               "sequence_on": 1})
    assert "pc_run" not in b and "pc_data_file" not in b


def test_heartbeat_live_summary_and_refresh_carry_pc_run_with_one_clock_age(client, cshub):
    gc_now = datetime.now() - timedelta(seconds=90)        # GC clock 90 s behind hub
    block = dict(PC_BLOCK,
                 run_time_at=(gc_now - timedelta(seconds=20)).strftime(FMT),
                 polled_at=(gc_now - timedelta(seconds=10)).strftime(FMT))
    r = client.post("/api/agent/heartbeat",
                    headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                    json={"version": "v10.2.0", "state": "idle",
                          "agent_time": gc_now.strftime(FMT), "chemstation": block})
    assert r.status_code == 200, r.get_json()

    # Immediate live summary (block_recorded)
    live = cs_status.live_summary()["gc2"]
    assert (live["pc_run"], live["pc_data_file"]) == ("sequence", "GC2_R000099")
    assert 10 <= live["run_status"]["age_s"] <= 13
    assert live["run_status"]["vial"] == 39

    # /api/instruments/<id>/chemstation status
    st = cs_status.status("gc2", db=cshub.db)
    assert st["live"] is True
    assert (st["block"]["pc_run"], st["block"]["pc_data_file"]) == ("sequence", "GC2_R000099")
    assert 10 <= st["run_status_age_s"] <= 13

    # Hub restart recovery via refresh_live
    cs_status.reset_live()
    cs_status.refresh_live(db=cshub.db)
    after = cs_status.live_summary()["gc2"]
    assert (after["pc_run"], after["pc_data_file"]) == ("sequence", "GC2_R000099")
    assert after["sequence_on"] == 1 and after["service"] == "log"
    assert 10 <= after["run_status"]["age_s"] <= 15

    # When the PC sequence ends, pc_run clears in live_summary
    idle_block = dict(OK_BLOCK, service="log", acq_status="PRERUN", sequence_on=0,
                      stage="Ready", polled_at=gc_now.strftime(FMT),
                      pc_run=None, pc_data_file=None)
    r2 = client.post("/api/agent/heartbeat",
                     headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                     json={"version": "v10.2.0", "state": "idle",
                           "agent_time": gc_now.strftime(FMT), "chemstation": idle_block})
    assert r2.status_code == 200
    cleared = cs_status.live_summary()["gc2"]
    assert (cleared["pc_run"], cleared["pc_data_file"]) == (None, None)


def test_older_agent_heartbeat_never_claims_pc_run(client, cshub):
    old = dict(OK_BLOCK, service="log", acq_status="RUN", sequence_on=1)
    r = client.post("/api/agent/heartbeat",
                    headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                    json={"version": "v10.1.0", "state": "idle",
                          "agent_time": datetime.now().strftime(FMT), "chemstation": old})
    assert r.status_code == 200
    live = cs_status.live_summary()["gc2"]
    assert (live["pc_run"], live["pc_data_file"]) == (None, None)


def test_start_refusal_points_at_pc_sequence(cshub):
    cshub.ready()
    cshub.heartbeat("gc2", block=PC_BLOCK)
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank", "vial": 1},
                                      {"name": "AF26", "kind": "qc", "vial": 2}],
                         method=METHOD, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.Refused) as exc:
        sequences.start("gc2", by="Ryan", db=cshub.db)
    assert exc.value.reason == "gc-busy"
    assert "started at the GC" in exc.value.message

    # Without pc_run (older agent or unknown), the generic busy wording stays
    cshub.heartbeat("gc2", block=dict(OK_BLOCK, service="log", acq_status="RUN", sequence_on=1))
    with pytest.raises(cs_status.Refused) as exc2:
        sequences.start("gc2", by="Ryan", db=cshub.db)
    assert exc2.value.reason == "gc-busy"
    assert "started at the GC" not in exc2.value.message


def test_single_pc_run_cleaned_and_refused_in_words(cshub):
    run_block = dict(PC_BLOCK, sequence_on=0, pc_run="run", pc_data_file="26-5555")
    b = cs_status.clean_block(run_block)
    assert (b["pc_run"], b["pc_data_file"]) == ("run", "26-5555")
    cshub.ready()
    cshub.heartbeat("gc2", block=run_block)
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank", "vial": 1},
                                      {"name": "AF26", "kind": "qc", "vial": 2}],
                         method=METHOD, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.Refused) as exc:
        sequences.start("gc2", by="Ryan", db=cshub.db)
    assert exc.value.reason == "gc-busy"
    assert "run started at the GC" in exc.value.message


def test_seq_runs_cleaned_and_forwarded_in_live_summary(client, cshub):
    gc_now = datetime.now()
    seq_runs = [
        {"line": 1, "vial": 1, "started_at": "2026-12-08T09:20:00",
         "ended_at": "2026-12-08T09:32:00", "data_file": "BLANK1", "state": "ended"},
        {"line": 2, "vial": 39, "started_at": "2026-12-08T09:38:00",
         "ended_at": None, "data_file": None, "state": "running"},
        {"line": 3, "vial": 99999, "started_at": "not-a-time", "state": "bogus"},  # dropped
    ]
    block = dict(PC_BLOCK, polled_at=gc_now.strftime(FMT),
                 run_time_at=gc_now.strftime(FMT), seq_runs=seq_runs)
    r = client.post("/api/agent/heartbeat",
                    headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                    json={"version": "v10.3.2", "state": "idle",
                          "agent_time": gc_now.strftime(FMT), "chemstation": block})
    assert r.status_code == 200
    live = cs_status.live_summary()["gc2"]
    assert len(live["run_status"]["seq_runs"]) == 2
    assert live["run_status"]["seq_runs"][0]["vial"] == 1
    assert live["run_status"]["seq_runs"][0]["data_file"] == "BLANK1"
    assert live["run_status"]["seq_runs"][1]["vial"] == 39
    assert live["run_status"]["seq_runs"][1]["state"] == "running"
