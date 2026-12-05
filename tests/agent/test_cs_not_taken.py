"""Review fix 6: when the box doesn't clear in time (cmdline.NotTaken) the
command may or may not have run. For RunSequence, StopMethod and
PauseSequence that is "unknown", never "refused": the agent watches
ChemStation's log and reports what actually happened."""
from __future__ import annotations

import pytest

from seqkit import BLANK, QC, S1, S2, TableKit, go, hold
from test_cs_phase0 import Kit


@pytest.fixture
def kit(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.cl.take_timeout_s = 1
    k.runner.set_sequence(7)
    return k


def _sticky_on(kit, word):
    """ChemStation runs ``word`` but its box doesn't clear (only for that command)."""
    real = kit.cs.enter

    def enter():
        if kit.cs.box_text == word:
            kit.cs.sticky_box = True
        real()
    kit.cs.enter = enter

    def after(text):
        pass
    return enter


def _unstick(kit):
    kit.cs.sticky_box = False
    kit.cs.box_text = ""


def test_runsequence_taken_late_is_followed_not_refused(kit):
    _sticky_on(kit, "RunSequence")
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    kit.step(1)
    _unstick(kit)
    assert (1, "refused") not in kit.reports()
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    assert [s for r, s in kit.reports() if r == 1][:2] == ["started", "running"]


def test_runsequence_never_taken_is_failed_after_the_log_shows_nothing(kit):
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    real = kit.cs.enter

    def enter():
        if kit.cs.box_text == "RunSequence":
            kit.cs.busy = True                   # it never takes it
            return
        real()
    kit.cs.enter = enter
    orig_post = kit.win.post_enter

    def post(h):
        if kit.cs.box_text == "RunSequence":
            kit.cs.busy = True
        return orig_post(h)
    kit.win.post_enter = post
    kit.step(1)
    kit.cs.busy = False
    assert (1, "refused") not in kit.reports()
    assert kit.run_until(lambda: (1, "failed") in kit.reports(), limit=100)
    err = [b for r, b in kit.hub.cs_run_reports if r == 1][-1]["error"]
    assert "didn't clear" in err and kit.cs.seq_on == 0


def test_an_abort_not_seen_taken_is_reported_from_the_log(kit):
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    kit.cs.sticky_box = True                     # StopMethod runs; the box keeps it
    out = kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                     "issued_by": "Ryan"})
    _unstick(kit)
    assert out == "sent"
    assert kit.run_until(lambda: any(r == "csr_1" and b["state"] == "done"
                                     for r, b in kit.hub.cs_control_reports))
    assert (1, "failed") in kit.reports()


def test_an_abort_chemstation_never_took_is_typed_again(kit):
    """(Round 3, B6: an abort's StopMethod is tried again, at most 3 times in all,
    and its report waits for every try.)"""
    kit.hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    kit.cs.busy = True
    kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {}, "issued_by": "Ryan"})
    kit.cs.busy = False
    kit.cs.box_text = ""
    assert kit.run_until(lambda: any(r == "csr_1" and b["state"] in ("done", "failed")
                                     for r, b in kit.hub.cs_control_reports), limit=200)
    assert [b for r, b in kit.hub.cs_control_reports if r == "csr_1"][-1]["state"] == "done"
    assert kit.typed("StopMethod") == ["StopMethod"] and kit.cs.seq_on == 0


def test_a_pause_not_seen_taken_is_tried_again_only_if_the_log_says_so(kit):
    kit.hub.cs_next_script = [(200, go(S1, [S2, QC]), 0)]
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.cs.sticky_box = True                     # PauseSequence runs; the box keeps it
    kit.runner.set_sequence(7, state="paused")
    kit.step()
    _unstick(kit)
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    assert kit.run_until(lambda: (3, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    assert kit.typed("PauseSequence") == ["PauseSequence"]     # the log showed it pausing
    assert len(kit.cs.injections) == 1


def test_the_test_run_taken_late_is_done_from_the_log(tmp_path, hub, clock):
    k = Kit(tmp_path, hub, clock)
    k.cl.take_timeout_s = 1
    k.req("write-test-table", rid="csr_1", qc_name="AF26", method="SIMDISTB.M")
    _sticky_on(k, "RunSequence")
    assert k.req("run-test", rid="csr_2", qc_name="AF26") == "sent"
    _unstick(k)
    for _ in range(600):
        k.step(dt=5.0)
        if k.final("csr_2") is not None:
            break
    assert k.final("csr_2")["state"] == "done", k.final("csr_2")
