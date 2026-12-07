"""v9.5 (spec §28): the REAL ``gchub.mac``, run by ``fakes/macro_interp.py``
against the v9.4 fake ChemStation, through its file protocol alone (command
files written here by hand, to the spec's layout, so the agent's MacroLink is
checked against the macro and not against itself).

Start (once, in its own processor), the heartbeat, readbacks, commands in
DIRECT and CP mode, a refused verb (nothing in its file runs), ; : ! never
run, an error line (the next still runs), a half-written file, the stop
file, the probe's time limit, GCHubStop, ChemStation closing, a file number
in use, oldest first, and a file the agent took back."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from fakes import fake_cmdline as fk
from fakes.macro_interp import MacroChemStation, on_disk, read_text
from gc_agent.chemstation import macroinstall as mi

AGENT = "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent"
BOX = AGENT + "\\cs-mailbox"
NONCE = "0123456789abcdef"


class Env:
    def __init__(self, tmp_path, clock, minutes=0, kind="probe"):
        self.clock = clock
        self.agent = tmp_path / "gc-agent"
        self.box = self.agent / "cs-mailbox"
        self.box.mkdir(parents=True)
        self.cs = fk.FakeCmdChemStation(clock, rows=[
            {"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB"},
            {"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB"}])
        self.mac = MacroChemStation(self.cs, clock, {AGENT: str(self.agent)})
        (self.agent / "gchub-probe.mac").write_bytes(
            mi.render_macro(BOX, kind=kind, max_minutes=minutes, version="9.5.0"))

    def start(self):
        self.mac.paste('Macro "%s\\gchub-probe.mac", go' % AGENT)

    def write(self, seq, lines, mode="DIRECT", end=True, name=None, count=None,
              encoding="utf-16-le"):
        """A command file as the agent writes it (UTF-16 LE with a BOM, its default;
        or ANSI)."""
        body = ["GCHUB-CMD 1 %06d %s %s %04d" % (seq, NONCE, mode,
                                                 len(lines) if count is None else count)]
        body += ["%04d %s" % (i, ln) for i, ln in enumerate(lines, 1)]
        if end:
            body.append("END " + NONCE)
        p = self.box / (name or "cmd-%06d.txt" % seq)
        text = "\r\n".join(body) + "\r\n"
        p.write_bytes(b"\xff\xfe" + text.encode("utf-16-le") if encoding == "utf-16-le"
                      else text.encode("ascii"))
        return p

    def write_raw(self, name, lines):
        """Lines as they are, in the agent's encoding (UTF-16 LE with a BOM)."""
        (self.box / name).write_bytes(b"\xff\xfe" + ("\r\n".join(lines) + "\r\n").encode("utf-16-le"))

    def file(self, name):
        """A mailbox file by its name in any case (ChemStation writes capitals)."""
        return Path(on_disk(str(self.box / name)))

    def has(self, name):
        return os.path.exists(on_disk(str(self.box / name)))

    def answer(self, seq, wait=10):
        for _ in range(int(wait * 10)):
            if self.has("ans-%06d.txt" % seq):
                break
            self.mac.advance(0.1)
        assert self.has("ans-%06d.txt" % seq), sorted(os.listdir(str(self.box)))
        return [ln.split("\t") for ln in read_text(self.file("ans-%06d.txt" % seq)).split("\r\n")
                if ln]

    def heartbeat(self):
        """The heartbeat's fields (its first line; the second is END)."""
        return read_text(self.file("heartbeat.txt")).split("\n")[0].rstrip("\r").split("\t")

    def stopped(self):
        return read_text(self.file("stopped.txt")).split("\n")[0].rstrip("\r").split("\t")


@pytest.fixture
def env(tmp_path, clock):
    return Env(tmp_path, clock)


def _status(ans, tag):
    return next(row[1:] for row in ans if row[0] == "S" + tag)


def _value(ans, tag):
    row = next(row for row in ans if row[0].strip() == "L" + tag)
    return row[1].strip()


