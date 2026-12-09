"""The blind review of 6d0b69f..25a9af7: its probes as tests (each failed
before its fix), and tests for the mutants that survived."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from fakes.cs_windows import FakeWindows
from fakes.macro_pc import MacroPC
from gc_agent.chemstation import cmdbuild as cb, cswindows as cw, macroinstall as mi
from gc_agent.chemstation import macrolink as ml, seqtable
from gc_agent.chemstation.cmderrors import AnswerMissing, CmdError, Unavailable

OLD_MAC = Path(__file__).resolve().parents[1] / "fakes" / "gchub_6d0b69f.mac"


def _runs(n=2, method="D2887.M"):
    return [{"id": i, "vial": i, "name": "S%d" % i, "kind": "sample", "method": method,
             "data_file": "GC2_R%06d" % i, "instrument_name": "D7096"} for i in range(1, n + 1)]


def _typed(pc, start):
    return [t for t in pc.cs.typed if t.startswith(start)]


# ── MUST 1: a macro that doesn't skip never gets a batch ─────────────────────
def test_an_old_macro_gets_one_command_a_file_and_nothing_after_a_failure(tmp_path, clock,
                                                                           monkeypatch):
    """The 6d0b69f macro is protocol 1 too and runs every line of a file, even after a
    failed one; ChemStation keeps it loaded until it restarts, so after an agent
    update it may be the one running. It doesn't say "skip": one command a file."""
    monkeypatch.setattr(mi, "TEMPLATE", str(OLD_MAC))
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": 1, "SampleName": "lab1"},
                                        {"Vial": 2, "SampleName": "lab2"}])
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    assert link.heartbeat().caps == []
    with pytest.raises(CmdError) as exc:
        link.send_many([cb.set_text(1, "SampleName", "A"), cb.set_text(200, "SampleName", "B"),
                        cb.set_text(2, "SampleName", "C")])
    assert pc.cs.table[1]["SampleName"] == "lab2"          # never sent
    assert [len(s["commands"]) for s in sent] == [1, 1]
    assert "1 of 3 commands ran before it" in exc.value.reason and "1 not sent" in exc.value.reason


