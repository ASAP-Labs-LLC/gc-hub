"""v9.4 (spec §27, coordinator's ruling: blocks, D17's lease): ChemStation's
table only ever holds the hub's go run and the runs after it up to and
including the next QC. The agent writes that block, reads it back, types
RunSequence and reports each row from ChemStation's log; ChemStation stops by
itself after the block. Then the agent asks the hub: a go (after the QC
passed) writes the next block into the idle table. If the agent or the hub is
gone, nothing runs past the QC. The hub's Pause is PauseSequence and then
StopMethod once the run in progress ended; Abort is StopMethod."""
from __future__ import annotations

import pytest

from seqkit import BLANK, QC, S1, S2, STOP, TableKit, go, hold, run
from gc_agent.chemstation import seqrunner


@pytest.fixture
def kit(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    return k


def _seq(kit, *answers, default=None):
    kit.hub.cs_next_script = [(200, a, 0) for a in answers]
    kit.hub.cs_next_default = (200, default or hold("nothing-to-run"))


def test_go_writes_the_block_reads_it_back_and_runs_it(kit):
    _seq(kit, go(BLANK, [QC]))
    kit.step(2)
    assert kit.typed("RunSequence") == ["RunSequence"]
    assert [r["SampleName"] for r in kit.cs.table] == ["Blank", "AF26"]
    body = kit.hub.cs_next_calls[0][1]
    assert body["table"] is True and body["restarted"] is True
    assert kit.reports()[0] == (1, "started")


def test_the_block_never_holds_more_than_the_next_qc(kit):
    _seq(kit, go(BLANK, [QC, S1, S2]))                # a hub that sent more: cut at the QC
    kit.step(2)
    assert [r["SampleName"] for r in kit.cs.table] == ["Blank", "AF26"]


def test_chemstation_stops_by_itself_after_the_qc(kit):
    _seq(kit, go(BLANK, [QC]), default=hold("waiting-qc"))
    assert kit.run_until(lambda: (2, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    kit.step(300)
    assert len(kit.cs.injections) == 2
    assert kit.typed("PauseSequence") == [] and kit.typed("ResumeSequence") == []
    assert [s for r, s in kit.reports() if r == 1] == ["started", "running", "ended"]


def test_a_pass_writes_the_next_block_into_the_idle_table(kit):
    _seq(kit, go(BLANK, [QC]), hold("waiting-qc"), go(S1, [S2]))
    assert kit.run_until(lambda: kit.typed("RunSequence") == ["RunSequence"] * 2)
    assert [r["SampleName"] for r in kit.cs.table] == ["26-1183", "26-1184"]
    assert kit.run_until(lambda: (4, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    assert len(kit.cs.injections) == 4 and kit.runner.t is None


def test_a_failed_qc_starts_nothing_more(kit):
    _seq(kit, go(BLANK, [QC]), default=hold("qc-only"))
    assert kit.run_until(lambda: (2, "ended") in kit.reports())
    kit.step(500)
    assert len(kit.cs.injections) == 2 and kit.typed("RunSequence") == ["RunSequence"]


def test_stop_after_the_block_starts_nothing_and_stops_asking(kit):
    _seq(kit, go(BLANK, [QC]), STOP)
    assert kit.run_until(lambda: kit.runner.stopped_seq == 7)
    calls = len(kit.hub.cs_next_calls)
    kit.step(50)
    assert len(kit.hub.cs_next_calls) == calls and kit.typed("RunSequence") == ["RunSequence"]


def test_a_table_that_reads_back_wrong_refuses_the_go(kit):
    real = kit.cs.execute

    def execute(text):                      # ChemStation takes a different name than sent
        real(text.replace('"AF26"', '"AF2"'))
    kit.cs.execute = execute
    _seq(kit, go(BLANK, [QC]))
    kit.step(2)
    assert (1, "refused") in kit.reports()
    err = [b for r, b in kit.hub.cs_run_reports if r == 1][0]["error"]
    assert "row 2" in err and "SampleName" in err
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
    assert kit.typed("RunSequence") == [] and not any(
        t.startswith(("DelTabRow", "InsTabRow", "SetTab")) for t in kit.cs.typed)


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


def test_the_hubs_pause_stops_after_the_run_in_progress(kit):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.set_sequence(7, state="paused")
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    assert kit.typed("StopMethod") == []                    # the run in progress finishes
    assert kit.run_until(lambda: (3, "ended") in kit.reports())
    assert kit.run_until(lambda: kit.typed("StopMethod") == ["StopMethod"])
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    kit.step(300)
    assert len(kit.cs.injections) == 1 and kit.runner.t is None
    assert (4, "refused") not in kit.reports()              # the hub stopped it, not a person
    kit.runner.set_sequence(7, state="running")             # resumed: the next block
    kit.hub.cs_next_script = [(200, go(S2, [QC]), 0)]
    assert kit.run_until(lambda: kit.typed("RunSequence") == ["RunSequence"] * 2)


def test_abort_is_stopmethod_and_fails_the_row(kit):
    kit.runner.abort_wait_s = 0.0     # v9.5.2: the autosampler wait is test_cs_abort_waits.py's
    _seq(kit, go(BLANK, [QC]))
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    out = kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                     "issued_by": "Ryan"})
    assert out == "sent"
    assert kit.typed("StopMethod") == ["StopMethod"]
    assert kit.run_until(lambda: (1, "failed") in kit.reports())
    assert kit.hub.cs_control_reports[-1][1]["state"] == "done"
    assert (2, "refused") not in kit.reports()


def test_wake_asks_at_once_and_load_method_is_refused(kit):
    assert kit.runner.handle_request({"id": "csr_2", "op": "wake", "args": {}}) == "done"
    assert kit.runner.handle_request({"id": "csr_3", "op": "load-method",
                                      "args": {"method": "D2887.M"}}) == "refused"


def test_a_restart_mid_block_says_unknown_and_stops_after_the_run(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: (1, "running") in k.reports())
    k.runner = k.make_runner()                     # the agent restarted (same ledger)
    k.runner.set_sequence(7)
    calls = len(k.hub.cs_next_calls)
    k.step()
    assert (1, "unknown") in k.reports()
    assert k.typed("PauseSequence") == ["PauseSequence"]
    assert k.run_until(lambda: k.cs.seq_on == 0)
    assert len(k.cs.injections) == 1 and k.typed("StopMethod") == ["StopMethod"]
    k.step(3)
    assert len(k.hub.cs_next_calls) > calls
    assert k.hub.cs_next_calls[calls][1]["restarted"] is True


def test_a_sequence_stopped_at_the_pc_refuses_the_next_row(kit):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "ended") in kit.reports())
    kit.cs.stop_method()                           # a person at the PC, between runs
    kit.step(3)
    assert (4, "refused") in kit.reports()
    calls = len(kit.hub.cs_next_calls)
    kit.step(20)
    assert kit.typed("RunSequence") == ["RunSequence"]
    assert len(kit.hub.cs_next_calls) == calls     # it never starts it again by itself


def test_a_vial_chemstation_did_not_expect_stops_the_block(kit):
    _seq(kit, go(S1, [S2, QC]))
    kit.step(2)
    kit.cs.table[1]["Vial"] = 9                    # ChemStation injects another vial
    assert kit.run_until(lambda: (4, "unknown") in kit.reports())
    assert "StopMethod" in kit.cs.typed
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    assert len(kit.cs.injections) == 2


def test_the_block_runs_to_its_qc_with_the_hub_gone(kit):
    _seq(kit, go(BLANK, [QC]))
    kit.step(2)
    kit.hub.go_down()
    assert kit.run_until(lambda: kit.cs.seq_on == 0 and len(kit.cs.injections) == 2)
    kit.step(100)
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


@pytest.mark.parametrize("state", [None, "starting", "running"])
def test_only_a_paused_or_gone_hub_sequence_stops_it(kit, state):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.set_sequence(7, state=state)
    kit.step(3)
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []
    kit.runner.set_sequence(None)                  # cancelled in the hub
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]


