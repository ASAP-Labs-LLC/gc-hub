"""v9.5.2: "Empty ChemStation's table (a copy is kept)" and "Put that table back".

Ryan's first hub sequence on GC-2: the agent refused its runs because the lab's
60-row table was back in ChemStation (the trial had put it back). That rule stays:
the agent never writes over someone's table on its own. Now the refusal says what
the table holds (its row count, its first rows, whether a sequence is on), and a
person can have it emptied from the hub: the agent checks the table is still the
one they confirmed, keeps a copy (as phase 0 does, in a file of its own), empties
it only with ChemStation idle and no window open (the checks before any write),
and records who. The copy can be put back the same way, into an empty table."""
from __future__ import annotations

import glob
import json
import os

import pytest

from gc_agent.chemstation import labtable, phase0
from seqkit import QC, S1, S2, TableKit, go, hold
from test_cs_phase0 import Kit

LAB = [{"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB"},
       {"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB"}]


@pytest.fixture
def kit(tmp_path, hub, clock):
    return Kit(tmp_path, hub, clock)


def _copies(kit):
    return sorted(glob.glob(os.path.join(phase0.backup_dir(kit.cl), labtable.PREFIX + "*.json")))


def _empty(kit, rid="csr_1", count=2, first=("Blank", "42100")):
    return kit.req("empty-table", rid=rid, inst_name="D7096", count=count, first=list(first))


def test_it_keeps_a_copy_then_empties_the_table_and_says_who(kit):
    assert _empty(kit) == "done"
    f = kit.final()
    assert f["state"] == "done" and kit.cs.table == []
    assert "a copy is kept" in f["detail"] and "2 rows" in f["detail"]
    assert f["result"] == {"emptied": True, "rows": 2, "first": ["Blank", "42100"],
                           "kept": os.path.basename(_copies(kit)[0])}
    k = json.load(open(_copies(kit)[0], encoding="utf-8"))
    assert [(r["Vial"], r["SampleName"]) for r in k["rows"]] == [("1", "Blank"), ("7", "42100")]
    assert k["emptied_by"] == "Ryan" and k["emptied_at"] and not k.get("restored_at")
    assert phase0.backup_path(kit.cl) is None          # never phase 0's kept table


def test_a_table_that_changed_since_it_was_shown_is_left_alone(kit):
    assert _empty(kit, count=3) == "refused"
    assert "changed" in kit.final()["error"] and "nothing was" in kit.final()["error"]
    assert _empty(kit, rid="csr_2", first=("Blank", "42101")) == "refused"
    assert [r["SampleName"] for r in kit.cs.table] == ["Blank", "42100"] and _copies(kit) == []


def test_never_with_a_window_open_or_a_sequence_on(kit):
    kit.cs.dialog_open = True
    assert _empty(kit) == "refused"
    assert len(kit.cs.table) == 2 and _copies(kit) == []
    kit.cs.dialog_open = False
    kit.busy = True                                       # the hub's block runs
    assert _empty(kit, rid="csr_2") == "refused"
    assert len(kit.cs.table) == 2


def test_never_without_allow_remote_control(kit):
    kit.consent = False
    assert _empty(kit) == "refused" and len(kit.cs.table) == 2


def test_the_copy_goes_back_into_an_empty_table(kit):
    _empty(kit)
    assert kit.req("put-table-back", rid="csr_2", inst_name="D7096") == "done"
    f = kit.final("csr_2")
    assert f["state"] == "done" and "2 rows" in f["detail"]
    assert [(r["Vial"], r["SampleName"]) for r in kit.cs.table] == [(1, "Blank"), (7, "42100")]
    assert json.load(open(_copies(kit)[0], encoding="utf-8"))["restored_at"]
    assert kit.req("put-table-back", rid="csr_3", inst_name="D7096") == "refused"   # once


def test_never_put_back_over_a_table(kit):
    _empty(kit)
    kit.cs.table = [{"Vial": 3, "SampleName": "26-1183", "Method": "SIMDISTB"}]
    assert kit.req("put-table-back", rid="csr_2", inst_name="D7096") == "refused"
    assert "isn't empty" in kit.final("csr_2")["error"]
    assert [r["SampleName"] for r in kit.cs.table] == ["26-1183"]


def test_no_copy_nothing_to_put_back(kit):
    assert kit.req("put-table-back", inst_name="D7096") == "refused"


def test_bad_arguments_are_refused(kit):
    assert kit.req("empty-table", inst_name="D7096", count="2", first=["Blank"]) == "refused"
    assert kit.req("empty-table", rid="csr_2", inst_name="D7096", count=2,
                   first=["a\nb"]) == "refused"
    assert len(kit.cs.table) == 2


# ── the refusal says what the table holds ───────────────────────────────────
def test_the_refusal_carries_what_the_table_holds(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    k.cs.table = [{"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB", "DataFile": "L1"},
                  {"Vial": 2, "SampleName": "AF26", "Method": "SIMDISTB", "DataFile": "L2"},
                  {"Vial": 3, "SampleName": "42100", "Method": "SIMDISTB", "DataFile": "L3"},
                  {"Vial": 4, "SampleName": "42101", "Method": "SIMDISTB", "DataFile": "L4"}]
    k.hub.cs_next_script = [(200, go(S1, [S2, QC]), 0)]
    k.hub.cs_next_default = (200, hold("waiting-qc"))
    k.step(2)
    got = [b for r, b in k.hub.cs_run_reports if b["state"] == "refused"]
    assert got and got[0]["table"] == {"count": 4, "first": ["Blank", "AF26", "42100"],
                                       "seq_on": False}
    assert "never writes over it" in got[0]["error"] and "focus" not in got[0]["error"]
