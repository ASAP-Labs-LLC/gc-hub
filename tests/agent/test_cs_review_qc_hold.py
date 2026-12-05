"""Blind review of v9.4 (ported): the QC hold must not depend on the agent
typing anything at the QC. With blocks, ChemStation's table ends at the QC,
so nothing runs past it whether ChemStation's window is minimized, someone
is typing in the command line, or the agent is down or restarting."""
import pytest

from fakes import fake_cmdline as fk
from seqkit import BLANK, QC, S1, S2, TableKit, go, hold


@pytest.fixture
def kit(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    return k


def _seq(kit, *answers):
    kit.hub.cs_next_script = [(200, a, 0) for a in answers]
    kit.hub.cs_next_default = (200, hold("qc-only"))       # the QC failed: hold forever


def test_window_minimized_when_qc_starts(kit):
    _seq(kit, go(BLANK, [QC, S1, S2]))
    assert kit.run_until(lambda: kit.cs.phase == "prerun" and kit.cs.row == 1)
    kit.win.windows[fk.TOP]["iconic"] = True            # someone minimized ChemStation
    assert kit.run_until(lambda: (2, "running") in kit.reports())
    kit.step(3)
    kit.win.windows[fk.TOP]["iconic"] = False           # restored a minute later
    kit.step(600)
    assert len(kit.cs.injections) == 2, "ran past the QC: %r" % kit.cs.injections


def test_someone_typing_when_qc_starts(kit):
    _seq(kit, go(BLANK, [QC, S1, S2]))
    assert kit.run_until(lambda: kit.cs.phase == "prerun" and kit.cs.row == 1)
    kit.cs.box_text = "Print _DataFile$"                 # analyst half-way through a command
    assert kit.run_until(lambda: (2, "running") in kit.reports())
    kit.step(3)
    kit.cs.box_text = ""
    kit.step(600)
    assert len(kit.cs.injections) == 2, "ran past the QC: %r" % kit.cs.injections


def test_agent_down_when_qc_starts(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC, S1, S2]))
    assert k.run_until(lambda: k.cs.phase == "prerun" and k.cs.row == 1)
    for _ in range(400):                                 # ChemStation alone for 33 min
        clock.advance(5.0)
        k.cs.tick()
    assert len(k.cs.injections) == 2, "ran past the QC with the agent down: %r" % k.cs.injections
    assert k.cs.seq_on == 0                              # it stopped by itself


def test_agent_restarts_after_the_block_ran_alone(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC, S1, S2]))
    assert k.run_until(lambda: k.cs.phase == "prerun" and k.cs.row == 1)
    for _ in range(400):
        clock.advance(5.0)
        k.cs.tick()
    k.runner = k.make_runner()          # the agent comes back: same ledger
    k.runner.set_sequence(7)
    k.step(50)
    assert len(k.cs.injections) == 2 and k.cs.seq_on == 0
    assert k.typed("RunSequence") == ["RunSequence"]     # nothing started again
    assert any(s == "unknown" for _r, s in k.reports())  # a person resolves what it missed
