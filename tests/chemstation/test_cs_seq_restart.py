"""Lane H review: an agent reinstalled (its ledger restarted at seq 1) keeps
being heard. A batch whose seqs restart below the stored maximum, with events
the hub does not have, starts a new numbering (an epoch base per instrument):
every event is stored, the ack is in the agent's own numbering, and a problem
event pauses and alerts. Problems are deduplicated by the stored rows only,
never by their time."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

import cs_status
import cs_store
import sequences
import store

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "AF26", "kind": "qc", "vial": 2}]
T0, T1, T2 = "2026-12-01T09:00:00", "2026-12-01T10:00:00", "2026-12-01T10:05:00"


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
    return seen


def _ev(seq, kind="state", at=T0, to="RUN"):
    return {"seq": seq, "at": at, "kind": kind, "from": "RUN", "to": to, "method": None,
            "data_file": None, "detail": None}


def _running(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    return seq_id


def _rows(cshub):
    return cs_store.timeline.list_for("gc2", db=cshub.db, limit=5000)


def test_a_reinstalled_agent_is_heard(cshub, alerts_seen):
    seq_id = _running(cshub)
    before = len(_rows(cshub))
    assert cs_status.add_events("gc2", [_ev(i, at=T0) for i in range(100, 106)], db=cshub.db) == 105
    acked = cs_status.add_events("gc2", [_ev(1, "error", at=T1, to="ERROR"),
                                         _ev(2, "stuck", at=T1, to="NOTREADY")], db=cshub.db)
    assert acked == 2                                         # the agent's own numbering
    rows = _rows(cshub)
    assert len(rows) == before + 8 and {"error", "stuck"} <= {r["kind"] for r in rows}
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "error"
    assert alerts_seen and alerts_seen[0][0] == "sequence-paused"
    n_alerts = len(alerts_seen)
    assert cs_status.add_events("gc2", [_ev(1, "error", at=T1, to="ERROR"),
                                        _ev(2, "stuck", at=T1, to="NOTREADY")], db=cshub.db) == 2
    assert len(_rows(cshub)) == before + 8 and len(alerts_seen) == n_alerts   # a re-send
    assert cs_status.add_events("gc2", [_ev(3, at=T2)], db=cshub.db) == 3
    assert len(_rows(cshub)) == before + 9
    assert cs_status.add_events("gc2", [], db=cshub.db) == 3


def test_a_restart_with_the_same_clock_second_is_heard(cshub, alerts_seen):
    """The review's probe: one stored event (seq 500), then the reinstalled
    agent's error and stuck at the same second."""
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(500, at=T1)], db=cshub.db)
    acked = cs_status.add_events("gc2", [_ev(1, "error", at=T1, to="ERROR"),
                                         _ev(2, "stuck", at=T1, to="NOTREADY")], db=cshub.db)
    assert acked == 2
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    assert alerts_seen


def test_an_earlier_dated_problem_still_pauses(cshub, alerts_seen):
    """Lane H re-review: problems are deduplicated by the stored rows (seq and
    epoch) only, never by their time: one event dated in the future (a PC
    clock once ahead, the repeated DST hour) must not hide later hard stops."""
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(10, "stuck", at="2026-12-03T10:00:00", to="NOTREADY")],
                         db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    n_alerts = len(alerts_seen)
    cs_status.add_events("gc2", [_ev(11, "error", at="2026-12-02T10:00:00", to="ERROR")],
                         db=cshub.db)
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "error"
    assert len(alerts_seen) == n_alerts + 1


def test_a_future_dated_event_never_hides_a_reinstall(cshub, alerts_seen):
    """The epoch rule compares the stored rows, and ignores an event dated
    more than 10 minutes past the hub's clock when it picks the one to compare."""
    seq_id = _running(cshub)
    cs_status.add_events("gc2", [_ev(20, at="2099-01-01T00:00:00")], db=cshub.db)
    acked = cs_status.add_events("gc2", [_ev(1, at="2099-01-01T00:00:00"),
                                         _ev(2, "error", at=T1, to="ERROR")], db=cshub.db)
    assert acked == 2
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM cs_timeline WHERE instrument_id='gc2' "
                            "AND kind='error'").fetchone()[0] == 1


def test_a_seq_collision_with_a_different_event_always_starts_a_new_epoch(cshub, alerts_seen):
    """Lane H re-review: a reinstalled agent whose clock is more than 10 min
    ahead: its event collides with a stored row of a different event, so a new
    epoch starts whatever its time (the 10-minute cap only picks the event
    compared when nothing collides)."""
    from datetime import datetime, timedelta
    seq_id = _running(cshub)                             # ready() stored seqs 1..5
    ahead = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S")
    before = len(_rows(cshub))
    assert cs_status.add_events("gc2", [_ev(1, "error", at=ahead, to="ERROR")], db=cshub.db) == 1
    rows = _rows(cshub)
    assert len(rows) == before + 1 and rows[-1]["kind"] == "error"
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    assert [a[0] for a in alerts_seen] == ["sequence-paused"]
    assert cs_status.add_events("gc2", [_ev(1, "error", at=ahead, to="ERROR")], db=cshub.db) == 1
    assert len(_rows(cshub)) == before + 1 and len(alerts_seen) == 1     # a re-send