def test_the_current_macro_says_skip_and_gets_batches(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": 1}, {"Vial": 2}])
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    assert "skip" in link.heartbeat().caps
    link.send_many([cb.set_text(1, "SampleName", "A"), cb.set_text(2, "SampleName", "B")])
    assert [len(s["commands"]) for s in sent] == [2]


# ── MUST 2: a readback that differs is never written over ──────────────────────
def test_a_persons_table_during_the_write_is_refused_never_written_over(tmp_path, clock):
    """The review's probe: the person's Sequence Table OK (and Run) lands after the hub's
    first cell; the hub's write used to empty the table and write it all again."""
    pc = MacroPC(tmp_path, clock, rows=[])
    link = pc.link()
    seen = {"n": 0}

    def person(text):
        if text.startswith("SetTab") and seen["n"] == 0:
            seen["n"] = 1
            pc.cs.table = [dict(pc.cs.columns, Vial=40 + i, SampleName="theirs%d" % i,
                                Method="THEIRS", Inj=3) for i in (1, 2)]
            pc.cs.seq_on = 1
    pc.cs.on_command = person
    with pytest.raises(seqtable.TableError):
        seqtable.write_block(link, _runs())
    assert len(_typed(pc, "DelTabRow")) == 1


def test_the_persons_ok_after_the_last_cell_is_refused(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[])
    link = pc.link()
    real_ask, done = link.ask, []

    def ask(exprs, tolerant=False):
        if not done and _typed(pc, "SetTab"):
            done.append(1)                      # the readback's first read: their OK, then Run
            pc.cs.table = [dict(pc.cs.columns, Vial=40 + i, SampleName="theirs%d" % i,
                                Method="THEIRS") for i in (1, 2)]
            pc.cs.seq_on = 1
        return real_ask(exprs, tolerant)
    link.ask = ask
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.write_block(link, _runs())
    assert "sequence is on" in exc.value.reason
    assert len(_typed(pc, "DelTabRow")) == 1
    assert [r["SampleName"] for r in pc.cs.table] == ["theirs1", "theirs2"]


def _change_at_readback(pc, link, row, col, value):
    real_ask, done = link.ask, []

    def ask(exprs, tolerant=False):
        if not done and _typed(pc, "SetTab"):
            done.append(1)
            pc.cs.table[row - 1][col] = value
        return real_ask(exprs, tolerant)
    link.ask = ask


def test_only_a_skipped_cell_that_differs_is_set_again_without_deltabrow(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[])
    link = pc.link()
    _change_at_readback(pc, link, 2, "Inj", 5)            # Inj 1 was left as inserted
    seqtable.write_block(link, _runs())
    assert len(_typed(pc, "DelTabRow")) == 1
    assert _typed(pc, 'SetTabVal _SEQUENCE[1], "SeqTable1", 2, "Inj"') == [
        'SetTabVal _SEQUENCE[1], "SeqTable1", 2, "Inj", 1']
    assert [r["Inj"] for r in pc.cs.table] == [1, 1]


def test_a_cell_the_write_set_that_differs_is_a_mismatch(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[])
    link = pc.link()
    _change_at_readback(pc, link, 2, "SampleName", "someone")
    with pytest.raises(seqtable.Mismatch):
        seqtable.write_block(link, _runs())
    assert len(_typed(pc, "DelTabRow")) == 1 and pc.cs.table[1]["SampleName"] == "someone"


def test_a_mismatch_reads_chemstations_readiness_again_first(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[])
    link = pc.link()
    real_ask, done = link.ask, []

    def ask(exprs, tolerant=False):
        if not done and _typed(pc, "SetTab"):
            done.append(1)
            pc.cs.table[1]["Inj"] = 5                     # a skipped cell, and a window opens
            pc.windows.open("Sequence Table: D7096")
        return real_ask(exprs, tolerant)
    link.ask = ask
    with pytest.raises(seqtable.TableError) as exc:
        seqtable.write_block(link, _runs())
    assert "Sequence Table" in exc.value.reason
    assert not _typed(pc, 'SetTabVal _SEQUENCE[1], "SeqTable1", 2, "Inj"')


def test_only_an_exactly_equal_inserted_value_is_left_and_method_is_always_written(tmp_path,
                                                                                    clock):
    """The review: "simdistb.M" inserted passed the readback's lenient Method compare."""
    pc = MacroPC(tmp_path, clock, rows=[])
    pc.cs.columns = dict(pc.cs.columns, Method="simdistb.M", Comment="x ")
    link = pc.link()
    seqtable.write_block(link, _runs(method="SIMDISTB.M"))
    assert len(_typed(pc, 'SetTabText _SEQUENCE[1], "SeqTable1", 1, "Method"')) == 1
    assert len(_typed(pc, 'SetTabText _SEQUENCE[1], "SeqTable1", 2, "Method"')) == 1
    pc2 = MacroPC(tmp_path / "b", clock, rows=[])
    pc2.cs.columns = dict(pc2.cs.columns, Method="SIMDISTB")
    seqtable.write_block(pc2.link(), _runs(method="SIMDISTB.M"))
    assert len(_typed(pc2, 'SetTabText _SEQUENCE[1], "SeqTable1", 1, "Method"')) == 1


# ── SHOULD 3: the window rule ────────────────────────────────────────────────
def test_an_offline_chemstation_is_another_process_and_is_ignored():
    w = FakeWindows()
    w.dialogs.append(cw.Win(0x40000, "D7096 (offline): Data Analysis ", w.main.cls, True, True,
                            0, 5151))
    w.dialogs.append(cw.Win(0x40001, "Sample Info: D7096", "#32770", True, True, 0x40000, 5151))
    assert cw.blocking(w()) is None


@pytest.mark.parametrize("cls", ["tooltips_class32", "WindowsForms10.tooltips_class32.app.0.378734a",
                                 "ComboLBox", "GDI+ Hook Window Class", "IME", "MSCTFIME UI",
                                 ".NET-BroadcastEventWindow.4.0.0.0.2bf8098.0"])
def test_windows_that_cant_write_the_table_never_block(cls):
    w = FakeWindows()
    w.dialogs.append(cw.Win(0x50000, "", cls, True, True, 0, 4242))
    assert cw.blocking(w()) is None


def test_a_window_without_a_title_is_named_by_its_class():
    w = FakeWindows()
    w.open("")
    assert cw.blocking(w()) == ("a window with no title (class #32770) is open at the PC: "
                                "close it first")


def test_a_window_gone_a_second_later_never_refuses(tmp_path, clock):
    pc = MacroPC(tmp_path, clock)
    reads = []

    def windows():
        reads.append(clock())
        w = FakeWindows()
        if len(reads) == 1:
            w.open("Sample Info: D7096")                  # a flicker: gone on the second read
        return w()
    link = pc.link(windows_fn=windows)
    assert link.window_why() is None
    assert len(reads) == 2 and reads[1] - reads[0] >= 1.0


def test_a_window_still_there_a_second_later_refuses(tmp_path, clock):
    pc = MacroPC(tmp_path, clock)
    pc.windows.open("Sample Info: D7096")
    assert pc.link().window_why() == "the Sample Info window is open at the PC: close it first"
    assert pc.windows.reads == 2


def test_a_disabled_main_window_still_isnt_ready():
    w = FakeWindows()
    w.main.enabled = False
    assert "main window is disabled" in cw.blocking(w())


# ── SHOULD 4: the half-written answer is read without blocking the macro's Rename ──
def test_the_half_written_answer_is_read_with_sharing(tmp_path, clock, monkeypatch):
    pc = MacroPC(tmp_path, clock)
    link = pc.link()
    (pc.box / "ans-000042.tmp").write_bytes(b"S0001\tOK\r\n")
    used = []
    real = ml.read_shared

    def spy(path):
        used.append(path)
        return real(path)
    monkeypatch.setattr(ml, "read_shared", spy)
    assert link._partial("000042")["s_lines"] == 1 and used


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing")
def test_a_file_read_with_sharing_can_be_renamed_meanwhile(tmp_path):
    import os
    p = tmp_path / "ans-000001.tmp"
    p.write_bytes(b"S0001\tOK\r\n")
    assert ml.read_shared(str(p)) == b"S0001\tOK\r\n"
    os.rename(str(p), str(tmp_path / "ans-000001.txt"))


@pytest.mark.parametrize("fails, answered", [(3, True), (5, False)])
def test_the_macro_tries_its_answers_rename_again(tmp_path, clock, fails, answered):
    """Another program holding the half-written answer (an antivirus, the agent's read)
    makes a Rename fail: the macro tries up to 5 times, 0.2 s apart."""
    from test_cs_macro_loop import Env
    env = Env(tmp_path, clock)
    env.start()
    env.mac.rename_fails = {"ans-000006.tmp": fails}
    env.write(6, ["Q _InstName$"])
    env.mac.advance(6)
    assert env.has("ans-000006.txt") is answered
    assert env.mac.busy("GCHUB") is answered               # 5 failures end the loop


# ── SHOULD 5: the readback's own budget is AnswerMissing, never "a late answer" ─
def test_the_ask_budget_is_answer_missing(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": i, "SampleName": "S%d" % i}
                                        for i in range(1, 41)])
    link = pc.link()
    link.ask_total_s = 3.0
    pc.mac.stall_reads = (50, 5)
    sent = []
    link.on_sent = sent.append
    with pytest.raises(AnswerMissing) as exc:
        link.ask([cb.cell(1 + i % 40, "SampleName", number=False) for i in range(250)])
    assert "longer than 3 s" in exc.value.reason
    assert not any(s.get("no_answer") for s in sent)


