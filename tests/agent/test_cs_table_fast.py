"""GC-2 on 6d0b69f, finding 5: --stop-test put a 60-row lab table back in
16.7 min, about 1,300 single commands at about 0.6 s each. Now the rows are
inserted, an inserted row is READ (what it already holds is learned, never
assumed), only the cells that differ from it are set, several commands go in
one command file (the macro skips every line after a failed one), and the
readback compare still decides: if it differs after a write that skipped
cells, every cell is written once more and compared again. The product's
block writes (seqtable) go the same way."""
from __future__ import annotations

import pytest

from fakes import fake_cmdline as fk
from test_cs_phase0 import Kit
from gc_agent.chemstation import macrolink as ml, phase0, seqtable

COLS = dict(fk.GC2_COLUMNS, CalLevel=1, Interval=-1, UpdateRF=1)
NUMS = fk.GC2_NUM + ("Interval", "UpdateRF")
LAB = [{"Vial": i, "SampleName": "Blank" if i == 1 else str(42098 + i),
        "Method": "SIMDISTB"} for i in range(1, 61)]


@pytest.fixture
def k(tmp_path, hub, clock):
    kit = Kit(tmp_path, hub, clock)
    cs = fk.FakeCmdChemStation(clock, log_path=tmp_path / "c.log", rows=LAB, columns=COLS,
                               numeric=NUMS)
    kit.cs = kit.pc.cs = kit.pc.mac.cs = cs
    kit.sent = []
    kit.cl.on_sent = kit.sent.append
    return kit


def _write_test(k):
    phase0.write_test(k.cl, "AF26", "SIMDISTB.M", "D7096")
    del k.sent[:]
    k.cs.typed[:] = []


def _commands(k):
    return [c for s in k.sent for c in s["commands"]]


def test_a_60_row_restore_sets_only_the_cells_an_inserted_row_lacks(k):
    before = [dict(r) for r in k.cs.table]
    _write_test(k)
    assert phase0.restore(k.cl, "D7096") == 60
    assert k.cs.table == before
    sets = [c for c in _commands(k) if c.startswith(("SetTabVal", "SetTabText"))]
    # an inserted row holds every column's default: only Vial (but row 1's) and
    # SampleName differ in the lab's rows; Method is always written (the review of 25a9af7)
    assert len(sets) == 59 + 60 + 60
    assert not any('"InjVial"' in c or '"CalLevel"' in c for c in sets)
    files = [s for s in k.sent if s["commands"]]
    # the rows inserted, then the cells: each in files of up to BATCH_C commands
    assert len(files) == -(-(1 + 60) // ml.BATCH_C) + -(-len(sets) // ml.BATCH_C)
    assert all(len(s["commands"]) <= ml.BATCH_C for s in files)


def test_what_an_inserted_row_holds_is_read_not_assumed(k):
    before = [dict(r) for r in k.cs.table]
    _write_test(k)
    k.cs.columns = dict(k.cs.columns, CalLevel=0)          # this ChemStation inserts CalLevel 0
    assert phase0.restore(k.cl, "D7096") == 60
    assert k.cs.table == before
    sets = [c for c in _commands(k) if '"CalLevel"' in c]
    assert len(sets) == 60                                  # every row's 1 is set


def test_a_middle_row_inserted_differently_sets_just_its_cell_never_a_rewrite(k):
    """The review of 25a9af7: a compare that differs after cells were left never empties
    the table again; ChemStation's readiness is read again, and only cells this write
    left are set (no DelTabRow), then compared again."""
    before = [dict(r) for r in k.cs.table]
    _write_test(k)
    real = k.cs._ins_row
    n = []

    def ins():
        real()
        n.append(1)
        if len(n) == 30:                                    # one row in the middle differs
            k.cs.table[-1]["CalLevel"] = 4
    k.cs._ins_row = ins
    assert phase0.restore(k.cl, "D7096") == 60
    assert k.cs.table == before
    assert sum(1 for c in _commands(k) if c.startswith("DelTabRow")) == 1
    assert [c for c in _commands(k) if '"CalLevel"' in c] == [
        'SetTabVal _SEQUENCE[1], "SeqTable1", 30, "CalLevel", 1']


def test_the_hubs_block_write_is_batched_and_still_read_back(k):
    from seqkit import go, BLANK, QC  # noqa: F401
    runs = [{"id": 1, "vial": 1, "name": "Blank", "kind": "blank", "method": "SIMDISTB.M",
             "data_file": "GC2_R000001", "instrument_name": "D7096"},
            {"id": 2, "vial": 2, "name": "AF26", "kind": "qc", "method": "SIMDISTB.M",
             "data_file": "GC2_R000002", "instrument_name": "D7096"}]
    rows, _kinds = seqtable.write_block(k.cl, runs)
    files = [s for s in k.sent if s["commands"]]
    assert len(files) <= 2                                  # rows inserted, then their cells
    assert [(r["Vial"], r["SampleName"]) for r in k.cs.table] == [(1, "Blank"), (2, "AF26")]
    # Method is always written (the review of 25a9af7), even where an inserted row holds it
    assert len([c for c in _commands(k) if '"Method"' in c]) == 2
