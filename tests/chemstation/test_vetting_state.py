"""Lane W (spec D19, §23): vetting on and off per GC (``vetting.turn_on`` /
``turn_off``), the ``cs_store.vetting`` data access, the ``vetting_on`` /
``vetting_off`` events, the alerts and the live event. Turning vetting off
approves nothing."""
from __future__ import annotations

import json

import pytest
from lane_h_helpers import cshub, utcnow  # noqa: F401

import cs_status
import cs_store
import live
import store
import vetting


def _alerts(db) -> list:
    with store.connection(db) as conn:
        return [dict(r) for r in conn.execute(
            "SELECT event, title, body, priority, click, instrument_id FROM alert_outbox ORDER BY id")]


def _events(db, kind) -> list:
    return [e for e in store.instrument_events.list(instrument_id="gc2", db=db) if e["kind"] == kind]


def test_off_by_default(cshub):
    st = vetting.status("gc2", db=cshub.db)
    assert st["on"] is False and st["since"] is None and st["waiting"] == 0
    assert cs_store.vetting.get("gc2", db=cshub.db) == {
        "on": False, "since": None, "by": None, "reason": None, "ended_at": None}


def test_turn_on_by_a_person(cshub):
    cursor = live.BUS.cursor()
    now = utcnow()
    assert vetting.turn_on("gc2", by="Ryan C (10.0.0.5)", reason="LEM module stopped",
                           db=cshub.db, now=now) is True
    st = vetting.status("gc2", db=cshub.db)
    assert st["on"] is True and st["since"] == cs_status.iso(now)
    assert st["by"] == "Ryan C (10.0.0.5)" and st["reason"] == "LEM module stopped"
    (ev,) = _events(cshub.db, "vetting_on")
    assert ev["by"] == "Ryan C (10.0.0.5)"
    assert ev["detail"] == {"reason": "LEM module stopped", "since": cs_status.iso(now)}
    (a,) = _alerts(cshub.db)
    assert a["event"] == "vetting-on" and a["priority"] == "high" and a["instrument_id"] == "gc2"
    assert a["title"] == "GC-2: results wait for approval"
    assert a["body"] == "Vetting turned on by Ryan C. New results wait for approval in the hub."
    assert a["click"].endswith("/vetting")
    assert "vetting" in live.BUS.since(cursor)["kinds"]
    # a second turn_on changes nothing and alerts nothing
    assert vetting.turn_on("gc2", by="Someone", reason="again", db=cshub.db) is False
    assert vetting.status("gc2", db=cshub.db)["by"] == "Ryan C (10.0.0.5)"
    assert len(_alerts(cshub.db)) == 1 and len(_events(cshub.db, "vetting_on")) == 1


def test_turn_on_by_the_lem_check_uses_lems_words(cshub):
    vetting.turn_on("gc2", by=vetting.LEM_CHECK_BY, reason="lem-stopped",
                    since="2026-12-01T08:00:00+00:00", db=cshub.db)
    assert vetting.status("gc2", db=cshub.db)["since"] == "2026-12-01T08:00:00.000000+00:00"
    (a,) = _alerts(cshub.db)
    assert a["title"] == "GC-2: LEM isn't reading it"
    assert a["body"] == "New results wait for approval in the hub."


@pytest.mark.parametrize("reason", [None, "", "   ", 7, "x" * 201])
def test_a_person_must_give_a_reason(cshub, reason):
    with pytest.raises(cs_status.BadRequest):
        vetting.turn_on("gc2", by="Ryan C", reason=reason, db=cshub.db)
    assert vetting.status("gc2", db=cshub.db)["on"] is False


def test_unknown_instrument(cshub):
    with pytest.raises(cs_status.NotFound):
        vetting.turn_on("nope", by="Ryan C", reason="x", db=cshub.db)
    with pytest.raises(cs_status.NotFound):
        vetting.turn_off("nope", by="Ryan C", db=cshub.db)