# ── SHOULD 6: a later file failing as a whole says what ran before it ─────────
def test_a_later_file_that_fails_whole_says_what_ran_in_earlier_files(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": i} for i in range(1, 31)])
    link = pc.link()
    link.pickup_s = 3

    def frozen(rec):
        pc.freeze()                                       # after the first file's answer
    link.on_sent = frozen
    with pytest.raises(Unavailable) as exc:
        link.send_many([cb.set_text(1 + i % 30, "SampleName", "N%d" % i)
                        for i in range(ml.BATCH_C + 5)])
    assert "(%d commands ran in earlier files)" % ml.BATCH_C in exc.value.reason


# ── SHOULD 7: the runner never empties the table under an open window ────────
def test_the_runner_leaves_its_rows_when_a_window_opens_and_says_so(tmp_path, hub, clock,
                                                                     monkeypatch):
    from seqkit import BLANK, QC, TableKit, go
    from test_cs_seqrunner import _seq
    k = TableKit(tmp_path, hub, clock)
    k.runner.set_sequence(7)
    real = seqtable.check_second_table

    def opens(cl):                                        # between the write and the last check
        k.pc.windows.open("Sequence Table: D7096")
        return real(cl)
    monkeypatch.setattr(seqtable, "check_second_table", opens)
    _seq(k, go(BLANK, [QC]))
    k.run_until(lambda: any(s == "refused" for _r, s in k.reports()), limit=50)
    refused = [b for r, b in k.hub.cs_run_reports if b["state"] == "refused"][-1]
    assert "Sequence Table" in refused["error"] and "left" in refused["error"]
    assert len(_typed(k.pc, "DelTabRow")) == 1               # the write's own, never a clear
    assert "RunSequence" not in k.pc.cs.typed


# ── SHOULD 8: the probe's end line counts aborts by time ─────────────────────
class _St:
    def __init__(self, aborts=(), stop=False):
        self.aborts, self.stop_requested = list(aborts), stop


def _end(st, runs, since):
    from gc_agent.chemstation import macroprobe as mp
    said = []
    code = mp._say_end(said.append, st, runs, since, 38)
    return code, said[-1]


T0 = datetime(2026, 12, 7, 9, 20)


def test_an_abort_before_runsequence_is_not_this_runs():
    old = {"kind": "abort", "at": T0 - timedelta(hours=10), "vial": 1, "cause": "instrument",
           "seq_stopped": False}
    code, line = _end(_St([old]), [{}, {}], T0)
    assert code == 0 and "by itself after its 2 injections" in line


def test_an_instrument_abort_after_runsequence_is_said():
    a = {"kind": "abort", "at": T0 + timedelta(minutes=5), "vial": 1, "cause": "instrument",
         "seq_stopped": True}
    code, line = _end(_St([a]), [{}], T0)
    assert code == 1 and "aborted by an instrument error after 1 of 2" in line


def test_a_stop_with_no_abort_in_the_log_is_said():
    code, line = _end(_St(stop=True), [{}, {}], T0)
    assert code == 1 and "stopped" in line and "by itself" not in line


# ── surviving mutants ─────────────────────────────────────────────────────────
def _env(tmp_path, clock):
    from test_cs_macro_loop import Env
    env = Env(tmp_path, clock)
    env.start()
    return env


def _st(ans):
    return {row[0]: row[1] for row in ans if row[0].startswith("S")}


def test_mm2_a_busy_p_line_skips_the_commands_after_it(tmp_path, clock):
    env = _env(tmp_path, clock)
    env.mac.cps["cp"].blocked = True
    env.write(7, ["P CPIDLE", 'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "X"'],
              mode="DIRECT")
    assert _st(env.answer(7, wait=30)) == {"S0001": "BUSY", "S0002": "SKIPPED"}
    assert env.cs.table[0]["SampleName"] != "X"


def test_mm3_a_line_refused_in_the_second_pass_skips_the_commands_after_it(tmp_path, clock):
    env = _env(tmp_path, clock)
    opens = []

    def on_open(path, local):
        if path.lower().endswith("cmd-000008.run"):
            opens.append(path)
            if len(opens) == 3:     # the second pass reads it again (v9.5.2: after the quick look)
                data = open(local, "rb").read().decode("utf-16-le")
                data = data.replace('SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "A"',
                                    "SaveSequence")
                open(local, "wb").write(data.encode("utf-16-le"))
    env.mac.on_open_input = on_open
    env.write(8, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "A"',
                  'C SetTabText _SEQUENCE[1], "SeqTable1", 2, "SampleName", "B"'])
    st = _st(env.answer(8))
    assert st["S0000"] == "REFUSED" and st["S0002"] == "SKIPPED"
    assert [r["SampleName"] for r in env.cs.table[:2]] != ["A", "B"]
    assert env.cs.table[1]["SampleName"] != "B"


