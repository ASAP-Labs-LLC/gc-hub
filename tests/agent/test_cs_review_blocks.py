"""Round 3 (the blind re-review's block scenarios, ported): GC-2 logs an edit
collision at the start of most sequences, so the agent takes its baseline
when the sequence first shows on; a finished block is cleared from
ChemStation, so a person pressing Run at the PC can't run it again."""
from __future__ import annotations

import pytest

from seqkit import QC, S1, S2, TableKit, go, hold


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