def test_parse_table_cuts_after_the_first_qc():
    assert [r["id"] for r in seqrunner.parse_table({"table": [QC, S1]}, BLANK)] == [2]
    assert seqrunner.parse_table({"table": [S1, QC]}, BLANK) is not None
    assert seqrunner.parse_table({"table": [S1]}, QC) == []        # a QC go runs alone
    assert seqrunner.parse_table({}, BLANK) == []
    assert seqrunner.parse_table({"table": [BLANK]}, BLANK) is None


def test_abort_never_stops_a_run_the_hub_did_not_start(kit):
    """Review fix 7: with no block of the hub's in ChemStation (a person's own
    run or sequence), Abort types nothing."""
    kit.cs.table.append({"Vial": 5, "SampleName": "x", "Method": "D2887", "Inj": 1,
                         "SampleType": 1, "DataFile": "", "Comment": ""})
    kit.cs.run_sequence()                          # a person's sequence at the PC
    kit.step()
    out = kit.runner.handle_request({"id": "csr_9", "op": "abort", "args": {},
                                     "issued_by": "Ryan"})
    assert out == "refused" and "StopMethod" not in kit.cs.typed
    kit.outbox.deliver(kit.client)
    assert "hub" in kit.hub.cs_control_reports[-1][1]["error"]
    assert kit.cs.seq_on == 1