def test_mm7_withdrawn_skips_the_commands_after_it(tmp_path, clock):
    env = _env(tmp_path, clock)
    env.mac.cps["cp"].hold = {"GCHubCpRun"}
    env.write(9, ["C RunSequence", 'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "X"'],
              mode="CPMAIN")
    assert _st(env.answer(9, wait=60)) == {"S0001": "WITHDRAWN", "S0002": "SKIPPED"}


def test_mm7_running_skips_the_commands_after_it(tmp_path, clock):
    env = _env(tmp_path, clock)
    env.mac.slow = {"runsequence": 45}
    env.write(10, ["C RunSequence", 'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "X"'],
              mode="CPMAIN")
    assert _st(env.answer(10, wait=60)) == {"S0001": "RUNNING", "S0002": "SKIPPED"}


def _put(pc, rows, every=False):
    sent = []
    link = pc.link()
    link.on_sent = sent.append
    cmds = [[seqtable._cell_cmd(i, c, v) for c, v in r.items()] for i, r in enumerate(rows, 1)]
    skipped = seqtable.put_rows(link, rows, cmds, None, every)
    return skipped, [c for s in sent for c in s["commands"] if c.startswith("SetTab")]


def test_sm1_a_last_row_inserted_unlike_the_first_sets_every_cell(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[])
    real, n = pc.cs._ins_row, []

    def ins():
        real()
        n.append(1)
        if len(n) == 3:
            pc.cs.table[-1]["Inj"] = 9                    # the last row inserted differently
    pc.cs._ins_row = ins
    rows = [{"Vial": i, "Inj": 1} for i in (1, 2, 3)]
    skipped, sets = _put(pc, rows)
    assert skipped == [] and len(sets) == 6


