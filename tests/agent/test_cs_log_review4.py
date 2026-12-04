"""v9.1 review, item 4: daylight saving. The log's times are the PC's local
wall time, which jumps an hour twice a year. Live, elapsed times come from
when the agent received the lines (its clock in seconds, no DST); in a
replay they come from the log's times converted DST-aware
(time.mktime, isdst=-1). US rules, America/Los_Angeles: 2026-03-08 02:00 PST
-> 03:00 PDT, 2026-11-01 02:00 PDT -> 01:00 PST."""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime

import pytest

from gc_agent.chemstation import corelog, logrules

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset (POSIX)")


@pytest.fixture(autouse=True)
def la(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def L(at, text):
    [ln] = corelog.parse_physical("Instr 1[%s]: %s" % (at, text))
    return ln


SEQ = "SEQ: HandleGMStart: sequence valid, setting status: eSTAT_SequenceRunning"


def test_spring_forward_is_no_false_stuck_in_a_replay():
    r = logrules.Rules()
    ev = r.feed([L("2026-03-08 01:50:00.000", SEQ),
                 L("2026-03-08 01:55:00.000", "ACQ: AcqSetNewAcqCpStatus: RUN"),
                 L("2026-03-08 03:10:00.000", "TOP: RT=0.3")])       # 15 min later, not 75
    assert [e["kind"] for e in ev] == ["state"]
    [e] = r.tick(T("2026-03-08 03:21:00.000"))                      # 26 min of RUN
    assert (e["kind"], e["at"]) == ("stuck", T("2026-03-08 03:20:00.000"))


def test_fall_back_in_a_replay_times_the_deadline_right():
    r = logrules.Rules()
    ev = r.feed([L("2026-11-01 00:30:00.000", SEQ),
                 L("2026-11-01 00:30:00.000", "ACQ: AcqSetNewAcqCpStatus: NOTREADY"),
                 L("2026-11-01 02:10:00.000", "TOP: RT=0.3")])       # 160 min later
    assert [(e["kind"], e["at"]) for e in ev if e["kind"] == "stuck"] == [
        ("stuck", T("2026-11-01 00:45:00.000"))]


def test_fall_back_live_counts_the_received_seconds():
    """01:50 PDT, then 01:05 PST on the wall: 15 minutes, not minus 45."""
    r = logrules.Rules()
    t0 = 1_793_523_000.0
    r.feed([L("2026-11-01 01:49:00.000", SEQ),
            L("2026-11-01 01:50:00.000", "ACQ: AcqSetNewAcqCpStatus: RUN")], t=t0)
    assert r.tick(T("2026-11-01 01:05:00.000"), t=t0 + 15 * 60) == []
    [e] = r.tick(T("2026-11-01 01:16:00.000"), t=t0 + 26 * 60)
    assert e["kind"] == "stuck" and e["to"] == "RUN"


def test_spring_forward_live_is_no_false_stuck():
    r = logrules.Rules()
    t0 = 1_772_963_700.0
    r.feed([L("2026-03-08 01:54:00.000", SEQ),
            L("2026-03-08 01:55:00.000", "ACQ: AcqSetNewAcqCpStatus: RUN")], t=t0)
    assert r.tick(T("2026-03-08 03:10:00.000"), t=t0 + 15 * 60) == []
