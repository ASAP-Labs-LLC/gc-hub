"""v9.4 (spec §27 "How the hub's sequences run", blocks): an agent driving
ChemStation's own sequence asks ``/next`` with ``table: true``; a go then
carries ``table``: the waiting runs after it up to and including the next
QC (a block; ChemStation stops by itself after it), each with its data file
assigned and leased, so their reports are accepted; it stops before a
sample QC only would hold. The heartbeat answer's
``cs_sequence`` carries the state (paused pauses ChemStation), and a table's
runs can't be removed or moved while ChemStation runs them."""
from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

import cs_status
import cs_store
import gate
import sequences
import store
from cs_status import Refused

ROWS = [{"name": "Blank", "kind": "blank", "vial": 1}, {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1183", "kind": "sample", "vial": 3},
        {"name": "26-1184", "kind": "sample", "vial": 4},
        {"name": "AF26", "kind": "qc", "vial": 2},
        {"name": "26-1185", "kind": "sample", "vial": 5}]
TABLE_BLOCK = dict(OK_BLOCK, service="log", cmdline="ok", cmdline_detail=None)


def _ask(h, seq_id, table=True, now=None, status=None):
    return sequences.next_for_agent("gc2", seq_id, restarted=False, status=status, db=h.db,
                                    now=now or utcnow(), table=table)[1]


# ── gate.table (pure) ───────────────────────────────────────────────────────
def fact(i, kind, state="waiting", verdict=None, pos=None):
    return gate.RunFact(id=i, position=pos or i, kind=kind, state=state, vial=i, resolution=None,
                        verdict=verdict, ended_at=None)


def facts(runs, **over):
    f = dict(seq_state="running", runs=tuple(runs), control_ok=True, control_item=None,
             trial_open=False, blank_vial=1, qc_only=False, latest_first_verdict=None,
             verdict_minutes=20, now=utcnow())
    f.update(over)
    return gate.GateFacts(**f)


def test_a_block_ends_at_the_next_qc():
    """Blocks (the coordinator's ruling, D17's lease): ChemStation's table holds the
    runs up to and including the next QC, so nothing runs past an unjudged QC."""
    runs = [fact(1, "blank"), fact(2, "qc"), fact(3, "sample"), fact(4, "qc"), fact(5, "sample")]
    assert gate.table(facts(runs), 1) == (2,)
    runs = [fact(1, "qc", "ended", verdict="pass"), fact(2, "sample"), fact(3, "sample"),
            fact(4, "qc"), fact(5, "sample")]
    assert gate.table(facts(runs), 2) == (3, 4)


def test_a_qc_go_runs_alone():
    runs = [fact(1, "qc"), fact(2, "sample"), fact(3, "sample")]
    assert gate.table(facts(runs), 1) == ()


@pytest.mark.parametrize("after", ["blank", "cal", "test"])
def test_nothing_after_the_qc_even_what_no_qc_holds(after):
    """Round 3, B9: a blank, a calibration or a test after the QC is never held by
    _coverage, so only the cut after the QC keeps it out (mutant: gate.py's
    ``r.kind == "qc"`` break)."""
    runs = [fact(1, "blank"), fact(2, "qc"), fact(3, after), fact(4, after)]
    assert gate.table(facts(runs), 1) == (2,)


@pytest.mark.parametrize("after", ["blank", "cal", "test"])
def test_a_qc_go_runs_alone_even_before_a_blank_or_a_cal(after):
    """Round 3, B9: after a QC go nothing waits on a QC verdict but samples, so
    only the QC-go-alone rule keeps a blank or cal out (mutant: gate.py's
    ``go.kind == "qc"``)."""
    runs = [fact(1, "qc"), fact(2, after), fact(3, after)]
    assert gate.table(facts(runs), 1) == ()


def test_qc_only_stops_before_a_sample():
    runs = [fact(1, "cal"), fact(2, "qc"), fact(3, "sample")]
    assert gate.table(facts(runs, qc_only=True), 1) == (2,)
    runs = [fact(1, "cal"), fact(2, "sample"), fact(3, "qc")]
    assert gate.table(facts(runs, qc_only=True), 1) == ()


def test_a_sample_with_no_qc_before_it_follows_the_gate():
    runs = [fact(1, "qc", "ended", verdict="fail"), fact(2, "blank"), fact(3, "sample")]
    assert gate.table(facts(runs, latest_first_verdict="fail"), 2) == ()
    runs = [fact(1, "qc", "ended", verdict="pass"), fact(2, "sample"), fact(3, "sample")]
    assert gate.table(facts(runs), 2) == (3,)


@pytest.mark.parametrize("over", [dict(trial_open=True), dict(seq_state="paused"),
                                  dict(control_ok=False)])
def test_no_table_in_a_trial_or_while_held(over):
    runs = [fact(1, "blank"), fact(2, "qc"), fact(3, "sample")]
    assert gate.table(facts(runs, **over), 1) == ()


def test_an_unsettled_run_gives_no_table():
    runs = [fact(1, "sample", "failed"), fact(2, "blank"), fact(3, "qc")]
    assert gate.table(facts(runs), 2) == ()


def test_the_table_is_capped():
    runs = [fact(1, "blank")] + [fact(i, "test") for i in range(2, 260)]
    assert len(gate.table(facts(runs), 1)) == gate.MAX_TABLE


# ── /next with table: true ──────────────────────────────────────────────────
def test_a_go_carries_the_table_assigned_and_leased(cshub):
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id)
    assert body["decision"] == "go" and body["run"]["id"] == ids[0]
    assert [r["id"] for r in body["table"]] == ids[1:2]               # up to the first QC
    assert [r["data_file"] for r in body["table"]] == ["GC2_R%06d" % ids[1]]
    assert body["lease"] == [] and body["lease_expires_at"]
    r = cs_store.runs.get(ids[1], db=cshub.db)
    assert r["state"] == "waiting" and r["leased_at"] and r["attempt"] == 1
    assert all(cs_store.runs.get(i, db=cshub.db)["leased_at"] is None for i in ids[2:])