def test_a_table_edited_at_the_pc_during_the_block_stops_it(kit):
    """Review fix 10: ChemStation takes table edits while a sequence runs (GC-2's
    log: "there was an edit collision"); if someone edits the hub's block at the
    PC, the agent stops it after the run in progress and says why."""
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.cs._set_text("2", "SampleName", "26-9999")          # a person, in ChemStation's editor
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    assert kit.run_until(lambda: (4, "refused") in kit.reports())
    assert kit.cs.seq_on == 0 and len(kit.cs.injections) == 1
    err = [b for r, b in kit.hub.cs_run_reports if r == 4][-1]["error"]
    assert "edited" in err


def test_an_abort_watched_when_the_agent_restarted_is_reported(tmp_path, hub, clock):
    """Round 3, B5: the abort's watch survives a restart as a report, never silence."""
    k = TableKit(tmp_path, hub, clock)
    k.runner.abort_wait_s = 0.0     # v9.5.2: the autosampler wait is test_cs_abort_waits.py's
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: (1, "running") in k.reports())
    k.cs.stop_method = lambda: None                         # ChemStation doesn't stop (yet)
    assert k.runner.handle_request({"id": "csr_1", "op": "abort", "args": {},
                                    "issued_by": "Ryan"}) == "sent"
    k.step()
    k.runner = k.make_runner()                              # the agent restarts
    k.runner.set_sequence(7)
    k.step(2)
    got = [b for r, b in k.hub.cs_control_reports if r == "csr_1" and b["state"] != "accepted"]
    assert got and got[0]["state"] == "failed" and got[0]["error"].startswith("unknown:")


def test_an_abort_right_after_a_restart_is_not_mistaken_for_an_old_one(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.abort_wait_s = 0.0     # v9.5.2: the autosampler wait is test_cs_abort_waits.py's
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: (1, "running") in k.reports())
    k.runner = k.make_runner()                              # restarted; no pass yet
    k.runner.abort_wait_s = 0.0
    k.runner.set_sequence(7)
    assert k.runner.handle_request({"id": "csr_5", "op": "abort", "args": {},
                                    "issued_by": "Ryan"}) == "sent"
    k.step(3)
    got = [b for r, b in k.hub.cs_control_reports if r == "csr_5" and b["state"] != "accepted"]
    assert not got or not (got[0].get("error") or "").startswith("unknown: the agent restarted")


