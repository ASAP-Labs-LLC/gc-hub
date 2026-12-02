"""Spec §5, §10, contract §5 /next: the first ask makes the sequence running;
a go marks the run starting with attempt + 1 and its data file in the same
transaction; two concurrent asks never both get a go; a restarted ask pauses;
draft/cancelled/finished stop; a lost go is re-sent; a bad run is refused."""
from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import sequences

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1183", "kind": "sample", "vial": 3}]


@pytest.fixture()
def alerts_seen(monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, event, facts, **k: seen.append((event, facts, k.get("dedupe_key"))))
    return seen


def _ask(cshub, seq_id, *, iid="gc2", restarted=False, status=None, now=None):
    return sequences.next_for_agent(iid, seq_id, restarted=restarted, status=status, db=cshub.db,
                                    now=now or utcnow())


def test_unknown_or_foreign_sequence_is_404(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    assert _ask(cshub, 999999)[0] == 404
    assert _ask(cshub, seq_id, iid="gc1")[0] == 404


def test_the_first_ask_goes_and_marks_the_run(cshub):
    cshub.ready()
    seq_id, (blank, _qc, _s) = make_sequence(cshub.db, ROWS, state="starting", first_ask=False)
    code, body = _ask(cshub, seq_id)
    assert code == 200 and body["decision"] == "go" and body["reason"] == "go"
    assert body["run"] == {"id": blank, "vial": 1, "name": "Blank", "kind": "blank",
                           "method": "SIMDISTB.M", "data_file": f"GC2_R{blank:06d}",
                           "instrument_name": "GC-2"}
    run = cs_store.runs.get(blank, db=cshub.db)
    assert run["state"] == "starting" and run["attempt"] == 1 and run["data_file"] == f"GC2_R{blank:06d}"
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "running" and seq["first_ask_at"]


def test_a_run_in_flight_holds(cshub):
    cshub.ready()
    seq_id, (blank, _qc, _s) = make_sequence(cshub.db, ROWS)
    _ask(cshub, seq_id)
    code, body = _ask(cshub, seq_id, status=dict(OK_BLOCK, run={"id": blank, "state": "starting"}))
    assert (body["decision"], body["reason"], body["run"]) == ("hold", "run-in-progress", None)


def test_a_lost_go_is_sent_again_after_15_seconds(cshub):
    cshub.ready()
    seq_id, (blank, _qc, _s) = make_sequence(cshub.db, ROWS)
    t = utcnow()
    first = _ask(cshub, seq_id, now=t)[1]
    soon = _ask(cshub, seq_id, status=OK_BLOCK, now=t + timedelta(seconds=5))[1]
    assert soon["reason"] == "run-in-progress"
    again = _ask(cshub, seq_id, status=OK_BLOCK, now=t + timedelta(seconds=20))[1]
    assert again["decision"] == "go" and again["run"] == first["run"]
    assert cs_store.runs.get(blank, db=cshub.db)["attempt"] == 1


def test_two_concurrent_asks_never_both_go(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    barrier, out = threading.Barrier(2), []

    def ask():
        barrier.wait()
        out.append(_ask(cshub, seq_id)[1]["decision"])
    threads = [threading.Thread(target=ask) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(out) == ["go", "hold"]


def test_a_restarted_ask_pauses_and_alerts(cshub, alerts_seen):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    code, body = _ask(cshub, seq_id, restarted=True)
    assert (body["decision"], body["reason"]) == ("hold", "paused")
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "paused" and seq["pause_reason"] == "restarted"
    assert alerts_seen[0][0] == "agent-restarted"


def test_restarted_on_the_very_first_ask_does_not_pause(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS, state="starting", first_ask=False)
    assert _ask(cshub, seq_id, restarted=True)[1]["decision"] == "go"


def test_draft_and_cancelled_stop(cshub):
    cshub.ready()
    draft_id, _ = make_sequence(cshub.db, ROWS, state="draft")
    assert _ask(cshub, draft_id)[1]["decision"] == "stop"
    seq_id, _ = make_sequence(cshub.db, ROWS[:1], iid="gc2", state="cancelled")
    assert _ask(cshub, seq_id)[1] == {"decision": "stop", "reason": "stopped", "run": None,
                                      "item": None, "lease": [], "lease_expires_at": None}


def test_nothing_left_finishes(cshub, alerts_seen):
    cshub.ready()
    seq_id, (blank,) = make_sequence(cshub.db, ROWS[:1])
    cs_store.runs.update(blank, state="ended", attempt=1, data_file="GC2_R000001", db=cshub.db)
    assert _ask(cshub, seq_id)[1]["decision"] == "stop"
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "finished"
    assert alerts_seen[-1][0] == "sequence-finished"


def test_the_go_sends_chemstations_own_name(cshub):
    cshub.ready()
    cshub.save_settings("gc2", cs_inst_name="Instrument 2")
    cshub.heartbeat(block=dict(OK_BLOCK, inst_name="Instrument 2"))
    seq_id, _ = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id)[1]
    assert body["decision"] == "go" and body["run"]["instrument_name"] == "Instrument 2"


def test_control_off_holds_with_the_item(cshub):
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, control_enabled=False))
    seq_id, _ = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id)[1]
    assert (body["decision"], body["reason"], body["item"]) == ("hold", "control-off", 8)


