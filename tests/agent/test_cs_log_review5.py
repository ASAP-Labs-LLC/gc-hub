"""v9.1 review, item 5: when a close is only found at ChemStation's next
start line, it is timed at the old session's last log line, not at the
start; a replay (no process list) never marks ChemStation running from a
start line, and live, a start line marks it running only from the next
line on; a live PC whose process list can't be read still finds closes in
the log."""
from __future__ import annotations

from datetime import datetime

from gc_agent.chemstation import corelog, logrules
from test_cs_corelog_parse import lines_of


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def L(at, text):
    [ln] = corelog.parse_physical("Instr 1[%s]: %s" % (at, text))
    return ln


START = "TOP: entering application's message loop - DISP_MessageAll()"


def closes(ev):
    return [(e["at"], e["detail"]) for e in ev if e["kind"] == "cs-closed"]


def test_a_crash_found_at_the_restart_is_timed_at_the_last_line():
    ev = logrules.Rules().feed(lines_of("restart_after_crash.txt"))
    assert closes(ev) == [(T("2026-12-03 10:33:44.779"),
                           "ChemStation closed unexpectedly (seen when it started again at "
                           "10:41:47)")]


def test_the_hung_sequence_s_kill_is_timed_at_its_last_line():
    ev = logrules.Rules().feed(lines_of("hung_sequence.txt"))
    assert [at for at, _d in closes(ev)] == [T("2026-10-05 15:47:29.306")]


def test_a_shutdown_without_its_last_line_is_timed_at_the_shutdown():
    r = logrules.Rules()
    ev = r.feed([L("2026-12-01 08:00:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN"),
                 L("2026-12-01 17:00:00.000", "TOP: in WM_TOP_BYE"),
                 L("2026-12-02 07:00:00.000", START)])
    assert closes(ev) == [(T("2026-12-01 17:00:00.000"), "ChemStation was closed")]


def test_a_replay_keeps_finding_closes_after_a_start():
    r = logrules.Rules()
    ev = r.feed([L("2026-12-01 17:00:00.000", "TOP: in WM_TOP_BYE"),
                 L("2026-12-01 17:00:30.000", "TOP: end of PHOENIX Toplevel"),
                 L("2026-12-02 07:00:00.000", START),
                 L("2026-12-02 17:00:00.000", "TOP: in WM_TOP_BYE"),
                 L("2026-12-02 17:00:30.000", "TOP: end of PHOENIX Toplevel")])
    assert [at for at, _d in closes(ev)] == [T("2026-12-01 17:00:30.000"),
                                             T("2026-12-02 17:00:30.000")]
    assert r.cs_running is None


def test_live_a_start_line_marks_running_from_the_next_line():
    r = logrules.Rules()
    r.process(True, T("2026-12-01 08:00:00.000"))
    r.process(False, T("2026-12-01 09:00:00.000"))
    r.feed([L("2026-12-01 09:05:00.000", START)])
    assert r.cs_running is False
    r.feed([L("2026-12-01 09:05:10.000", "TOP: in WMU_TOP_INIT")])
    assert r.cs_running is True


def test_an_unreadable_process_list_still_finds_closes_in_the_log():
    r = logrules.Rules()
    r.process(True, T("2026-12-01 08:00:00.000"))
    r.process(None, T("2026-12-01 08:00:30.000"))             # the list can't be read now
    ev = r.feed([L("2026-12-01 17:00:00.000", "TOP: in WM_TOP_BYE"),
                 L("2026-12-01 17:00:30.000", "TOP: end of PHOENIX Toplevel")])
    assert closes(ev) == [(T("2026-12-01 17:00:30.000"), "ChemStation was closed")]
