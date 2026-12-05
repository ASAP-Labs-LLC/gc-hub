"""v9.4 (spec §27 "Phase 0 for this transport"): the coordinator's tool on the
GC PC, ``python -m gc_agent.chemstation.cmdline``. ``--check`` finds the
window and the box and sends nothing; ``--read-table`` reads only (through
the answer file); ``--write-test-table`` writes the 2-line test table and
reads it back without running it; ``--run-test``, ``--pause``, ``--resume``
and ``--stop`` drive the test sequence. Every one that changes ChemStation
needs ``--i-am-at-the-pc``; writing and running need an idle GC per the log,
pause and resume need the test table running, stop needs only the flag."""
from __future__ import annotations

import io

import pytest

from fakes import fake_cmdline as fk
from gc_agent.chemstation import cmdline


@pytest.fixture
def env(tmp_path, clock):
    log = tmp_path / "HPCORELOG-ONLINE.TXT"
    cs = fk.FakeCmdChemStation(clock, log_path=log, rows=[
        {"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB"},
        {"Vial": 2, "SampleName": "AF26", "Method": "SIMDISTB"}],
        answers=(fk.CS_ANSWERS, str(tmp_path / "a")))
    win = fk.FakeWin32(cs)

    def run(*argv):
        out = io.StringIO()

        def cmd_for(consent):
            return cmdline.CmdLine(win, answers_dir=str(tmp_path / "a"), clock=clock,
                                   sleep=clock.advance, consent_fn=lambda: consent,
                                   cs_answers_dir=fk.CS_ANSWERS)
        code = cmdline.main(list(argv), out=out, cmd_for=cmd_for, log_path=str(log), clock=clock,
                            sleep=clock.advance)
        return code, out.getvalue()
    return cs, win, run


def test_check_finds_the_box_and_sends_nothing(env):
    cs, win, run = env
    code, out = run("--check")
    assert code == 0
    assert "D7096 (online)" in out and "Found ChemStation's command line" in out
    assert "Nothing was sent" in out
    assert win.messages == [] and cs.typed == []


def test_check_says_why_not(env):
    cs, win, run = env
    win.windows.pop(fk.TOP)
    code, out = run("--check")
    assert code == 1 and "isn't open" in out


def test_read_table_only_reads(env):
    cs, win, run = env
    code, out = run("--read-table")
    assert code == 0
    assert "D7096" in out and "PRERUN" in out and "2 rows" in out
    assert "Blank" in out and "AF26" in out and "SIMDISTB" in out
    assert all(t.startswith(("Open ", "Print #", "Close #")) for t in cs.typed)


def test_read_table_names_a_column_chemstation_lacks(env):
    cs, win, run = env
    del cs.columns["DataFile"]
    code, out = run("--read-table")
    assert code == 1
    assert "has no DataFilename or DataFile column" in out
    assert "Blank" in out                               # the other columns still shown


@pytest.mark.parametrize("op", ["--write-test-table", "--run-test", "--pause", "--resume",
                                "--stop"])
def test_changes_need_the_flag(env, op):
    cs, win, run = env
    code, out = run(op)
    assert code == 2 and "--i-am-at-the-pc" in out
    assert cs.typed == []


def test_write_test_table_writes_two_rows_and_runs_nothing(env):
    cs, win, run = env
    code, out = run("--write-test-table", "--i-am-at-the-pc")
    assert code == 0, out
    assert [(r["Vial"], r["SampleName"]) for r in cs.table] == [(1, "Blank"), (2, "AF26")]
    files = [r["DataFile"] for r in cs.table]
    assert files[0].startswith("GCHUB_") and files[0].endswith("_1") and files[1].endswith("_2")
    assert "RunSequence" not in cs.typed and cs.seq_on == 0
    assert "read it back" in out and "Nothing was run" in out and "--restore-table" in out
    assert "kept in the agent's folder" in out and "no sequence file was saved" in out


