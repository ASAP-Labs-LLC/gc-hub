"""Contract §5 events / spec §10: stuck, error, no-injection and external-run
pause an active sequence and alert (external-run as pc-used); a re-sent batch
never pauses again; no active sequence, no pause and no alert."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

import cs_status
import cs_store
import sequences
import store

ROWS = [{"name": "26-1183", "kind": "sample", "vial": 3}, {"name": "26-1184", "kind": "sample", "vial": 4}]


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
    return seen


def _ev(seq, kind, to="ERROR"):
    return {"seq": seq, "at": "2026-12-01T10:00:00", "kind": kind, "from": "RUN", "to": to,
            "method": "SIMDISTB.M", "data_file": "GC2_R000001", "detail": None}


def _running(cshub):
    cshub.ready()
    seq_id, (r1, _r2) = make_sequence(cshub.db, ROWS)
    cs_store.runs.update(r1, state="running", attempt=1, data_file="GC2_R000001",
                         started_at=store.now_iso(), db=cshub.db)
    return seq_id


@pytest.mark.parametrize("kind", ["stuck", "error", "no-injection"])
def test_a_run_problem_pauses_and_alerts(cshub, alerts_seen, kind):
    seq_id = _running(cshub)
    assert cs_status.add_events("gc2", [_ev(10, kind)], db=cshub.db) == 10
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == kind
    event, facts, key = alerts_seen[0]
    assert event == "sequence-paused" and facts["reason_code"] == kind and facts["vial"] == 3
    assert key == f"cs-pause:gc2:{seq_id}:{seq['paused_at']}"          # once per pause


def test_someone_used_the_pc(cshub, alerts_seen):
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(11, "external-run", to="PRERUN")], db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["pause_reason"] == "external-run"
    assert alerts_seen[0][0] == "pc-used"


def test_a_resent_problem_never_pauses_again(cshub, alerts_seen):
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(10, "error")], db=cshub.db)
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    cs_status.add_events("gc2", [_ev(10, "error")], db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running"
    assert len(alerts_seen) == 1


def test_no_active_sequence_no_pause_no_alert(cshub, alerts_seen):
    cshub.ready()
    cs_status.add_events("gc2", [_ev(1, "error")], db=cshub.db)
    assert alerts_seen == [] and len(cs_store.timeline.list_for("gc2", db=cshub.db)) >= 1


def test_a_problem_while_paused_still_alerts(cshub, alerts_seen):
    seq_id = _running(cshub)
    sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)
    cs_status.add_events("gc2", [_ev(12, "stuck", to="NOTREADY")], db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["pause_reason"] == "person"
    assert alerts_seen[0][0] == "sequence-paused"


def test_ordinary_events_change_nothing(cshub, alerts_seen):
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(20, "state", to="RUN"), _ev(21, "post-run")], db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running" and alerts_seen == []


def _outbox(db, event):
    with store.connection(db) as conn:
        return conn.execute("SELECT COUNT(*) FROM alert_outbox WHERE event=?", (event,)).fetchone()[0]


def test_problems_alert_once_per_pause(cshub, monkeypatch):
    """Lane H review: a problem that pauses the sequence alerts once; more
    problems while it stays paused (for it, or by a person) add no alert; a new
    pause after a resume alerts again."""
    import alerts
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(10, "error"), _ev(11, "stuck", to="NOTREADY")], db=cshub.db)
    cs_status.add_events("gc2", [{**_ev(12, "error"), "at": "2026-12-01T10:05:00"}], db=cshub.db)
    assert _outbox(cshub.db, "sequence-paused") == 1
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)
    cs_status.add_events("gc2", [{**_ev(13, "stuck"), "at": "2026-12-01T10:10:00"}], db=cshub.db)
    cs_status.add_events("gc2", [{**_ev(14, "stuck"), "at": "2026-12-01T10:15:00"}], db=cshub.db)
    assert _outbox(cshub.db, "sequence-paused") == 2
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    cs_status.add_events("gc2", [{**_ev(15, "error"), "at": "2026-12-01T10:20:00"}], db=cshub.db)
    assert _outbox(cshub.db, "sequence-paused") == 3