# ── round 3, B6: StopMethod is retried at most 3 times, then a person is asked ──
def test_a_stop_that_never_takes_is_typed_3_times_then_alerts(kit):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "ended") in kit.reports())     # between rows
    kit.cs.stop_method = lambda: None                               # ChemStation ignores it
    kit.runner.set_sequence(7, state="paused")
    kit.cs.PRERUN_S = 10 ** 6                                       # row 2 waits in PRERUN
    for _ in range(400):                                            # over half an hour
        kit.step(dt=5.0)
    assert kit.typed("StopMethod") == ["StopMethod"] * seqrunner.STOP_TRIES
    err = [b for r, b in kit.hub.cs_run_reports if r == 4 and b["state"] == "unknown"]
    assert err and "StopMethod was typed 3 times" in err[0]["error"]
    assert kit.runner.t is not None and kit.runner.busy() is False  # never blocks the update


def test_an_abort_counts_as_the_first_try(kit):
    _seq(kit, go(BLANK, [QC]))
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    kit.cs.stop_method = lambda: None
    kit.runner.handle_request({"id": "csr_1", "op": "abort", "args": {}, "issued_by": "Ryan"})
    for _ in range(400):
        kit.step(dt=5.0)
    assert kit.typed("StopMethod") == ["StopMethod"] * seqrunner.STOP_TRIES
    assert kit.runner.busy() is False
    got = [b for r, b in kit.hub.cs_control_reports if r == "csr_1" and b["state"] != "accepted"]
    assert len(got) == 1 and got[0]["state"] == "failed" and "still" in got[0]["error"]


def test_a_stuck_stop_is_not_retried_after_a_restart(tmp_path, hub, clock):
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC]))
    assert k.run_until(lambda: (1, "running") in k.reports())
    k.cs.stop_method = lambda: None
    k.cs.RUN_S = 10 ** 6                                          # the blank's run goes on
    k.runner.handle_request({"id": "csr_1", "op": "abort", "args": {}, "issued_by": "Ryan"})
    for _ in range(400):
        k.step(dt=5.0)
    assert k.typed("StopMethod") == ["StopMethod"] * seqrunner.STOP_TRIES
    typed = len(k.typed())
    k.runner = k.make_runner()                                    # the agent restarts
    k.runner.set_sequence(7)
    for _ in range(100):
        k.step(dt=5.0)
    assert k.typed()[typed:] == [] and k.runner.busy() is False


def test_a_data_file_name_chemstation_did_not_use_is_logged(tmp_path, hub, clock, caplog):
    """Round 3, B8: the log's data-file name is compared with the row's."""
    import logging
    k = TableKit(tmp_path, hub, clock)
    k.cs.honor_data_file = False
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC]))
    with caplog.at_level(logging.WARNING, logger="gc_agent.chemstation.seqrunner"):
        assert k.run_until(lambda: (1, "running") in k.reports())
        k.step(n=6)                     # the run's own data-file line comes after its injection
    assert any("names data file 049F4901.D, not GC2_R000001" in r.getMessage()
               for r in caplog.records)


def test_the_data_file_is_checked_against_the_runs_own_line_not_the_one_before(
        tmp_path, hub, clock, caplog):
    """GC-2 on 6d0b69f (A11c): a run's data-file line comes after its injection, so
    the name in the log at the injection is the run before's. The check waits for
    the run's own line: no false warning for the blank or the QC."""
    import logging
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    _seq(k, go(BLANK, [QC]))
    with caplog.at_level(logging.WARNING, logger="gc_agent.chemstation.seqrunner"):
        assert k.run_until(lambda: (2, "running") in k.reports())
        k.step(n=6)
    assert not any("names data file" in r.getMessage() for r in caplog.records)