def test_a_run_the_hub_cannot_send_is_refused(cshub, alerts_seen):
    cshub.ready()
    seq_id, (bad,) = make_sequence(cshub.db, [{"name": "bad'name", "kind": "test", "vial": 5}])
    body = _ask(cshub, seq_id)[1]
    assert (body["decision"], body["reason"]) == ("hold", "needs-a-person")
    assert cs_store.runs.get(bad, db=cshub.db)["state"] == "refused"
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    assert alerts_seen[0][0] == "sequence-paused"


def test_the_status_block_is_recorded(cshub):
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    _ask(cshub, seq_id, status=dict(OK_BLOCK, acq_status="PRERUN"))
    assert cs_store.agent_cs.get("gc2", db=cshub.db)[0]["acq_status"] == "PRERUN"


@pytest.mark.parametrize("block,item", [(dict(OK_BLOCK, bridge="no-chemstation"), 2),
                                        (dict(OK_BLOCK, control_enabled=False), 8)])
def test_the_asks_own_status_counts_before_the_gate(cshub, block, item):
    """Lane H review: /next records the agent's status block inside its
    transaction before the gate's facts, so a status saying ChemStation is gone
    or consent is off at the PC answers hold control-off, never go."""
    cshub.ready()
    seq_id, (blank, _qc, _s) = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id, status=block)[1]
    assert (body["decision"], body["reason"], body["item"], body["run"]) == \
        ("hold", "control-off", item, None)
    assert cs_store.runs.get(blank, db=cshub.db)["state"] == "waiting"
    assert cs_store.agent_cs.get("gc2", db=cshub.db)[0] == cs_status.clean_block(block)


def test_two_asks_that_interleave_inside_the_gate_never_both_go(cshub, monkeypatch):
    """Lane H review: a barrier inside gate_facts makes the two asks meet
    there, so only the transaction (BEGIN IMMEDIATE) keeps the second from
    deciding on the same facts; without it both would answer go."""
    cshub.ready()
    seq_id, _ = make_sequence(cshub.db, ROWS)
    barrier = threading.Barrier(2)
    real = sequences.gate_facts

    def meet(*a, **k):
        try:
            barrier.wait(timeout=2)
        except threading.BrokenBarrierError:
            pass
        return real(*a, **k)
    monkeypatch.setattr(sequences, "gate_facts", meet)
    out = []

    def ask():
        out.append(_ask(cshub, seq_id)[1]["decision"])
    threads = [threading.Thread(target=ask) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(out) == ["go", "hold"]
    starting = [r for r in cs_store.runs.list_for(seq_id, db=cshub.db) if r["state"] == "starting"]
    assert len(starting) == 1 and starting[0]["attempt"] == 1