def test_write_refuses_a_busy_gc(env):
    cs, win, run = env
    cs.run_sequence()
    code, out = run("--write-test-table", "--i-am-at-the-pc")
    assert code == 1 and "not idle" in out
    assert not any(t.startswith("DelTabRow") for t in cs.typed)


def test_run_test_needs_the_test_table(env):
    cs, win, run = env
    code, out = run("--run-test", "--i-am-at-the-pc")
    assert code == 1 and "--write-test-table" in out
    assert "RunSequence" not in cs.typed


def test_the_whole_phase0_flow(env, clock):
    cs, win, run = env
    assert run("--write-test-table", "--i-am-at-the-pc")[0] == 0
    code, out = run("--run-test", "--i-am-at-the-pc")
    assert code == 0, out
    assert "RunSequence" in cs.typed and cs.seq_on == 1
    assert "sequence on" in out
    code, out = run("--pause", "--i-am-at-the-pc")
    assert code == 0 and cs.typed[-1] == "PauseSequence"
    clock.advance(1200)
    cs.tick()
    assert cs.paused and len(cs.injections) == 1
    code, out = run("--resume", "--i-am-at-the-pc")
    assert code == 0 and cs.typed[-1] == "ResumeSequence"
    code, out = run("--stop", "--i-am-at-the-pc")
    assert code == 0 and "StopMethod" in cs.typed and cs.seq_on == 0
    assert "Put the lab's table back: 2 rows" in out           # the lab's table is back
    assert [(r["Vial"], r["SampleName"]) for r in cs.table] == [(1, "Blank"), (2, "AF26")]
    assert [r["Method"] for r in cs.table] == ["SIMDISTB", "SIMDISTB"]


def test_pause_refuses_a_sequence_that_is_not_the_test(env):
    cs, win, run = env
    cs.run_sequence()                          # the lab's own sequence
    code, out = run("--pause", "--i-am-at-the-pc")
    assert code == 1 and "test table" in out
    assert "PauseSequence" not in cs.typed


def test_pause_refuses_with_no_sequence_on(env):
    cs, win, run = env
    run("--write-test-table", "--i-am-at-the-pc")
    code, out = run("--pause", "--i-am-at-the-pc")
    assert code == 1 and "no sequence" in out.lower()


def test_one_op_at_a_time(env):
    cs, win, run = env
    code, out = run("--check", "--read-table")
    assert code == 2


# ── round 3, A3: --read-table types many readback commands: only on an idle GC ──
def test_read_table_needs_an_idle_gc(env, tmp_path):
    cs, win, run = env
    cs.run_sequence()                                  # the log shows a sequence on
    code, out = run("--read-table")
    assert code == 1 and "not idle" in out and "nothing was sent" in out
    assert cs.typed == []


def test_read_table_refuses_when_the_log_says_nothing(env, tmp_path):
    cs, win, run = env
    log = tmp_path / "HPCORELOG-ONLINE.TXT"
    log.write_bytes("﻿".encode("utf-16-le"))      # no state lines yet: unknown
    code, out = run("--read-table")
    assert code == 1 and "not idle" in out
    assert cs.typed == []


def test_read_table_refuses_without_the_log(env, tmp_path):
    cs, win, run = env
    (tmp_path / "HPCORELOG-ONLINE.TXT").rename(tmp_path / "moved.txt")
    code, out = run("--read-table")
    assert code == 1 and "can't be read" in out and cs.typed == []


def test_each_run_test_gets_new_data_file_names(env, clock):
    """Round 3, B8: a second --run-test never reuses the first one's names."""
    cs, win, run = env
    assert run("--write-test-table", "--i-am-at-the-pc")[0] == 0
    assert run("--run-test", "--i-am-at-the-pc")[0] == 0
    first = [r["DataFile"] for r in cs.table]
    assert run("--stop", "--i-am-at-the-pc")[0] == 0           # (puts the lab's table back)
    assert run("--write-test-table", "--i-am-at-the-pc")[0] == 0
    clock.advance(60)
    assert run("--run-test", "--i-am-at-the-pc")[0] == 0
    second = [r["DataFile"] for r in cs.table]
    assert not set(first) & set(second)