def test_the_data_file_name_chemstation_used_is_not_flagged(kit, caplog):
    import logging
    _seq(kit, go(BLANK, [QC]))
    with caplog.at_level(logging.WARNING, logger="gc_agent.chemstation.seqrunner"):
        assert kit.run_until(lambda: (1, "running") in kit.reports())
    assert not any("names data file" in r.getMessage() for r in caplog.records)


# ── round 3, B10: the hub's Pause -> StopMethod path, branch by branch ───────
def test_the_hubs_pause_between_rows_is_stopmethod_at_once(kit):
    """Between a block's runs (post-run, cool-down) nothing is injecting: no
    PauseSequence, StopMethod at once; the rest of the block comes back later."""
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "ended") in kit.reports())
    assert kit.cs.seq_on == 1 and kit.cs.phase in ("notready", "between")
    kit.runner.set_sequence(7, state="paused")
    kit.step()
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == ["StopMethod"]
    assert kit.run_until(lambda: kit.cs.seq_on == 0 and kit.runner.t is None)
    kit.step(50)
    assert len(kit.cs.injections) == 1
    assert not any(r == 4 for r, _s in kit.reports())         # paused by the hub: no refusal
    assert kit.cs.table == []                                  # B2: the block left ChemStation


def test_the_hubs_pause_during_a_run_waits_for_its_end_then_stops(kit):
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.set_sequence(7, state="paused")
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    stopped_at = []
    kit.cs.on_command = lambda text: stopped_at.append((kit.cs.phase, kit.cs.acq)) \
        if text == "StopMethod" else None
    assert kit.run_until(lambda: kit.typed("StopMethod") == ["StopMethod"], limit=2000)
    assert stopped_at and stopped_at[0][1] not in ("RUN", "POSTRUN")   # never mid-run
    assert kit.run_until(lambda: kit.cs.seq_on == 0)
    assert len(kit.cs.injections) == 1 and (3, "ended") in kit.reports()


def test_chemstation_already_paused_is_stopped_even_if_its_state_line_lags(kit):
    """GC-2 logs "HandleSeqRunDone ... wPaused=1" when a pause took; if the log's
    ACQ line still says RUN then, the paused sequence is still stopped."""
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.set_sequence(7, state="paused")
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    kit.cs.RUN_S = 10 ** 6                                     # the ACQ line stays RUN
    kit.cs.log("SEQ", "HandleSeqRunDone, bStopReq=0 wOverStop=0 wPaused=1")
    kit.step()
    assert kit.typed("StopMethod") == ["StopMethod"]


def test_slow_table_write_does_not_falsely_fail_start_timeout(kit):
    """v10.3.2: START_WAIT_S counts from after RunSequence returns, not before
    write_block() (a large table whose write + readback exceeds 120 s must not
    immediately report row 0 failed while ChemStation is starting the block)."""
    orig_send = kit.runner.cmd.send

    def slow_send(cmd):
        res = orig_send(cmd)
        if cmd.text == "RunSequence":
            kit.clock.advance(150.0)     # simulate > START_WAIT_S spent writing + RunSequence
        return res

    kit.runner.cmd.send = slow_send
    _seq(kit, go(S1, [S2, QC]))
    kit.step()                           # write_block + RunSequence
    assert kit.runner.t is not None
    # Simulate ChemStation's log lagging by one poll before showing sequence_on=1
    kit.cs.seq_on = 0
    kit.rules.state.sequence_on = 0
    kit.step()
    assert kit.runner.t is not None
    assert not any(state == "failed" for _r, state in kit.reports())
    kit.cs.seq_on = 1
    assert kit.run_until(lambda: (3, "running") in kit.reports())


