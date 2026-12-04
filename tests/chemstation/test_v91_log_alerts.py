"""v9.1 (spec §24): a GC whose agent reads ChemStation's log runs ChemStation's
own sequences, not the hub's, so its ``stuck``, ``error`` and ``cs-closed``
events alert by themselves (one alert per event); a hub sequence's problems
still pause it and alert as before (spec §10). No Lab IDs in the words."""
from __future__ import annotations

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence  # noqa: F401

import alerts_text
import cs_status
import cs_store
import store

LOG_BLOCK = dict(OK_BLOCK, service="log", cp_status=None, detail=None)


@pytest.fixture()
def seen(monkeypatch):
    out = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: out.append((iid, event, facts,
                                                                   k.get("dedupe_key"))))
    return out


def _ev(seq, kind, to=None, detail=None):
    return {"seq": seq, "at": "2026-12-03T10:00:00", "kind": kind, "from": None, "to": to,
            "method": "SIMDISTB.M", "data_file": "S0001.D", "detail": detail}


def _log_gc(cshub, block=LOG_BLOCK):
    cshub.heartbeat("gc2", block=block)


STUCK = _ev(5, "stuck", "PRERUN", "PRERUN for over 10 min during a sequence (vial 96)")


def test_stuck_during_chemstation_s_sequence_alerts(cshub, seen):
    _log_gc(cshub)
    cs_status.add_events("gc2", [_ev(4, "state", "PRERUN"), STUCK], db=cshub.db)
    assert seen == [("gc2", "gc-stuck", {"instrument": "GC-2", "state": "PRERUN", "minutes": 10,
                                         "vial": 96}, "cs-log:gc2:5")]


def test_one_alert_per_event(cshub, seen):
    _log_gc(cshub)
    cs_status.add_events("gc2", [STUCK], db=cshub.db)
    cs_status.add_events("gc2", [STUCK], db=cshub.db)                    # re-sent
    assert len(seen) == 1


@pytest.mark.parametrize("ev,event", [
    (_ev(6, "error", "ERROR", "ChemStation in ERROR for over 1 min"), "gc-error"),
    (_ev(7, "cs-closed", None, "ChemStation closed unexpectedly"), "cs-closed-unexpectedly"),
    (_ev(8, "cs-closed", None, "ChemStation closed unexpectedly (its last log line was at "
                               "10:33:44)"), "cs-closed-unexpectedly"),
    (_ev(9, "cs-closed", None, "ChemStation was closed"), "cs-closed"),
    (_ev(10, "cs-closed", None, "ChemStation crashed"), "cs-crashed")])
def test_errors_and_closes(cshub, seen, ev, event):
    _log_gc(cshub)
    cs_status.add_events("gc2", [ev], db=cshub.db)
    assert [s[1] for s in seen] == [event]


def test_states_and_methods_never_alert(cshub, seen):
    _log_gc(cshub)
    cs_status.add_events("gc2", [_ev(1, "state", "RUN"), _ev(2, "method-loaded")], db=cshub.db)
    assert seen == []


def test_a_dde_bridge_s_events_keep_the_v9_0_rule(cshub, seen):
    """Without the log (the DDE bridge, locked anyway): no hub sequence, no alert."""
    _log_gc(cshub, block=OK_BLOCK)
    cs_status.add_events("gc2", [STUCK], db=cshub.db)
    assert seen == []


def test_a_leftover_hub_sequence_never_silences_the_log(cshub, seen):
    """Review item 3: control is locked, so a hub sequence can't run; one left
    running (v9.0.0) is paused as before, but the log's problem alerts through
    the log path, never as "sequence paused"."""
    _log_gc(cshub)
    cshub.ready()
    seq_id, (r1, _r2) = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3},
                                                 {"name": "26-1184", "kind": "sample", "vial": 4}])
    cs_store.runs.update(r1, state="running", attempt=1, data_file="GC2_R000001",
                         started_at=store.now_iso(), db=cshub.db)
    _log_gc(cshub)
    cs_status.add_events("gc2", [STUCK], db=cshub.db)
    assert [s[1] for s in seen] == ["gc-stuck"]
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"


def test_a_dde_block_with_a_hub_sequence_keeps_the_v9_0_alert(cshub, seen):
    cshub.ready()
    seq_id, (r1, _r2) = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3},
                                                 {"name": "26-1184", "kind": "sample", "vial": 4}])
    cs_store.runs.update(r1, state="running", attempt=1, data_file="GC2_R000001",
                         started_at=store.now_iso(), db=cshub.db)
    cs_status.add_events("gc2", [STUCK], db=cshub.db)
    assert [s[1] for s in seen] == ["sequence-paused"]


def test_the_queued_alert_carries_the_words(cshub, monkeypatch):
    import alerts
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)
    _log_gc(cshub)
    cs_status.add_events("gc2", [STUCK], db=cshub.db)
    with store.connection(cshub.db) as conn:
        rows = conn.execute("SELECT event, title, body, priority FROM alert_outbox").fetchall()
    assert [tuple(r) for r in rows] == [(
        "gc-stuck", "GC-2: stuck in PRERUN",
        "ChemStation has been in PRERUN for over 10 min during its sequence, at vial 96. "
        "Check the GC.", "urgent")]