def test_without_table_the_answer_is_v9_0s(cshub):
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id, table=False)
    assert "table" not in body and [r["id"] for r in body["lease"]] == ids[1:2]


def test_a_table_run_reports_in_without_its_own_go(cshub):
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS)
    body = _ask(cshub, seq_id)
    for rid, state in ((ids[0], "running"), (ids[0], "ended"), (ids[1], "running")):
        df = body["run"]["data_file"] if rid == ids[0] else body["table"][0]["data_file"]
        code, out = sequences.report_run("gc2", rid, {"state": state, "data_file": df},
                                         db=cshub.db)
        assert code == 200 and out["run_state"] == state
    seq = cs_store.sequences.get(seq_id, db=cshub.db)
    assert seq["state"] == "running"                    # never paused as "ran while held"


def test_a_hold_unleases_the_table(cshub):
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS)
    _ask(cshub, seq_id)
    held = _ask(cshub, seq_id)                         # run-in-progress
    assert held["decision"] == "hold" and held.get("table", []) == []
    assert all(cs_store.runs.get(i, db=cshub.db)["leased_at"] is None for i in ids[1:])


def test_the_route_takes_table(cshub):
    import chemstation_api  # noqa: F401  (the route reads body["table"]: a bool)
    import inspect
    src = inspect.getsource(chemstation_api.api_cs_next)
    assert '"table"' in src and "table must be true or false" in src


# ── the heartbeat names the state ───────────────────────────────────────────
def test_the_heartbeat_names_the_sequence_and_its_state(cshub):
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS, state="paused")
    rev = hashlib.sha1(",".join(str(i) for i in ids).encode()).hexdigest()[:12]
    assert cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_sequence"] == {
        "id": seq_id, "state": "paused", "rev": rev}


