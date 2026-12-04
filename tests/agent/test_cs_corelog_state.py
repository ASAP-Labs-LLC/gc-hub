"""v9.1 (spec §24): LogState, the log's facts folded into the GC's state."""
from __future__ import annotations

from datetime import datetime

from gc_agent.chemstation import corelog
from test_cs_corelog_parse import lines_of


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def run(name, state=None):
    st = state or corelog.LogState()
    changes = []
    for ln in lines_of(name):
        changes.extend(st.feed(ln))
    return st, changes


def L(at, text):
    [ln] = corelog.parse_physical("Instr 1[%s]: %s" % (at, text))
    return ln


def test_one_sequence_with_one_run():
    st, ch = run("one_run_sequence.txt")
    assert st.acq_status == "PRERUN" and st.acq_since == T("2026-11-25 12:31:32.352")
    assert st.sequence_on == 0
    # the vial is the run in progress's: none once the sequence ended (review item 1)
    assert (st.vial, st.data_file, st.method) == (None, "S0001.D", "SIMDISTB.M")
    assert st.last_injection is not None and st.stop_requested is False
    assert st.last_line_at == T("2026-11-25 12:31:32.367")
    states = [(c["from"], c["to"]) for c in ch if c["kind"] == "state"]
    assert states[:2] == [(None, "NOTREADY"), ("NOTREADY", "PRERUN")]
    assert ("RUN", "POSTRUN") in states and states[-1] == ("NOTREADY", "PRERUN")
    seq = [(c["on"], c["at"]) for c in ch if c["kind"] == "seq"]
    assert seq == [(True, T("2026-11-25 12:10:51.546")), (False, T("2026-11-25 12:26:46.887"))]
    assert [c["method"] for c in ch if c["kind"] == "method"] == ["SIMDISTB.M"]


def test_sequence_since_is_its_start():
    st = corelog.LogState()
    for ln in lines_of("one_run_sequence.txt"):
        st.feed(ln)
        if ln.text == "AcqSetNewAcqCpStatus: RUN":
            break
    assert st.sequence_on == 1 and st.seq_since == T("2026-11-25 12:10:51.546")
    assert st.acq_status == "RUN"


def test_a_stale_sequence_on_after_the_end_is_ignored():
    st, ch = run("error_end.txt")
    # 16:16:14.453 HandleEndPostSequence, then PRERUN with _SEQUENCEON==1 at 16:16:14.851
    assert st.sequence_on == 0 and st.acq_status == "PRERUN"
    assert [c["on"] for c in ch if c["kind"] == "seq"] == [True, False]


def test_sequence_on_from_the_variable_alone():
    st = corelog.LogState()
    st.feed(L("2026-12-01 08:00:00.000", "ACQ: AcqSetNewAcqCpStatus: NOTREADY"))
    ch = st.feed(L("2026-12-01 08:00:00.000",
                   "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==1.000000"))
    assert st.sequence_on == 1 and st.seq_since == T("2026-12-01 08:00:00.000")
    assert ch == [{"kind": "seq", "on": True, "at": T("2026-12-01 08:00:00.000")}]
    st.feed(L("2026-12-01 08:05:00.000",
              "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==1.000000"))
    assert st.seq_since == T("2026-12-01 08:00:00.000")        # still the same sequence
    st.feed(L("2026-12-01 08:06:00.000",
              "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==0.000000"))
    assert st.sequence_on == 0 and st.seq_since is None


def test_a_new_sequence_after_an_end_turns_it_on_again():
    st, _ = run("error_end.txt")
    st.feed(L("2026-10-28 17:21:57.500", "SEQ: HandleGMStart: sequence valid, setting status: "
                                         "eSTAT_SequenceRunning"))
    assert st.sequence_on == 1 and st.seq_since == T("2026-10-28 17:21:57.500")


def test_a_person_stopping_it():
    st, _ = run("stopped_by_person.txt")
    assert st.stop_requested is True and st.sequence_on == 0
    assert st.seq_end_stopped is True              # stopped (HandleGMStop) before the end
    st.feed(L("2026-09-23 11:00:00.000", "SEQ: HandleGMStart: sequence valid, setting status: x"))
    assert st.stop_requested is False and st.seq_end_stopped is False


def test_a_restart_after_a_crash():
    st, ch = run("restart_after_crash.txt")
    [start] = [c for c in ch if c["kind"] == "start"]
    assert start == {"kind": "start", "at": T("2026-12-03 10:41:47.544"),
                     "had_session": True, "prev_closing": False,
                     "prev_last": T("2026-12-03 10:33:44.779")}
    assert st.started_at == T("2026-12-03 10:41:47.544")
    assert st.closing is False and st.closed is False
    assert st.sequence_on == 0 and st.acq_status == "PRERUN"


def test_a_normal_close_then_a_start():
    st, ch = run("normal_close.txt")
    kinds = [c["kind"] for c in ch]
    assert kinds.index("closed") < kinds.index("start")
    [closed] = [c for c in ch if c["kind"] == "closed"]
    assert closed["at"] == T("2026-10-26 10:47:46.471")
    [start] = [c for c in ch if c["kind"] == "start"]
    assert start["prev_closing"] is True and start["at"] == T("2026-10-26 10:48:38.049")
    assert st.closing is False and st.closed is False


def test_a_start_with_nothing_before_it():
    st = corelog.LogState()
    [c] = st.feed(L("2026-06-09 15:13:42.631", "TOP: entering application's message loop - "
                                               "DISP_MessageAll()"))
    assert c["had_session"] is False and c["prev_last"] is None


def test_a_start_clears_the_run():
    st, _ = run("one_run_sequence.txt")
    st.feed(L("2026-11-25 13:00:00.000", "TOP: entering application's message loop - x"))
    assert (st.acq_status, st.acq_since, st.vial, st.data_file, st.method) == (None,) * 5
    assert st.sequence_on == 0


def test_continuations_and_unknown_lines_change_nothing():
    st = corelog.LogState()
    assert st.feed(corelog.Line(None, None, None, "  PRERUN")) == []
    assert st.last_line_at is None
    assert st.feed(L("2026-12-01 08:00:00.000", "TOP: RT=0.3")) == []
    assert st.last_line_at == T("2026-12-01 08:00:00.000")


def test_the_same_state_again_is_no_change():
    st = corelog.LogState()
    st.feed(L("2026-12-01 08:00:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN"))
    assert st.feed(L("2026-12-01 08:01:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN")) == []
    assert st.acq_since == T("2026-12-01 08:00:00.000")


def test_another_chemstation_window_closing_is_not_a_close():
    """GC-2's log has DISP_MessageAll() left / end of PHOENIX Toplevel without a
    WM_TOP_BYE while the online session runs on (another PHOENIX instance,
    e.g. 2026-09-29 12:21): only a close that began with WM_TOP_BYE counts."""
    st = corelog.LogState()
    st.feed(L("2026-09-29 12:00:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN"))
    assert st.feed(L("2026-09-29 12:21:08.767", "TOP: DISP_MessageAll() left")) == []
    assert st.feed(L("2026-09-29 12:21:08.767", "TOP: end of PHOENIX Toplevel")) == []
    assert st.closed is False and st.acq_status == "PRERUN"
