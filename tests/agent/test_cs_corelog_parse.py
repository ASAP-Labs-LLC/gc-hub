"""v9.1 (spec §24): ChemStation's own log, line by line. The fixtures in
tests/fixtures/chemstation/corelog are excerpts of GC-2's HPCORELOG-ONLINE.TXT
(UTF-16 LE + BOM, CRLF, as ChemStation writes it) with the data files and
sequence folders renamed (S0001.D, SEQ-A); timestamps and message shapes are
ChemStation's own. Some noisy repeats (TOP: RT=, STARTRUN2, AcqSendIniInjMsg)
are thinned out."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from gc_agent.chemstation import corelog

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "chemstation" / "corelog"


def lines_of(name):
    out = []
    for raw in corelog.decode((FIX / name).read_bytes()).split("\r\n"):
        out.extend(corelog.parse_physical(raw))
    return out


def test_fixtures_are_utf16_with_bom_and_crlf():
    for f in FIX.glob("*.txt"):
        data = f.read_bytes()
        assert data[:2] == b"\xff\xfe", f.name
        text = data[2:].decode("utf-16-le")
        assert "\r\n" in text and "\n" not in text.replace("\r\n", ""), f.name


def test_a_line():
    [ln] = corelog.parse_physical(
        "Instr 1[2026-11-25 12:31:32.352]: ACQ: AcqSetNewAcqCpStatus: PRERUN\r\n")
    assert ln == corelog.Line(1, datetime(2026, 11, 25, 12, 31, 32, 352000), "ACQ",
                              "AcqSetNewAcqCpStatus: PRERUN")


def test_a_line_without_a_module_and_one_without_milliseconds():
    [a] = corelog.parse_physical("Instr 1[2026-12-03 10:41:58.438]:      Dev State Change    GCI 1:"
                                 " state 1, parm 1")
    assert a.module is None and a.text == "     Dev State Change    GCI 1: state 1, parm 1"
    [b] = corelog.parse_physical("Instr 2[2026-10-08 12:27:53]: SEQ: x")
    assert (b.instr, b.at, b.module, b.text) == (2, datetime(2026, 10, 8, 12, 27, 53), "SEQ", "x")
    [c] = corelog.parse_physical("Instr 1[2026-12-03 10:41:58.439]: ACQ_STA_ERROR_NOERROR: "
                                 "bSevereError = FALSE")
    assert c.module is None and c.text.startswith("ACQ_STA_ERROR_NOERROR:")


def test_continuation_lines_have_no_time():
    [ln] = corelog.parse_physical("                                                 PRERUN")
    assert ln.at is None and ln.instr is None and ln.text.strip() == "PRERUN"
    assert corelog.parse_physical("") == [] and corelog.parse_physical("\r\n") == []


def test_a_bad_time_is_a_continuation():
    [ln] = corelog.parse_physical("Instr 1[2026-13-45 99:00:00.000]: ACQ: x")
    assert ln.at is None


def test_two_lines_run_together_are_split():
    got = [ln for ln in lines_of("stopped_by_person.txt")
           if ln.at == datetime(2026, 9, 23, 10, 21, 44, 48000)
           and "COPYMETHOD" in ln.text and ln.module == "TOP"]
    texts = [g.text for g in got]
    assert ("RunMethWindowProc in WMU_MTH_ACQSTOPDONE, GCI Prerun mode, posting WMU_MTH_COPYMETHOD"
            in texts)
    assert ("RunMethWindowProc in WMU_MTH_COPYMETHOD, bAbortMethod = 0, bAcqRunDone = 1" in texts)


def test_the_bom_is_dropped():
    assert corelog.decode(b"\xff\xfe" + "Instr 1[".encode("utf-16-le")) == "Instr 1["
    assert corelog.decode("x".encode("utf-16-le")) == "x"


def facts_of(name):
    return [(ln.at, f) for ln in lines_of(name) for f in corelog.facts(ln)]


def test_facts_of_one_sequence_with_one_run():
    got = [f for _at, f in facts_of("one_run_sequence.txt")]
    kinds = [f[0] for f in got]
    # GC-2 logs an edit collision when a person starts a sequence with its table open
    assert [k for k in kinds if k != "seq_edit_collision"][0] == "seq_start"
    acq = [f[1] for f in got if f[0] == "acq"]
    assert acq == ["NOTREADY", "PRERUN", "NOTREADY", "PRERUN", "RUN", "POSTRUN", "PRERUN",
                   "NOTREADY", "PRERUN"]
    assert ("vial", 2) in got
    assert ("data_file", "S0001.D") in got
    assert ("method", "SIMDISTB.M") in got
    assert ("method", "RUN.M") not in got           # the copy inside the .D folder
    assert ("seq_end", False) in got and ("seq_on", 0) in got and ("seq_on", 1) in got
    assert not any(f[0] == "injection" for f in got)          # the RUN state is the injection


def test_facts_of_a_person_stopping_a_sequence():
    got = [f for _at, f in facts_of("stopped_by_person.txt")]
    assert ("stop_requested", None) in got
    assert got.index(("stop_requested", None)) < got.index(("seq_end", False))


def test_facts_of_a_normal_close_and_a_start():
    got = [f[0] for _at, f in facts_of("normal_close.txt")]
    assert got.index("cs_closing") < got.index("cs_closed") < got.index("cs_start")


def test_facts_of_a_restart_after_a_crash():
    got = facts_of("restart_after_crash.txt")
    kinds = [f[0] for _at, f in got]
    assert "cs_closing" not in kinds and "cs_closed" not in kinds
    [start] = [at for at, f in got if f[0] == "cs_start"]
    assert start == datetime(2026, 12, 3, 10, 41, 47, 544000)


@pytest.mark.parametrize("text,fact", [
    ("ACQ: AcqSetNewAcqCpStatus: ERROR", ("acq", "ERROR")),
    ("ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==1.000000", ("seq_on", 1)),
    ("ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==0.000000", ("seq_on", 0)),
    ("TOP: RunMethWindowProc in WMU_MTH_ACQRUN, szVial for LBK entry = Vial 87", ("vial", 87)),
    ("TOP: RunMethWindowProc in WMU_MTH_ACQREMOTERUN, szVial for LBK entry = 5 (front)",
     ("vial", 5)),
    (r"MTH: StartStateMachine, load Data 7ab7c0 type 3 file C:\CHEM32\1\DATA\SEQ-A\S0009.D\RUN.M"
     "\\", ("data_file", "S0009.D")),
    ("MTH: MTH_WindowProc: WM_MethodStored success: ASTM D2887B.M", ("method", "ASTM D2887B.M")),
    ("MTH: MTH_WindowProc: WM_MethodLoaded success: SIMDISTB.M", ("method", "SIMDISTB.M")),
    ("SEQ: HandleGMStart: sequence valid, setting status: eSTAT_SequenceRunning",
     ("seq_start", None)),
    ("SEQ: HandleEndPostSequence, bStopped=1", ("seq_end", True)),
    ("SEQ: HandleGMStop, bStopReq=1", ("stop_requested", None)),
    ("SEQ: SeqEngWndProc: GM_ABORT, calling SeqX_StopSequence", ("stop_requested", None)),
    ("TOP: entering application's message loop - DISP_MessageAll()", ("cs_start", None)),
    ("TOP: in WM_TOP_BYE", ("cs_closing", None)),
    ("TOP: in WM_CLOSE, calling ClosePhx macro", ("cs_closing", None)),
    ("TOP: end of PHOENIX Toplevel", ("cs_closed", None)),
    ("TOP: DISP_MessageAll() left", ("cs_closed", None)),
])
def test_each_fact(text, fact):
    [ln] = corelog.parse_physical("Instr 1[2026-12-01 08:00:00.000]: " + text)
    assert corelog.facts(ln) == [fact]


@pytest.mark.parametrize("text", [
    "SEQ: SeqEngWndProc: WMU_SEQ_ENDSEQUENCE2",
    "SEQ: SeqEngWndProc: WMU_SEQ_ENDSEQUENCE",         # review 10: nothing read it
    "TOP: in WM_TOP_BYE2",
    "TOP: in WM_CLOSE",                # a click on close that did not close (GC-2, 2026-10-05)
    "MTH: MTH_WindowProc: WM_MethodStored success: DA.M",
    "MTH: MTH_WindowProc: WM_MethodStored success: ACQ.M",
    "SEQ: HandleSeqDoNext iSelectRunVial=0, bStopReq=1",      # a normal end, not a person
    "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0:ACQ_STA_ERROR",
])
def test_lines_that_are_no_fact(text):
    [ln] = corelog.parse_physical("Instr 1[2026-12-01 08:00:00.000]: " + text)
    assert corelog.facts(ln) == []


def test_a_continuation_has_no_fact():
    assert corelog.facts(corelog.Line(None, None, None, "  PRERUN")) == []


def test_v94_pause_and_resume_lines():
    """GC-2's own lines (2026-06-29, 2026-11-30): a pause taking effect and a resume."""
    from gc_agent.chemstation import corelog as cl
    st = cl.LogState()
    for text in ("Instr 1[2026-06-29 14:36:30.749]: SEQ: HandleGMStart: sequence valid",
                 "Instr 1[2026-06-29 14:36:30.750]: SEQ: HandleGMPause PAUSESTATE1, setting "
                 "status to eSTAT_SequencePausing"):
        for ln in cl.parse_physical(text):
            st.feed(ln)
    assert st.pausing is True
    for ln in cl.parse_physical("Instr 1[2026-11-30 16:22:05.148]: SEQ: ResumeSequence,  "
                                "bStopped=0 wPaused=0 wPauseState=2"):
        st.feed(ln)                      # logged at every sequence start: not a resume
    assert st.pausing is True
    for ln in cl.parse_physical("Instr 1[2026-11-30 16:40:05.148]: SEQ: ResumeSequence,  "
                                "bStopped=0 wPaused=1 wPauseState=2"):
        st.feed(ln)
    assert st.pausing is False