# ── a table's runs stay put while ChemStation runs them ─────────────────────
def test_a_tables_runs_cannot_be_removed_or_moved_while_running(cshub):
    cshub.ready()
    cshub.heartbeat("gc2", block=TABLE_BLOCK)
    seq_id, ids = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3},
                                           {"name": "26-1184", "kind": "sample", "vial": 4},
                                           {"name": "AF26", "kind": "qc", "vial": 2},
                                           {"name": "26-1185", "kind": "sample", "vial": 5}])
    body = _ask(cshub, seq_id, status=TABLE_BLOCK)
    assert [r["id"] for r in body["table"]] == ids[1:3]
    with pytest.raises(Refused) as exc:
        sequences.edit_runs(seq_id, {"remove": [ids[1]]}, by="Ryan", db=cshub.db)
    assert "sequence table" in exc.value.message
    sequences.edit_runs(seq_id, {"remove": [ids[3]]}, by="Ryan", db=cshub.db)   # not in the block
    sequences.pause(seq_id, by="Ryan", reason="change the runs", db=cshub.db)
    sequences.edit_runs(seq_id, {"remove": [ids[1]]}, by="Ryan", db=cshub.db)
    assert cs_store.runs.get(ids[1], db=cshub.db)["state"] == "removed"


def test_a_hold_keeps_the_names_of_runs_that_never_started(cshub):
    """ChemStation's paused table still holds them: the next go names them the
    same, so the agent resumes instead of rewriting the table."""
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS)
    first = _ask(cshub, seq_id)
    _ask(cshub, seq_id)                                # a hold unleases the table
    cs_store.runs.update(ids[0], state="ended", ended_at=store.now_iso(), db=cshub.db)
    second = _ask(cshub, seq_id)
    assert second["run"]["id"] == ids[1]
    assert second["run"]["data_file"] == first["table"][0]["data_file"]
    assert [r["data_file"] for r in second["table"]] == [r["data_file"] for r in first["table"][1:]]


def test_a_retried_run_gets_a_new_name_in_a_table(cshub):
    cshub.ready()
    seq_id, ids = make_sequence(cshub.db, ROWS)
    first = _ask(cshub, seq_id)
    sequences.report_run("gc2", ids[0], {"state": "failed", "data_file": first["run"]["data_file"],
                                         "error": "x"}, db=cshub.db)
    sequences.resolve_run(seq_id, ids[0], action="retry", by="Ryan", db=cshub.db)
    sequences.resume(seq_id, by="Ryan", db=cshub.db)
    again = _ask(cshub, seq_id)
    assert again["run"]["id"] == ids[0] and again["run"]["data_file"] != first["run"]["data_file"]


def test_a_v95_agents_table_runs_stay_put_while_its_macro_is_away(cshub):
    """v9.5: the runs in ChemStation's table are the macro-driven agent's too, and
    stay put while the macro doesn't answer for a moment (they are still in
    ChemStation's table)."""
    v95 = dict(OK_BLOCK, service="log", macro="ok", macro_detail=None, macro_version="9.5.0")
    cshub.ready()
    cshub.heartbeat("gc2", block=v95)
    seq_id, ids = make_sequence(cshub.db, [{"name": "26-1183", "kind": "sample", "vial": 3},
                                           {"name": "26-1184", "kind": "sample", "vial": 4},
                                           {"name": "AF26", "kind": "qc", "vial": 2}])
    body = _ask(cshub, seq_id, status=v95)
    assert [r["id"] for r in body["table"]] == ids[1:3]
    cshub.heartbeat("gc2", block=dict(v95, macro="stale"))
    with pytest.raises(Refused) as exc:
        sequences.edit_runs(seq_id, {"remove": [ids[1]]}, by="Ryan", db=cshub.db)
    assert "sequence table" in exc.value.message
