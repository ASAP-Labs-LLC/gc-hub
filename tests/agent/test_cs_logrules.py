"""v9.1 (spec §24 "States and stuck rules", "Heartbeat block"): logrules
turns ChemStation's log into the events and the heartbeat block the hub
already knows (master §5)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from gc_agent.chemstation import corelog, logrules
from test_cs_corelog_parse import lines_of

LOG = "C:\\Chem32\\1\\TEMP\\HPCORELOG-ONLINE.TXT"


def T(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f")


def L(at, text):
    [ln] = corelog.parse_physical("Instr 1[%s]: %s" % (at, text))
    return ln


def replay(*names, minutes=10):
    r = logrules.Rules(stuck_minutes=minutes)
    ev = []
    for n in names:
        ev.extend(r.feed(lines_of(n)))
    return r, ev


def problems(ev):
    return [(e["kind"], e["at"], e.get("to"), e["detail"]) for e in ev if e["kind"] != "state"
            and e["kind"] != "method-loaded"]


def acq(at, state):
    return L(at, "ACQ: AcqSetNewAcqCpStatus: " + state)


def seq_on(at):
    return L(at, "SEQ: HandleGMStart: sequence valid, setting status: eSTAT_SequenceRunning")


def seq_end(at):
    return L(at, "SEQ: HandleEndPostSequence, bStopped=0")


def test_a_normal_sequence_raises_nothing_but_states():
    r, ev = replay("one_run_sequence.txt")
    assert problems(ev) == []
    states = [(e["from"], e["to"]) for e in ev if e["kind"] == "state"]
    assert ("RUN", "POSTRUN") in states and len(states) == 9
    run = [e for e in ev if e["kind"] == "state" and e["to"] == "POSTRUN"][0]
    assert run["method"] == "SIMDISTB.M"
    assert [e["method"] for e in ev if e["kind"] == "method-loaded"] == ["SIMDISTB.M"]


def test_a_hung_sequence_is_stuck_then_closed_unexpectedly():
    r, ev = replay("hung_sequence.txt")
    assert problems(ev) == [
        ("error", T("2026-10-05 14:51:39.990"), None,           # no state line yet
         "A run was stopped by an instrument error (vial 96); the sequence stopped"),
        ("stuck", T("2026-10-05 15:02:12.851"), "PRERUN",
         "PRERUN for over 10 min during a sequence (vial 96)"),
        ("cs-closed", T("2026-10-05 15:47:29.306"), None,        # its last line (review 5)
         "ChemStation closed unexpectedly (seen when it started again at 15:49:39)"),
    ]


def test_prerun_uses_stuck_minutes():
    r, ev = replay("hung_sequence.txt", minutes=30)
    assert [e["at"] for e in ev if e["kind"] == "stuck"] == [T("2026-10-05 15:22:12.851")]


def test_a_brief_error_state_and_a_stale_sequence_flag_raise_nothing_more():
    """The 33 ms ERROR state is no error by itself, and the stale _SEQUENCEON==1
    after the end is no stuck; the run it aborted is the one event."""
    r, ev = replay("error_end.txt")
    assert [(e[0], e[1]) for e in problems(ev)] == [("error", T("2026-10-28 16:16:02.542"))]
    assert r.state.sequence_on == 0


def test_a_normal_close():
    r, ev = replay("normal_close.txt")
    assert problems(ev) == [("cs-closed", T("2026-10-26 10:47:46.471"), None,
                             "ChemStation was closed")]


def test_a_crash_found_at_the_restart():
    r, ev = replay("restart_after_crash.txt")
    assert problems(ev) == [("cs-closed", T("2026-12-03 10:33:44.779"), None,
                             "ChemStation closed unexpectedly (seen when it started again at "
                             "10:41:47)")]


@pytest.mark.parametrize("state,limit", [("RUN", 25), ("POSTRUN", 10), ("NOTREADY", 15),
                                         ("PRERUN", 7)])
def test_each_state_limit_during_a_sequence(state, limit):
    r = logrules.Rules(stuck_minutes=7)
    r.feed([seq_on("2026-12-01 08:00:00.000"), acq("2026-12-01 08:00:01.000", state)])
    start = T("2026-12-01 08:00:01.000")
    assert r.tick(start + timedelta(minutes=limit)) == []           # not longer than the limit
    [e] = r.tick(start + timedelta(minutes=limit, seconds=1))
    assert (e["kind"], e["to"], e["at"]) == ("stuck", state, start + timedelta(minutes=limit))
    assert e["detail"] == "%s for over %d min during a sequence" % (state, limit)
    assert r.tick(start + timedelta(hours=5)) == []                  # one event per occurrence


def test_the_same_states_without_a_sequence_are_never_stuck():
    r = logrules.Rules()
    for state in ("PRERUN", "NOTREADY", "RUN", "POSTRUN"):
        r.feed([acq("2026-12-01 08:00:00.000", "INITIALIZING"),
                acq("2026-12-01 08:00:01.000", state)])
        assert r.tick(T("2026-12-09 08:00:00.000")) == []


def test_time_counts_from_the_sequence_start_when_the_state_began_before_it():
    r = logrules.Rules()
    r.feed([acq("2026-12-01 08:00:00.000", "NOTREADY"),       # idle and not ready all night
            seq_on("2026-12-02 07:00:00.000")])
    assert r.tick(T("2026-12-02 07:15:00.000")) == []
    [e] = r.tick(T("2026-12-02 07:15:00.500"))
    assert e["at"] == T("2026-12-02 07:15:00.000") and e["to"] == "NOTREADY"


def test_a_new_occurrence_raises_again():
    r = logrules.Rules()
    r.feed([seq_on("2026-12-01 08:00:00.000"), acq("2026-12-01 08:00:00.000", "PRERUN")])
    assert len(r.tick(T("2026-12-01 08:11:00.000"))) == 1
    r.feed([acq("2026-12-01 08:12:00.000", "RUN"), acq("2026-12-01 08:24:00.000", "POSTRUN"),
            acq("2026-12-01 08:26:00.000", "PRERUN")])
    assert [e["kind"] for e in r.tick(T("2026-12-01 08:36:00.001"))] == ["stuck"]


def test_a_sequence_ending_stops_the_clock():
    r = logrules.Rules()
    r.feed([seq_on("2026-12-01 08:00:00.000"), acq("2026-12-01 08:00:00.000", "PRERUN"),
            seq_end("2026-12-01 08:05:00.000")])
    assert r.tick(T("2026-12-01 18:00:00.000")) == []


def test_error_for_over_a_minute():
    r = logrules.Rules()
    r.feed([acq("2026-12-01 08:00:00.000", "ERROR")])
    assert r.tick(T("2026-12-01 08:01:00.000")) == []
    [e] = r.tick(T("2026-12-01 08:01:00.100"))
    assert (e["kind"], e["to"], e["at"]) == ("error", "ERROR", T("2026-12-01 08:01:00.000"))
    assert e["detail"] == "ChemStation in ERROR for over 1 min"
    assert r.tick(T("2026-12-01 09:00:00.000")) == []


def test_replayed_lines_raise_deadlines_in_order():
    r = logrules.Rules()
    ev = r.feed([seq_on("2026-12-01 08:00:00.000"), acq("2026-12-01 08:00:00.000", "PRERUN"),
                 L("2026-12-01 09:00:00.000", "TOP: in WM_CLOSE")])
    assert [e["kind"] for e in ev] == ["state", "stuck"]
    assert ev[1]["at"] == T("2026-12-01 08:10:00.000")


def test_a_crash_mid_sequence_is_closed_not_stuck():
    r = logrules.Rules()
    ev = r.feed([seq_on("2026-12-01 08:00:00.000"), acq("2026-12-01 08:00:00.000", "RUN"),
                 L("2026-12-01 11:00:00.000", "TOP: entering application's message loop - x")])
    assert [e["kind"] for e in ev] == ["state", "cs-closed"]


def test_warm_up_raises_nothing_and_suppresses_what_is_already_over():
    r = logrules.Rules()
    r.warm(lines_of("hung_sequence.txt")[:373], now=T("2026-10-05 15:30:00.000"))
    assert r.state.acq_status == "PRERUN" and r.state.sequence_on == 1
    assert r.tick(T("2026-10-05 15:31:00.000")) == []          # stuck since before the agent
    ev = r.feed([acq("2026-10-05 15:32:00.000", "NOTREADY")])
    assert [e["kind"] for e in ev] == ["state"]
    assert [e["kind"] for e in r.tick(T("2026-10-05 15:47:00.001"))] == ["stuck"]


def test_chemstation_vanishing():
    r = logrules.Rules()
    r.feed([acq("2026-12-01 08:00:00.000", "PRERUN")])
    assert r.process(None, T("2026-12-01 08:00:30.000")) == []       # unknown: nothing
    assert r.process(True, T("2026-12-01 08:01:00.000")) == []
    [e] = r.process(False, T("2026-12-01 08:01:30.000"))
    assert (e["kind"], e["detail"]) == ("cs-closed", "ChemStation closed unexpectedly")
    assert r.process(False, T("2026-12-01 08:02:00.000")) == []
    # its restart line later is the same closure: no second event
    assert [e["kind"] for e in r.feed([L("2026-12-01 08:05:00.000",
                                         "TOP: entering application's message loop - x")])] == []


def test_chemstation_closed_by_a_person():
    r = logrules.Rules()
    r.process(True, T("2026-12-01 08:00:00.000"))
    r.feed([L("2026-12-01 08:01:00.000", "TOP: in WM_TOP_BYE")])
    [e] = r.process(False, T("2026-12-01 08:01:30.000"))
    assert e["detail"] == "ChemStation was closed"


def test_the_log_close_then_the_process_list_is_one_event():
    """With a process list, the process check raises it (it can see a crash)."""
    r = logrules.Rules()
    r.process(True, T("2026-12-01 08:00:00.000"))
    ev = r.feed([L("2026-12-01 08:01:00.000", "TOP: in WM_TOP_BYE"),
                 L("2026-12-01 08:01:30.000", "TOP: end of PHOENIX Toplevel")])
    assert ev == []
    assert [e["detail"] for e in r.process(False, T("2026-12-01 08:02:00.000"))] == [
        "ChemStation was closed"]
    assert r.process(False, T("2026-12-01 08:02:30.000")) == []


def test_not_running_at_start_is_no_event_and_no_stuck():
    r = logrules.Rules()
    r.warm([seq_on("2026-12-01 08:00:00.000"), acq("2026-12-01 08:00:00.000", "RUN")],
           now=T("2026-12-01 08:01:00.000"))
    assert r.process(False, T("2026-12-01 08:01:00.000")) == []
    assert r.tick(T("2026-12-01 10:00:00.000")) == []


# ── the heartbeat block (spec §24, master §5) ──────────────────────────────

def block(r, **kw):
    args = dict(log_found=True, inst_name="D7096", control_enabled=False,
                polled_at=T("2026-12-01 08:00:02.000"))
    args.update(kw)
    return r.block(**args)


def test_block_keys_are_the_bridge_block_and_a_detail():
    from gc_agent.chemstation import bridge
    b = block(logrules.Rules())
    assert tuple(b) == bridge.BLOCK_KEYS + ("detail", "macro", "macro_detail",
                                            "macro_version",    # v9.5 (v9.4: cmdline)
                                            "stage", "run_time_min", "run_time_at",
                                            "expected_run_min", "vial", "seq_line",   # v9.5.2
                                            "pc_run", "pc_data_file", "seq_runs")     # v10.2/v10.3.2


def test_block_reading_the_log():
    r, _ = replay("one_run_sequence.txt")
    b = block(r)
    assert b == {"bridge": "ok", "service": "log", "cp_status": None, "acq_status": "PRERUN",
                 "acq_status_since": "2026-11-25T12:31:32", "method_on": 0, "sequence_on": 0,
                 "method": "SIMDISTB.M", "data_file": "S0001.D", "sample": None,
                 "inst_name": "D7096", "control_enabled": False, "run": None,
                 "abort_supported": False, "vial_supported": False,
                 "polled_at": "2026-12-01T08:00:02", "detail": None,
                 "macro": None, "macro_detail": None,
                 "macro_version": None,                 # v9.5: the log bridge fills them
                 # v9.5.2: what ChemStation is doing now (the one run took 11.61 min)
                 "stage": "Ready", "run_time_min": None, "run_time_at": None,
                 "expected_run_min": 11.61, "vial": None, "seq_line": None,
                 "pc_run": None, "pc_data_file": None, "seq_runs": None}  # v10.2/v10.3.2


@pytest.mark.parametrize("state,on,method_on", [
    ("RUN", 0, 1), ("POSTRUN", 0, 1), ("INJECTING", 0, 1),
    ("PRERUN", 1, 1), ("NOTREADY", 1, 1), ("PRERUN", 0, 0), ("NOTREADY", 0, 0),
    ("ERROR", 1, 0), ("INITIALIZING", 0, 0)])
def test_method_on(state, on, method_on):
    r = logrules.Rules()
    lines = [acq("2026-12-01 08:00:00.000", state)]
    if on:
        lines.insert(0, seq_on("2026-12-01 07:59:00.000"))
    else:
        lines.append(L("2026-12-01 08:00:00.000",
                       "ACQ: AcqRunState: WMU_ACQ_STA_RUNSTATE0: Get _SEQUENCEON==0.000000"))
    r.feed(lines)
    assert block(r)["method_on"] == method_on and block(r)["sequence_on"] == on


def test_sequence_not_known_yet():
    r = logrules.Rules()
    r.feed([acq("2026-12-01 08:00:00.000", "PRERUN")])
    assert (block(r)["sequence_on"], block(r)["method_on"]) == (None, 0)


def test_block_when_the_log_is_missing():
    b = block(logrules.Rules(), log_found=False)
    assert (b["bridge"], b["service"], b["detail"]) == ("no-chemstation", "log",
                                                        "ChemStation's log isn't there")
    assert b["acq_status"] is None and b["inst_name"] == "D7096"


def test_block_when_chemstation_is_not_running():
    r, _ = replay("one_run_sequence.txt")
    r.process(False, T("2026-12-01 08:00:00.000"))
    b = block(r)
    assert (b["bridge"], b["detail"]) == ("no-chemstation", "ChemStation is not running")
    assert b["acq_status"] is None and b["method_on"] is None


def test_block_caps_text():
    r = logrules.Rules()
    b = block(r, inst_name="x" * 500)
    assert len(b["inst_name"]) == 200


def test_stuck_minutes_from_the_hub():
    r = logrules.Rules()
    r.set_stuck_minutes(30)
    assert r.stuck_minutes == 30
    for bad in (None, 0, 1, 121, "10", True, 2.5):
        r.set_stuck_minutes(bad)
        assert r.stuck_minutes == 30


def test_a_closure_found_days_later_names_the_day():
    r = logrules.Rules()
    ev = r.feed([acq("2026-09-09 17:41:02.398", "PRERUN"),
                 L("2026-09-11 08:51:43.624", "TOP: entering application's message loop - x")])
    [e] = [x for x in ev if x["kind"] == "cs-closed"]
    assert e["detail"] == ("ChemStation closed unexpectedly (seen when it started again at "
                           "2026-09-11 08:51:43)")
    assert e["at"] == T("2026-09-09 17:41:02.398")
