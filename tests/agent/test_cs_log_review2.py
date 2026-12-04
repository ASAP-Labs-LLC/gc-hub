"""v9.1 review, item 2: an agent that starts while ChemStation is already
closed must not alert that closure when ChemStation starts again (the agent
before it saw the close, or nobody was watching): with the previous state
not known and ChemMain.exe not running, the close counts as reported."""
from __future__ import annotations

from datetime import datetime

from gc_agent.chemstation import corelog, logrules


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def L(at, text):
    [ln] = corelog.parse_physical("Instr 1[%s]: %s" % (at, text))
    return ln


def test_closed_at_agent_start_is_not_alerted_at_the_restart():
    r = logrules.Rules()
    r.warm([L("2026-12-03 10:42:22.249", "ACQ: AcqSetNewAcqCpStatus: PRERUN")],
           now=T("2026-12-03 12:00:00.000"))
    assert r.process(False, T("2026-12-03 12:00:00.000")) == []
    ev = r.feed([L("2026-12-03 17:14:45.000", "TOP: entering application's message loop - x")])
    assert [e for e in ev if e["kind"] == "cs-closed"] == []


def test_a_close_seen_live_still_alerts_once():
    r = logrules.Rules()
    r.warm([L("2026-12-03 10:42:22.249", "ACQ: AcqSetNewAcqCpStatus: PRERUN")],
           now=T("2026-12-03 10:43:00.000"))
    assert r.process(True, T("2026-12-03 10:43:00.000")) == []
    assert [e["kind"] for e in r.process(False, T("2026-12-03 11:00:30.000"))] == ["cs-closed"]
    ev = r.feed([L("2026-12-03 17:14:45.000", "TOP: entering application's message loop - x")])
    assert [e for e in ev if e["kind"] == "cs-closed"] == []


def test_a_later_session_closing_alerts_again():
    r = logrules.Rules()
    r.process(False, T("2026-12-03 12:00:00.000"))
    r.feed([L("2026-12-03 17:14:45.000", "TOP: entering application's message loop - x")])
    r.process(True, T("2026-12-03 17:15:00.000"))
    assert [e["kind"] for e in r.process(False, T("2026-12-03 18:00:00.000"))] == ["cs-closed"]