# ── starting ─────────────────────────────────────────────────────────────
def test_the_pasted_line_starts_the_loop_in_its_own_processor(env):
    env.start()
    assert "gchub" in env.mac.cps and env.mac.busy("GCHUB")
    assert not env.mac.busy("CP")                         # ChemStation's own processor is free
    hb = env.heartbeat()
    assert hb[0:3] == ["GCHUB-HB", "1", "probe"]
    assert hb[5] == "GCHUB" and hb[6] == "D7096" and hb[10] == "9.5.0"
    assert "GCHUB" in hb[8].split(",") and "CP" in hb[8].split(",")
    assert any("GC Hub macro started (probe)" in t for _cp, t in env.mac.messages)
    assert not any(cp.errors for cp in env.mac.cps.values())


def test_the_heartbeat_beats_every_two_seconds(env):
    env.start()
    first = int(env.heartbeat()[3])
    env.mac.advance(10)
    assert int(env.heartbeat()[3]) >= first + 4
    assert abs(os.stat(str(env.file("heartbeat.txt"))).st_mtime - env.clock()) <= 2


def test_a_second_start_does_nothing(env):
    env.start()
    env.mac.advance(3)
    env.start()
    env.mac.advance(3)
    assert any("already running" in t for _cp, t in env.mac.messages)
    assert [n for n in env.mac.cps if n == "gchub"] == ["gchub"]
    assert not any(cp.errors for cp in env.mac.cps.values())


def test_no_mailbox_no_start(env):
    (env.agent / "gchub-probe.mac").write_bytes(
        mi.render_macro(AGENT + "\\no-such-box", kind="probe", version="9.5.0"))
    env.start()
    assert "gchub" not in env.mac.cps
    assert any("mailbox folder is missing" in t for _cp, t in env.mac.messages)


# ── reading back and commands ────────────────────────────────────────────
def test_readbacks_answer_like_v94s_readback_lines(env):
    env.start()
    env.write(1, ["Q ACQSTATUS$", 'Q TabHdrVal(_SEQUENCE[1], "SeqTable1", "NumberOfRows")',
                  'Q TabText$(_SEQUENCE[1], "SeqTable1", 2, "SampleName")',
                  'Q TabVal(_SEQUENCE[1], "SeqTable1", 2, "Vial")', "Q GCHubEq(1, 2)"])
    ans = env.answer(1)
    assert ans[0] == ["GCHUB-ANS", "1", "000001", NONCE, "DIRECT"]
    assert ans[-1] == ["END " + NONCE]
    assert [_value(ans, "%04d" % i) for i in range(1, 6)] == ["PRERUN", "2", "42100", "7", "0"]
    assert all(_status(ans, "%04d" % i) == ["OK"] for i in range(1, 6))
    assert not env.has("cmd-000001.run") and not env.has("cmd-000001.txt")


def test_a_command_runs_in_gchub_in_direct_mode(env):
    env.start()
    env.write(2, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "AF26"'])
    ans = env.answer(2)
    assert _status(ans, "0001") == ["OK"]
    assert env.cs.table[0]["SampleName"] == "AF26"
    assert env.mac.ran == [("GCHUB", 'SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", '
                                     '"AF26"')]


def test_a_command_runs_in_chemstations_own_processor_in_cp_mode(env):
    env.start()
    env.write(3, ['C SetTabVal _SEQUENCE[1], "SeqTable1", 2, "Vial", 9'], mode="CPMAIN")
    ans = env.answer(3)
    assert ans[0][-1] == "CPMAIN"
    assert _status(ans, "0001") == ["OK"]
    assert env.cs.table[1]["Vial"] == 9
    assert env.mac.ran == [("CP", 'SetTabVal _SEQUENCE[1], "SeqTable1", 2, "Vial", 9')]
    env.mac.advance(3)
    assert env.heartbeat()[9] == "CPMAIN"


def test_cp_mode_never_sends_a_command_while_chemstations_processor_is_busy(env):
    """Review: CP must answer a no-op first; else the line is not sent at all
    (BUSY), so nothing waits there to run later."""
    env.start()
    env.mac.cps["cp"].blocked = True                     # a dialog, or something running in CP
    env.write(4, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "X1"',
                  "C RunSequence"], mode="CPMAIN")
    ans = env.answer(4, wait=60)
    # GC-2 on 6d0b69f (finding 5): every command after one that wasn't OK in its file is
    # SKIPPED (never run, never sent to CP)
    assert _status(ans, "0001") == ["BUSY"] and _status(ans, "0002") == ["SKIPPED"]
    env.mac.cps["cp"].blocked = False
    env.mac.advance(5)
    assert env.mac.ran == [] and env.cs.seq_on == 0      # only the no-op pings ran later


