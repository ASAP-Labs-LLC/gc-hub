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

from lane_h_helpers import OK_BLOCK, cshub  # noqa: F401

flask = pytest.importorskip("flask")

import cs_status  # noqa: E402
import ingest_api  # noqa: E402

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


def _heartbeat(client, cshub, skew_s: float, polled_s_ago: float):
    gc_now = datetime.now() + timedelta(seconds=skew_s)          # the GC's own (skewed) clock
    r = client.post("/api/agent/heartbeat", headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"},
                    json={"version": "v10.1.0", "state": "idle", "agent_time": gc_now.strftime(FMT),
                          "chemstation": _run_block(gc_now, polled_s_ago, polled_s_ago + 10)})
    assert r.status_code == 200, r.get_json()


def test_polled_age_is_a_gc_clock_difference():
    b = {"polled_at": "2026-12-08T09:57:00"}
    assert cs_status.polled_age_s(b, "2026-12-08T10:00:00") == 180.0
    assert cs_status.polled_age_s(b, "2026-12-08T09:56:00") == 0.0          # never negative
    assert cs_status.polled_age_s(b, None) is None
    assert cs_status.polled_age_s({}, "2026-12-08T10:00:00") is None


@pytest.mark.parametrize("skew_s", [0, -90, 90, -3600])
def test_the_age_is_the_same_whatever_the_gcs_clock(client, cshub, skew_s):
    _heartbeat(client, cshub, skew_s, polled_s_ago=10)
    st = cs_status.status("gc2", db=cshub.db)
    assert 10 <= st["run_status_age_s"] <= 13, (skew_s, st["run_status_age_s"])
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
