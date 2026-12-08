"""v9.5.2: what ChemStation is doing now, for the status line (and v9.6's tray,
timeline and cards). Ryan: "it could read what step in the process it is in, like
'data capture: time elapsed:' with a timer".

GC-2's HPCORELOG writes "TOP: RT=<minutes>" about once a second during a run (the
time in the state: it counts up through RUN, then again in POSTRUN; the first line
at RUN is the last run's value), and AcqSetNewAcqCpStatus the stages. The block now
carries ``stage`` (plain words), ``run_time_min`` and ``run_time_at`` (the reading
and when it was logged), ``expected_run_min`` (the median of this GC's last runs:
RUN to POSTRUN), ``vial`` and ``seq_line`` (the n-th injection of the sequence on).
These are GC-2's own lines (scratchpad/gchelp/corelog-now.txt, 2026-11-26)."""
from __future__ import annotations

from datetime import datetime

from gc_agent.chemstation import corelog, logrules

RUN_1 = """\
Instr 1[2026-11-26 23:22:02.495]: ACQ: AcqSetNewAcqCpStatus: PRERUN
Instr 1[2026-11-26 23:23:50.238]: ACQ: AcqSetNewAcqCpStatus: RUN
Instr 1[2026-11-26 23:23:50.238]: TOP: RT=11.6
Instr 1[2026-11-26 23:24:49.369]: TOP: RT=1.0
Instr 1[2026-11-26 23:29:49.758]: TOP: RT=6.0
Instr 1[2026-11-26 23:35:26.664]: ACQ: AcqSetNewAcqCpStatus: POSTRUN
Instr 1[2026-11-26 23:35:42.383]: TOP: RT=0.2
Instr 1[2026-11-26 23:37:26.215]: ACQ: AcqSetNewAcqCpStatus: PRERUN
Instr 1[2026-11-26 23:37:27.229]: ACQ: AcqSetNewAcqCpStatus: NOTREADY
"""


def _state(text):
    st = corelog.LogState()
    for raw in text.splitlines():
        for ln in corelog.parse_physical(raw):
            st.feed(ln)
    return st


def test_rt_is_read_with_when_it_was_logged():
    st = _state(RUN_1.split("Instr 1[2026-11-26 23:35:26")[0])
    assert st.acq_status == "RUN"
    assert st.run_time_min == 6.0 and st.run_time_at == datetime(2026, 11, 26, 23, 29, 49, 758000)
    assert st.run_time() == 6.0


def test_the_first_reading_at_run_is_the_last_runs_and_is_not_used():
    st = _state(RUN_1.split("Instr 1[2026-11-26 23:24:49")[0])
    assert st.run_time_min == 11.6 and st.run_time() == 0.0      # just started


def test_stages_in_plain_words():
    st = _state(RUN_1.split("Instr 1[2026-11-26 23:35:26")[0])
    assert st.stage_words() == "Data capture"
    st = _state(RUN_1.split("Instr 1[2026-11-26 23:37:26")[0])
    assert st.stage_words() == "Post-run (processing the run)"
    st = _state(RUN_1)
    assert st.stage_words() == "Getting ready (GC not ready yet)"
    st = _state(RUN_1.split("Instr 1[2026-11-26 23:37:27")[0])
    assert st.stage_words() == "Ready"                          # PRERUN, no sequence on
    st.sequence_on, st.seq_since = 1, datetime(2026, 11, 26, 23, 37, 0)
    assert st.stage_words() == "Waiting for the GC to be ready"  # on, no injection since
    st.acq_status = "INJECTING"
    assert st.stage_words() == "Injecting"


def test_the_expected_run_is_the_median_of_the_last_runs():
    st = _state(RUN_1)
    assert round(st.expected_run_min(), 1) == 11.6                # 23:23:50 to 23:35:26
    st.run_lengths.extend([11.0, 12.0, 30.0])
    assert round(st.expected_run_min(), 1) == 11.8                # the median, not a long one


def test_the_block_carries_it():
    rules = logrules.Rules()
    rules.feed([ln for raw in RUN_1.split("Instr 1[2026-11-26 23:35:26")[0].splitlines()
                for ln in corelog.parse_physical(raw)], t=0)
    rules.cs_running = True
    b = rules.block(True, "D7096", False, datetime(2026, 11, 26, 23, 29, 50))
    assert b["stage"] == "Data capture" and b["run_time_min"] == 6.0
    assert b["run_time_at"] == "2026-11-26T23:29:49" and b["expected_run_min"] is None
    assert "vial" in b and "seq_line" in b