def test_cp_mode_withdraws_a_command_cp_didnt_run_so_it_never_runs_later(env):
    env.start()
    env.mac.cps["cp"].hold = {"GCHubCpRun"}              # CP answers the no-op, then stalls
    env.write(4, ["C RunSequence"], mode="CPMAIN")
    ans = env.answer(4, wait=60)
    assert _status(ans, "0001") == ["WITHDRAWN"]
    env.mac.cps["cp"].hold = set()
    env.mac.advance(5)
    assert env.mac.ran == [] and env.cs.seq_on == 0      # the late run saw it withdrawn


def test_the_cp_idle_probe(env):
    env.start()
    env.write(26, ["P CPIDLE"])
    assert _status(env.answer(26), "0001") == ["OK"]
    env.mac.cps["cp"].blocked = True
    env.write(27, ["P CPIDLE"])
    assert _status(env.answer(27, wait=30), "0001") == ["BUSY"]
    for line in ("P CPIDLE2", "P RunSequence", "P "):
        env.write(28, [line])
        assert env.answer(28, wait=30)[1][0] == "R"


def test_an_error_line_answers_chemstations_error_and_the_next_line_runs(env):
    env.start()
    env.write(5, ['C SetTabText _SEQUENCE[1], "SeqTable1", 9, "SampleName", "AF26"',
                  'Q TabText$(_SEQUENCE[1], "SeqTable1", 9, "SampleName")',
                  "Q _InstName$"])
    ans = env.answer(5)
    st = _status(ans, "0001")
    assert st[0] == "ERR" and "out of range" in st[2]
    assert _status(ans, "0002")[0] == "ERR"
    assert _value(ans, "0003") == "D7096" and _status(ans, "0003") == ["OK"]
    assert not any(row[0].strip() == "L0002" for row in ans)


# ── what never runs ──────────────────────────────────────────────────────
@pytest.mark.parametrize("line", [
    "C SaveSequence", "C LoadMethod _MethPath$, \"D2887.M\"", 'C Macro "x.mac", go',
    'C Open "C:\\x.txt" For Output As #5', "C Close", "C CmdLine ON",
    'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "a" + Foo()',
    'C SetTabVal _SEQUENCE[1], "SeqTable1", 1, "Vial", MyMacro',
    'C SetTabText _SEQUENCE[1], "SeqTable2", 1, "SampleName", "x"',
    'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "a;b"',
    'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "Comment", "12:30"',
    'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "a!b"',
    'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "unclosed',
    "C RunSequence; StopMethod", "Q Delete(1)", "Q _MethFile$ + Foo$()", "X RunSequence",
    'Q TabVal(_SEQUENCE[1], "SeqTable1", 1, "Vial") + Secret', "C runsequence2"])
def test_a_refused_line_runs_nothing_in_its_file(env, line):
    env.start()
    env.write(6, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "AF26"', line,
                  "C RunSequence"])
    ans = env.answer(6)
    refused = [row for row in ans if row[0] == "R"]
    assert len(refused) == 1 and refused[0][1] == "0002", ans
    assert not any(row[0].startswith(("S", "L")) for row in ans)
    assert env.mac.ran == [] and env.cs.table[0]["SampleName"] == "Blank"
    assert env.cs.seq_on == 0


def test_a_half_written_file_is_never_read(env):
    env.start()
    tmp = env.write(7, ["C RunSequence"], name="cmd-000007.tmp")
    env.mac.advance(6)
    assert tmp.exists() and env.cs.seq_on == 0 and env.mac.ran == []
    assert not env.has("ans-000007.txt")


def test_a_file_cut_short_runs_nothing(env):
    env.start()
    env.write(8, ["C RunSequence", "C StopMethod"], end=False)
    ans = env.answer(8)
    assert ans[1][0] == "R" and "incomplete" in ans[1][2]
    env.write(9, ["C RunSequence", "C StopMethod"], count=3)     # END read as a line
    ans = env.answer(9)
    assert ans[1][0] == "R" and "no tag" in ans[1][2]
    env.write(17, ["C RunSequence", "C StopMethod"], count=4, end=False)
    ans = env.answer(17)
    assert ans[1][0] == "R" and "ends before" in ans[1][2]
    assert env.mac.ran == []


