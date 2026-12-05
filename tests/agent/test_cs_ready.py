"""Review fixes 5 and 11: before writing the table and before every
RunSequence the agent reads ``StartSequenceAllowed()``, ``_SequenceOn`` and
``ACQSTATUS$`` back through the file and refuses unless ChemStation allows a
start and is idle; ChemStation's main window must take input (no dialog
open) and its title must name the GC's configured ChemStation name. An
unknown state is never idle. Nothing is written or run otherwise."""
from __future__ import annotations

import pytest

from fakes import fake_cmdline as fk
from seqkit import BLANK, QC, TableKit, go
from gc_agent.chemstation import seqtable


@pytest.fixture
def kit(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    k.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    return k


def _writes(kit):
    return [t for t in kit.cs.typed if t.startswith(("DelTabRow", "InsTabRow", "SetTab",
                                                     "RunSequence"))]


def _error(kit):
    return kit.hub.cs_run_reports[0][1]["error"]


def test_a_run_started_at_the_pc_refuses_the_go(kit):
    kit.cs._acq("RUN")                              # a single run at the PC, no sequence
    kit.step(2)
    assert kit.reports() == [(1, "refused")] and kit.cs.typed == []


def test_a_sequence_the_log_hasnt_shown_yet_refuses(kit):
    kit.cs.seq_on = 1                               # ChemStation says so; the log doesn't yet
    kit.step(2)
    assert kit.reports() == [(1, "refused")]
    assert "sequence is on" in _error(kit) and _writes(kit) == []


def test_chemstation_saying_no_start_refuses(kit):
    kit.cs.dialog_open = True                       # the sequence table window is open
    kit.step(2)
    assert kit.reports() == [(1, "refused")]
    assert "can't start" in _error(kit) and _writes(kit) == []


def test_a_dialog_in_front_refuses_before_anything_is_typed(kit):
    kit.win.windows[fk.TOP]["enabled"] = False      # a modal dialog disables the main window
    kit.step(2)
    assert kit.reports() == [(1, "refused")]
    assert "dialog" in _error(kit) and kit.cs.typed == []


def test_the_window_must_be_the_gcs(kit):
    kit.win.windows[fk.TOP]["title"] = "D7097 (online): Method and Run Control "
    kit.step(2)
    assert kit.reports() == [(1, "refused")]
    assert "D7097" in _error(kit) and kit.cs.typed == []


def test_an_unknown_state_is_never_idle(kit):
    kit.cs.acq = "INITIALIZING"                    # readback: not idle
    kit.step(2)
    assert kit.reports() == [(1, "refused")] and _writes(kit) == []


def test_the_log_saying_nothing_is_never_idle():
    from gc_agent.chemstation import corelog
    st = corelog.LogState()
    assert seqtable.idle(st) is False
    st.sequence_on, st.acq_status = 0, "PRERUN"
    assert seqtable.idle(st) is True
    st.acq_status = None
    assert seqtable.idle(st) is False


def test_it_checks_again_right_before_runsequence(kit):
    def hook(text):
        if text.startswith("InsTabRow"):
            kit.cs.dialog_open = True               # someone opens the sequence table meanwhile
    kit.cs.on_command = hook
    kit.step(2)
    assert kit.reports() == [(1, "refused")] and "RunSequence" not in kit.cs.typed


def test_a_ready_chemstation_runs(kit):
    kit.step(2)
    assert kit.typed("RunSequence") == ["RunSequence"]
    reads = " ".join(t for t in kit.cs.typed if t.startswith("Print #"))
    assert "StartSequenceAllowed()" in reads and "_SequenceOn" in reads and "ACQSTATUS$" in reads