def test_pause_then_resume_mid_run_still_drains_old_block(kit):
    """v10.3.2: if the operator pauses mid-run (e.g. removes/skips waiting samples)
    and resumes before the run in progress ends, the agent still stops the old
    ChemStation block after that run so /next can send the updated block."""
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.set_sequence(7, state="paused")
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    # Operator edits queue and resumes while S1 is still injecting
    kit.runner.set_sequence(7, state="running")
    kit.hub.cs_next_script = [(200, go(QC, []), 0)]
    assert kit.run_until(lambda: kit.typed("StopMethod") == ["StopMethod"], limit=2000)
    assert kit.run_until(lambda: (2, "running") in kit.reports(), limit=2000)
    # Skipped/removed S2 (vial 12, run 4) never ran
    assert not any(r == 4 for r, _s in kit.reports())


# ── v10.4: fast dialog detection, mid-run seq_rev reload, block re-attach ────

def test_fast_abort_dialog_detection_alerts_in_15s_and_emits_outbox_error(kit):
    dialog = [None]
    kit.runner.dialog_fn = lambda: dialog[0]
    _seq(kit, go(BLANK, [QC]))
    assert kit.run_until(lambda: (1, "running") in kit.reports(), dt=1.0)
    for _ in range(15):
        kit.step(dt=5.0)

    def stop_with_dialog():
        kit.cs.POSTRUN_S = 10 ** 6
        kit.cs.phase, kit.cs.phase_at = "postrun", kit.clock()
        kit.cs.log("SEQ", "HandleGMStop, bStopReq=1")
        kit.cs._acq("POSTRUN")
        dialog[0] = "the Return Vial window is open at the PC: close it first"

    kit.cs.stop_method = stop_with_dialog
    t0 = kit.clock()
    assert kit.runner.handle_request({"id": "csr_dlg", "op": "abort", "args": {},
                                      "issued_by": "Ryan"}) == "sent"
    # Before STOP_DIALOG_CHECK_S (15 s): not stuck yet
    for _ in range(5):
        kit.step(dt=2.0)
    assert not kit.runner.t.get("stop_stuck")

    # Cross 15 s (well before STOP_WAIT_S = 300 s): stop_stuck + outbox error event
    for _ in range(5):
        kit.step(dt=2.0)
        if kit.runner.t.get("stop_stuck"):
            break
    assert kit.runner.t.get("stop_stuck") is True
    assert kit.clock() - t0 < 30.0
    assert kit.typed("StopMethod") == ["StopMethod"]
    errs = [e for e in kit.hub.cs_events if e["kind"] == "error" and "Return Vial" in (e.get("detail") or "")]
    assert len(errs) == 1
    assert "answer it" in errs[0]["detail"]
    # Stepping more emits no duplicate error event
    for _ in range(10):
        kit.step(dt=2.0)
    errs2 = [e for e in kit.hub.cs_events if e["kind"] == "error" and "Return Vial" in (e.get("detail") or "")]
    assert len(errs2) == 1


def test_mid_run_seq_rev_change_drains_current_block_and_reloads(kit):
    kit.runner.set_sequence(7, state="running", rev="rev1")
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    assert kit.runner.t["rev"] == "rev1"
    # Hub updates the sequence queue (e.g. skip/reorder) without pausing
    kit.runner.set_sequence(7, state="running", rev="rev2")
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    assert kit.typed("StopMethod") == []            # finishes S1 first
    kit.hub.cs_next_script = [(200, go(QC, []), 0)]
    assert kit.run_until(lambda: kit.typed("StopMethod") == ["StopMethod"], limit=2000)
    assert kit.run_until(lambda: (2, "running") in kit.reports(), limit=2000)
    assert (3, "ended") in kit.reports()
    assert not any(r == 4 for r, _s in kit.reports())