def test_sm5_every_sets_every_cell(tmp_path, clock):
    pc = MacroPC(tmp_path, clock, rows=[])
    rows = [{"Vial": 1, "Inj": 1}, {"Vial": 2, "Inj": 1}]
    skipped, sets = _put(pc, rows, every=True)
    assert skipped == [] and len(sets) == 4
    skipped, sets = _put(pc, rows)
    assert sorted(skipped) == [(1, "Inj"), (1, "Vial"), (2, "Inj")] and len(sets) == 1


def test_pm2_the_put_back_is_compared_again_after_the_skipped_cells_are_set(tmp_path, hub,
                                                                             clock):
    from test_cs_table_fast import k as _k  # noqa: F401
    from test_cs_table_fast import COLS, LAB, NUMS
    from test_cs_phase0 import Kit
    from fakes import fake_cmdline as fk
    from gc_agent.chemstation import phase0
    kit = Kit(tmp_path, hub, clock)
    cs = fk.FakeCmdChemStation(clock, log_path=tmp_path / "c.log", rows=LAB, columns=COLS,
                               numeric=NUMS)
    kit.cs = kit.pc.cs = kit.pc.mac.cs = cs
    phase0.write_test(kit.cl, "AF26", "SIMDISTB.M", "D7096")
    real_ask, step = kit.cl.ask, {"n": 0}

    def ask(exprs, tolerant=False):
        if any("CalLevel" in e.text for e in exprs) and kit.cs.typed.count(
                'DelTabRow _SEQUENCE[1], "SeqTable1", -1') >= 2:
            kit.cs.table[4]["CalLevel"] = 7                # a skipped cell keeps changing
        return real_ask(exprs, tolerant)
    kit.cl.ask = ask
    with pytest.raises(seqtable.Mismatch):
        phase0.restore(kit.cl, "D7096")
    assert kit.cs.typed.count('DelTabRow _SEQUENCE[1], "SeqTable1", -1') == 2   # test + put-back


def test_am4_a_number_with_an_answer_left_is_never_reused(tmp_path, clock):
    pc = MacroPC(tmp_path, clock)
    link = pc.link()
    n = link.last_seq
    (pc.box / ("ANS-%06d.TXT" % (n + 1))).write_bytes(b"x")
    (pc.box / ("ans-%06d.tmp" % (n + 2))).write_bytes(b"x")
    assert link._next_seq() == "%06d" % (n + 3)


# ── ALSO: the GCHubStart hint when gchub.mac never loaded ─────────────────────
def test_the_gchubstart_hint_says_what_unknown_means(tmp_path, clock):
    from gc_agent.chemstation import macrostate as ms
    from test_cs_macro_state import _installed
    from test_cs_macrolink import Kit
    kit = Kit(tmp_path, clock)
    kit.start()
    (kit.box / "stop.txt").write_text("x")
    kit.mac.advance(3)
    started = datetime.fromtimestamp(kit.clock() + 5)        # ChemStation started after it,
    kit.mac.advance(95)                                        # past v9.5.1's minute
    s = ms.read(kit.link, running=True, found=_installed(tmp_path), cs_started=started)
    assert "doesn't know GCHubStart" in s.detail and "didn't load" in s.detail
    assert "restart ChemStation once" in s.detail and "Remove and Install again" in s.detail


def test_a_cell_is_left_only_when_its_text_is_exactly_what_an_inserted_row_holds(tmp_path,
                                                                                  clock):
    """Equal as numbers isn't enough: "1.0" wanted where an inserted row reads "1" is set."""
    pc = MacroPC(tmp_path, clock, rows=[])
    link = pc.link()
    sent = []
    link.on_sent = sent.append
    rows = [{"Vial": 1, "Inj": "1.0"}, {"Vial": 2, "Inj": "1"}]
    cmds = [[cb.set_number(i, "Vial", r["Vial"]), cb.put_back_number(i, "Inj", r["Inj"])]
            for i, r in enumerate(rows, 1)]
    left = seqtable.put_rows(link, rows, cmds, {"Vial": 3, "Inj": 3})
    assert left == [(1, "Vial"), (2, "Inj")]
    assert [c for s in sent for c in s["commands"] if c.startswith("SetTab")] == [
        'SetTabVal _SEQUENCE[1], "SeqTable1", 1, "Inj", 1.0',
        'SetTabVal _SEQUENCE[1], "SeqTable1", 2, "Vial", 2']
