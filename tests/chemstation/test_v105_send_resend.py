"""v10.5.0: "Send table to ChemStation" (Feature A), "Re-send table and continue"
(Feature C) and the edit-runs polish (Feature B), the hub's side.

A: on a paused sequence the hub writes the same block a go would (the go run and the
runs after it up to and including the next QC) into ChemStation's table through the
agent (control request ``write-table``; the agent fetches the rows from
``/sequences/<id>/table``), and nothing starts. If the operator then presses Run at the
PC, the hub follows it as its own run: the sequence flips to running, the rest of the
block is leased, and nothing is "ran while held".

C: retry the refused/failed runs, void the lease, forget a sent table, resume, wake.

B: an insert or a move wakes the agent (it reloads ChemStation's table)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, set_admin_password, utcnow  # noqa: F401

import cs_control
import cs_status
import cs_store
import cs_table
import sequences
import store
from cs_status import Refused

flask = pytest.importorskip("flask")

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1},
        {"name": "TEST1", "kind": "test", "vial": 5},
        {"name": "TEST2", "kind": "test", "vial": 6},
        {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1185", "kind": "sample", "vial": 3}]
TABLE_BLOCK = dict(OK_BLOCK, service="log", macro="ok", macro_detail=None, macro_version="9.5.0")
SOMEONES = {"count": 60, "first": ["Blank", "AF26", "42100"], "seq_on": False}


def _paused(h, rows=ROWS, block=TABLE_BLOCK):
    h.ready()
    h.heartbeat("gc2", block=block)
    seq_id, ids = make_sequence(h.db, rows, state="paused")
    cs_store.sequences.update(seq_id, paused_at=store.now_iso(), paused_by="Ryan",
                              pause_reason="person", db=h.db)
    return seq_id, ids


def _requests(h, op):
    return [r for r in cs_store.requests.list_for("gc2", db=h.db) if r["op"] == op]


def _events(h, kind):
    return [e for e in store.instrument_events.list("gc2", db=h.db) if e["kind"] == kind]


def _sent(h, seq_id):
    v = sequences.send_table(seq_id, by="Ryan", db=h.db)
    return v, v["request"]


def _done(h, req, rows=4):
    cs_control.report("gc2", req["id"], {"state": "accepted"}, db=h.db)
    return cs_control.report("gc2", req["id"], {"state": "done", "detail": "written",
                                                "result": {"rows": rows}}, db=h.db)


def _ask(h, seq_id, table=True, status=None):
    return sequences.next_for_agent("gc2", seq_id, restarted=False, status=status, db=h.db,
                                    now=utcnow(), table=table)[1]


# ── Feature A: send table only ──────────────────────────────────────────────

def test_send_table_assigns_the_block_and_asks_the_agent_to_write_it(cshub):
    seq_id, ids = _paused(cshub)
    v, req = _sent(cshub, seq_id)
    assert req["op"] == "write-table"
    assert req["args"] == {"seq_id": seq_id, "rev": cs_status.sequence_rev(seq_id, db=cshub.db)}
    for rid in ids[:4]:                                  # the go run + the block to the QC
        r = cs_store.runs.get(rid, db=cshub.db)
        assert r["state"] == "waiting" and r["data_file"] == "GC2_R%06d" % rid
        assert r["attempt"] == 1 and r["leased_at"] is None and r["started_at"] is None
    assert cs_store.runs.get(ids[4], db=cshub.db)["data_file"] is None
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    kv = cs_table.load_sent("gc2", cshub.db)
    assert kv["seq_id"] == seq_id and kv["run_ids"] == ids[:4] and kv["state"] == "pending"
    assert kv["request_id"] == req["id"] and kv["by"] == "Ryan" and kv["rev"] == req["args"]["rev"]
    assert v["table_sent"]["state"] == "pending" and v["table_sent"]["rows"] == 4
    assert set(v["table_sent"]) == {"at", "by", "rows", "state", "words"}
    assert v["table_actions"]["send"]["ok"] is False      # already being sent


def test_a_qc_go_is_sent_alone(cshub):
    seq_id, ids = _paused(cshub, rows=[{"name": "AF26", "kind": "qc", "vial": 2},
                                       {"name": "Blank", "kind": "blank", "vial": 1}])
    _sent(cshub, seq_id)
    assert cs_table.load_sent("gc2", cshub.db)["run_ids"] == ids[:1]


def test_send_table_refuses_unless_paused(cshub):
    seq_id, _ids = _paused(cshub)
    cs_store.sequences.update(seq_id, state="running", paused_at=None, paused_by=None,
                              pause_reason=None, db=cshub.db)
    with pytest.raises(Refused) as exc:
        sequences.send_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "not-paused"
    act = sequences.view(seq_id, db=cshub.db)["table_actions"]["send"]
    assert act == {"ok": False, "why": exc.value.message}
    assert _requests(cshub, "write-table") == []


def test_send_table_refuses_with_a_run_in_flight(cshub):
    seq_id, ids = _paused(cshub)
    cs_store.runs.update(ids[0], state="running", started_at=store.now_iso(),
                         data_file="GC2_R%06d" % ids[0], attempt=1, db=cshub.db)
    with pytest.raises(Refused) as exc:
        sequences.send_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "run-in-progress"


def test_send_table_refuses_when_the_agent_is_offline(cshub):
    seq_id, _ids = _paused(cshub)
    old = store._ts(utcnow() - timedelta(minutes=10))
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'", (old,))
        conn.commit()
    with pytest.raises(Refused) as exc:
        sequences.send_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "agent-offline"
    assert sequences.view(seq_id, db=cshub.db)["table_actions"]["send"]["ok"] is False


def test_send_table_refuses_with_the_gates_hold_words(cshub):
    seq_id, ids = _paused(cshub)
    cs_store.runs.update(ids[0], state="failed", ended_at=store.now_iso(), state_detail="x",
                         db=cshub.db)
    with pytest.raises(Refused) as exc:
        sequences.send_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "needs-a-person"
    assert exc.value.message == "A run on GC-2 needs a person."


def test_the_agent_table_endpoint_answers_like_a_go_with_write_only(cshub):
    seq_id, ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    code, out = sequences.table_for_agent("gc2", seq_id, db=cshub.db)
    assert code == 200 and out["decision"] == "go" and out["write_only"] is True
    assert out["run"]["id"] == ids[0] and out["run"]["data_file"] == "GC2_R%06d" % ids[0]
    assert [r["id"] for r in out["table"]] == ids[1:4]
    assert out["rev"] == req["args"]["rev"] and out["lease"] == []
    assert set(out["run"]) == {"id", "vial", "name", "kind", "method", "data_file",
                               "instrument_name"}
    # read-only: nothing leased, nothing started
    assert all(cs_store.runs.get(i, db=cshub.db)["leased_at"] is None for i in ids)
    assert cs_store.runs.get(ids[0], db=cshub.db)["state"] == "waiting"


def test_the_agent_table_endpoint_is_409_when_nothing_is_being_sent(cshub):
    seq_id, _ids = _paused(cshub)
    code, out = sequences.table_for_agent("gc2", seq_id, db=cshub.db)
    assert code == 409 and out["reason"] == "not-sent" and out["error"]
    _v, req = _sent(cshub, seq_id)
    _done(cshub, req)                                    # sent: no longer pending
    assert sequences.table_for_agent("gc2", seq_id, db=cshub.db)[0] == 409
    assert sequences.table_for_agent("gc1", seq_id, db=cshub.db)[0] == 404


def test_the_agent_table_route_checks_the_token(cshub):
    import chemstation_api
    seq_id, ids = _paused(cshub)
    _sent(cshub, seq_id)
    app = flask.Flask(__name__)
    app.register_blueprint(chemstation_api.bp)
    c = app.test_client()
    path = f"/api/agent/chemstation/sequences/{seq_id}/table"
    assert c.post(path, json={}).status_code == 401
    r = c.post(path, json={}, headers={"Authorization": f"Bearer {cshub.tokens['gc2']}"})
    assert r.status_code == 200 and r.get_json()["run"]["id"] == ids[0]
    assert r.get_json()["write_only"] is True
    r = c.post(path, json={}, headers={"Authorization": f"Bearer {cshub.tokens['gc1']}"})
    assert r.status_code == 404


def test_write_table_done_marks_it_sent(cshub):
    seq_id, _ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    assert _done(cshub, req)[0] == 200
    assert cs_table.load_sent("gc2", cshub.db)["state"] == "sent"
    ev = _events(cshub, "table_sent")
    assert ev and ev[0]["detail"] == {"sequence_id": seq_id, "rows": 4}
    v = sequences.view(seq_id, db=cshub.db)
    assert v["table_sent"]["state"] == "sent" and v["table_sent"]["words"] is None
    assert v["table_sent"]["by"] == "Ryan" and v["table_sent"]["rows"] == 4
    assert v["table_actions"]["send"]["ok"] is True         # it can be sent again


def test_write_table_refused_over_someones_table_offers_to_empty_it(cshub):
    seq_id, _ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    cs_control.report("gc2", req["id"], {
        "state": "refused", "error": "someone's table is in ChemStation",
        "result": {"table": SOMEONES}}, db=cshub.db)
    v = sequences.view(seq_id, db=cshub.db)
    assert v["table_sent"]["state"] == "refused"
    assert v["table_sent"]["words"].startswith("ChemStation's sequence table still holds")
    assert "AF26" not in v["table_sent"]["words"]
    assert v["lab_table"]["count"] == 60 and v["lab_table"]["seq_id"] == seq_id
    assert v["lab_table"]["run_id"] is None
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"


def test_write_table_refused_plainly_keeps_the_agents_words(cshub):
    seq_id, _ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    cs_control.report("gc2", req["id"], {"state": "failed", "error": "ChemStation is busy"},
                      db=cshub.db)
    v = sequences.view(seq_id, db=cshub.db)
    assert v["table_sent"] == dict(v["table_sent"], state="refused", words="ChemStation is busy")
    assert v["lab_table"] is None


def test_an_expired_write_table_shows_refused(cshub):
    seq_id, _ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    cs_control.expire_due(db=cshub.db, now=utcnow() + timedelta(minutes=5))
    v = sequences.view(seq_id, db=cshub.db)
    assert v["table_sent"]["state"] == "refused" and v["table_sent"]["words"]
    assert v["table_actions"]["send"]["ok"] is True


def test_emptying_someones_table_after_a_send_sends_it_again_without_starting(cshub):
    seq_id, _ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    cs_control.report("gc2", req["id"], {"state": "refused", "error": "x",
                                         "result": {"table": SOMEONES}}, db=cshub.db)
    shown = {"count": 60, "first": ["Blank", "the QC sample", "42100"]}
    empty = cs_table.empty("gc2", by="Ryan", expect=shown, db=cshub.db)
    cs_control.report("gc2", empty["id"], {"state": "done", "detail": "emptied", "result": {
        "emptied": True, "rows": 60, "first": SOMEONES["first"], "kept": "k.json"}}, db=cshub.db)
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"   # nothing starts
    writes = _requests(cshub, "write-table")
    assert len(writes) == 2 and writes[0]["id"] != req["id"]
    assert cs_table.load_sent("gc2", cshub.db)["state"] == "pending"


def test_a_pc_start_of_the_sent_table_is_followed(cshub):
    seq_id, ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    _done(cshub, req)
    df = "GC2_R%06d" % ids[0]
    code, out = sequences.report_run("gc2", ids[0], {"state": "running", "data_file": df},
                                     db=cshub.db)
    assert code == 200 and out["run_state"] == "running"
    run = cs_store.runs.get(ids[0], db=cshub.db)
    assert run["state"] == "running" and run["state_detail"] is None   # not "ran while held"
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "running" and seq["paused_at"] is None and seq["pause_reason"] is None
    assert seq["lease_expires_at"]
    assert all(cs_store.runs.get(i, db=cshub.db)["leased_at"] for i in ids[1:4])
    assert cs_store.runs.get(ids[4], db=cshub.db)["leased_at"] is None
    ev = _events(cshub, "sequence_resumed")
    assert ev and ev[0]["by"] == "ChemStation (started at the PC)"
    assert sequences.view(seq_id, db=cshub.db)["table_sent"] is None   # it runs now
    for rid in ids[:4]:                                  # the block runs and ends
        d = "GC2_R%06d" % rid
        for st in ("running", "ended"):
            assert sequences.report_run("gc2", rid, {"state": st, "data_file": d},
                                        db=cshub.db)[0] == 200
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running"
    assert cs_table.load_sent("gc2", cshub.db) is None   # the sent block finished


def test_a_pc_start_survives_a_hold_that_voids_the_lease(cshub):
    seq_id, ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    _done(cshub, req)
    sequences.report_run("gc2", ids[0], {"state": "running", "data_file": "GC2_R%06d" % ids[0]},
                         db=cshub.db)
    assert _ask(cshub, seq_id)["decision"] == "hold"        # run-in-progress voids the lease
    sequences.report_run("gc2", ids[0], {"state": "ended", "data_file": "GC2_R%06d" % ids[0]},
                         db=cshub.db)
    code, out = sequences.report_run("gc2", ids[1], {"state": "running",
                                                     "data_file": "GC2_R%06d" % ids[1]},
                                     db=cshub.db)
    assert code == 200 and cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "running"
    assert cs_store.runs.get(ids[1], db=cshub.db)["state_detail"] is None


def test_without_a_sent_table_a_run_while_paused_is_still_held(cshub):
    seq_id, ids = _paused(cshub)
    cs_store.runs.update(ids[0], data_file="GC2_R%06d" % ids[0], attempt=1, db=cshub.db)
    sequences.report_run("gc2", ids[0], {"state": "running", "data_file": "GC2_R%06d" % ids[0]},
                         db=cshub.db)
    assert cs_store.runs.get(ids[0], db=cshub.db)["state_detail"] == sequences.HELD_TEXT
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"


def test_a_pending_table_is_not_followed(cshub):
    """Only once the agent said the table is written."""
    seq_id, ids = _paused(cshub)
    _sent(cshub, seq_id)
    sequences.report_run("gc2", ids[0], {"state": "running", "data_file": "GC2_R%06d" % ids[0]},
                         db=cshub.db)
    assert cs_store.runs.get(ids[0], db=cshub.db)["state_detail"] == sequences.HELD_TEXT


def test_resume_after_a_sent_table_keeps_the_names_and_clears_it_on_the_go(cshub):
    seq_id, ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    _done(cshub, req)
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    assert cs_table.load_sent("gc2", cshub.db) is not None     # kept until the go
    go = _ask(cshub, seq_id, status=TABLE_BLOCK)
    assert go["decision"] == "go" and go["run"]["data_file"] == "GC2_R%06d" % ids[0]
    assert [r["data_file"] for r in go["table"]] == ["GC2_R%06d" % i for i in ids[1:4]]
    assert cs_table.load_sent("gc2", cshub.db) is None


def test_a_retried_run_keeps_its_sent_name_on_the_go(cshub):
    seq_id, ids = _paused(cshub)
    cs_store.runs.update(ids[0], note="retried", db=cshub.db)
    _v, req = _sent(cshub, seq_id)
    _done(cshub, req)
    sent_name = cs_store.runs.get(ids[0], db=cshub.db)["data_file"]
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    assert _ask(cshub, seq_id, status=TABLE_BLOCK)["run"]["data_file"] == sent_name


def test_an_edit_that_changes_the_runs_forgets_the_sent_table(cshub):
    seq_id, ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    _done(cshub, req)
    sequences.edit_runs(seq_id, {"remove": [ids[4]]}, by="Ryan", db=cshub.db)
    assert cs_table.load_sent("gc2", cshub.db) is None
    assert sequences.view(seq_id, db=cshub.db)["table_sent"] is None


def test_cancel_forgets_the_sent_table(cshub):
    seq_id, _ids = _paused(cshub)
    _sent(cshub, seq_id)
    sequences.cancel(seq_id, by="Ryan", confirm="GC-2", db=cshub.db)
    assert cs_table.load_sent("gc2", cshub.db) is None


def test_write_table_args_are_checked(cshub):
    cshub.ready()
    with pytest.raises(cs_status.BadRequest):
        cs_control.issue("gc2", "write-table", {"seq_id": "1", "rev": "abc"}, by="t", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        cs_control.issue("gc2", "write-table", {"seq_id": 1}, by="t", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        cs_control.issue("gc2", "write-table", {"seq_id": True, "rev": "abc"}, by="t", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        cs_control.issue("gc2", "write-table", {"seq_id": 1, "rev": "a b"}, by="t", db=cshub.db)
    req = cs_control.issue("gc2", "write-table", {"seq_id": 1, "rev": "abc123"}, by="t",
                           db=cshub.db)
    assert req["args"] == {"seq_id": 1, "rev": "abc123"}
    assert "write-table" in cs_store.REQUEST_OPS
    assert cs_control.ACCEPTED_FOR["write-table"] == cs_control.ACCEPTED_FOR["empty-table"]


# ── Feature C: re-send the table and continue ───────────────────────────────

def _failed(h, seq_id, rid, state="failed"):
    df = "GC2_R%06d" % rid
    cs_store.runs.update(rid, state=state, data_file=df, attempt=1, started_at=store.now_iso(),
                         ended_at=store.now_iso(), state_detail="it stopped", db=h.db)


def test_resend_retries_voids_resumes_and_wakes(cshub):
    seq_id, ids = _paused(cshub)
    _failed(cshub, seq_id, ids[0], "refused")
    _failed(cshub, seq_id, ids[1], "failed")
    cs_store.runs.update(ids[2], leased_at=store.now_iso(), data_file="GC2_R%06d" % ids[2],
                         db=cshub.db)
    cs_table.save_sent("gc2", {"seq_id": seq_id, "run_ids": ids[2:4], "rev": "x", "at": "t",
                               "by": "Ryan", "state": "sent", "request_id": None}, cshub.db)
    wakes = len(_requests(cshub, "wake"))
    v = sequences.resend_table(seq_id, by="Ryan", db=cshub.db)
    for rid in ids[:2]:
        r = cs_store.runs.get(rid, db=cshub.db)
        assert r["state"] == "waiting" and r["note"] == "retried" and r["data_file"] is None
    waiting = [r["id"] for r in sorted(cs_store.runs.list_for(seq_id, db=cshub.db),
                                       key=lambda r: r["position"]) if r["state"] == "waiting"]
    assert waiting[:2] == ids[:2]                         # in their order, first
    assert cs_store.runs.get(ids[2], db=cshub.db)["leased_at"] is None
    assert cs_table.load_sent("gc2", cshub.db) is None
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "running" and seq["paused_at"] is None
    assert _events(cshub, "sequence_resent")
    assert len(_requests(cshub, "wake")) == wakes + 1
    assert v["sequence"]["state"] == "running"


def test_resend_refuses_an_unknown_run(cshub):
    seq_id, ids = _paused(cshub)
    _failed(cshub, seq_id, ids[0], "unknown")
    with pytest.raises(Refused) as exc:
        sequences.resend_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "unknown-runs"
    assert exc.value.message == ("Choose It ran, Retry or Skip for vial 1 first: "
                                 "it may have injected.")
    act = sequences.view(seq_id, db=cshub.db)["table_actions"]["resend"]
    assert act == {"ok": False, "why": exc.value.message}


def test_resend_while_running_needs_nothing_in_flight_and_chemstation_idle(cshub):
    seq_id, ids = _paused(cshub)
    cs_store.sequences.update(seq_id, state="running", paused_at=None, db=cshub.db)
    assert sequences.view(seq_id, db=cshub.db)["table_actions"]["resend"]["ok"] is True
    cshub.heartbeat("gc2", block=dict(TABLE_BLOCK, sequence_on=1))
    with pytest.raises(Refused) as exc:
        sequences.resend_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "gc-busy"
    cshub.heartbeat("gc2", block=TABLE_BLOCK)
    cs_store.runs.update(ids[0], state="running", started_at=store.now_iso(),
                         data_file="GC2_R%06d" % ids[0], db=cshub.db)
    with pytest.raises(Refused) as exc:
        sequences.resend_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "run-in-progress"
    cs_store.runs.update(ids[0], state="ended", ended_at=store.now_iso(), db=cshub.db)
    v = sequences.resend_table(seq_id, by="Ryan", db=cshub.db)
    assert v["sequence"]["state"] == "running"


def test_resend_refuses_when_offline_or_not_active(cshub):
    seq_id, _ids = _paused(cshub)
    old = store._ts(utcnow() - timedelta(minutes=10))
    with store.connection(cshub.db) as conn:
        conn.execute("UPDATE agents SET last_seen=? WHERE instrument_id='gc2'", (old,))
        conn.commit()
    with pytest.raises(Refused) as exc:
        sequences.resend_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "agent-offline"
    cshub.heartbeat("gc2", block=TABLE_BLOCK)
    cs_store.sequences.update(seq_id, state="finished", db=cshub.db)
    with pytest.raises(Refused) as exc:
        sequences.resend_table(seq_id, by="Ryan", db=cshub.db)
    assert exc.value.reason == "not-active"
    assert sequences.view(seq_id, db=cshub.db)["table_actions"] == {}


# ── Feature B and the view ──────────────────────────────────────────────────

def test_insert_and_move_wake_the_agent(cshub):
    seq_id, ids = _paused(cshub)
    n = len(_requests(cshub, "wake"))
    sequences.edit_runs(seq_id, {"insert": {"rows": [{"name": "Blank", "kind": "blank",
                                                      "vial": None}], "after": None}},
                        by="Ryan", db=cshub.db)
    assert len(_requests(cshub, "wake")) == n + 1
    waiting = [r["id"] for r in sorted(cs_store.runs.list_for(seq_id, db=cshub.db),
                                       key=lambda r: r["position"]) if r["state"] == "waiting"]
    sequences.edit_runs(seq_id, {"move": [waiting[1], waiting[0]] + waiting[2:]}, by="Ryan",
                        db=cshub.db)
    assert len(_requests(cshub, "wake")) == n + 2


def test_the_view_has_in_table_table_sent_and_table_actions(cshub):
    cshub.ready()
    cshub.heartbeat("gc2", block=TABLE_BLOCK)
    seq_id, ids = make_sequence(cshub.db, ROWS)
    v = sequences.view(seq_id, db=cshub.db)
    assert v["in_table"] == [] and v["table_sent"] is None
    assert set(v["table_actions"]) == {"send", "resend"}
    assert v["table_actions"]["send"]["ok"] is False and v["table_actions"]["send"]["why"]
    _ask(cshub, seq_id, status=TABLE_BLOCK)
    v = sequences.view(seq_id, db=cshub.db)
    assert v["in_table"] == ids[1:4]
    assert v["table_actions"]["resend"]["ok"] is False      # a run is in flight
    sequences.pause(seq_id, by="Ryan", reason="person", db=cshub.db)
    assert sequences.view(seq_id, db=cshub.db)["in_table"] == []


def test_paused_ok_actions(cshub):
    seq_id, _ids = _paused(cshub)
    act = sequences.view(seq_id, db=cshub.db)["table_actions"]
    assert act == {"send": {"ok": True, "why": None}, "resend": {"ok": True, "why": None}}


# ── the routes ──────────────────────────────────────────────────────────────

def test_the_admin_routes(cshub, monkeypatch):
    import sequences_api
    seq_id, _ids = _paused(cshub)
    pw = set_admin_password(cshub.db, monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    c = app.test_client()
    r = c.post(f"/api/admin/sequences/{seq_id}/send-table", json={})
    assert r.status_code in (401, 403)
    r = c.post(f"/api/admin/sequences/{seq_id}/send-table", json={"password": pw})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["request"]["op"] == "write-table" and body["table_sent"]["state"] == "pending"
    r = c.post(f"/api/admin/sequences/{seq_id}/send-table", json={"password": pw})
    assert r.status_code == 409 and r.get_json()["reason"] == "sending"
    r = c.post(f"/api/admin/sequences/{seq_id}/resend-table", json={"password": pw})
    assert r.status_code == 200 and r.get_json()["sequence"]["state"] == "running"
    r = c.post(f"/api/admin/sequences/{seq_id}/resend-table", json={"password": pw})
    assert r.status_code == 200                           # running, idle: allowed again


# ── v10.5 alerts: run-starting & no false urgent vial-1 refusal on start ────

def test_table_refusal_right_after_start_suppresses_urgent_vial1_alert(cshub, monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, ev, facts, **kw: seen.append((ev, facts, kw.get("dedupe_key"))))
    cshub.ready()
    cshub.heartbeat("gc2", block=TABLE_BLOCK)
    now = utcnow()
    seq_id, ids = make_sequence(cshub.db, ROWS, state="running")
    cs_store.sequences.update(seq_id, started_at=cs_status.iso(now - timedelta(seconds=10)),
                              db=cshub.db)
    go = sequences.next_for_agent("gc2", seq_id, restarted=False, status=TABLE_BLOCK,
                                  db=cshub.db, now=now, table=True)[1]
    df = go["run"]["data_file"]
    code, out = sequences.report_run("gc2", ids[0], {
        "state": "refused", "data_file": df, "error": "someone's table",
        "table": SOMEONES}, db=cshub.db, now=now)
    assert code == 200 and out["run_state"] == "refused"
    assert cs_store.sequences.get(seq_id, db=cshub.db)["state"] == "paused"
    assert sequences.view(seq_id, db=cshub.db)["lab_table"]["count"] == 60
    assert not any(ev == "sequence-paused" for ev, _f, _k in seen)


def test_table_refusal_later_in_sequence_alerts_table_occupied(cshub, monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, ev, facts, **kw: seen.append((ev, facts, kw.get("dedupe_key"))))
    cshub.ready()
    cshub.heartbeat("gc2", block=TABLE_BLOCK)
    now = utcnow()
    seq_id, ids = make_sequence(cshub.db, ROWS, state="running")
    cs_store.sequences.update(seq_id, started_at=cs_status.iso(now - timedelta(minutes=30)),
                              db=cshub.db)
    go = sequences.next_for_agent("gc2", seq_id, restarted=False, status=TABLE_BLOCK,
                                  db=cshub.db, now=now, table=True)[1]
    df = go["run"]["data_file"]
    sequences.report_run("gc2", ids[0], {
        "state": "refused", "data_file": df, "error": "someone's table",
        "table": SOMEONES}, db=cshub.db, now=now)
    paused = [f for ev, f, _k in seen if ev == "sequence-paused"]
    assert len(paused) == 1 and paused[0]["reason_code"] == "table-occupied"
    assert paused[0]["vial"] == 1


def test_started_report_emits_run_starting_alert_once_and_forgets_refusal(cshub, monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, ev, facts, **kw: seen.append((ev, facts, kw.get("dedupe_key"))))
    cshub.ready()
    cshub.heartbeat("gc2", block=TABLE_BLOCK)
    now = utcnow()
    seq_id, ids = make_sequence(cshub.db, ROWS, state="running")
    # Seed a stale lab_table refusal; reporting "started" must clear it too
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            cs_table.note_refusal(conn, "gc2", cs_store.sequences.get(seq_id, db=conn),
                                  cs_store.runs.get(ids[0], db=conn), SOMEONES, now)
    assert sequences.view(seq_id, db=cshub.db)["lab_table"] is not None
    go = sequences.next_for_agent("gc2", seq_id, restarted=False, status=TABLE_BLOCK,
                                  db=cshub.db, now=now, table=True)[1]
    df = go["run"]["data_file"]
    code, out = sequences.report_run("gc2", ids[0], {"state": "started", "data_file": df},
                                     db=cshub.db, now=now)
    assert code == 200 and out["run_state"] == "starting"
    assert sequences.view(seq_id, db=cshub.db)["lab_table"] is None
    starts = [(f, k) for ev, f, k in seen if ev == "run-starting"]
    assert len(starts) == 1
    assert starts[0][0]["vial"] == 1 and starts[0][0]["runs"] == 5
    assert starts[0][1] == f"run-starting:gc2:{seq_id}:{ids[0]}:1"


def test_pc_start_of_sent_table_emits_run_starting_alert(cshub, monkeypatch):
    seen = []
    monkeypatch.setattr(cs_status, "alert",
                        lambda iid, ev, facts, **kw: seen.append((ev, facts, kw.get("dedupe_key"))))
    seq_id, ids = _paused(cshub)
    _v, req = _sent(cshub, seq_id)
    _done(cshub, req)
    df = "GC2_R%06d" % ids[0]
    code, _ = sequences.report_run("gc2", ids[0], {"state": "running", "data_file": df},
                                   db=cshub.db)
    assert code == 200
    starts = [f for ev, f, _k in seen if ev == "run-starting"]
    assert len(starts) == 1 and starts[0]["vial"] == 1