def test_turn_off_approves_nothing(cshub):
    from datetime import timedelta
    vetting.turn_on("gc2", by="Ryan C", reason="LEM down", db=cshub.db,
                    now=utcnow() - timedelta(hours=1))   # its alert an hour ago: this off alerts
    sid = cshub.final_sample("gc2", "40304", "2026-12-01 09:00:00")
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            cs_store.vetting.hold(sid, db=conn)
    rows = store.export_rows.rows_after("gc2", 0, db=cshub.db)
    assert vetting.status("gc2", db=cshub.db)["waiting"] == 1
    now = utcnow()
    assert vetting.turn_off("gc2", by="Ryan C (10.0.0.5)", db=cshub.db, now=now) is True
    st = vetting.status("gc2", db=cshub.db)
    assert st["on"] is False and st["ended_at"] == cs_status.iso(now) and st["waiting"] == 1
    s = store.samples.get(sid, db=cshub.db)
    assert s["vetting_hold"] == 1 and s["vetted_at"] is None
    assert store.samples.is_gated(sid, db=cshub.db) is False
    assert store.export_rows.rows_after("gc2", 0, db=cshub.db) == rows
    (ev,) = _events(cshub.db, "vetting_off")
    assert ev["detail"] == {"waiting": 1}
    a = _alerts(cshub.db)[-1]
    assert a["event"] == "vetting-off" and a["priority"] == "default"
    assert a["title"] == "GC-2: vetting turned off by Ryan C"
    assert a["body"] == "New results go out as usual. 1 result still waits for approval."
    assert vetting.turn_off("gc2", by="Ryan C", db=cshub.db) is False      # already off


def test_waiting_lists_held_unapproved_results_in_injection_order(cshub):
    a = cshub.final_sample("gc2", "B", "2026-12-01 10:00:00")
    b = cshub.final_sample("gc2", "A", "2026-12-01 09:00:00")
    c = cshub.final_sample("gc2", "C", "2026-12-01 11:00:00")
    other = cshub.final_sample("gc1", "D", "2026-12-01 09:30:00")
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            for sid in (a, b, c, other):
                cs_store.vetting.hold(sid, db=conn)
    store.samples.update(c, vetted_at=store.now_iso(), vetted_by="Ryan C", db=cshub.db)
    assert [s["id"] for s in cs_store.vetting.waiting("gc2", db=cshub.db)] == [b, a]
    assert cs_store.vetting.waiting_counts(db=cshub.db) == {"gc2": 2, "gc1": 1}


def test_hold_needs_the_callers_transaction(cshub):
    sid = cshub.final_sample("gc2", "A", "2026-12-01 09:00:00")
    with store.connection(cshub.db) as conn:
        with pytest.raises(RuntimeError):
            cs_store.vetting.hold(sid, db=conn)       # outside write_txn: refused


def test_an_approval_row_round_trips(cshub):
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            aid = cs_store.vetting.add_approval(
                iid="gc2", at=utcnow(), by="Ryan C", comment="Checked against the chart",
                sample_ids=[3, 1, 2], qc_sample_id=1, qc_outcome="fail", qc_overridden=True,
                db=conn)
    got = cs_store.vetting.approval(aid, db=cshub.db)
    assert got["sample_ids"] == [3, 1, 2] and got["qc_overridden"] == 1
    assert got["approved_by"] == "Ryan C" and got["qc_outcome"] == "fail"
    with store.connection(cshub.db) as conn:
        raw = conn.execute("SELECT sample_ids FROM vetting_approvals WHERE id=?", (aid,)).fetchone()[0]
    assert json.loads(raw) == [3, 1, 2]


def test_the_workers_final_hook_refreshes_the_live_count(cshub):
    """hub.note_vetting (chained after the QC judge on every final result):
    a held result shows in /api/live's vetting count at once."""
    import hub
    vetting.reset_live()
    sid = cshub.final_sample("gc2", "40304", "2026-12-01 09:00:00")
    hub.note_vetting(sid, cshub.db)
    assert vetting.live_summary() == {}                       # not held: nothing to refresh
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            cs_store.vetting.hold(sid, db=conn)
    hub.note_vetting(sid, cshub.db)
    assert vetting.live_summary() == {"gc2": {"on": False, "waiting": 1}}
    hub.note_vetting(999999, cshub.db)                        # never raises


def test_a_hand_off_and_its_stickiness_commit_together(cshub, monkeypatch):
    """Review nit: turn_off and the key that keeps the LEM check from turning
    it straight back on are one transaction: if the key can't be written,
    vetting stays on (never off without the key)."""
    import pytest as _pytest
    vetting.turn_on("gc2", by="Ryan C", reason="LEM down", db=cshub.db)
    real = store.settings_kv.set

    def boom(key, value, *, db=None):
        if key.startswith("vetting_off_by_hand:"):
            raise RuntimeError("disk full")
        return real(key, value, db=db)

    monkeypatch.setattr(store.settings_kv, "set", boom)
    with _pytest.raises(RuntimeError):
        vetting.turn_off("gc2", by="Ryan C (10.0.0.5)", db=cshub.db)
    assert vetting.status("gc2", db=cshub.db)["on"] is True
    monkeypatch.setattr(store.settings_kv, "set", real)
    assert vetting.turn_off("gc2", by="Ryan C (10.0.0.5)", db=cshub.db) is True
    assert vetting._suppressed(cshub.db, "gc2") is True