def test_same_or_none_seq_rev_does_not_reload(kit):
    kit.runner.set_sequence(7, state="running", rev="rev1")
    _seq(kit, go(BLANK, [QC]))
    assert kit.run_until(lambda: (1, "running") in kit.reports())
    kit.runner.set_sequence(7, state="running", rev="rev1")
    kit.step(2)
    kit.runner.set_sequence(7, state="running", rev=None)
    kit.step(2)
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []
    assert kit.run_until(lambda: (2, "ended") in kit.reports())


def test_self_healing_reattach_from_seq_table_and_tracks_remaining_rows(kit, caplog):
    import logging
    kit.runner.set_sequence(7, state="running", rev="r1")
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    # Simulate runner losing self.t (e.g. START_WAIT_S timeout) while ChemStation runs our block
    kit.ledger.set_kv(seqrunner.KV, "")
    kit.runner = kit.make_runner()
    kit.runner.set_sequence(7, state="running", rev="r1")
    with caplog.at_level(logging.INFO, logger="gc_agent.chemstation.seqrunner"):
        kit.runner.step(kit.rules.state, [], seq_table={"curr_data_file": "gc2_r000003"})
    assert kit.runner.t is not None
    assert kit.runner.t["seq"] == 7
    assert kit.runner.t["injected"] == 1
    assert kit.runner.t["in_run"] is True
    assert kit.runner.t["seq_seen"] is True
    assert kit.runner.t["rev"] == "r1"
    assert any("sequence 7: re-attached to ChemStation block at row 1/3" in r.getMessage()
               for r in caplog.records)
    assert kit.run_until(lambda: (2, "ended") in kit.reports(), limit=3000)
    assert (3, "ended") in kit.reports()
    assert (4, "running") in kit.reports() and (4, "ended") in kit.reports()
    assert (2, "running") in kit.reports() and (2, "ended") in kit.reports()


def test_self_healing_reattach_from_log_data_file_with_dot_d(kit):
    kit.runner.set_sequence(7, state="running", rev="r1")
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.step(n=6)                                   # ensure st.data_file is populated for S1
    assert kit.rules.state.data_file == "GC2_R000003.D"
    kit.ledger.set_kv(seqrunner.KV, "")
    kit.runner = kit.make_runner()
    kit.runner.set_sequence(7, state="running", rev="r1")
    kit.runner.step(kit.rules.state, [], seq_table=None)
    assert kit.runner.t is not None
    assert kit.runner.t["injected"] == 1 and kit.runner.t["in_run"] is True


def test_self_healing_never_adopts_wrong_seq_unrelated_pc_seq_or_stale_data_file(kit):
    from datetime import timedelta
    kit.runner.set_sequence(7, state="running", rev="r1")
    _seq(kit, go(S1, [S2, QC]))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.step(n=6)
    kit.ledger.set_kv(seqrunner.KV, "")

    # 1. Different sequence id -> never re-attach
    r_other = kit.make_runner()
    r_other.set_sequence(99, state="running")
    r_other.step(kit.rules.state, [], seq_table={"curr_data_file": "GC2_R000003"})
    assert r_other.t is None

    # 2. Sequence paused -> never re-attach
    r_paused = kit.make_runner()
    r_paused.set_sequence(7, state="paused")
    r_paused.step(kit.rules.state, [], seq_table={"curr_data_file": "GC2_R000003"})
    assert r_paused.t is None

    # 3. Unrelated PC sequence data file -> never re-attach
    r_pc = kit.make_runner()
    r_pc.set_sequence(7, state="running")
    r_pc.step(kit.rules.state, [], seq_table={"curr_data_file": "039F3901"})
    assert r_pc.t is None

    # 4. Stale st.data_file from an earlier sequence (data_file_at < seq_since) -> never re-attach
    st = kit.rules.state
    st.data_file = "GC2_R000003.D"
    st.data_file_at = st.seq_since - timedelta(minutes=10)
    r_stale = kit.make_runner()
    r_stale.set_sequence(7, state="running")
    r_stale.step(st, [], seq_table=None)
    assert r_stale.t is None