# ── the words (alerts_text) ─────────────────────────────────────────────────

@pytest.mark.parametrize("event,facts,want", [
    ("gc-stuck", {"instrument": "GC-2", "state": "NOTREADY", "minutes": 15},
     ("GC-2: stuck in NOTREADY",
      "ChemStation has been in NOTREADY for over 15 min during its sequence. Check the GC.",
      "urgent")),
    ("gc-stuck", {"instrument": "GC-2"},
     ("GC-2: stuck", "ChemStation is stuck during its sequence. Check the GC.", "urgent")),
    ("gc-error", {"instrument": "GC-2", "state": "ERROR"},
     ("GC-2: ChemStation shows an error",
      "ChemStation has been in ERROR for over a minute. Check the GC.", "urgent")),
    ("cs-closed-unexpectedly", {"instrument": "GC-2"},
     ("GC-2: ChemStation closed unexpectedly",
      "Nothing runs on GC-2 until someone opens ChemStation again.", "urgent")),
    ("cs-crashed", {"instrument": "GC-2"},
     ("GC-2: ChemStation crashed",
      "Windows recorded a ChemStation crash. Nothing runs on GC-2 until someone opens "
      "ChemStation again.", "urgent")),
    ("cs-closed", {"instrument": "GC-2"},
     ("GC-2: ChemStation was closed",
      "Nothing runs on GC-2 until someone opens ChemStation again.", "default")),
])
def test_the_words(event, facts, want):
    assert alerts_text.compose(event, facts) == want



def test_hostile_facts_are_covered_for_the_new_events():
    """tests/chemstation/test_alerts_text.py runs its hostile facts (a Lab ID, a
    customer) through every event in alerts_text.EVENTS, these included."""
    for event in ("gc-stuck", "gc-error", "cs-closed-unexpectedly", "cs-closed", "cs-crashed"):
        assert event in alerts_text.EVENTS


# ── a run aborted by an instrument error (the log's error events) ──────────

ABORT = _ev(20, "error", "PRERUN",
            "A run was stopped by an instrument error (vial 37); the sequence stopped")


def test_an_aborted_run_alerts_with_its_vial(cshub, seen):
    _log_gc(cshub)
    cs_status.add_events("gc2", [ABORT], db=cshub.db)
    assert seen == [("gc2", "run-aborted", {"instrument": "GC-2", "reason_code":
                                            "instrument-error-stopped", "vial": 37},
                     "cs-log:gc2:20")]


def test_an_aborted_run_without_a_sequence(cshub, seen):
    _log_gc(cshub)
    cs_status.add_events("gc2", [_ev(21, "error", "RUN",
                                     "A run was stopped by an instrument error")], db=cshub.db)
    assert seen[0][1:3] == ("run-aborted", {"instrument": "GC-2", "reason_code": "instrument-error"})


def test_a_run_stopped_at_the_pc_is_kept_but_not_alerted(cshub, seen):
    _log_gc(cshub)
    cs_status.add_events("gc2", [_ev(22, "error", "PRERUN", "A run was stopped at the PC (vial 16); "
                                                            "the sequence stopped")], db=cshub.db)
    assert seen == []
    assert [e["detail"] for e in cs_store.timeline.list_for("gc2", db=cshub.db)
            if e["kind"] == "error"] == ["A run was stopped at the PC (vial 16); the sequence stopped"]


@pytest.mark.parametrize("facts,want", [
    ({"instrument": "GC-2", "reason_code": "instrument-error-stopped", "vial": 37},
     ("GC-2: a run was stopped by an instrument error",
      "Vial 37 was stopped by an instrument error. The sequence stopped. Check the GC.")),
    ({"instrument": "GC-2", "reason_code": "instrument-error"},
     ("GC-2: a run was stopped by an instrument error",
      "A run was stopped by an instrument error. Check the GC.")),
])
def test_the_abort_words(facts, want):
    assert alerts_text.compose("run-aborted", facts) == want + ("urgent",)


def test_the_error_state_words_are_their_own():
    """Review item 6: two alerts, two switches."""
    assert alerts_text.compose("gc-error", {"instrument": "GC-2", "reason_code": "instrument-error",
                                            "vial": 3})[:2] == (
        "GC-2: ChemStation shows an error",
        "ChemStation has been in ERROR for over a minute. Check the GC.")


def test_each_alert_has_its_own_switch(cshub, monkeypatch):
    import alerts
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)
    alerts.save_settings({"events": {"gc-error": False}}, by="Ryan", db=cshub.db)
    assert alerts.settings(db=cshub.db)["events"]["run-aborted"] is True       # default on
    _log_gc(cshub)
    cs_status.add_events("gc2", [ABORT, _ev(30, "error", "ERROR",
                                            "ChemStation in ERROR for over 1 min")], db=cshub.db)
    with store.connection(cshub.db) as conn:
        rows = dict(conn.execute("SELECT event, state FROM alert_outbox").fetchall())
    assert rows["run-aborted"] != "failed" and rows["gc-error"] == "failed"
