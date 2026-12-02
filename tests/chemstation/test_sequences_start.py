"""Spec §7 lifecycle: Start runs the checks again and is refused (409 with a
reason) when the first run would be held for anything but waiting-qc, the
agent is silent, ChemStation isn't answering or the GC is busy; otherwise
draft -> starting, a wake request, an event and (after the commit) an alert."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, METHOD, cshub, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences
import store

ROWS = [{"name": "Blank", "kind": "blank"}, {"name": "AF26", "kind": "qc"},
        {"name": "26-1183", "kind": "sample"}]


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert", lambda iid, event, facts, **k: seen.append((event, facts)))
    return seen


def _refusal(cshub):
    with pytest.raises(cs_status.Refused) as exc:
        sequences.start("gc2", by="Ryan", db=cshub.db, now=utcnow())
    return exc.value.reason


def test_no_draft(cshub):
    assert _refusal(cshub) == "no-draft"


def test_start(cshub, alerts_seen):
    cshub.ready()
    d = sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    v = sequences.start("gc2", by="Ryan (10.0.0.5)", db=cshub.db, now=utcnow())
    assert v["sequence"]["id"] == d["sequence"]["id"] and v["sequence"]["state"] == "starting"
    assert v["sequence"]["started_at"] and v["sequence"]["first_ask_at"] is None
    assert [r["vial"] for r in v["runs"]] == [1, 2, 3]
    assert [r["method"] for r in v["runs"]] == [METHOD] * 3
    reqs = cs_store.requests.list_for("gc2", db=cshub.db)
    assert [r["op"] for r in reqs] == ["wake"] and reqs[0]["state"] == "pending"
    kinds = [e["kind"] for e in store.instrument_events.list("gc2", db=cshub.db)]
    assert "sequence_started" in kinds
    assert alerts_seen[0][0] == "sequence-started" and alerts_seen[0][1]["runs"] == 3


def test_one_active_sequence_per_gc(cshub):
    cshub.ready()
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    sequences.start("gc2", by="Ryan", db=cshub.db, now=utcnow())
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "busy"


def test_failed_checks(cshub):
    cshub.ready()
    cs_store.inventory.replace("gc2", ["OTHER.M"], seen_at=store.now_iso(), db=cshub.db)
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "check"


def test_agent_offline(cshub):
    cshub.ready()
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'",
                     (store._ts(utcnow() - timedelta(minutes=10)),))
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "agent-offline"


@pytest.mark.parametrize("block,reason", [(dict(OK_BLOCK, bridge="no-chemstation"), "bridge"),
                                          (dict(OK_BLOCK, method_on=1), "gc-busy"),
                                          (dict(OK_BLOCK, sequence_on=1), "gc-busy")])
def test_chemstation_not_ready(cshub, block, reason):
    cshub.ready()
    cshub.heartbeat(block=block)
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == reason


def test_control_off(cshub):
    cshub.ready()
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    sequences.save_draft("gc2", runs=ROWS, method=METHOD, by="Ryan", db=cshub.db)
    assert _refusal(cshub) == "control-off"


def test_qc_only_with_a_sample_first(cshub):
    """Plan §3.9 (a QC before every sample): the start's re-check refuses a
    sample with no QC before it before the gate is asked."""
    cshub.ready()
    cs_store.cs_instrument.start_qc_only("gc2", by="t", reason="test", at=store.now_iso(), db=cshub.db)
    sequences.save_draft("gc2", runs=[{"name": "26-1183", "kind": "sample"}], method=METHOD,
                         by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.Refused) as exc:
        sequences.start("gc2", by="Ryan", db=cshub.db, now=utcnow())
    assert exc.value.reason == "check" and "QC before the first sample" in exc.value.message
    assert cs_store.sequences.draft_for("gc2", db=cshub.db) is not None


def test_the_trial_lets_a_blank_through(cshub):
    cshub.ready()
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    cs_store.cs_instrument.set_trial("gc2", store._ts(utcnow() + timedelta(minutes=30)), "Ryan",
                                     db=cshub.db)
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank"}], method=METHOD,
                         by="Ryan", db=cshub.db)
    assert sequences.start("gc2", by="Ryan", db=cshub.db, now=utcnow())["sequence"]["state"] == "starting"