def test_a_file_the_agent_took_back_never_runs(env):
    env.start()
    env.mac.advance(0.5)
    p = env.write(10, ["C RunSequence"])
    p.rename(env.box / "cmd-000010.gone")
    env.mac.advance(6)
    assert env.mac.ran == [] and not env.has("ans-000010.txt")


def test_the_oldest_file_runs_first(env):
    env.mac.findfile_reverse = True
    env.start()
    env.mac.cps["gchub"].blocked = True                  # both arrive between two passes
    env.write(12, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "second"'])
    env.write(11, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "first"'])
    env.mac.cps["gchub"].blocked = False
    env.answer(12)
    assert [r[1].rsplit(", ", 1)[1] for r in env.mac.ran] == ['"first"', '"second"']


def test_a_line_whose_carriage_return_chemstation_drops_reads_the_same(env):
    env.mac.input_strips_cr = True
    env.start()
    env.write(13, ["Q ACQSTATUS$"])
    assert _value(env.answer(13), "0001") == "PRERUN"


# ── ending ───────────────────────────────────────────────────────────────
def test_the_stop_file_ends_the_loop_cleanly(env):
    env.start()
    (env.box / "stop.txt").write_text("stop")
    env.mac.advance(3)
    assert not env.mac.busy("GCHUB")
    assert env.stopped()[0:3] == ["GCHUB-STOPPED", "1", "the stop file"]
    # phase 0 on GC-2: nothing deleted (ChemStation would echo it): the stop file is
    # renamed, and the heartbeat stays, older than stopped.txt
    assert not env.has("stop.txt") and env.has("stop.done")
    assert os.stat(str(env.file("stopped.txt"))).st_mtime >= \
        os.stat(str(env.file("heartbeat.txt"))).st_mtime
    assert env.mac.files == {}                            # every file it opened is closed
    # GCHUB sits idle; a new start reuses it (CpStart would refuse a second one)
    env.start()
    env.mac.advance(1)
    assert env.mac.busy("GCHUB") and env.has("heartbeat.txt")
    assert not any(cp.errors for cp in env.mac.cps.values())


def test_the_probe_ends_by_itself_after_its_time_unless_renewed(tmp_path, clock):
    env = Env(tmp_path, clock, minutes=1)
    env.start()
    env.mac.advance(50)
    env.write(14, ["Q ACQSTATUS$"])
    env.answer(14)                                        # renews: another minute from now
    env.mac.advance(50)
    assert env.mac.busy("GCHUB")
    env.mac.advance(15)
    assert not env.mac.busy("GCHUB")
    assert "time limit" in env.stopped()[2]


def test_an_installed_copy_has_no_time_limit(tmp_path, clock):
    env = Env(tmp_path, clock, kind="installed")
    env.start()
    env.mac.advance(4000, step=1)
    assert env.mac.busy("GCHUB") and env.heartbeat()[2] == "installed"


def test_gchubstop_typed_at_the_pc_ends_it(env):
    env.start()
    env.mac.paste("GCHubStop")
    env.mac.advance(3)
    assert not env.mac.busy("GCHUB") and "GCHubStop" in env.stopped()[2]


def test_chemstation_closing_ends_the_loop_and_its_processor(env):
    env.start()
    env.mac.close_app()
    env.mac.advance(4)
    assert "gchub" not in env.mac.cps
    assert env.stopped()[2] == "ChemStation is closing"
    assert not any(cp.errors for cp in env.mac.cps.values())


def test_a_file_number_in_use_stops_the_loop_without_touching_it(env):
    env.mac.open_fails = {93}
    env.start()
    env.write(15, ["C RunSequence"])
    env.mac.advance(4)
    assert not env.mac.busy("GCHUB")
    assert "#93" in env.stopped()[2]
    assert env.mac.ran == [] and env.cs.seq_on == 0
    assert 93 not in env.mac.files


def test_the_heartbeat_number_in_use_stops_the_loop(env):
    """Five failed Opens in a row (about 10 s: one alone is a passing clash)."""
    env.mac.open_fails = {91}
    env.start()
    env.mac.advance(3)
    assert env.mac.busy("GCHUB")
    env.mac.advance(10)
    assert not env.mac.busy("GCHUB")
    assert not env.has("heartbeat.txt")


def test_run_sequence_runs_and_the_loop_keeps_beating(env):
    env.start()
    env.write(16, ["C RunSequence"])
    assert _status(env.answer(16), "0001") == ["OK"]
    assert env.cs.seq_on == 1
    before = int(env.heartbeat()[3])
    env.mac.advance(20)
    assert int(env.heartbeat()[3]) > before


def test_the_heartbeat_keeps_beating_while_cp_mode_waits_for_chemstation(env):
    env.start()
    env.mac.cps["cp"].hold = {"GCHubCpRun"}
    env.write(18, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "X1"'], mode="CPMAIN")
    env.mac.advance(1)
    ages = []
    for _ in range(12):                                   # 24 s of the 30 s wait
        env.mac.advance(2)
        ages.append(env.clock() - os.stat(str(env.file("heartbeat.txt"))).st_mtime)
    assert max(ages) <= 3
    assert _status(env.answer(18), "0001") == ["WITHDRAWN"]


def test_a_line_longer_than_207_characters_is_refused(env):
    env.start()
    long_text = 'C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "%s"' % ("x" * 160)
    env.write(19, [long_text])
    ans = env.answer(19)
    assert ans[1][0] == "R" and "too long" in ans[1][2] and env.mac.ran == []


# ── review: each guard, alone (the mutants that survived) ────────────────
@pytest.mark.parametrize("text", ['"a=b"', '"a@b"', '"a\\b"', '"a$b"', '"a*b"', "\"a'b\"",
                                  '"a<b"', '"a[b]"', '"a?b"'])
def test_a_character_not_allowed_inside_quotes_is_refused(env, text):
    env.start()
    env.write(20, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", %s' % text])
    ans = env.answer(20)
    assert ans[1][0] == "R" and env.mac.ran == []


@pytest.mark.parametrize("line", ["0001xC RunSequence", "0001 CxRunSequence", "0001  C RunSequence"])
def test_a_line_not_laid_out_tag_kind_text_is_refused(env, line):
    env.start()
    body = ["GCHUB-CMD 1 000021 %s DIRECT 0001" % NONCE, line, "END " + NONCE]
    env.write_raw("cmd-000021.txt", body)
    ans = env.answer(21)
    assert ans[1][0] == "R" and env.mac.ran == [] and env.cs.seq_on == 0


@pytest.mark.parametrize("nonce", ["0123456789ABCDEF", "zzzzzzzzzzzzzzzz", "0123456789abcde ",
                                   "-123456789abcdef"])
def test_a_header_without_a_hex_nonce_is_refused(env, nonce):
    env.start()
    body = ["GCHUB-CMD 1 000022 %s DIRECT 0001" % nonce, "0001 C RunSequence", "END " + nonce]
    env.write_raw("cmd-000022.txt", body)
    env.mac.advance(6)
    if env.has("ans-000022.txt"):
        rows = env.answer(22)
        assert rows[1][0] == "R", rows
    assert env.mac.ran == [] and env.cs.seq_on == 0


def test_more_than_500_lines_in_one_file_is_refused(env):
    env.start()
    env.write(23, ["Q ACQSTATUS$"] * 500 + ["C RunSequence"])
    ans = env.answer(23, wait=60)
    assert ans[1][0] == "R" and "500" in ans[1][2]
    assert env.mac.ran == [] and env.cs.seq_on == 0
    env.write(24, ["Q ACQSTATUS$"] * 500)
    ans = env.answer(24, wait=60)
    assert ans[1][0].strip() == "L0001"                  # 500 is still taken


# ── review B3: never in an offline session; cheap: Delete never a folder ─
def test_an_offline_chemstation_session_never_starts_the_loop(env):
    env.mac.offline = 1.0
    env.start()
    env.mac.advance(3)
    assert "gchub" not in env.mac.cps and not env.has("heartbeat.txt")
    assert any("offline" in t for _cp, t in env.mac.messages)


def test_the_heartbeat_says_online(env):
    env.start()
    assert env.heartbeat()[11] == "0"


@pytest.mark.parametrize("name", ["heartbeat.txt", "ans-000025.tmp", "ans-000025.txt",
                                  "stopped.txt", "cmd-000025.done", "stop.done"])
def test_a_folder_where_the_macro_expects_a_file_is_never_deleted(env, name):
    (env.box / name).mkdir()
    (env.box / name / "keep.txt").write_text("a person's file")
    env.start()
    env.write(25, ["Q ACQSTATUS$"])
    env.mac.advance(6)
    (env.box / "stop.txt").write_text("x")
    env.mac.advance(4)
    assert (env.box / name / "keep.txt").exists() and env.mac.deleted_dirs == []


# ── re-review: the last two mutants, the time gap, data-file names, CP ───
def test_the_loop_checks_offline_itself_not_only_gchubstart(env):
    """X6: a loop started without GCHubStart (by hand) in an offline session. It
    ends at once and, since the af938e3 re-review, touches no file (the mailbox
    may be an online session's): it says why on the message line only."""
    env.mac.offline = 1.0
    env.write(30, ["C RunSequence"])
    env.mac.paste('Macro "%s\\gchub-probe.mac"' % AGENT)       # loaded, not started
    env.mac.paste('CpStart "GCHUB"')
    env.mac.paste('CpRequest "GCHUB", "GCHubLoop"')
    env.mac.advance(4)
    assert not env.mac.busy("GCHUB") and "offline" in env.mac.message_line
    assert env.mac.ran == [] and not env.has("heartbeat.txt") and not env.has("stopped.txt")
    assert sorted(p.name for p in env.box.iterdir()) == ["cmd-000030.txt"]


def test_a_stale_file_the_sweep_cant_set_aside_stops_the_loop(env):
    """X11: it must never run instead."""
    env.write(5, ["C RunSequence"])
    (env.box / "cmd-000005.gone").mkdir()                    # the rename can't happen
    env.start()
    env.mac.advance(6)
    assert not env.mac.busy("GCHUB") and "could not be set aside" in env.stopped()[2]
    assert env.mac.ran == [] and env.cs.seq_on == 0
    assert env.has("cmd-000005.txt") and os.path.isdir(env.file("cmd-000005.gone"))


def test_the_heartbeat_carries_chemstations_own_time_gap(env):
    env.mac.time_offset = 37.0                               # ChemStation's Time() runs ahead
    env.start()
    env.mac.advance(5)
    assert abs(float(env.heartbeat()[12]) - 37) <= 1


@pytest.mark.parametrize("name", ['"GCHUB/1"', '"..GCHUB_1"', '"GCHUB_1..2"', '"a\\b"'])
@pytest.mark.parametrize("col", ["DataFilename", "DataFile"])
def test_a_data_file_name_with_a_folder_in_it_is_refused(env, col, name):
    env.start()
    env.write(31, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "%s", %s' % (col, name)])
    ans = env.answer(31)
    assert ans[1][0] == "R" and env.mac.ran == []


def test_a_slash_in_other_text_is_still_a_kept_value(env):
    env.start()
    env.write(32, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "lot 4/5"'])
    assert _status(env.answer(32), "0001") == ["OK"]


def test_cp_mode_says_running_when_a_command_started_in_time_runs_long(env):
    env.mac.slow = {"runsequence": 45}
    env.start()
    env.write(33, ["C RunSequence"], mode="CPMAIN")
    ans = env.answer(33, wait=60)
    assert _status(ans, "0001") == ["RUNNING"]
    env.mac.advance(20)
    assert env.mac.ran == [("CP", "RunSequence")] and env.cs.seq_on == 1


def test_cp_mode_says_withdrawn_when_cp_never_started_it(env):
    env.start()
    env.mac.cps["cp"].hold = {"GCHubCpRun"}
    env.write(34, ["C RunSequence"], mode="CPMAIN")
    assert _status(env.answer(34, wait=60), "0001") == ["WITHDRAWN"]
    env.mac.cps["cp"].hold = set()
    env.mac.advance(5)
    assert env.mac.ran == []
