"""Round 3 (the blind re-review's block scenarios, ported): GC-2 logs an edit
collision at the start of most sequences, so the agent takes its baseline
when the sequence first shows on; a finished block is cleared from
ChemStation, so a person pressing Run at the PC can't run it again."""
from __future__ import annotations

import pytest

from seqkit import QC, S1, S2, TableKit, go, hold, run

QC5 = run(6, 2, "AF26", "qc")


@pytest.fixture
def kit(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    return k


def _seq(kit, *answers, default=None):
    kit.hub.cs_next_script = [(200, a, 0) for a in answers]
    kit.hub.cs_next_default = (200, default or hold("waiting-qc"))


def test_a_start_that_logs_an_edit_collision_like_gc2_runs_to_its_qc(kit):
    """GC-2: 67 of 75 sequence starts log "seqcmd_EditSeq ... there was an edit
    collision" right before StartSequence (the fake does too). The block must
    still run to its QC, and nothing is reported as edited."""
    assert kit.cs.start_collision
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: kit.cs.seq_on == 0 and len(kit.cs.injections) == 3, limit=2000)
    kit.step(50)
    assert len(kit.cs.injections) == 3, "the block was cut short by its own start's log line"
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []
    assert (3, "ended") in kit.reports() and (2, "ended") in kit.reports()
    assert not any(s == "refused" for _r, s in kit.reports())


def test_an_edit_after_the_start_still_stops_the_block(kit):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.cs._set_text("2", "SampleName", "26-9999")          # a person, in ChemStation's editor
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    assert kit.run_until(lambda: (4, "refused") in kit.reports())


# ── round 3, B2: a finished block leaves ChemStation's table ────────────────
def _block_done(kit, n=3):
    assert kit.run_until(lambda: kit.cs.seq_on == 0 and len(kit.cs.injections) == n
                         and kit.runner.t is None, limit=2000)
    kit.step(3)


def test_a_finished_block_is_cleared_from_chemstation(kit):
    """The re-review: after a hold, pressing Run at the PC re-ran the same three
    data-file names. Now the table is emptied (DelTabRow -1, read back as 0)."""
    _seq(kit, go(S1, [S2, QC]))
    _block_done(kit)
    assert kit.cs.table == []
    assert kit.typed("DelTabRow") == ['DelTabRow _SEQUENCE[1], "SeqTable1", -1'] * 2
    last = max(i for i, t in enumerate(kit.cs.typed) if t.startswith("DelTabRow"))
    assert any("NumberOfRows" in t for t in kit.cs.typed[last:])       # read back: 0 rows
    with pytest.raises(Exception, match="empty"):
        kit.cs.run_sequence()                       # a person pressing Run: nothing to run
    names = [f for _r, _v, f in kit.cs.injections]
    assert len(names) == len(set(names)) == 3


def test_a_block_stopped_by_the_hubs_pause_is_cleared_too(kit):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.set_sequence(7, state="paused")
    assert kit.run_until(lambda: kit.cs.seq_on == 0 and kit.runner.t is None, limit=2000)
    kit.step(3)
    assert kit.cs.table == [] and len(kit.cs.injections) == 1


def test_a_block_edited_at_the_pc_is_left_for_the_person(kit):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.cs._set_text("2", "SampleName", "26-9999")          # a person, in ChemStation's editor
    assert kit.run_until(lambda: kit.cs.seq_on == 0 and kit.runner.t is None, limit=2000)
    kit.step(3)
    assert [r["SampleName"] for r in kit.cs.table] == ["26-1183", "26-9999", "AF26"]
    assert kit.typed("DelTabRow") == ['DelTabRow _SEQUENCE[1], "SeqTable1", -1']   # the write's