# ── v10.4.3 regressions: /next rev sync, startup StopMethod guard, pre-injection reattach ──

def test_next_rev_syncs_block_rev_even_when_heartbeat_was_stale(kit):
    """v10.4.3: if /next carries 'rev', t['rev'] captures it directly so a stale pre-edit
    heartbeat never causes a spurious reload right after RunSequence."""
    kit.runner.set_sequence(7, state="running", rev="old_hb_rev")
    body = dict(go(S1, [S2]), rev="fresh_next_rev")
    _seq(kit, body)
    kit.step(2)
    assert kit.runner.t is not None and kit.runner.t["rev"] == "fresh_next_rev"
    # Subsequent heartbeat delivering fresh_next_rev triggers zero Pause/Stop
    kit.runner.set_sequence(7, state="running", rev="fresh_next_rev")
    assert kit.run_until(lambda: (4, "ended") in kit.reports(), limit=3000)
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []


def test_reload_block_never_fires_stopmethod_before_row0_injects(kit):
    """v10.4.3: if rev changes right after RunSequence before row 0 has injected,
    seqrunner waits for row 0 to inject and finish cleanly instead of slamming
    StopMethod into ChemStation startup."""
    kit.runner.set_sequence(7, state="running", rev="rev1")
    _seq(kit, go(S1, [S2, QC]))
    kit.step(2)
    assert kit.runner.t is not None and kit.runner.t["injected"] == 0
    # Sequence just started (PRERUN / NOTREADY, row 0 not yet injected): rev flips!
    kit.runner.set_sequence(7, state="running", rev="rev2")
    kit.step(3)
    assert kit.typed("StopMethod") == []
    # Row 0 injects, PauseSequence goes while running, then StopMethod after row 0 ends
    assert kit.run_until(lambda: (3, "running") in kit.reports(), limit=2000)
    kit.step()
    assert kit.typed("PauseSequence") == ["PauseSequence"]
    assert kit.typed("StopMethod") == []
    kit.hub.cs_next_script = [(200, dict(go(QC, []), rev="rev2"), 0)]
    assert kit.run_until(lambda: (3, "ended") in kit.reports(), limit=2000)
    assert kit.run_until(lambda: (2, "ended") in kit.reports(), limit=2000)


def test_reload_block_on_final_row_lets_block_finish_naturally(kit):
    """v10.4.3: when already on the final row of a block, rev change does not send
    PauseSequence or StopMethod; the final row completes naturally."""
    kit.runner.set_sequence(7, state="running", rev="rev1")
    _seq(kit, go(S1, []))
    assert kit.run_until(lambda: (3, "running") in kit.reports())
    kit.runner.set_sequence(7, state="running", rev="rev2")
    assert kit.run_until(lambda: (3, "ended") in kit.reports(), limit=2000)
    assert kit.typed("PauseSequence") == [] and kit.typed("StopMethod") == []


def test_reattach_before_first_injection_sets_injected_zero(kit):
    """v10.4.3: re-attaching while sequence_on=1 in PRERUN before row 0 injects must
    keep injected=0 so row 0's imminent injection isn't mis-attributed to row 1."""
    from datetime import timedelta
    kit.runner.set_sequence(7, state="running", rev="r1")
    _seq(kit, go(S1, [S2]))
    assert kit.run_until(lambda: kit.rules.state.sequence_on == 1)
    # Simulate PRERUN before first injection of this sequence
    st = kit.rules.state
    st.acq_status = "PRERUN"
    st.last_injection = st.seq_since - timedelta(minutes=5)
    kit.ledger.set_kv(seqrunner.KV, "")
    r = kit.make_runner()
    r.set_sequence(7, state="running", rev="r1")
    r.step(st, [], seq_table={"curr_data_file": "GC2_R000003"})
    assert r.t is not None
    assert r.t["injected"] == 0 and r.t["in_run"] is False and r.t["expect"] == S1["id"]
