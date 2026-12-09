"""v10.5.2 alerts: cheerful "Way to go!" completion, 25%/50%/75% progress
milestones for sequences with > 10 samples, and hourly "happily chugging away"
check-ins while a sequence is actively running."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from lane_h_helpers import METHOD, OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

import alerts
import cs_status
import cs_store
import qc_check
import sequences
import store


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)
    monkeypatch.setattr(sequences, "_notify", lambda level, msg: None)


def _outbox(db, event=None):
    with store.connection(db) as conn:
        if event is None:
            return [dict(r) for r in conn.execute("SELECT * FROM alert_outbox ORDER BY id")]
        return [dict(r) for r in conn.execute(
            "SELECT * FROM alert_outbox WHERE event=? ORDER BY id", (event,))]


def _set_agent_seen(db, at: datetime, *, iid: str = "gc2", block=OK_BLOCK):
    with store.connection(db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id=?", (store._ts(at), iid))
    if block is not None:
        cs_store.agent_cs.record(iid, cs_status.clean_block(block), cs_status.iso(at), db=db)


def _sample_rows(n_samples: int, *, with_blank_qc: bool = False) -> list[dict]:
    rows: list[dict] = []
    vial = 1
    if with_blank_qc:
        rows.append({"name": "Blank", "kind": "blank", "vial": 1})
        rows.append({"name": "AF26", "kind": "qc", "vial": 2})
        vial = 3
    for i in range(n_samples):
        rows.append({"name": f"26-{4400 + i}", "kind": "sample", "vial": vial + i})
    return rows


def _finish_run(db, run_id: int, df: str, *, at: datetime):
    cs_store.runs.update(run_id, state="running", attempt=1, data_file=df,
                         started_at=cs_status.iso(at - timedelta(minutes=15)), db=db)
    code, body = sequences.report_run(
        "gc2", run_id,
        {"state": "ended", "at": cs_status.iso(at), "data_file": df,
         "error": None, "status_after": None, "offline": False},
        db=db, now=at,
    )
    assert code == 200 and body["run_state"] == "ended"


# ── cheerful completion ("Way to go!") ───────────────────────────────────────

def test_sequence_finished_has_way_to_go_and_dedupes(cshub):
    cshub.ready()
    t0 = utcnow()
    seq_id, (r1, r2) = make_sequence(cshub.db, [
        {"name": "Blank", "kind": "blank", "vial": 1},
        {"name": "26-4401", "kind": "sample", "vial": 3},
    ])
    _finish_run(cshub.db, r1, "GC2_R000001", at=t0)
    _finish_run(cshub.db, r2, "GC2_R000002", at=t0 + timedelta(minutes=20))
    rows = _outbox(cshub.db, "sequence-finished")
    assert len(rows) == 1
    assert rows[0]["dedupe_key"] == f"sequence-finished:{seq_id}"
    assert "2 runs" in rows[0]["title"]
    assert "Way to go!" in rows[0]["body"]
    assert "26-4401" not in rows[0]["title"] + rows[0]["body"]
    # Running tick afterward never duplicates the completion alert
    sequences.tick(db=cshub.db, now=t0 + timedelta(minutes=21))
    assert len(_outbox(cshub.db, "sequence-finished")) == 1


def test_resolve_run_finish_includes_run_count_and_dedupes(cshub):
    cshub.ready()
    t0 = utcnow()
    seq_id, (r1, r2) = make_sequence(cshub.db, [
        {"name": "Blank", "kind": "blank", "vial": 1},
        {"name": "26-4401", "kind": "sample", "vial": 3},
    ])
    _finish_run(cshub.db, r1, "GC2_R000001", at=t0)
    cs_store.runs.update(r2, state="failed", attempt=1, data_file="GC2_R000002", db=cshub.db)
    sequences.resolve_run(seq_id, r2, action="skip", by="Ryan", db=cshub.db)
    rows = _outbox(cshub.db, "sequence-finished")
    assert len(rows) == 1
    assert rows[0]["dedupe_key"] == f"sequence-finished:{seq_id}"
    assert "1 run" in rows[0]["title"]
    assert "Way to go! 1 run is in the books" in rows[0]["body"]


# ── 25% / 50% / 75% progress milestones (> 10 samples) ───────────────────────

def test_ten_or_fewer_samples_never_fires_progress_milestones(cshub):
    """10 samples (+ blank + QC = 12 runs total) is NOT > 10 samples."""
    cshub.ready()
    t0 = utcnow()
    seq_id, ids = make_sequence(cshub.db, _sample_rows(10, with_blank_qc=True))
    # Give the QC run a passing verdict so the sequence settles when the last sample ends
    qc_sid = cshub.final_sample("gc2", "AF26", "2026-12-09 10:00:00")
    cs_store.runs.update(ids[1], sample_id=qc_sid, db=cshub.db)
    cs_store.verdicts.add(
        sample_id=qc_sid, revision=1, instrument_id="gc2", run_id=ids[1],
        qc_name="AF26", injection_dt="2026-12-09 10:00:00", at=cs_status.iso(t0),
        outcome="pass", reason="ok", cuts=[{"test": "IBP", "ok": True}],
        limits={}, first=True, db=cshub.db,
    )
    # Mark blank + QC + 9 of 10 samples ended (11/12 = 91%)
    for idx, rid in enumerate(ids[:-1]):
        _finish_run(cshub.db, rid, f"GC2_R00{idx + 1:04d}", at=t0 + timedelta(minutes=15 * (idx + 1)))
    assert _outbox(cshub.db, "sequence-progress") == []
    # Finishing last run sends sequence-finished, still zero progress alerts
    _finish_run(cshub.db, ids[-1], "GC2_R000099", at=t0 + timedelta(minutes=200))
    assert _outbox(cshub.db, "sequence-progress") == []
    assert len(_outbox(cshub.db, "sequence-finished")) == 1


def test_over_ten_samples_fires_25_50_75_once_each_and_not_100(cshub):
    """12 samples (12 runs total): crosses 25% at 3/12, 50% at 6/12, 75% at 9/12,
    and finishes with sequence-finished at 12/12 (no 100% progress alert)."""
    cshub.ready()
    t0 = utcnow()
    seq_id, ids = make_sequence(cshub.db, _sample_rows(12))
    for idx, rid in enumerate(ids):
        _finish_run(cshub.db, rid, f"GC2_R00{idx + 1:04d}", at=t0 + timedelta(minutes=15 * (idx + 1)))

    prog = _outbox(cshub.db, "sequence-progress")
    assert len(prog) == 3
    assert [r["dedupe_key"] for r in prog] == [
        f"seq-update:gc2:{seq_id}:m:25",
        f"seq-update:gc2:{seq_id}:m:50",
        f"seq-update:gc2:{seq_id}:m:75",
    ]
    assert prog[0]["title"] == "GC-2: 25% done (3/12)"
    assert "great start" in prog[0]["body"]
    assert prog[1]["title"] == "GC-2: halfway there (6/12)"
    assert "halfway mark" in prog[1]["body"]
    assert prog[2]["title"] == "GC-2: 75% done (9/12)"
    assert "home stretch" in prog[2]["body"]
    for row in prog:
        assert "26-44" not in row["title"] + row["body"]

    fin = _outbox(cshub.db, "sequence-finished")
    assert len(fin) == 1
    assert "Way to go! All 12 runs" in fin[0]["body"]


def test_eleven_samples_with_blank_and_qc_crosses_milestones(cshub):
    """11 samples (> 10) + blank + QC = 13 runs total: 25% at 4/13 (30%),
    50% at 7/13 (53%), 75% at 10/13 (76%)."""
    cshub.ready()
    t0 = utcnow()
    seq_id, ids = make_sequence(cshub.db, _sample_rows(11, with_blank_qc=True))
    for idx, rid in enumerate(ids[:-1]):
        _finish_run(cshub.db, rid, f"GC2_R00{idx + 1:04d}", at=t0 + timedelta(minutes=15 * (idx + 1)))
    prog = _outbox(cshub.db, "sequence-progress")
    assert [r["title"] for r in prog] == [
        "GC-2: 25% done (4/13)",
        "GC-2: halfway there (7/13)",
        "GC-2: 75% done (10/13)",
    ]


def test_jumping_over_milestones_fires_only_highest_and_never_backwards(cshub):
    """If several runs are already ended and a report pushes straight past 50%,
    only 50% fires (no 25% backfill). Adding more runs later never fires 25%."""
    cshub.ready()
    t0 = utcnow()
    seq_id, ids = make_sequence(cshub.db, _sample_rows(20))
    # Pre-mark first 10 runs ended (e.g., reconciled/seeded before report)
    for idx in range(10):
        cs_store.runs.update(ids[idx], state="ended", attempt=1, data_file=f"GC2_R00{idx + 1:04d}",
                             db=cshub.db)
    # 11th run ends -> 11/20 = 55% -> fires ONLY 50% (not 25%)
    _finish_run(cshub.db, ids[10], "GC2_R000011", at=t0 + timedelta(minutes=30))
    prog = _outbox(cshub.db, "sequence-progress")
    assert len(prog) == 1
    assert prog[0]["dedupe_key"] == f"seq-update:gc2:{seq_id}:m:50"

    # Append 20 more samples (now 11/40 = 27.5%); ending 12th run (12/40 = 30%) must NOT fire 25%
    extra = [{"name": f"26-{4500 + i}", "kind": "sample", "vial": 30 + i, "vial_pinned": 0,
              "method": None, "batch_id": None, "added_in_qc_only": 0, "note": None}
             for i in range(20)]
    cs_store.runs.insert(seq_id, extra, at_position=21, db=cshub.db)
    _finish_run(cshub.db, ids[11], "GC2_R000012", at=t0 + timedelta(minutes=45))
    assert len(_outbox(cshub.db, "sequence-progress")) == 1


def test_milestones_suppressed_while_paused_or_qc_only(cshub):
    cshub.ready()
    t0 = utcnow()
    seq_id, ids = make_sequence(cshub.db, _sample_rows(12))
    qc_check.start_qc_only("gc2", by="Ryan", reason="test", db=cshub.db)
    for idx in range(3):
        _finish_run(cshub.db, ids[idx], f"GC2_R00{idx + 1:04d}", at=t0 + timedelta(minutes=15 * (idx + 1)))
    assert _outbox(cshub.db, "sequence-progress") == []


# ── hourly "happily chugging away" heartbeat ─────────────────────────────────

def _make_running_sequence(cshub, t0: datetime, n_samples: int = 20, *, done: int = 2):
    """Start a running sequence at ``t0`` with ``done`` ended runs and run ``done``
    currently running."""
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, _sample_rows(n_samples))
    cs_store.sequences.update(seq_id, started_at=cs_status.iso(t0),
                              first_ask_at=cs_status.iso(t0), db=cshub.db)
    for idx in range(done):
        cs_store.runs.update(
            ids[idx], state="ended", attempt=1, data_file=f"GC2_R00{idx + 1:04d}",
            started_at=cs_status.iso(t0 + timedelta(minutes=15 * idx)),
            ended_at=cs_status.iso(t0 + timedelta(minutes=15 * (idx + 1))),
            db=cshub.db,
        )
    cs_store.runs.update(
        ids[done], state="running", attempt=1, data_file=f"GC2_R00{done + 1:04d}",
        started_at=cs_status.iso(t0 + timedelta(minutes=15 * done)),
        db=cshub.db,
    )
    return seq_id, ids


def test_hourly_heartbeat_fires_every_hour_with_chugging_copy(cshub):
    t0 = utcnow()
    seq_id, ids = _make_running_sequence(cshub, t0, n_samples=20, done=3)
    in_flight = {"id": ids[3], "state": "running"}

    # At 59 minutes: too soon
    t59 = t0 + timedelta(minutes=59)
    _set_agent_seen(cshub.db, t59, block=dict(OK_BLOCK, run=in_flight))
    out = sequences.tick(db=cshub.db, now=t59)
    assert out["heartbeats"] == 0
    assert _outbox(cshub.db, "sequence-heartbeat") == []

    # At 60 minutes: fires once with "happily chugging away (3/20)"
    t60 = t0 + timedelta(minutes=60)
    _set_agent_seen(cshub.db, t60, block=dict(OK_BLOCK, run=in_flight))
    out = sequences.tick(db=cshub.db, now=t60)
    assert out["heartbeats"] == 1
    hbs = _outbox(cshub.db, "sequence-heartbeat")
    assert len(hbs) == 1
    assert hbs[0]["title"] == "GC-2: running smoothly (3/20)"
    assert hbs[0]["body"].startswith("GC-2 is happily chugging away (3/20)")

    # Repeated ticks inside the next hour never double-fire
    t90 = t0 + timedelta(minutes=90)
    _set_agent_seen(cshub.db, t90, block=dict(OK_BLOCK, run=in_flight))
    assert sequences.tick(db=cshub.db, now=t90)["heartbeats"] == 0
    assert len(_outbox(cshub.db, "sequence-heartbeat")) == 1

    # At 120 minutes: fires second hourly check-in
    t120 = t0 + timedelta(minutes=120)
    _set_agent_seen(cshub.db, t120, block=dict(OK_BLOCK, run=in_flight))
    assert sequences.tick(db=cshub.db, now=t120)["heartbeats"] == 1
    assert len(_outbox(cshub.db, "sequence-heartbeat")) == 2


def test_heartbeat_suppressed_when_paused_qc_only_offline_or_cs_down(cshub):
    t0 = utcnow()
    seq_id, ids = _make_running_sequence(cshub, t0, n_samples=10, done=2)
    in_flight = {"id": ids[2], "state": "running"}
    t65 = t0 + timedelta(minutes=65)

    # 1. Agent offline (last_seen still at t0, 65 min stale)
    sequences.tick(db=cshub.db, now=t65)
    assert _outbox(cshub.db, "sequence-heartbeat") == []

    # 2. Agent online, but ChemStation down
    _set_agent_seen(cshub.db, t65, block=dict(OK_BLOCK, bridge="no-chemstation"))
    sequences.tick(db=cshub.db, now=t65)
    assert _outbox(cshub.db, "sequence-heartbeat") == []

    # 3. Sequence paused
    _set_agent_seen(cshub.db, t65, block=dict(OK_BLOCK, run=in_flight))
    cs_store.sequences.update(seq_id, state="paused", paused_at=cs_status.iso(t65), db=cshub.db)
    sequences.tick(db=cshub.db, now=t65)
    assert _outbox(cshub.db, "sequence-heartbeat") == []

    # 4. QC-only active
    cs_store.sequences.update(seq_id, state="running", paused_at=None, db=cshub.db)
    qc_check.start_qc_only("gc2", by="Ryan", reason="test", db=cshub.db)
    sequences.tick(db=cshub.db, now=t65)
    assert _outbox(cshub.db, "sequence-heartbeat") == []


def test_heartbeat_suppressed_when_held_waiting_for_qc_verdict(cshub):
    """If the sequence is held waiting on a QC verdict, it is NOT running smoothly."""
    t0 = utcnow()
    cshub.ready()
    seq_id, (qc, s1, s2) = make_sequence(cshub.db, [
        {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-4401", "kind": "sample", "vial": 3},
        {"name": "26-4402", "kind": "sample", "vial": 4},
    ])
    cs_store.sequences.update(seq_id, started_at=cs_status.iso(t0),
                              first_ask_at=cs_status.iso(t0), db=cshub.db)
    cs_store.runs.update(qc, state="ended", attempt=1, data_file="GC2_R000001",
                         ended_at=cs_status.iso(t0 + timedelta(minutes=15)), db=cshub.db)
    t65 = t0 + timedelta(minutes=65)
    _set_agent_seen(cshub.db, t65, block=OK_BLOCK)
    sequences.tick(db=cshub.db, now=t65)
    assert _outbox(cshub.db, "sequence-heartbeat") == []


def test_heartbeat_skips_when_last_run_finishes_within_five_minutes(cshub):
    """Avoid sending 'chugging away (9/10)' right before 'sequence finished'."""
    t0 = utcnow()
    seq_id, ids = _make_running_sequence(cshub, t0, n_samples=10, done=9)
    # Default cycle is 20 min; start last run 18 min before t60 -> 2 min left (<= 5 min)
    t60 = t0 + timedelta(minutes=60)
    cs_store.runs.update(ids[9], started_at=cs_status.iso(t60 - timedelta(minutes=18)), db=cshub.db)
    _set_agent_seen(cshub.db, t60, block=dict(OK_BLOCK, run={"id": ids[9], "state": "running"}))
    assert sequences.tick(db=cshub.db, now=t60)["heartbeats"] == 0
    assert _outbox(cshub.db, "sequence-heartbeat") == []


def test_heartbeat_waits_one_hour_after_resume(cshub):
    t0 = utcnow() - timedelta(hours=2)
    seq_id, ids = _make_running_sequence(cshub, t0, n_samples=10, done=2)
    in_flight = {"id": ids[2], "state": "running"}
    # Pause and resume right now (utcnow)
    cs_store.sequences.update(seq_id, state="paused", paused_at=cs_status.iso(t0 + timedelta(minutes=30)),
                              db=cshub.db)
    sequences.resume(seq_id, by="Ryan", db=cshub.db)

    # 30 min after resume: still too soon despite started_at being > 2h ago
    t_soon = utcnow() + timedelta(minutes=30)
    _set_agent_seen(cshub.db, t_soon, block=dict(OK_BLOCK, run=in_flight))
    assert sequences.tick(db=cshub.db, now=t_soon)["heartbeats"] == 0

    # 61 min after resume: fires
    t_due = utcnow() + timedelta(minutes=61)
    _set_agent_seen(cshub.db, t_due, block=dict(OK_BLOCK, run=in_flight))
    assert sequences.tick(db=cshub.db, now=t_due)["heartbeats"] == 1


def test_milestone_resets_heartbeat_quiet_window_when_enabled(cshub):
    """A 25% milestone at T+45m delays the hourly check-in until T+105m so the
    user isn't double-pinged 15 minutes later."""
    t0 = utcnow()
    seq_id, ids = _make_running_sequence(cshub, t0, n_samples=12, done=2)
    in_flight = {"id": ids[3], "state": "running"}

    # At T+45m, 3rd run ends -> 25% milestone fires
    t45 = t0 + timedelta(minutes=45)
    _finish_run(cshub.db, ids[2], "GC2_R000003", at=t45)
    cs_store.runs.update(ids[3], state="running", attempt=1, data_file="GC2_R000004",
                         started_at=cs_status.iso(t45), db=cshub.db)
    assert len(_outbox(cshub.db, "sequence-progress")) == 1

    # At T+60m (only 15m after milestone): heartbeat waits
    t60 = t0 + timedelta(minutes=60)
    _set_agent_seen(cshub.db, t60, block=dict(OK_BLOCK, run=in_flight))
    assert sequences.tick(db=cshub.db, now=t60)["heartbeats"] == 0

    # At T+105m (60m after milestone): heartbeat fires!
    t105 = t0 + timedelta(minutes=105)
    _set_agent_seen(cshub.db, t105, block=dict(OK_BLOCK, run=in_flight))
    assert sequences.tick(db=cshub.db, now=t105)["heartbeats"] == 1
    hbs = _outbox(cshub.db, "sequence-heartbeat")
    assert len(hbs) == 1 and hbs[0]["title"] == "GC-2: running smoothly (3/12)"


