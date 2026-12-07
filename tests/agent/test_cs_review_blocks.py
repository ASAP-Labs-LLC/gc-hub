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


# ── round 3, B3: only an empty table, or the hub's own last block, is written over ──
LAB = [{"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB", "Inj": 1, "SampleType": 1,
        "DataFile": "LAB_1", "Comment": ""}]


def _refusal(kit, rid):
    return [b for r, b in kit.hub.cs_run_reports if r == rid and b["state"] == "refused"]


def test_someones_sequence_in_the_table_is_never_written_over(kit):
    kit.cs.table = [dict(r) for r in LAB]                    # the lab's own sequence, loaded
    _seq(kit, go(S1, [S2, QC]))
    kit.step(2)
    got = _refusal(kit, 3)
    assert got and "someone's sequence is in ChemStation's table" in got[0]["error"]
    assert not any(t.startswith(("DelTabRow", "InsTabRow", "SetTab", "RunSequence"))
                   for t in kit.cs.typed)
    assert kit.cs.table == LAB


def test_a_sequence_loaded_after_the_hubs_block_is_never_written_over(kit):
    _seq(kit, go(S1, [S2, QC]))
    _block_done(kit)
    kit.cs.table = [dict(r) for r in LAB]                    # someone loads a sequence
    kit.hub.cs_next_script = [(200, go(run(5, 5, "26-1185"), [QC5]), 0)]   # the QC passed
    assert kit.run_until(lambda: _refusal(kit, 5), limit=200)
    assert kit.cs.table == LAB and kit.typed("RunSequence") == ["RunSequence"]


def test_a_clear_that_failed_after_the_block_is_tried_again_then_the_next_block_runs(kit):
    """Before the re-review of a07ae33 the hub's rows stayed and the next block wrote over
    its own last block; now the failed clear is kept and tried again on the next pass."""
    _seq(kit, go(S1, [S2, QC]))
    real = kit.cs._del_rows
    calls = {"n": 0}

    def del_rows():                                      # the clear after the block fails
        calls["n"] += 1
        if calls["n"] == 2:
            from fakes.fake_cmdline import _CsError
            raise _CsError("not now")
        real()
    kit.cs._del_rows = del_rows
    _block_done(kit)
    kit.step(2)
    assert kit.cs.table == [] and calls["n"] >= 3          # the write's, the clear, its retry
    kit.hub.cs_next_script = [(200, go(run(5, 5, "26-1185"), [QC5]), 0)]   # the QC passed
    assert kit.run_until(lambda: kit.typed("RunSequence") == ["RunSequence"] * 2, limit=200)
    assert [r["SampleName"] for r in kit.cs.table] == ["26-1185", "AF26"]


def test_a_write_that_fails_part_way_is_cleared(kit):
    real = kit.cs.execute

    def execute(text):                      # ChemStation takes a different name than sent
        real(text.replace('"AF26"', '"AF2"'))
    kit.cs.execute = execute
    _seq(kit, go(S1, [S2, QC]))
    kit.step(2)
    assert _refusal(kit, 3) and kit.typed("RunSequence") == []
    assert kit.cs.table == []                                # nothing half-written is left


# ── round 3, B4: Abort in the gap between a block's runs ───────────────────
def test_abort_between_rows_stops_the_block_and_pauses_the_hub(kit):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "ended") in kit.reports())       # row 1 done: cool-down
    assert kit.cs.seq_on == 1 and len(kit.cs.injections) == 1
    out = kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                     "issued_by": "Ryan"})
    assert out == "sent" and kit.typed("StopMethod") == ["StopMethod"]
    assert kit.run_until(lambda: kit.runner.t is None)
    kit.step(20)
    assert len(kit.cs.injections) == 1                                 # nothing more ran
    err = [b for r, b in kit.hub.cs_run_reports if r == 4 and b["state"] == "refused"]
    assert err and "aborted from the hub (Ryan)" in err[0]["error"]   # the hub pauses, alerts
    assert kit.hub.cs_control_reports[-1][1]["state"] == "done"
    assert kit.runner.stopped_seq == 7 and kit.typed("RunSequence") == ["RunSequence"]


# ── round 3, B9: a run the block doesn't have is stopped (seqrunner._injected) ──
def test_a_run_the_block_does_not_have_is_stopped(kit):
    """ChemStation's table ends up with a row the agent didn't write (here added
    as RunSequence is typed, so no edit collision is logged): once ChemStation
    injects it, the agent types StopMethod and reports nothing for it."""
    extra = dict(kit.cs.columns, Vial=9, SampleName="not the hub's", DataFile="X_9")
    real = kit.cs.run_sequence

    def run_with_an_extra_row():
        kit.cs.table.append(dict(extra))
        return real()
    kit.cs.run_sequence = run_with_an_extra_row
    at = []
    kit.cs.on_command = lambda text: at.append(len(kit.cs.injections)) \
        if text == "StopMethod" else None
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: len(kit.cs.injections) == 4, limit=2000)
    kit.step()
    assert kit.typed("StopMethod") == ["StopMethod"] and at == [4]      # once it injected
    assert kit.run_until(lambda: kit.cs.seq_on == 0 and kit.runner.t is None)
    assert {r for r, _s in kit.reports()} == {2, 3, 4}            # nothing for the extra run


def test_a_run_pressed_at_the_pc_just_before_the_clear_keeps_its_table(kit):
    """The third review: seconds pass between the block's end and DelTabRow; if
    a person presses Run in them, ChemStation's own answers (_SequenceOn,
    StartSequenceAllowed()) read right before DelTabRow stop the clear."""
    _seq(kit, go(S1, [S2, QC]))
    real = kit.runner._is_last

    def is_last_then_someone_presses_run():
        ours = real()
        if ours and kit.cs.seq_on == 0:
            kit.cs.run_sequence()                      # Run pressed at the PC
        return ours
    kit.runner._is_last = is_last_then_someone_presses_run
    assert kit.run_until(lambda: len(kit.cs.injections) >= 4, limit=3000)
    assert kit.typed("DelTabRow") == ['DelTabRow _SEQUENCE[1], "SeqTable1", -1']  # the write's
    assert kit.cs.edits_while_running == 0
