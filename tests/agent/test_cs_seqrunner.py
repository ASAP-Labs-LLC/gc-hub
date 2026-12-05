"""v9.4 (spec §27): the table runner. On the hub's go it writes the go run
and the hub's table into ChemStation's sequence table, reads it back, and
types RunSequence; it reports each row from ChemStation's own log; when a
QC row's run starts it types PauseSequence (ChemStation stops after that
run), asks the hub, and types ResumeSequence only on the hub's go for the
next row (a fail stays paused: QC only). Abort is StopMethod."""
from __future__ import annotations

import pytest

from seqkit import BLANK, QC, S1, S2, STOP, TableKit, go, hold, run
from gc_agent.chemstation import seqrunner


@pytest.fixture
def kit(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    return k


def _seq(kit, *answers):
    kit.hub.cs_next_script = [(200, a, 0) for a in answers]
    kit.hub.cs_next_default = (200, hold("nothing-to-run"))


def test_go_writes_the_table_reads_it_back_and_runs_it(kit):
    _seq(kit, go(BLANK, [QC, S1, S2]))
    kit.step(2)
    assert kit.typed("RunSequence") == ["RunSequence"]
    assert [r["SampleName"] for r in kit.cs.table] == ["Blank", "AF26", "26-1183", "26-1184"]
    body = kit.hub.cs_next_calls[0][1]
    assert body["table"] is True and body["restarted"] is True
    assert kit.reports()[0] == (1, "started")


def test_rows_report_from_the_log_and_the_qc_pauses(kit):
    _seq(kit, go(BLANK, [QC, S1, S2]))
    assert kit.run_until(lambda: (2, "running") in kit.reports())
    assert (1, "ended") in kit.reports()
    assert kit.typed("PauseSequence") == ["PauseSequence"]          # at the QC's injection
    assert kit.run_until(lambda: (2, "ended") in kit.reports())
    kit.step(200)
    assert kit.cs.paused and kit.cs.seq_on == 1                      # stopped after the QC
    assert len(kit.cs.injections) == 2
    assert kit.typed("ResumeSequence") == []                         # the hub held (no verdict)


def test_a_pass_resumes_only_on_the_go_for_the_next_row(kit):
    _seq(kit, go(BLANK, [QC, S1, S2]), hold(), go(S1, [S2]))
    assert kit.run_until(lambda: kit.cs.paused)
    assert kit.run_until(lambda: kit.typed("ResumeSequence") == ["ResumeSequence"])
    assert kit.run_until(lambda: (4, "ended") in kit.reports())
    assert [s for r, s in kit.reports() if r == 3] == ["running", "ended"]
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    assert len(kit.cs.injections) == 4 and kit.runner.t is None


def test_a_failed_qc_stays_paused(kit):
    _seq(kit, go(BLANK, [QC, S1, S2]))
    kit.hub.cs_next_default = (200, hold("qc-only"))
    assert kit.run_until(lambda: kit.cs.paused)
    kit.step(500)
    assert kit.cs.paused and len(kit.cs.injections) == 2
    assert kit.typed("ResumeSequence") == [] and kit.typed("StopMethod") == []


def test_a_different_go_after_the_qc_rewrites_the_table(kit):
    cal = run(9, 100, "CAL-B", "cal")
    _seq(kit, go(BLANK, [QC, S1]), go(cal, [QC]))
    assert kit.run_until(lambda: kit.typed("RunSequence") == ["RunSequence"] * 2)
    assert kit.typed("StopMethod") == ["StopMethod"]
    assert [r["SampleName"] for r in kit.cs.table] == ["CAL-B", "AF26"]
    assert kit.run_until(lambda: (9, "running") in kit.reports())


def test_stop_while_paused_ends_chemstations_sequence(kit):
    _seq(kit, go(BLANK, [QC, S1]), STOP)
    assert kit.run_until(lambda: kit.typed("StopMethod") == ["StopMethod"])
    kit.step(5)
    assert kit.cs.seq_on == 0 and len(kit.cs.injections) == 2


def test_a_table_that_reads_back_wrong_refuses_the_go(kit):
    real = kit.cs.enter

    def enter():
        kit.cs.box_text = kit.cs.box_text.replace('"26-1183"', '"26-118"')
        real()
    kit.cs.enter = enter
    _seq(kit, go(BLANK, [QC, S1]))
    kit.step(2)
    assert (1, "refused") in kit.reports()
    err = [b for r, b in kit.hub.cs_run_reports if r == 1][0]["error"]
    assert "row 3" in err and "SampleName" in err
    assert kit.typed("RunSequence") == []


def test_consent_off_refuses_and_types_nothing(kit):
    kit.consent = False
    _seq(kit, go(BLANK, [QC]))
    kit.step(2)
    assert kit.reports() == [(1, "refused")]
    assert kit.cs.typed == []


def test_a_sequence_running_at_the_pc_refuses(kit):
    kit.cs.table.append({"Vial": 5, "SampleName": "x", "Method": "D2887", "Inj": 1,
                         "SampleType": 1, "DataFile": "", "Comment": ""})
    kit.cs.run_sequence()
    kit.step()
    _seq(kit, go(BLANK, [QC]))
    kit.step(2)
    assert (1, "refused") in kit.reports()
    assert "RunSequence" not in kit.cs.typed


def test_another_instrument_name_refuses(kit):
    _seq(kit, go(run(1, 1, "Blank", "blank", inst="GC-1"), [QC]))
    kit.step(2)
    assert kit.reports() == [(1, "refused")]
    assert kit.cs.typed == []


@pytest.mark.parametrize("table", [[BLANK], [QC, QC], [dict(QC, vial=0)], "x",
                                   [dict(QC, data_file=BLANK["data_file"])]])
def test_a_bad_table_starts_nothing(kit, table):
    _seq(kit, go(BLANK, table))
    kit.step(2)
    assert kit.cs.typed == [] and kit.reports() == []


def test_the_hubs_pause_reaches_chemstation_before_the_next_row(kit):
    _seq(kit, go(BLANK, [S1, S2]))
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    kit.runner.set_sequence(7, state="paused")
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    kit.hub.cs_next_default = (200, hold("paused"))
    kit.step(400)
    assert kit.cs.paused and len(kit.cs.injections) == 1
    kit.runner.set_sequence(7, state="running")
    kit.hub.cs_next_script = [(200, go(S1, [S2]), 0)]
    assert kit.run_until(lambda: kit.typed("ResumeSequence") == ["ResumeSequence"])


def test_abort_is_stopmethod_and_fails_the_row(kit):
    _seq(kit, go(BLANK, [QC]))
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    kit.hub.cs_control_queue = []
    out = kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                     "issued_by": "Ryan"})
    assert out == "sent"
    assert kit.typed("StopMethod") == ["StopMethod"]
    assert kit.run_until(lambda: (1, "failed") in kit.reports())
    assert kit.hub.cs_control_reports[-1][1]["state"] == "done"


