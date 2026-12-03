"""Master §1 cs_ticker: sequences.tick every pass (15 s), rejudge every 60 s,
the 180-day timeline prune once a day (a UTC cutoff), the live summary; one
failing step never stops the others."""
from __future__ import annotations

import time
from datetime import timedelta

from lane_h_helpers import cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import cs_ticker
import qc_check
import sequences
import vetting


def _record(monkeypatch, calls, fail=()):
    def step(name):
        def fn(*a, **k):
            calls.append((name, k.get("older_than")))
            if name in fail:
                raise RuntimeError(name)
            return 0
        return fn
    monkeypatch.setattr(sequences, "tick", step("tick"))
    monkeypatch.setattr(qc_check, "rejudge_pending", step("rejudge"))
    monkeypatch.setattr(cs_store.timeline, "prune", step("prune"))
    monkeypatch.setattr(cs_status, "refresh_live", step("live"))
    monkeypatch.setattr(vetting, "check_lem", step("vetting"))          # lane W
    monkeypatch.setattr(vetting, "refresh_live", step("vetting-live"))


def test_the_schedule(cshub, monkeypatch):
    calls, clock = [], [0.0]
    _record(monkeypatch, calls)
    t = cs_ticker.Ticker(cshub.db, clock=lambda: clock[0])
    now = utcnow()
    t.run_once(now=now)
    assert [c[0] for c in calls] == ["tick", "rejudge", "vetting", "prune", "live", "vetting-live"]
    assert calls[3][1] == cs_status.iso(now - timedelta(days=180))
    calls.clear()
    clock[0] = 30.0
    t.run_once(now=now)
    assert [c[0] for c in calls] == ["tick", "live", "vetting-live"]
    calls.clear()
    clock[0] = 61.0
    t.run_once(now=now + timedelta(days=1))
    assert [c[0] for c in calls] == ["tick", "rejudge", "vetting", "prune", "live", "vetting-live"]


def test_a_failing_step_does_not_stop_the_others(cshub, monkeypatch):
    calls = []
    _record(monkeypatch, calls, fail=("tick", "rejudge", "vetting"))
    cs_ticker.Ticker(cshub.db).run_once(now=utcnow())
    assert [c[0] for c in calls] == ["tick", "rejudge", "vetting", "prune", "live", "vetting-live"]


def test_refresh_live_fills_the_summary(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    cs_status.refresh_live(db=cshub.db)
    gc2 = cs_status.live_summary()["gc2"]
    assert gc2["sequence_id"] == seq_id and gc2["gate_reason"] == "go"
    assert gc2["state"] == "STANDBY" and gc2["qc_only"] is False and gc2["eta"] is not None


def test_the_thread(cshub):
    t = cs_ticker.Ticker(cshub.db)
    t.start(interval=0.05)
    assert t.is_alive()
    t.stop(timeout=5)
    time.sleep(0.1)
    assert not t.is_alive()
