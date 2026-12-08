"""Review fix 6, over the GC Hub macro (v9.5, spec §28): when the macro took
a command but didn't answer in time (MacroLink's NotTaken) it may or may
not have run. For RunSequence, StopMethod and PauseSequence that is
"unknown", never "refused": the agent watches ChemStation's log and reports
what actually happened. Here ChemStation's own processor is busy with the
command for longer than the macro waits (30 s, so it answers RUNNING): it
runs late (``slow``), or it never runs (``lost``)."""
from __future__ import annotations

import pytest

from seqkit import BLANK, QC, S1, S2, TableKit, go
from test_cs_phase0 import Kit


@pytest.fixture
def kit(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)                   # the product's safe default: CP mode
    k.runner.set_sequence(7)
    return k


def _late(kit, word, secs=40):
    kit.pc.mac.slow[word.lower()] = secs                 # it runs, after the macro gave up


def _lost(kit, word, secs=40):
    kit.pc.mac.lost[word.lower()] = secs                 # it never runs


def test_runsequence_taken_late_is_followed_not_refused(kit):
    _late(kit, "RunSequence")
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    kit.step(1)
    assert (1, "refused") not in kit.reports()
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    assert [s for r, s in kit.reports() if r == 1][:2] == ["started", "running"]


def test_runsequence_never_taken_is_failed_after_the_log_shows_nothing(kit):
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    _lost(kit, "RunSequence")
    kit.step(1)
    assert (1, "refused") not in kit.reports()
    assert kit.run_until(lambda: (1, "failed") in kit.reports(), limit=100)
    err = [b for r, b in kit.hub.cs_run_reports if r == 1][-1]["error"]
    assert "didn't answer in time" in err and kit.cs.seq_on == 0


def test_an_abort_not_seen_taken_is_reported_from_the_log(kit):
    kit.runner.abort_wait_s = 0.0     # v9.5.2: the autosampler wait is test_cs_abort_waits.py's
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    _late(kit, "StopMethod")
    out = kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                     "issued_by": "Ryan"})
    assert out == "sent"
    assert kit.run_until(lambda: any(r == "csr_1" and b["state"] == "done"
                                     for r, b in kit.hub.cs_control_reports))
    assert (1, "failed") in kit.reports()


def test_an_abort_chemstation_never_took_is_sent_again(kit):
    """(Round 3, B6: an abort's StopMethod is tried again, at most 3 times in all,
    and its report waits for every try.)"""
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    _lost(kit, "StopMethod")
    kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {}, "issued_by": "Ryan"})
    assert kit.run_until(lambda: any(r == "csr_1" and b["state"] in ("done", "failed")
                                     for r, b in kit.hub.cs_control_reports), limit=200)
    assert [b for r, b in kit.hub.cs_control_reports if r == "csr_1"][-1]["state"] == "done"
    assert kit.typed("StopMethod") == ["StopMethod"] and kit.cs.seq_on == 0


def test_a_pause_not_seen_taken_is_tried_again_only_if_the_log_says_so(kit):
    kit.hub.cs_next_script = [(200, go(S1, [S2, QC]), 0)]
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    _late(kit, "PauseSequence")
    kit.runner.set_sequence(7, state="paused")
    kit.step()
    assert kit.run_until(lambda: (3, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    assert kit.typed("PauseSequence") == ["PauseSequence"]     # the log showed it pausing
    assert len(kit.cs.injections) == 1


def test_the_test_run_taken_late_is_done_from_the_log(tmp_path, hub, clock):
    k = Kit(tmp_path, hub, clock)
    k.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    k.pc.mac.slow["runsequence"] = 40
    assert k.req("run-test", rid="csr_2", qc_name="AF26") == "sent"
    for _ in range(600):
        k.step(dt=5.0)
        if k.final("csr_2") is not None:
            break
    assert k.final("csr_2")["state"] == "done", k.final("csr_2")
