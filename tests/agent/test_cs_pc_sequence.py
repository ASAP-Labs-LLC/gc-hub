"""v10.2 (Ryan, 2026-12-08: "it says paused but a local sequence is running, so add it in
there too"): the agent says when ChemStation runs a sequence started at the GC, not by
the hub. On GC-2 that day the hub's block stopped after a person opened the Sequence
Table mid-sequence (an edit collision); later an analyst started a sequence at the GC
itself, and the hub's pages said only "Paused".

The signal is the agent's own: a sequence on in ChemStation's log that the agent is not
following (no hub block in the table runner, no phase-0 test) is someone else's. Data-file
names can't say it: that person's 09:13 sequence re-ran a hub row and wrote GC2_R000099.
A sequence that came on within ``logrules.LATE_START_S`` of a RunSequence the agent typed
may be the agent's own late start: not known, so nothing is claimed. The block carries
``pc_run`` ("sequence" or None) and ``pc_data_file`` (the run in progress's own data file,
once ChemStation's log names it). An older hub ignores both keys.

``fixtures/chemstation/corelog/pc_sequence_after_hub_block.txt`` is GC-2's own log of
2026-12-08 (UTF-16 LE + BOM, CRLF): the hub's block stopped after the edit (08:40-08:42),
ChemStation closed (09:28) and started again, and a person's sequence on vial 39
(09:39:54), injected at 09:42:17, RT 2.0 at 09:44:17. Folders renamed (SEQ-A, SEQ-B); the
data files are the hub's own names; RT, STARTRUN2 and AcqSendIniInjMsg lines thinned."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from seqkit import BLANK, QC, go
from gc_agent.chemstation import corelog, logrules
from test_cs_v95_wiring import Parts, _bridge, _steps

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "chemstation" / "corelog"
NAME = "pc_sequence_after_hub_block.txt"


def lines(name=NAME):
    out = []
    for raw in corelog.decode((FIX / name).read_bytes()).split("\r\n"):
        out.extend(corelog.parse_physical(raw))
    return out


def replay(until=None):
    """The fixture fed line by line (a replay: each line's own time)."""
    r = logrules.Rules()
    for ln in lines():
        if until is not None and ln.at > until:
            break
        r.feed([ln])
    return r


def T(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f")


# ── the fixture: GC-2's own log ─────────────────────────────────────────────
def test_the_fixture_ends_with_a_persons_sequence_running():
    r = replay()
    st = r.state
    assert st.sequence_on == 1 and st.seq_since == T("2026-12-08 09:39:54.207")
    assert (st.acq_status, st.vial, st.run_time()) == ("RUN", 39, 2.0)
    assert st.stage_words() == "Data capture"
    assert st.data_file is None                        # its own data-file line comes later


def test_a_sequence_the_agent_is_not_following_is_started_at_the_gc():
    r = replay()
    assert logrules.pc_run(r.state, ours=False, seq_t=r.seq_started_t()) == "sequence"
    assert logrules.pc_run(r.state, ours=True, seq_t=r.seq_started_t()) is None
    assert logrules.pc_run(r.state, ours=None, seq_t=r.seq_started_t()) is None   # not known


def test_the_hubs_own_block_in_the_same_log_is_never_the_pcs():
    r = replay(until=T("2026-12-08 08:42:01.000"))              # the hub's block, run 100 next
    assert r.state.sequence_on == 1
    assert logrules.pc_run(r.state, ours=True, seq_t=r.seq_started_t()) is None
    r = replay(until=T("2026-12-08 08:42:16.000"))              # stopped after the edit: off
    assert r.state.sequence_on == 0
    assert logrules.pc_run(r.state, ours=False, seq_t=r.seq_started_t()) is None
    r = replay(until=T("2026-12-08 09:39:50.000"))              # ChemStation open again, idle
    assert logrules.pc_run(r.state, ours=False, seq_t=r.seq_started_t()) is None


def test_a_sequence_soon_after_the_agents_own_run_sequence_is_not_known():
    r = replay()
    seq_t = r.seq_started_t()
    assert seq_t == logrules.local_epoch(T("2026-12-08 09:39:54.207"))
    for typed in (seq_t - 2, seq_t - 119, seq_t - logrules.LATE_START_S + 1):
        assert logrules.pc_run(r.state, ours=False, typed_at=typed, seq_t=seq_t) is None, typed
    for typed in (seq_t - logrules.LATE_START_S - 1, seq_t - 6 * 3600):
        assert logrules.pc_run(r.state, ours=False, typed_at=typed, seq_t=seq_t) == "sequence"
    # RunSequence typed after the sequence was already on: that one is someone else's
    assert logrules.pc_run(r.state, ours=False, typed_at=seq_t + 30, seq_t=seq_t) == "sequence"


def test_the_block_carries_it():
    r = replay()
    now = T("2026-12-08 09:44:18.000")
    b = r.block(log_found=True, inst_name="GC-2", control_enabled=True, polled_at=now, ours=False)
    assert (b["pc_run"], b["pc_data_file"]) == ("sequence", None)
    assert (b["stage"], b["vial"], b["sequence_on"]) == ("Data capture", 39, 1)
    # a caller that doesn't say whose it is claims nothing; the keys are always there
    b = r.block(log_found=True, inst_name="GC-2", control_enabled=True, polled_at=now)
    assert "pc_run" in b and (b["pc_run"], b["pc_data_file"]) == (None, None)
    b = r.block(log_found=True, inst_name="GC-2", control_enabled=True, polled_at=now, ours=True)
    assert b["pc_run"] is None
    # ChemStation closed: nothing is claimed
    r.cs_running = False
    b = r.block(log_found=True, inst_name="GC-2", control_enabled=True, polled_at=now, ours=False)
    assert b["pc_run"] is None


def _line(at, text):
    return corelog.parse_physical("Instr 1[%s]: %s\r\n" % (at, text))[0]


def test_the_runs_own_data_file_once_the_log_names_it():
    """GC-2 names a run's data file in the log near its end (08:38:45 for the run injected at
    08:27): until then the name in the log is the run before's, never shown."""
    r = replay()
    r.feed([_line("2026-12-08 09:52:31.000", "MTH: StartStateMachine, load Data 115d194 type 3 "
                  "file C:\\CHEM32\\1\\DATA\\SEQ-B\\GC2_R000099.D\\RUN.M\\")])
    assert logrules.pc_data_file(r.state) == "GC2_R000099"
    b = r.block(log_found=True, inst_name="GC-2", control_enabled=True,
                polled_at=T("2026-12-08 09:52:32.000"), ours=False)
    assert (b["pc_run"], b["pc_data_file"]) == ("sequence", "GC2_R000099")
    # the next run's injection: its own name isn't in yet
    r.feed([_line("2026-12-08 09:56:00.000", "ACQ: AcqSetNewAcqCpStatus: POSTRUN"),
            _line("2026-12-08 09:58:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN"),
            _line("2026-12-08 10:00:00.000", "ACQ: AcqSetNewAcqCpStatus: RUN")])
    assert logrules.pc_data_file(r.state) is None
    # a data file named before this sequence started is never this sequence's
    r2 = replay(until=T("2026-12-08 09:39:50.000"))
    r2.state.data_file, r2.state.data_file_at = "GC2_R000100", T("2026-12-08 08:42:02.972")
    r2.feed([ln for ln in lines() if ln.at > T("2026-12-08 09:39:50.000")])
    assert logrules.pc_data_file(r2.state) is None


# ── the log bridge: the agent's own state decides ──────────────────────────
@pytest.fixture
def parts(tmp_path, clock):
    return Parts(tmp_path, clock)


def _persons_sequence(parts, vial=39):
    """Someone at the GC presses Run on a table of their own."""
    parts.cs.table[:] = [{"Vial": vial, "SampleName": "S1", "Method": "D2887", "Inj": 1,
                          "SampleType": 1, "DataFile": "", "Comment": ""}]
    parts.cs.run_sequence()


def test_the_bridge_says_a_sequence_started_at_the_gc(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    assert lb.snapshot()["pc_run"] is None                 # idle: nothing to say
    _persons_sequence(parts)
    _steps(lb, parts, n=3)
    b = lb.snapshot()
    assert (b["sequence_on"], b["pc_run"], b["vial"]) == (1, "sequence", 39)
    assert lb.pc_run() == "sequence"


def test_the_hubs_own_block_is_never_called_the_pcs(tmp_path, hub, clock, parts):
    hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.set_sequence(7, "running")
    seen = []
    for _ in range(80):
        _steps(lb, parts, dt=5.0)
        b = lb.snapshot()
        seen.append((b["sequence_on"], b["pc_run"]))
    assert (1, None) in seen and all(pc is None for _on, pc in seen)
    assert "RunSequence" in parts.cs.typed


def test_the_agents_late_start_is_not_known(tmp_path, hub, clock, parts):
    """The agent typed RunSequence; the runner gave up on it (the log showed no sequence in
    time) and ChemStation started it after all: never "started at the GC"."""
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.runner.run_typed_at = clock() - 200                 # typed, then given up on
    _persons_sequence(parts)
    _steps(lb, parts, n=3)
    assert lb.snapshot()["sequence_on"] == 1 and lb.snapshot()["pc_run"] is None
    clock.advance(logrules.LATE_START_S)                   # later: the sequence is still the same
    _steps(lb, parts)
    assert lb.snapshot()["pc_run"] is None


def test_the_runner_keeps_when_it_typed_run_sequence(tmp_path, hub, clock, parts):
    hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.set_sequence(7, "running")
    _steps(lb, parts, n=3)
    typed = lb.runner.run_typed_at
    assert typed is not None and abs(typed - clock()) < 60
    again = _bridge(tmp_path, hub, clock, parts)           # an agent restart: kept in the ledger
    assert again.runner.run_typed_at == typed


def test_resume_into_a_persons_sequence_is_refused_in_words_that_say_so(tmp_path, hub, clock,
                                                                        parts):
    """The hub's existing refusal still applies (nothing written, nothing typed); its words
    now point at the sequence started at the GC."""
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    _persons_sequence(parts)
    _steps(lb, parts, n=60, dt=5.0)                       # injected: Data capture
    hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    lb.set_sequence(7, "running")                          # the hub's Resume
    _steps(lb, parts, n=3)
    refused = [b for r, b in hub.cs_run_reports if r == 1 and b["state"] == "refused"]
    assert refused, hub.cs_run_reports
    why = refused[-1]["error"]
    assert why.startswith("ChemStation is running a sequence started at the GC (vial 39"), why
    assert "nothing was written" in why and "retry it once that sequence has ended" in why
    assert refused[-1]["status_after"]["pc_run"] == "sequence"
    assert parts.cs.typed.count("RunSequence") == 0
    assert not any(t.startswith(("DelTabRow", "InsTabRow", "SetTab")) for t in parts.cs.typed)


def test_the_old_words_stay_when_it_isnt_known_whose_it_is(tmp_path, hub, clock, parts):
    lb = _bridge(tmp_path, hub, clock, parts)
    lb.step()
    lb.runner.run_typed_at = clock() - 30
    _persons_sequence(parts)
    _steps(lb, parts, n=3)
    hub.cs_next_script = [(200, go(BLANK, [QC]), 0)]
    lb.set_sequence(7, "running")
    _steps(lb, parts, n=3)
    refused = [b for r, b in hub.cs_run_reports if r == 1 and b["state"] == "refused"]
    assert refused and refused[-1]["error"].startswith("ChemStation isn't idle by its log ("), refused
    assert "started at the GC" not in refused[-1]["error"]


def test_single_run_started_at_gc_reports_pc_run_and_data_file():
    """v10.3.2: a single run (no sequence on) started at the GC reports pc_run='run'
    and its own data file once logged, and clears once idle."""
    r = logrules.Rules()
    r.feed([
        _line("2026-12-08 10:00:00.000", "TOP: in ChkRunMethod"),
        _line("2026-12-08 10:00:01.000", "TOP: szVial for LBK entry = Vial 14"),
        _line("2026-12-08 10:00:05.000", "ACQ: AcqSetNewAcqCpStatus: RUN"),
        _line("2026-12-08 10:02:05.000", "TOP: RT=2.0"),
    ])
    assert logrules.pc_run(r.state, ours=False) == "run"
    assert logrules.pc_run(r.state, ours=True) is None
    assert logrules.pc_run(r.state, ours=None) is None
    assert logrules.pc_data_file(r.state) is None
    b = r.block(log_found=True, inst_name="GC-2", control_enabled=True,
                polled_at=T("2026-12-08 10:02:06.000"), ours=False)
    assert (b["pc_run"], b["pc_data_file"], b["vial"], b["stage"]) == ("run", None, 14, "Data capture")
    r.feed([_line("2026-12-08 10:09:00.000", "MTH: StartStateMachine, load Data 1 type 3 "
                  "file C:\\CHEM32\\1\\DATA\\MANUAL\\26-5555.D\\RUN.M\\")])
    assert logrules.pc_data_file(r.state) == "26-5555"
    b2 = r.block(log_found=True, inst_name="GC-2", control_enabled=True,
                 polled_at=T("2026-12-08 10:09:01.000"), ours=False)
    assert (b2["pc_run"], b2["pc_data_file"]) == ("run", "26-5555")
    r.feed([_line("2026-12-08 10:12:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN")])
    assert logrules.pc_run(r.state, ours=False) is None
    assert logrules.pc_data_file(r.state) is None


def test_seq_runs_tracks_multi_vial_pc_sequence_history():
    """v10.3.2: ChemStation's log tracks every finished, failed, and currently running
    injection in an active sequence so the website can render the tray and timeline."""
    r = logrules.Rules()
    r.feed([
        _line("2026-12-08 10:00:00.000", "SEQ: HandleGMStart: sequence valid"),
        _line("2026-12-08 10:00:05.000", "TOP: szVial for LBK entry = Vial 1"),
        _line("2026-12-08 10:00:10.000", "ACQ: AcqSetNewAcqCpStatus: RUN"),
        _line("2026-12-08 10:10:00.000", "MTH: StartStateMachine, load Data 1 type 3 "
              "file C:\\CHEM32\\1\\DATA\\S\\BLANK1.D\\RUN.M\\"),
        _line("2026-12-08 10:12:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN"),
        _line("2026-12-08 10:13:00.000", "TOP: szVial for LBK entry = Vial 5"),
        _line("2026-12-08 10:13:05.000", "ACQ: AcqSetNewAcqCpStatus: RUN"),
        _line("2026-12-08 10:15:05.000", "TOP: RT=2.0"),
    ])
    b = r.block(log_found=True, inst_name="GC-1", control_enabled=True,
                polled_at=T("2026-12-08 10:15:06.000"), ours=False)
    assert b["pc_run"] == "sequence"
    assert b["seq_runs"] == [
        {"line": 1, "vial": 1, "started_at": "2026-12-08T10:00:10",
         "ended_at": "2026-12-08T10:12:00", "data_file": "BLANK1", "state": "ended"},
        {"line": 2, "vial": 5, "started_at": "2026-12-08T10:13:05",
         "ended_at": None, "data_file": None, "state": "running"},
    ]
    # Once the sequence ends, seq_runs is None on idle blocks
    r.feed([
        _line("2026-12-08 10:25:00.000", "ACQ: AcqSetNewAcqCpStatus: PRERUN"),
        _line("2026-12-08 10:25:05.000", "SEQ: HandleEndPostSequence, bStopped=0"),
    ])
    b_idle = r.block(log_found=True, inst_name="GC-1", control_enabled=True,
                     polled_at=T("2026-12-08 10:25:06.000"), ours=False)
    assert b_idle["seq_runs"] is None