def test_wake_asks_at_once_and_load_method_is_refused(kit):
    assert kit.runner.handle_request({"id": "csr_2", "op": "wake", "args": {}}) == "done"
    assert kit.runner.handle_request({"id": "csr_3", "op": "load-method",
                                      "args": {"method": "D2887.M"}}) == "refused"


def test_a_restart_mid_table_pauses_chemstation_and_says_unknown(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [S1, S2]))
    assert k.run_until(lambda: (1, "running") in k.reports())
    k.runner = k.make_runner()                     # the agent restarted (same ledger)
    k.runner.set_sequence(7)
    calls = len(k.hub.cs_next_calls)
    k.step()
    assert (1, "unknown") in k.reports()
    assert k.typed("PauseSequence") == ["PauseSequence"]
    k.step(3)
    assert len(k.hub.cs_next_calls) > calls
    assert k.hub.cs_next_calls[calls][1]["restarted"] is True


def test_a_sequence_stopped_at_the_pc_while_paused_refuses_the_next_row(kit):
    _seq(kit, go(BLANK, [QC, S1]))
    assert kit.run_until(lambda: kit.cs.paused)
    kit.cs.stop_method()                           # a person at the PC
    kit.step(3)
    assert (3, "refused") in kit.reports()
    calls = len(kit.hub.cs_next_calls)
    kit.step(20)
    assert kit.typed("RunSequence") == ["RunSequence"]
    assert len(kit.hub.cs_next_calls) == calls     # it never starts it again by itself


def test_a_vial_chemstation_did_not_expect_pauses(kit):
    _seq(kit, go(BLANK, [S1, S2]))
    kit.step(2)
    kit.cs.table[1]["Vial"] = 9                    # ChemStation injects another vial
    assert kit.run_until(lambda: (3, "unknown") in kit.reports())
    assert "PauseSequence" in kit.cs.typed


def test_the_qc_pause_needs_no_hub(kit):
    _seq(kit, go(BLANK, [QC, S1]))
    kit.step(2)
    kit.hub.go_down()
    assert kit.run_until(lambda: kit.cs.paused)
    assert len(kit.cs.injections) == 2
    kit.hub.come_back()
    assert kit.run_until(lambda: (2, "ended") in kit.reports())
    order = [s for r, s in kit.reports() if r in (1, 2)]
    assert order == ["started", "running", "ended", "running", "ended"]


def test_block_names_the_row_in_progress(kit):
    _seq(kit, go(BLANK, [QC]))
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    assert kit.runner.run_block() == {"id": 1, "state": "running"}
    assert kit.runner.busy()


def test_parse_table():
    ok = seqrunner.parse_table({"table": [QC, S1]}, BLANK)
    assert [r["id"] for r in ok] == [2, 3]
    assert seqrunner.parse_table({}, BLANK) == []
    assert seqrunner.parse_table({"table": [BLANK]}, BLANK) is None


@pytest.mark.parametrize("state", [None, "starting", "running"])
def test_only_a_paused_or_gone_hub_sequence_pauses(kit, state):
    _seq(kit, go(BLANK, [S1]))
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    kit.runner.set_sequence(7, state=state)
    kit.step(3)
    assert kit.typed("PauseSequence") == []
    kit.runner.set_sequence(None)                  # cancelled in the hub
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
