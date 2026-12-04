"""v9.1 (coordinator, GC-2 2026-12-03 17:14-17:15): an injection is the run
starting, ``AcqSetNewAcqCpStatus: RUN``. ``AcqSendIniInjMsg … InjNum=1`` and
``ACQ_STA_INJECTOR`` are not: ChemStation logs both at start-up (fixture
startup.txt, 17:14:45-17:15:16: no run, sequence off, PRERUN) and while it
loads a method ("RapidControl InjVerifyON"). Only ``corelog --now`` reads
the last injection; no event, the hub's no-injection rule, ETA or run
linking takes it from the log."""
from __future__ import annotations

import io
from datetime import datetime

import pytest

from gc_agent.chemstation import corelog
from test_cs_corelog_cli import FIX
from test_cs_corelog_parse import lines_of


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


@pytest.mark.parametrize("text", [
    "ACQ: AcqSendIniInjMsg: CurrInj=GC Injector; hMdl=1; InjNum=1",
    "ACQ: AcqSendIniInjMsg: Message 8270 sent to module GCI 1 with return code 6",
    "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0:ACQ_STA_INJECTOR",
])
def test_injector_messages_are_no_injection(text):
    [ln] = corelog.parse_physical("Instr 1[2026-12-03 17:15:14.018]: " + text)
    assert corelog.facts(ln) == []


def test_chemstation_starting_up_injects_nothing():
    st = corelog.LogState()
    for ln in lines_of("startup.txt"):
        st.feed(ln)
    assert st.last_injection is None
    assert (st.acq_status, st.sequence_on) == ("PRERUN", 0)
    assert st.started_at == T("2026-12-03 17:14:45.112")


def test_the_run_starting_is_the_injection():
    st = corelog.LogState()
    for ln in lines_of("one_run_sequence.txt"):
        st.feed(ln)
    assert st.last_injection == T("2026-11-25 12:12:58.085")


def test_now_after_a_start_up_says_no_injection(tmp_path):
    log = tmp_path / "HPCORELOG-ONLINE.TXT"
    log.write_bytes((FIX / "startup.txt").read_bytes())
    out = io.StringIO()
    corelog.main(["--now", "--path", str(log), "--ini", str(tmp_path / "x.ini")], out=out)
    assert "; no injection in the log's tail" in out.getvalue()
