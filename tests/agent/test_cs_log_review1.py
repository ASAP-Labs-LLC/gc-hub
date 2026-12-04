"""v9.1 review, item 1: a stale vial and a false "the sequence stopped".

What GC-2's log shows for 2026-09-23 10:21 -> 2026-09-25 01:28
(fixture idle_abort.txt): a person stopped the sequence at 10:21:44, it
ended (HandleEndPostSequence 10:21:55, WMU_SEQ_SEQFINISHED 10:21:56), and a
run the method had armed sat in PRERUN, then NOTREADY. At 09-25 01:28:08 the
instrument reported a severe error and that run was aborted; ChemStation
itself logged "WMU_MTH_METHDONE, No Seq On", and its sequence engine then
logged a second HandleSeqRunDone RC_ERROR, bStopReq=1 / end (the 09-23 stop
request still set). So no sequence was running on 09-25: the abort is "A
run was stopped by an instrument error", with no vial and no "the sequence
stopped".

The vial is cleared at a sequence's start and end and at each run's start
(SeqStartMethodRun "normal seq found run", or ChkRunMethod for a single run)
and set from that run's szVial line. SeqStartMethodRun and HandleSeqDoNext
iSelectRunVial>=1 only happen in a running sequence, so they turn it on
when no _SEQUENCEON==1 or HandleGMStart line was seen (HandleSeqRunDone does
not: 09-25 logs one with no sequence)."""
from __future__ import annotations

from datetime import datetime

import pytest

from gc_agent.chemstation import corelog, logrules
from test_cs_corelog_parse import lines_of


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def L(at, text):
    [ln] = corelog.parse_physical("Instr 1[%s]: %s" % (at, text))
    return ln


@pytest.mark.parametrize("text,fact", [
    ("SEQ: SeqStartMethodRun, normal seq found run, scheduling WMU_SEQ_STARTMETHOD",
     [("run_start", True)]),
    ("TOP: in ChkRunMethod", [("run_start", False)]),
    ("SEQ: HandleSeqDoNext, iSelectRunVial=3", [("seq_running", None)]),
    ("SEQ: HandleSeqDoNext, iSelectRunVial=0", []),
    ("TOP: RunMethWindowProc in WMU_MTH_METHDONE, No Seq On - UpdateRunCounter", []),
])
def test_the_run_start_facts(text, fact):
    [ln] = corelog.parse_physical("Instr 1[2026-12-01 08:00:00.000]: " + text)
    assert corelog.facts(ln) == fact


def test_09_25_was_an_abort_with_no_sequence():
    r = logrules.Rules()
    on_between = []
    ev = []
    for ln in lines_of("idle_abort.txt"):
        ev.extend(r.feed([ln]))
        if ln.at and T("2026-09-23 10:22:00.000") < ln.at < T("2026-09-25 01:28:00.000"):
            on_between.append(r.state.sequence_on)
    assert set(on_between) == {0}
    problems = [(e["kind"], e["at"], e["detail"]) for e in ev
                if e["kind"] not in ("state", "method-loaded")]
    assert problems == [
        ("error", T("2026-09-23 10:21:44.448"),
         "A run was stopped at the PC (vial 16); the sequence stopped"),
        ("error", T("2026-09-25 01:28:08.115"), "A run was stopped by an instrument error")]


def test_the_vial_belongs_to_the_run_in_progress():
    st = corelog.LogState()
    seen = []
    for ln in lines_of("one_run_sequence.txt"):
        st.feed(ln)
        seen.append((ln.at, st.vial))
    assert st.vial is None                                     # the sequence ended
    assert (T("2026-11-25 12:24:34.600"), 2) in seen           # vial 2 while it ran


def test_a_new_run_clears_the_last_one_s_vial():
    st = corelog.LogState()
    st.feed(L("2026-12-01 08:00:00.000", "TOP: RunMethWindowProc in WMU_MTH_ACQRUN, szVial for "
                                         "LBK entry = Vial 7"))
    assert st.vial == 7
    st.feed(L("2026-12-01 08:20:00.000", "SEQ: SeqStartMethodRun, normal seq found run, "
                                         "scheduling WMU_SEQ_STARTMETHOD"))
    assert st.vial is None
    st.feed(L("2026-12-01 08:20:01.000", "TOP: RunMethWindowProc in WMU_MTH_ACQRUN, szVial for "
                                         "LBK entry = Vial 8"))
    assert st.vial == 8
    st.feed(L("2026-12-01 08:40:00.000", "TOP: in ChkRunMethod"))
    assert st.vial is None


def test_engine_lines_prove_a_running_sequence():
    st = corelog.LogState()
    st.feed(L("2026-12-01 08:00:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN"))
    ch = st.feed(L("2026-12-01 08:00:01.000", "SEQ: HandleSeqDoNext, iSelectRunVial=5"))
    assert st.sequence_on == 1 and ch == [{"kind": "seq", "on": True,
                                           "at": T("2026-12-01 08:00:01.000")}]
    st2 = corelog.LogState()
    st2.feed(L("2026-12-01 08:00:00.000", "SEQ: HandleEndPostSequence, bStopped=0"))
    st2.feed(L("2026-12-01 08:00:01.000", "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get "
                                          "_SEQUENCEON==1.000000"))
    assert st2.sequence_on == 0                                # stale read, still ignored
    st2.feed(L("2026-12-01 09:00:00.000", "SEQ: SeqStartMethodRun, normal seq found run, "
                                          "scheduling WMU_SEQ_STARTMETHOD"))
    assert st2.sequence_on == 1                                # a sequence's run: it runs


def test_no_sequence_no_sequence_stopped():
    r = logrules.Rules()
    ev = r.feed([L("2026-12-01 08:10:00.000", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE"),
                 L("2026-12-01 08:10:00.100", "SEQ: HandleSeqRunDone RC_ERROR, bStopReq=1")])
    assert [e["detail"] for e in ev if e["kind"] == "error"] == [
        "A run was stopped by an instrument error"]


def test_a_szvial_just_before_its_run_start_is_kept():
    """GC-2 2026-10-08 14:50:10: a remote run logs its szVial line ("96
    (front)") 0.4 s before SeqStartMethodRun's "normal seq found run"."""
    st = corelog.LogState()
    st.feed(L("2026-10-08 14:50:10.398", "TOP: RunMethWindowProc in WMU_MTH_ACQREMOTERUN, szVial "
                                         "for LBK entry = 96 (front)"))
    st.feed(L("2026-10-08 14:50:10.829", "SEQ: SeqStartMethodRun, normal seq found run, scheduling "
                                         "WMU_SEQ_STARTMETHOD"))
    assert st.vial == 96