def test_v94_edit_collision_and_paused_run_done_lines():
    """GC-2's lines: someone edited the sequence table while it ran; a run done
    with the sequence pausing (wPaused=1)."""
    from gc_agent.chemstation import corelog as cl
    st = cl.LogState()
    lines = ["Instr 1[2026-11-30 16:22:05.100]: SEQ: HandleGMStart: sequence valid",
             "Instr 1[2026-11-30 16:22:05.148]: SEQ: seqcmd_EditSeq,  bEditComplete=1, there was "
             "an edit collision, sending WMU_SEQ_EDITCOMPLETE",
             "Instr 1[2026-11-30 16:37:44.268]: SEQ: HandleSeqRunDone, bStopReq=0 wOverStop=0 "
             "wPaused=1"]
    for text in lines:
        for ln in cl.parse_physical(text):
            st.feed(ln)
    assert st.edit_collisions == 1 and st.paused is True
    for ln in cl.parse_physical("Instr 1[2026-11-30 16:40:00.000]: SEQ: HandleEndPostSequence, "
                                "bStopped=1"):
        st.feed(ln)
    assert st.paused is False


def test_rt_is_a_fact_since_v952():
    """v9.5.2: "TOP: RT=<minutes>" is ChemStation's run time (test_cs_run_status.py)."""
    [ln] = corelog.parse_physical("Instr 1[2026-12-07 17:44:47.000]: TOP: RT=0.3")
    assert corelog.facts(ln) == [("rt", 0.3)]
