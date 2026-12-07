"""The third review's scenarios, ported (v9.5: over the GC Hub macro): a
fresh agent beside a lab sequence sends nothing that changes ChemStation
(consent off: not one command to the macro), and the lab's table is never put back over a table a
person loaded after step 2's write stopped part-way (B7): only an empty
table, or one whose rows are the leading rows of the test table being
written, counts as the agent's."""
from __future__ import annotations

import pytest

from seqkit import BLANK, QC, TableKit, go, hold
from test_cs_table_backup import _lab_rows, _restart, gc2  # noqa: F401 (fixture)
from gc_agent.chemstation import phase0

CHANGED = "ChemStation's table has changed since the test table was written"


def _lab_sequence(cs):
    """A person's own sequence running in ChemStation (3 rows)."""
    cs.table = [dict(cs.columns, Vial=v, SampleName="lab-%d" % v) for v in (11, 12, 13)]
    cs.run_sequence()


def _p0(kit):
    return phase0.Phase0(kit.cl, kit.outbox, client_fn=lambda: kit.client,
                         consent_fn=lambda: kit.consent, block_fn=kit.block,
                         busy_fn=lambda: kit.runner.busy(), inst_name_fn=lambda: "D7096",
                         clock=kit.clock, ledger=kit.ledger)


def _run(kit, p0, n):
    for _ in range(n):
        kit.step()
        p0.step(kit.rules.state)


@pytest.mark.parametrize("consent", [False, True])
@pytest.mark.parametrize("answer", ["go", "hold"])
def test_release_state_types_nothing(tmp_path, hub, clock, consent, answer):
    """Fresh v9.4 agent: no block in the ledger, no kept copy, a lab sequence running,
    an active hub sequence answering go or hold; then an agent restart mid-sequence."""
    kit = TableKit(tmp_path, hub, clock, consent=consent)
    first = kit.cl.last_seq
    kit.runner.set_sequence(7)
    kit.hub.cs_next_script = []
    kit.hub.cs_next_default = (200, go(BLANK, [QC]) if answer == "go" else hold("control-off"))
    _lab_sequence(kit.cs)
    p0 = _p0(kit)
    _run(kit, p0, 200)
    kit.runner = kit.make_runner()           # agent restart while the lab sequence runs
    kit.runner.set_sequence(7)
    p0 = _p0(kit)
    _run(kit, p0, 400)
    if not consent:
        assert kit.cl.last_seq == first       # not one command to the macro
    assert kit.cs.typed == [] or all(t.startswith(("Open ", "Print #", "Close #"))
                                     for t in kit.cs.typed)
    assert [r["SampleName"] for r in kit.cs.table] == ["lab-11", "lab-12", "lab-13"]


def _interrupt_step_2(k, after_sets=2):
    """Step 2's write stops part-way: ChemStation stops taking commands after
    the ``after_sets``-th cell."""
    cs = k.cs
    n = {"set": 0}

    def hook(text):
        if text.startswith(("SetTabText", "SetTabVal")):
            n["set"] += 1
            if n["set"] == after_sets:
                k.pc.freeze()               # the macro stops answering mid-write
    cs.on_command = hook
    k.cl.pickup_s = 3
    assert k.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M") \
        == "failed"
    cs.on_command = None
    k.pc.freeze(False)
    k.pc.advance(3)                         # it beats again once ChemStation is free


def test_b7_interrupted_write_then_someones_two_row_sequence(gc2):
    """The reviewer's reproduction: step 2's write stops part-way, a person loads
    their own 2-row sequence, the agent restarts with the GC idle and consent
    on: nothing is put back over it, and the hub is told why."""
    _interrupt_step_2(gc2)
    gc2.cs.table = [dict(gc2.cs.columns, Vial=21, SampleName="someone-a"),
                    dict(gc2.cs.columns, Vial=22, SampleName="someone-b")]   # loaded at the PC
    _restart(gc2)
    gc2.step(5)
    assert [r["SampleName"] for r in gc2.cs.table] == ["someone-a", "someone-b"], \
        "the agent wrote the old kept copy over someone's 2-row sequence"
    assert gc2.p0.note == "the lab's table wasn't put back: " + CHANGED   # in the hub's block
    assert gc2.req("restore-table", rid="csr_9") == "refused"             # the button too
    assert CHANGED in gc2.final("csr_9")["error"]
    assert [r["SampleName"] for r in gc2.cs.table] == ["someone-a", "someone-b"]
    assert phase0.backup_path(gc2.cl) is not None                         # kept, nothing lost


def test_a_one_row_sequence_with_the_test_vial_is_not_the_agents(gc2):
    _interrupt_step_2(gc2)
    gc2.cs.table = [dict(gc2.cs.columns, Vial=1, SampleName="someone's blank")]
    _restart(gc2)
    gc2.step(5)
    assert [r["SampleName"] for r in gc2.cs.table] == ["someone's blank"]


# the test table's write sets 5 cells since 6d0b69f's finding 5 (only those an inserted row
# doesn't already hold), so 4 and 5 are the late stops
@pytest.mark.parametrize("after_sets", [1, 2, 4, 5])
def test_a_write_that_stopped_part_way_is_still_put_back(gc2, after_sets):
    """What the interrupted write left (its own leading rows, cells written or
    still at ChemStation's initial values) is the agent's: put back."""
    before = _lab_rows(gc2.cs)
    _interrupt_step_2(gc2, after_sets)
    _restart(gc2)
    gc2.step(5)
    assert _lab_rows(gc2.cs) == before and gc2.p0.note is None


def test_an_empty_table_after_a_stopped_write_is_put_back(gc2):
    before = _lab_rows(gc2.cs)
    _interrupt_step_2(gc2)
    gc2.cs.table = []                                  # only DelTabRow had gone in
    _restart(gc2)
    gc2.step(5)
    assert _lab_rows(gc2.cs) == before


def test_a_row_beyond_the_test_tables_two_is_not_the_agents(gc2):
    _interrupt_step_2(gc2, after_sets=5)
    gc2.cs.table.append(dict(gc2.cs.columns, Vial=23, SampleName="someone-c"))
    _restart(gc2)
    gc2.step(5)
    assert [r["SampleName"] for r in gc2.cs.table][-1] == "someone-c"
    assert gc2.p0.note == "the lab's table wasn't put back: " + CHANGED


def test_an_empty_table_is_the_agents_even_for_an_older_kept_copy(gc2):
    """A kept copy without the test rows (written before this fix) can still be
    put back over an empty table, never over anything else."""
    import json
    before = _lab_rows(gc2.cs)
    _interrupt_step_2(gc2)
    path = phase0.backup_path(gc2.cl)
    k = json.load(open(path, encoding="utf-8"))
    k.pop("test_rows")
    json.dump(k, open(path, "w", encoding="utf-8"))
    gc2.cs.table = []
    _restart(gc2)
    gc2.step(5)
    assert _lab_rows(gc2.cs) == before
