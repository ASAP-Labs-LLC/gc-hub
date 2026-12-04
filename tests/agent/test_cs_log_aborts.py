"""v9.1 (coordinator, GC-2 replay): an instrument error that aborts a run is an
``error`` event. ChemStation logs it as ``ACQ_RUNREPLY_SEVEREERROR`` (as
``RunResult = …`` and/or a ``…, bAbortMethod = TRUE`` line) and, in a
sequence, ``HandleSeqRunDone RC_ERROR, bStopReq=1`` (the sequence then
stops). One event per abort, however many lines it logs; a run a person
stopped at the PC (HandleGMStop, then RC_ERROR) is told apart."""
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


def errors(ev):
    return [(e["at"], e["detail"]) for e in ev if e["kind"] == "error"]


@pytest.mark.parametrize("text,fact", [
    ("ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: RunResult = ACQ_RUNREPLY_SEVEREERROR",
     ("severe_error", None)),
    ("     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE", ("severe_error", None)),
    ("SEQ: HandleSeqRunDone RC_ERROR, bStopReq=1", ("run_error", True)),
    ("SEQ: HandleSeqRunDone RC_ERROR, bStopReq=0", ("run_error", False)),
])
def test_the_abort_facts(text, fact):
    [ln] = corelog.parse_physical("Instr 1[2026-12-01 08:00:00.000]: " + text)
    assert corelog.facts(ln) == [fact]


@pytest.mark.parametrize("text", ["     ACQ_RUNREPLY_OK", "ACQ_STA_ERROR_SEVERE: bSevereError = TRUE",
                                  "SEQ: HandleSeqRunDone, bStopReq=1 wOverStop=0 wPaused=0"])
def test_not_abort_facts(text):
    [ln] = corelog.parse_physical("Instr 1[2026-12-01 08:00:00.000]: " + text)
    assert corelog.facts(ln) == []


def replay(name):
    r = logrules.Rules()
    return r.feed(lines_of(name))


def test_an_instrument_error_ends_the_sequence():
    """GC-2 2026-10-28 16:16: RunResult + bAbortMethod lines, then RC_ERROR."""
    assert errors(replay("error_end.txt")) == [
        (T("2026-10-28 16:16:02.542"),
         "A run was stopped by an instrument error (vial 36); the sequence stopped")]


def test_the_hung_sequence_began_with_an_abort():
    ev = replay("hung_sequence.txt")
    assert errors(ev) == [
        (T("2026-10-05 14:51:39.990"),
         "A run was stopped by an instrument error (vial 96); the sequence stopped")]
    assert [e["kind"] for e in ev if e["kind"] != "state" and e["kind"] != "method-loaded"] == [
        "error", "stuck", "cs-closed"]


def test_a_person_stopping_a_run_is_told_apart():
    assert errors(replay("stopped_by_person.txt")) == [
        (T("2026-09-23 10:21:44.448"), "A run was stopped at the PC (vial 16); the sequence stopped")]


def test_a_normal_sequence_has_none():
    assert errors(replay("one_run_sequence.txt")) == []


def test_one_event_for_several_lines_of_one_abort():
    r = logrules.Rules()
    ev = r.feed([L("2026-12-01 07:59:00.000", "SEQ: HandleGMStart: sequence valid, setting status: "
                                              "eSTAT_SequenceRunning"),
                 L("2026-12-01 08:00:00.000", "TOP: RunMethWindowProc in WMU_MTH_ACQRUN, szVial "
                                              "for LBK entry = Vial 37"),
                 L("2026-12-01 08:10:00.000", "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: RunResult "
                                              "= ACQ_RUNREPLY_SEVEREERROR"),
                 L("2026-12-01 08:10:00.000", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE"),
                 L("2026-12-01 08:10:00.100", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE"),
                 L("2026-12-01 08:10:00.200", "SEQ: HandleSeqRunDone RC_ERROR, bStopReq=1"),
                 L("2026-12-01 08:10:30.000", "SEQ: HandleSeqRunDone RC_ERROR, bStopReq=1")])
    assert errors(ev) == [(T("2026-12-01 08:10:00.000"),
                           "A run was stopped by an instrument error (vial 37); the sequence stopped")]


def test_an_abort_with_no_sequence_is_raised_after_a_minute():
    r = logrules.Rules()
    ev = r.feed([L("2026-12-01 08:10:00.000", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE")])
    assert errors(ev) == []
    assert r.tick(T("2026-12-01 08:10:59.000")) == []
    assert errors(r.tick(T("2026-12-01 08:11:00.500"))) == [
        (T("2026-12-01 08:10:00.000"), "A run was stopped by an instrument error")]
    assert r.tick(T("2026-12-01 09:00:00.000")) == []


def test_two_aborts_a_minute_apart_are_two_events():
    r = logrules.Rules()
    ev = r.feed([L("2026-12-01 08:10:00.000", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE"),
                 L("2026-12-01 08:10:00.100", "SEQ: HandleSeqRunDone RC_ERROR, bStopReq=1"),
                 L("2026-12-01 08:11:30.000", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE"),
                 L("2026-12-01 08:11:30.100", "SEQ: HandleSeqRunDone RC_ERROR, bStopReq=1")])
    assert len(errors(ev)) == 2


def test_a_pending_abort_is_raised_before_a_restart():
    r = logrules.Rules()
    ev = r.feed([L("2026-12-01 08:10:00.000", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE"),
                 L("2026-12-01 08:10:20.000", "TOP: entering application's message loop - x")])
    assert [e["kind"] for e in ev] == ["error", "cs-closed"]


def test_warm_up_raises_no_abort():
    r = logrules.Rules()
    r.warm([L("2026-12-01 08:10:00.000", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE")],
           now=T("2026-12-01 08:10:05.000"))
    assert r.tick(T("2026-12-01 08:12:00.000")) == []


def test_severe_lines_right_after_the_abort_are_the_same_abort():
    """GC-2 2026-10-26 16:54:45: RC_ERROR, then more RunResult/bAbortMethod lines."""
    r = logrules.Rules()
    ev = r.feed([L("2026-10-26 16:54:45.923", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE"),
                 L("2026-10-26 16:54:45.986", "SEQ: HandleSeqRunDone RC_ERROR, bStopReq=1"),
                 L("2026-10-26 16:54:46.001", "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: RunResult "
                                              "= ACQ_RUNREPLY_SEVEREERROR"),
                 L("2026-10-26 16:54:46.017", "     ACQ_RUNREPLY_SEVEREERROR, bAbortMethod = TRUE")])
    ev += r.tick(T("2026-10-26 17:00:00.000"))
    assert len(errors(ev)) == 1
