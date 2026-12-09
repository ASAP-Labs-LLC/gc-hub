"""v10.1.1 (review): a run status's age is measured on the GC's own clock and never
compared with the hub's. At each heartbeat the hub takes agent_time − polled_at (both the
GC's clock: any skew cancels) and keeps it with the block, whose cs_seen is the hub's own
receive time; it serves that age plus the hub's own time since (hub clock − hub clock):
run_status_age_s on GET /api/instruments/<id>/chemstation and run_status.age_s in /api/live's
ChemStation summary, computed when it is asked for. A GC 90 s behind or ahead reads the same
as one in step."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence  # noqa: F401

flask = pytest.importorskip("flask")

import cs_control  # noqa: E402
import cs_status  # noqa: E402
import cs_store  # noqa: E402
import ingest_api  # noqa: E402
import sequences  # noqa: E402

FMT = "%Y-%m-%dT%H:%M:%S"


@pytest.fixture()
def client(cshub, monkeypatch):
    monkeypatch.setattr(ingest_api, "agent_package", lambda version=None: (b"", "0" * 64))
    cs_status.reset_live()
    app = flask.Flask(__name__)
    app.register_blueprint(ingest_api.bp)
    yield app.test_client()
    cs_status.reset_live()


def _run_block(gc_now: datetime, polled_s_ago: float, rt_s_ago: float):
    return dict(OK_BLOCK, acq_status="RUN", stage="Data capture", run_time_min=6.3,
                run_time_at=(gc_now - timedelta(seconds=rt_s_ago)).strftime(FMT),
                polled_at=(gc_now - timedelta(seconds=polled_s_ago)).strftime(FMT),
                expected_run_min=11.6, vial=9, seq_line=9)


def _heartbeat(client, cshub, skew_s: float, polled_s_ago: float, *,
               agent_time: bool = True, block=None):
    gc_now = datetime.now() + timedelta(seconds=skew_s)          # the GC's own (skewed) clock
    body = {"version": "v10.1.0", "state": "idle",
            "chemstation": block if block is not None else _run_block(gc_now, polled_s_ago, polled_s_ago + 10)}
    if agent_time:
        body["agent_time"] = gc_now.strftime(FMT)
    r = client.post("/api/agent/heartbeat", headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                    json=body)
    assert r.status_code == 200, r.get_json()
    return gc_now


def test_polled_age_is_a_gc_clock_difference():
    b = {"polled_at": "2026-12-08T09:57:00"}
    assert cs_status.polled_age_s(b, "2026-12-08T10:00:00") == 180.0
    assert cs_status.polled_age_s(b, "2026-12-08T09:56:00") == 0.0          # never negative
    assert cs_status.polled_age_s(b, None) is None
    assert cs_status.polled_age_s({}, "2026-12-08T10:00:00") is None


@pytest.mark.parametrize("skew_s", [-120, -90, 0, 90, 120, -3600])
def test_the_age_is_the_same_whatever_the_gcs_clock(client, cshub, skew_s):
    _heartbeat(client, cshub, skew_s, polled_s_ago=10)
    st = cs_status.status("gc2", db=cshub.db)
    assert 10 <= st["run_status_age_s"] <= 13, (skew_s, st["run_status_age_s"])
    assert "polled_age_s" not in st["block"]                # internal only, never leaked in block
    rs = cs_status.live_summary()["gc2"]["run_status"]
    assert 10 <= rs["age_s"] <= 13 and rs["stage"] == "Data capture"
    assert not any(k.startswith("_") for k in rs)          # internals never served


def test_a_live_agent_with_an_old_reading(client, cshub):
    """A live agent whose status was read 3 min before it sent it: 3 min old, not fresh."""
    _heartbeat(client, cshub, 90, polled_s_ago=180)
    assert 180 <= cs_status.status("gc2", db=cshub.db)["run_status_age_s"] <= 183
    assert 180 <= cs_status.live_summary()["gc2"]["run_status"]["age_s"] <= 183


def test_the_age_grows_on_the_hubs_clock(client, cshub):
    _heartbeat(client, cshub, -90, polled_s_ago=5)
    later = cs_status.utc_now() + timedelta(seconds=40)
    assert 45 <= cs_status.live_summary(now=later)["gc2"]["run_status"]["age_s"] <= 48
    assert 45 <= cs_status.status("gc2", db=cshub.db, now=later)["run_status_age_s"] <= 48


def test_no_stage_no_age(client, cshub):
    r = client.post("/api/agent/heartbeat", headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                    json={"version": "v10.1.0", "state": "idle", "agent_time": datetime.now().strftime(FMT),
                          "chemstation": OK_BLOCK})
    assert r.status_code == 200
    assert cs_status.status("gc2", db=cshub.db)["run_status_age_s"] is None


# ── v10.2: stale blocks never overwrite fresh ones across all 4 write paths ──

def test_command_report_same_or_older_block_never_resets_age(client, cshub):
    """A stuck bridge (10 min old) then a command report carrying the same or older
    status_after: neither /chemstation nor /api/live resets to age 0."""
    gc_now = _heartbeat(client, cshub, 0, polled_s_ago=600)
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    cs_control.wait_for("gc2", wait_s=1, db=cshub.db)
    cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db)
    same = _run_block(gc_now, 600, 610)
    code, _ = cs_control.report("gc2", req["id"], {"state": "done", "status_after": same}, db=cshub.db)
    assert code == 200
    assert 600 <= cs_status.status("gc2", db=cshub.db)["run_status_age_s"] <= 605
    assert 600 <= cs_status.live_summary()["gc2"]["run_status"]["age_s"] <= 605
    # an older status_after is also ignored
    req2 = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    cs_control.wait_for("gc2", wait_s=1, db=cshub.db)
    cs_control.report("gc2", req2["id"], {"state": "accepted"}, db=cshub.db)
    older = _run_block(gc_now, 900, 910)
    older["stage"] = "Injecting"
    code, _ = cs_control.report("gc2", req2["id"], {"state": "done", "status_after": older}, db=cshub.db)
    assert code == 200
    assert cs_status.status("gc2", db=cshub.db)["block"]["stage"] == "Data capture"
    assert 600 <= cs_status.status("gc2", db=cshub.db)["run_status_age_s"] <= 605


def test_command_report_newer_block_computes_polled_age_skew_free(client, cshub):
    """A command report carrying a newer block that is itself 3 min old keeps that age
    even with a skewed GC clock."""
    gc_now = _heartbeat(client, cshub, -120, polled_s_ago=600)
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    cs_control.wait_for("gc2", wait_s=1, db=cshub.db)
    cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db)
    newer = _run_block(gc_now, 180, 185)
    newer["stage"] = "Post-run (processing the run)"
    code, _ = cs_control.report("gc2", req["id"], {"state": "done", "status_after": newer}, db=cshub.db)
    assert code == 200
    st = cs_status.status("gc2", db=cshub.db)
    assert st["block"]["stage"] == "Post-run (processing the run)"
    assert 179 <= st["run_status_age_s"] <= 185
    rs = cs_status.live_summary()["gc2"]["run_status"]
    assert rs["stage"] == "Post-run (processing the run)" and 179 <= rs["age_s"] <= 185


def test_late_run_report_never_overwrites_newer_heartbeat(client, cshub):
    """A run report queued earlier (outbox) arriving after a newer heartbeat must not
    replace the stored block or reset its age."""
    gc_now = _heartbeat(client, cshub, 120, polled_s_ago=10)
    seq_id, (run_id,) = make_sequence(cshub.db, [{"name": "S1", "kind": "sample"}])
    cs_store.runs.update(run_id, state="running", data_file="GC2_R000001", db=cshub.db)
    # queued 5 min before the heartbeat
    stale_after = _run_block(gc_now, 310, 320)
    stale_after["stage"] = "Injecting"
    code, _ = sequences.report_run(
        "gc2", run_id,
        {"state": "ended", "at": (gc_now - timedelta(seconds=300)).strftime(FMT),
         "data_file": "GC2_R000001", "status_after": stale_after},
        db=cshub.db,
    )
    assert code == 200
    st = cs_status.status("gc2", db=cshub.db)
    assert st["block"]["stage"] == "Data capture"
    assert 10 <= st["run_status_age_s"] <= 15
    assert cs_status.live_summary()["gc2"]["run_status"]["stage"] == "Data capture"


def test_run_report_newer_block_keeps_age(client, cshub):
    """A run report whose status_after is newer than stored still ages on the GC clock."""
    gc_now = _heartbeat(client, cshub, 120, polled_s_ago=600)
    seq_id, (run_id,) = make_sequence(cshub.db, [{"name": "S1", "kind": "sample"}])
    cs_store.runs.update(run_id, state="running", data_file="GC2_R000001", db=cshub.db)
    newer_after = _run_block(gc_now, 120, 125)
    newer_after["stage"] = "Post-run (processing the run)"
    code, _ = sequences.report_run(
        "gc2", run_id,
        {"state": "ended", "at": (gc_now - timedelta(seconds=115)).strftime(FMT),
         "data_file": "GC2_R000001", "status_after": newer_after},
        db=cshub.db,
    )
    assert code == 200
    st = cs_status.status("gc2", db=cshub.db)
    assert st["block"]["stage"] == "Post-run (processing the run)"
    assert 119 <= st["run_status_age_s"] <= 125
    rs = cs_status.live_summary()["gc2"]["run_status"]
    assert rs["stage"] == "Post-run (processing the run)" and 119 <= rs["age_s"] <= 125


def test_next_stale_status_never_resets_age_and_newer_updates_live_summary(client, cshub):
    """/next with the same stale status keeps age 600 on both /chemstation and /api/live;
    /next with a newer status updates both /chemstation and /api/live with the same age."""
    gc_now = _heartbeat(client, cshub, -120, polled_s_ago=600)
    seq_id, _ids = make_sequence(cshub.db, [{"name": "S1", "kind": "sample"}])
    sequences.next_for_agent("gc2", seq_id, restarted=False, status=_run_block(gc_now, 600, 610), db=cshub.db)
    assert 600 <= cs_status.status("gc2", db=cshub.db)["run_status_age_s"] <= 605
    assert 600 <= cs_status.live_summary()["gc2"]["run_status"]["age_s"] <= 605
    # now /next carries a newer reading (still 90 s old on the GC clock)
    newer = _run_block(gc_now, 90, 95)
    newer["stage"] = "Post-run (processing the run)"
    sequences.next_for_agent("gc2", seq_id, restarted=False, status=newer, db=cshub.db)
    st = cs_status.status("gc2", db=cshub.db)
    rs = cs_status.live_summary()["gc2"]["run_status"]
    assert st["block"]["stage"] == "Post-run (processing the run)"
    assert rs["stage"] == "Post-run (processing the run)"
    assert 89 <= st["run_status_age_s"] <= 95
    assert 89 <= rs["age_s"] <= 95


def test_stuck_bridge_heartbeat_stays_live_and_ages(client, cshub):
    """A live agent whose bridge is stuck sends heartbeats with the same polled_at and
    advancing agent_time: /chemstation stays live and run_status_age_s keeps growing."""
    gc_t0 = datetime.now()
    stuck_block = _run_block(gc_t0, 600, 610)
    r = client.post("/api/agent/heartbeat", headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                    json={"version": "v10.1.0", "state": "idle", "agent_time": gc_t0.strftime(FMT),
                          "chemstation": stuck_block})
    assert r.status_code == 200
    r2 = client.post("/api/agent/heartbeat", headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                     json={"version": "v10.1.0", "state": "idle",
                           "agent_time": (gc_t0 + timedelta(seconds=30)).strftime(FMT),
                           "chemstation": stuck_block})
    assert r2.status_code == 200
    st = cs_status.status("gc2", db=cshub.db)
    assert st["live"] is True
    assert 629 <= st["run_status_age_s"] <= 635


def test_older_agent_without_polled_at_or_agent_time_keeps_working(client, cshub):
    """Missing polled_at means 'can't compare' (stored safely); missing agent_time ages from cs_seen."""
    gc_now = _heartbeat(client, cshub, 0, polled_s_ago=300, agent_time=False)
    st = cs_status.status("gc2", db=cshub.db)
    assert st["live"] is True
    assert 0 <= st["run_status_age_s"] <= 3       # no agent_time: ages from cs_seen on hub clock
    # a block without polled_at (older agent or bridge-down after restart) still stores safely
    b = _run_block(gc_now, 0, 2)
    b.pop("polled_at")
    b["stage"] = "Waiting for the GC to be ready"
    _heartbeat(client, cshub, 0, 0, block=b)
    st2 = cs_status.status("gc2", db=cshub.db)
    assert st2["block"]["stage"] == "Waiting for the GC to be ready"
    assert 0 <= st2["run_status_age_s"] <= 3