def test_muted_milestone_does_not_delay_hourly_heartbeat(cshub):
    """If the user turned off sequence-progress in Settings → Alerts, a muted
    25% milestone at T+45m does NOT push back the hourly heartbeat at T+60m."""
    t0 = utcnow()
    seq_id, ids = _make_running_sequence(cshub, t0, n_samples=12, done=2)
    in_flight = {"id": ids[3], "state": "running"}
    alerts.save_settings({"events": {"sequence-progress": False}}, by="Ryan", db=cshub.db)

    t45 = t0 + timedelta(minutes=45)
    _finish_run(cshub.db, ids[2], "GC2_R000003", at=t45)
    cs_store.runs.update(ids[3], state="running", attempt=1, data_file="GC2_R000004",
                         started_at=cs_status.iso(t45), db=cshub.db)
    prog = _outbox(cshub.db, "sequence-progress")
    assert len(prog) == 1 and prog[0]["state"] == "failed" and prog[0]["error"] == alerts.TURNED_OFF

    # At T+60m: heartbeat fires right on schedule
    t60 = t0 + timedelta(minutes=60)
    _set_agent_seen(cshub.db, t60, block=dict(OK_BLOCK, run=in_flight))
    assert sequences.tick(db=cshub.db, now=t60)["heartbeats"] == 1
    hbs = _outbox(cshub.db, "sequence-heartbeat")
    assert len(hbs) == 1 and hbs[0]["state"] == "pending"


def test_muted_heartbeat_does_not_spam_outbox_every_tick(cshub):
    """When sequence-heartbeat is switched off, repeated ticks inside the same
    hour do not write extra rows, and milestones keep working."""
    t0 = utcnow()
    seq_id, ids = _make_running_sequence(cshub, t0, n_samples=12, done=2)
    in_flight = {"id": ids[2], "state": "running"}
    alerts.save_settings({"events": {"sequence-heartbeat": False}}, by="Ryan", db=cshub.db)

    for mins in (60, 61, 62, 75):
        t = t0 + timedelta(minutes=mins)
        _set_agent_seen(cshub.db, t, block=dict(OK_BLOCK, run=in_flight))
        sequences.tick(db=cshub.db, now=t)
    hbs = _outbox(cshub.db, "sequence-heartbeat")
    assert len(hbs) == 1 and hbs[0]["state"] == "failed" and hbs[0]["error"] == alerts.TURNED_OFF

    # Milestones still fire normally while heartbeat is muted
    _finish_run(cshub.db, ids[2], "GC2_R000003", at=t0 + timedelta(minutes=80))
    prog = _outbox(cshub.db, "sequence-progress")
    assert len(prog) == 1 and prog[0]["state"] == "pending"
