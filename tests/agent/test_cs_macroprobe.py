"""v9.5 (spec §28): the phase-0 kit at the GC PC, ``python -m
gc_agent.chemstation.macroprobe``, against the REAL ``gchub.mac``
(``fakes/macro_interp``) and the v9.4 fake ChemStation.

Read-only ops need no flag (--locate, --stage, --status, --ping,
--read-table); anything that changes ChemStation or its files needs
--i-am-at-the-pc. Every op says in plain words what it did and what it
sent, names the mode, and adds its output to the record file."""
from __future__ import annotations

import io
import os
import re

import pytest

from fakes import fake_cmdline as fk
from fakes.macro_interp import MacroChemStation
from gc_agent.chemstation import macroinstall as mi, macrolink as ml, macroprobe as mp

AGENT = "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent"
BOX = AGENT + "\\cs-mailbox"


class Env:
    def __init__(self, tmp_path, clock):
        self.clock = clock
        self.agent = tmp_path / "gc-agent"
        self.box = self.agent / "cs-mailbox"
        self.log = tmp_path / "HPCORELOG-ONLINE.TXT"
        self.cs = fk.FakeCmdChemStation(clock, log_path=self.log, rows=[
            {"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB"},
            {"Vial": 2, "SampleName": "AF26", "Method": "SIMDISTB"}])
        self.mac = MacroChemStation(self.cs, clock, {AGENT: str(self.agent)})
        self.clip = []
        self.found = None
        self.record = tmp_path / "record.txt"

    def run(self, *argv, typed=None):
        """``typed``: what the person types at a prompt (None: end of input)."""
        out = io.StringIO()
        answers = list(typed or [])
        self.prompts = []

        def ask(prompt):
            self.prompts.append(prompt)
            if not answers:
                raise EOFError
            return answers.pop(0)

        def link_for(consent, mode):
            return ml.MacroLink(str(self.box), consent_fn=lambda: consent, clock=self.clock,
                                sleep=self.mac.advance, mode=mode)
        code = mp.main(list(argv), out=out, link_for=link_for, log_path=str(self.log),
                       clock=self.clock, sleep=self.mac.advance, mailbox=str(self.box),
                       cs_mailbox=BOX, clipboard=lambda s: self.clip.append(s) or True,
                       locate_fn=lambda: self.found, record=str(self.record), input_fn=ask)
        return code, out.getvalue()

    def start(self):
        code, out = self.run("--stage")
        assert code == 0, out
        self.mac.paste(self.clip[-1])
        self.mac.advance(0.5)


@pytest.fixture
def env(tmp_path, clock):
    return Env(tmp_path, clock)


def test_usage_and_the_flags(env):
    assert env.run()[0] == 2
    assert env.run("--status", "--ping")[0] == 2
    assert env.run("--stop", "--i-am-at-the-pc")[0] == 2           # review A3: --stop-test now
    for op in ("--write-test-table", "--run-test", "--stop-test", "--restore-table",
               "--stop-macro", "--probe-refusal"):
        code, out = env.run(op, "--qc-name", "QC1")
        assert code == 2 and "--i-am-at-the-pc" in out, op
    for op in ("--install", "--uninstall"):                        # their own flag
        code, out = env.run(op, "--i-am-at-the-pc")
        assert code == 2 and "--yes-install-into-chemstation" in out, op
    for op in ("--write-test-table", "--run-test", "--stop-test"):  # no default QC name
        code, out = env.run(op, "--i-am-at-the-pc")
        assert code == 2 and "--qc-name" in out, op
    assert env.cs.typed == [] and env.mac.ran == []


def test_stage_puts_the_probe_and_the_guarded_start_file_beside_the_mailbox(env):
    code, out = env.run("--stage", "--minutes", "20")
    assert code == 0
    probe = env.agent / "gchub-probe.mac"
    assert probe.read_bytes() == mi.render_macro(BOX, kind="probe", max_minutes=20,
                                                 version=mp.agent_version())
    assert (env.agent / "gchub-start.mac").read_bytes() == mi.start_file(AGENT + "\\gchub-probe.mac")
    assert env.box.is_dir()
    assert env.clip == ['Macro "%s\\gchub-start.mac"' % AGENT]        # no go: as user.mac loads
    assert "Ctrl+V" in out and "command line" in out and env.clip[0] in out
    assert "user.mac" in out and "nothing was changed in chemstation" in out.lower()
    assert "Cancel" in out                               # review A1: close ChemStation's windows
    env.mac.paste(env.clip[0])
    env.mac.advance(1)
    assert env.mac.busy("GCHUB")
    assert [t for _cp, t in env.mac.messages] == [
        "GC Hub macro started (probe) - mailbox %s" % BOX]


def test_stage_refuses_while_the_macro_runs(env):
    """Review A2: pasting again reloads every GCHub macro while the loop runs."""
    env.start()
    before = (env.agent / "gchub-probe.mac").read_bytes()
    env.clip.clear()
    code, out = env.run("--stage")
    assert code == 1 and "running" in out and "--stop-macro" in out
    assert env.clip == [] and (env.agent / "gchub-probe.mac").read_bytes() == before
    code, out = env.run("--stage", "--absent")
    assert code == 1 and (env.agent / "gchub-probe.mac").exists()


def test_stage_absent_proves_the_block_when_the_macro_file_isnt_there(env):
    """Review B1: the same guarded block, its macro file renamed away."""
    code, out = env.run("--stage", "--absent")
    assert code == 0, out
    assert not (env.agent / "gchub-probe.mac").exists()
    assert "isn't there" in out
    env.mac.paste(env.clip[-1])
    env.mac.advance(2)
    assert [t for _cp, t in env.mac.messages] == [
        "GC Hub macro not started - its macro file isn't there"]
    assert not env.mac.busy("GCHUB") and not any(cp.errors for cp in env.mac.cps.values())
    code, out = env.run("--stage")                       # puts it back
    assert code == 0 and (env.agent / "gchub-probe.mac").exists()


def test_stage_without_a_clipboard_prints_the_line(env, tmp_path):
    out = io.StringIO()
    mp.main(["--stage"], out=out, mailbox=str(env.box), cs_mailbox=BOX, clipboard=lambda s: False,
            record=str(tmp_path / "r.txt"), log_path=str(env.log), clock=env.clock)
    assert "copy this line" in out.getvalue().lower()


def test_status_before_and_after(env):
    code, out = env.run("--status")
    assert code == 1 and "isn't running" in out and "never started" in out
    env.start()
    code, out = env.run("--status")
    assert code == 0
    for bit in ("running", "GCHUB", "probe", "D7096", "heartbeat", "s old"):
        assert bit in out, bit
    assert "time limit" in out
    assert "time gap isn't measured yet" in out
    env.mac.time_offset = 12.0
    env.mac.advance(5)
    code, out = env.run("--status")
    assert "(FileStat TIME) differ by 12 s, as ChemStation measured it" in out


def test_ping_times_three_round_trips_and_shows_the_error_coming_back(env):
    env.start()
    code, out = env.run("--ping")
    assert code == 0, out
    assert len(re.findall(r"\d+\.\d s", out)) >= 3
    assert "empty" in out and "GCHubEq(1, 1)" in out and "row 200" in out
    assert "out of range" in out                         # ChemStation's own words came back
    assert "mode CPMAIN" in out                          # the product's default (review)
    assert env.mac.ran == []


def test_read_table_only_reads(env):
    env.start()
    code, out = env.run("--read-table")
    assert code == 0, out
    assert "2 rows" in out and "AF26" in out and "SIMDISTB" in out
    assert env.mac.ran == []
    assert "Only read" in out and "readback" in out.lower()
    assert re.search(r"The read took \d+\.\d s", out)


def test_read_table_needs_an_idle_gc(env):
    env.start()
    env.cs.run_sequence()
    code, out = env.run("--read-table")
    assert code == 1 and "not idle" in out


def test_a_refusal_names_the_macro_not_consent(env):
    code, out = env.run("--read-table")
    assert code == 1 and "the GC Hub macro isn't running in ChemStation" in out
    assert "remote control" not in out.lower()


def test_write_run_stop_restore_with_someone_at_the_pc(env):
    env.start()
    code, out = env.run("--write-test-table", "--i-am-at-the-pc", "--qc-name", "AF26",
                        "--method", "SIMDISTB.M")
    assert "--stop-test" in out
    assert code == 0, out
    assert "sent: DelTabRow" in out and "sent: SetTabText" in out
    assert [r["SampleName"] for r in env.cs.table] == ["Blank", "AF26"]

    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", typed=["AF26"])
    assert code == 0, out
    assert "sent: RunSequence" in out and "round trip" in out
    assert "vial 1" in out and "vial 2" in out
    assert "ended the test table by itself after its 2 injections" in out
    assert "heartbeat" in out and "round trip took" in out
    assert "not beating" not in out                    # the pings kept the probe alive
    assert [i[1] for i in env.cs.injections] == [1, 2] and env.cs.seq_on == 0

    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", "--no-follow",
                        typed=["AF26"])
    assert code == 0 and env.cs.seq_on == 1
    while len(env.cs.injections) < 3:
        env.mac.advance(5, step=1)
    code, out = env.run("--stop-test", "--i-am-at-the-pc", "--qc-name", "AF26")
    assert code == 0, out
    assert "sent: StopMethod" in out and "Put the lab's table back" in out
    assert [i[1] for i in env.cs.injections] == [1, 2, 1]
    assert [(r["Vial"], r["SampleName"]) for r in env.cs.table] == [(1, "Blank"), (2, "AF26")]


def test_cp_mode_is_said_and_used(env):
    env.start()
    code, out = env.run("--write-test-table", "--i-am-at-the-pc", "--mode", "cp",
                        "--qc-name", "QC1")
    assert code == 0, out
    assert "mode CPMAIN" in out
    assert {p for p, _s in env.mac.ran} == {"CP"}


def test_stop_macro_ends_the_loop(env):
    env.start()
    code, out = env.run("--stop-macro", "--i-am-at-the-pc")
    assert code == 0, out
    assert "stopped.txt says: the stop file" in out and not env.mac.busy("GCHUB")
    code, out = env.run("--stop-macro", "--i-am-at-the-pc")
    assert code == 1 and "isn't running" in out
    assert not (env.box / "stop.txt").exists()


def test_locate_install_uninstall(env, tmp_path):
    from test_cs_macroinstall import GC2, GC2_USER_MAC
    (tmp_path / "pc").mkdir()
    g = GC2(tmp_path / "pc")
    env.found = g.locate()
    before = g.snapshot()
    code, out = env.run("--locate")
    assert code == 0 and "B.04.03" in out and "D7096" in out and "Would add" in out
    assert g.snapshot() == before
    env.found = g.locate()
    code, out = env.run("--install", "--yes-install-into-chemstation")
    assert code == 0, out
    assert "Backed up user.mac" in out and "restart ChemStation" in out
    assert (g.core / "user.mac").read_bytes().startswith(GC2_USER_MAC)
    env.found = g.locate()
    code, out = env.run("--uninstall", "--yes-install-into-chemstation")
    assert code == 0 and (g.core / "user.mac").read_bytes() == GC2_USER_MAC


def test_locate_says_why_it_cant_install(env, tmp_path):
    from test_cs_macroinstall import GC2
    (tmp_path / "pc").mkdir()
    g = GC2(tmp_path / "pc", ini=False)
    env.found = g.locate()
    code, out = env.run("--locate")
    assert code == 1 and "wasn't found" in out
    code, out = env.run("--install", "--yes-install-into-chemstation")
    assert code == 1 and "wasn't found" in out


def test_every_op_is_added_to_the_record_file(env):
    env.run("--status")
    env.start()
    env.run("--ping")
    text = env.record.read_text()
    assert text.count("=== ") >= 3 and "--ping" in text and "--status" in text


def test_ctrl_c_says_whether_the_command_was_taken_back(env):
    """Review A4: "nothing more was sent" only when the file really was taken back."""
    env.start()
    env.mac.cps["gchub"].blocked = True
    out = io.StringIO()

    def interrupt(dt):
        raise KeyboardInterrupt

    def link_for(consent, mode):
        return ml.MacroLink(str(env.box), consent_fn=lambda: consent, clock=env.clock,
                            sleep=interrupt, mode=mode)
    code = mp.main(["--ping"], out=out, link_for=link_for, log_path=str(env.log), clock=env.clock,
                   sleep=interrupt, mailbox=str(env.box), cs_mailbox=BOX, record=str(env.record))
    text = out.getvalue()
    assert code == 1 and "taken back" in text and "never runs" in text
    assert "may have run" not in text


# ── review A3: --stop-test never stops a lab sequence ────────────────────
def test_stop_test_refuses_with_no_sequence_on(env):
    env.start()
    code, out = env.run("--stop-test", "--i-am-at-the-pc", "--qc-name", "AF26")
    assert code == 1 and "no sequence" in out.lower() and "Nothing was sent" in out
    assert env.mac.ran == []


def test_stop_test_never_stops_a_lab_sequence(env):
    env.start()
    env.cs.table = [dict(env.cs.columns, Vial=7, SampleName="26-1183")]
    env.cs.run_sequence()
    env.mac.advance(2)
    code, out = env.run("--stop-test", "--i-am-at-the-pc", "--qc-name", "AF26")
    assert code == 1 and "isn't the test table" in out and "Nothing was sent" in out
    assert not any("StopMethod" in s for _p, s in env.mac.ran) and env.cs.seq_on == 1


# ── review B2: the refusal probe ─────────────────────────────────────────
def test_probe_refusal_every_forbidden_line_is_refused_and_nothing_runs(env):
    env.start()
    code, out = env.run("--probe-refusal", "--i-am-at-the-pc")
    assert code == 0, out
    assert out.count("refused, as it must") == len(mp.REFUSAL_PROBES)
    assert "MUST NEVER SHOW" not in " ".join(t for _cp, t in env.mac.messages)
    assert env.mac.ran == []


def test_probe_refusal_catches_a_macro_that_would_run_one(env):
    data = mi.render_macro(BOX, kind="probe", max_minutes=60, version=mp.agent_version())
    broken = data.replace(b'  Return "not a command the GC Hub macro runs"', b'  Return ""', 1)
    env.run("--stage")
    (env.agent / "gchub-probe.mac").write_bytes(broken)
    env.mac.paste(env.clip[-1])
    env.mac.advance(1)
    code, out = env.run("--probe-refusal", "--i-am-at-the-pc")
    assert code == 1 and "THE MACRO RAN A LINE IT MUST REFUSE" in out and "stop-macro" in out


# ── review A1: is ChemStation ready? (phase 0 proves the guards) ─────────
def test_ready_says_which_guard_stops_a_start(env):
    env.start()
    code, out = env.run("--ready")
    assert code == 0 and "ready" in out.lower() and "StartSequenceAllowed() 1" in out
    env.mac.cps["cp"].blocked = True                    # a dialog open in ChemStation's CP
    code, out = env.run("--ready")
    assert code == 1 and "didn't answer within 3 s" in out
    env.mac.cps["cp"].blocked = False
    env.mac.advance(4)
    env.cs.dialog_open = True                            # the Sequence Table window
    code, out = env.run("--ready")
    assert code == 1 and "StartSequenceAllowed() 0" in out


# ── re-review blocker (A2): a stuck loop is not a stopped one ────────────
def _freeze(env):
    """GCHUB stuck in a command that never returns (e.g. a RunSequence)."""
    env.start()
    env.mac.cps["gchub"].blocked = True
    env.mac.advance(30)


def test_stage_refuses_while_the_loop_is_stuck(env):
    _freeze(env)
    code, out = env.run("--status")
    assert code == 1 and "no heartbeat for" in out
    env.clip.clear()
    code, out = env.run("--stage")
    assert code == 1 and "stuck" in out and "restart ChemStation" in out
    assert env.clip == []
    code, out = env.run("--stage", "--absent")
    assert code == 1 and (env.agent / "gchub-probe.mac").exists()


def test_stage_goes_once_chemstation_restarted_after_the_last_heartbeat(env):
    _freeze(env)
    env.clock.advance(60)
    env.cs.log("TOP", "entering application's message loop")    # ChemStation started again,
    env.cs.log("ACQ", "AcqSetNewAcqCpStatus: PRERUN")            # as GC-2 logs a start
    env.cs.log("ACQ", "Get _SEQUENCEON==0.000000")
    code, out = env.run("--stage")
    assert code == 0, out
    assert env.clip[-1].endswith('gchub-start.mac"')


def test_stage_goes_once_the_macro_said_it_stopped(env):
    env.start()
    code, out = env.run("--stop-macro", "--i-am-at-the-pc")
    assert code == 0
    (env.box / "heartbeat.txt").write_text("GCHUB-HB\t1\tprobe\r\n")      # an older one left
    os.utime(str(env.box / "heartbeat.txt"), (env.clock() - 100, env.clock() - 100))
    code, out = env.run("--stage")
    assert code == 0, out


def test_stage_needs_the_log_to_show_chemstation_idle(env):
    env.cs.run_sequence()
    code, out = env.run("--stage")
    assert code == 1 and "not idle" in out and env.clip == []


def test_stage_broken_proves_the_blocks_on_error_on_gc2(env):
    """Re-review, optional step: a deliberately broken probe copy must make the
    start block print only its trap line, and nothing starts."""
    code, out = env.run("--stage", "--broken")
    assert code == 0, out
    assert b"Name GCHubBrokenProbe" in (env.agent / "gchub-probe.mac").read_bytes()
    assert "GC Hub macro not started - " in out
    env.mac.paste(env.clip[-1])
    env.mac.advance(2)
    said = [t for _cp, t in env.mac.messages]
    assert len(said) == 1 and said[0].startswith("GC Hub macro not started - ")
    assert "isn't there" not in said[0]
    assert not env.mac.busy("GCHUB") and not any(cp.errors for cp in env.mac.cps.values())
    code, out = env.run("--stage")                       # a good copy again
    assert code == 0 and b"GCHubBrokenProbe" not in (env.agent / "gchub-probe.mac").read_bytes()
    assert env.run("--stage", "--broken", "--absent")[0] == 2


def test_mode_defaults_to_cp_like_the_product_and_encoding_is_chosen(env):
    """Stage-2 review: --mode defaults to cp (the product's); phase 0 on GC-2:
    --encoding utf-16-le (default) or ansi, said in every op's first line."""
    env.start()
    code, out = env.run("--ping")
    assert code == 0 and "mode CPMAIN" in out and "encoding utf-16-le" in out, out
    seen = []
    real = ml.MacroLink._encode_cmd

    def spy(self, lines):
        data = real(self, lines)
        seen.append(data[:2])
        return data
    ml.MacroLink._encode_cmd = spy
    try:
        env.mac.input_reads_ansi = True                  # this ChemStation reads ANSI too
        code, out = env.run("--ping", "--encoding", "ansi")
    finally:
        ml.MacroLink._encode_cmd = real
    assert code == 0 and "encoding ansi" in out and seen and seen[-1] == b"GC", out
    assert env.run("--ping", "--encoding", "utf-8")[0] == 2


def test_stop_macro_refuses_while_a_sequence_runs(env):
    """The re-review: stopping the macro mid-block leaves the hub unable to follow
    or abort it. ChemStation stops by itself at the block's QC; Abort or Pause on
    the hub's run page stop it sooner."""
    env.start()
    env.cs.run_sequence()
    env.mac.advance(2)
    code, out = env.run("--stop-macro", "--i-am-at-the-pc")
    assert code == 1 and "a sequence is running" in out
    assert "stops by itself after the block's QC" in out and "Abort" in out
    assert env.mac.busy("GCHUB") and not (env.box / "stop.txt").exists()
    assert env.run("--stop-macro")[0] == 2                   # --i-am-at-the-pc still required


# ── GC-2's B0: every read shape the product uses, one file each ───────────
def test_read_shapes_reads_each_shape_in_its_own_file_and_says_pass_or_fail(env):
    """Phase 0 learns them all in one visit: one failure never hides the rest."""
    env.start()
    code, out = env.run("--read-shapes")
    assert code == 0, out
    for shape in ("1", "GCHubEq(1, 1)", "GCHubEq(1, 2)", "ACQSTATUS$", "_InstName$",
                  "StartSequenceAllowed()", '"NumberOfRows"', '"NumberOfCol"', "TabColName$(",
                  "TabColType(", 'TabVal(_SEQUENCE[1], "SeqTable1", 1, ',
                  'TabText$(_SEQUENCE[1], "SeqTable1", 1, '):
        assert shape in out, shape
    assert "pass  GCHubEq(1, 1) -> 1" in out and "pass  GCHubEq(1, 2) -> 0" in out
    assert "pass  _InstName$ -> D7096" in out
    assert "All 21 read shapes passed" in out
    assert env.mac.ran == [] and env.cs.typed and all(t.startswith("Print #")
                                                      for t in env.cs.typed)   # reads only


def test_read_shapes_goes_on_past_a_failure_and_names_chemstations_words(env, monkeypatch):
    env.start()
    real = env.cs._value

    def broken(expr, raw=False):
        if expr == "_MethFile$":                    # (the heartbeat reads _InstName$)
            from fakes.fake_cmdline import _CsError
            raise _CsError("Undefined variable _MethFile$")
        return real(expr, raw=raw) if raw else real(expr)
    monkeypatch.setattr(env.cs, "_value", broken)
    code, out = env.run("--read-shapes")
    assert code == 1
    line = next(ln for ln in out.splitlines() if ln.startswith("FAIL  _MethFile$ -> "))
    assert "Undefined variable _MethFile$" in line
    assert "pass  StartSequenceAllowed() -> " in out             # read after the failure
    assert "1 of 21 read shapes failed" in out


def test_read_shapes_reads_row_0_when_the_table_is_empty(env):
    env.cs.table = []
    env.start()
    code, out = env.run("--read-shapes")
    assert code == 0 and 'TabVal(_SEQUENCE[1], "SeqTable1", 0, ' in out


def test_read_shapes_only_on_an_idle_gc(env):
    env.start()
    env.cs.run_sequence()
    env.mac.advance(2)
    code, out = env.run("--read-shapes")
    assert code == 1 and "idle" in out and env.cs.typed == []


def test_read_shapes_runs_under_either_encoding(env, monkeypatch):
    """Phase 0 runs it twice: --encoding utf-16-le (the default) and ansi."""
    env.start()
    seen = []
    real = ml.MacroLink._encode_cmd

    def spy(self, lines):
        data = real(self, lines)
        seen.append(data[:2])
        return data
    monkeypatch.setattr(ml.MacroLink, "_encode_cmd", spy)
    code, out = env.run("--read-shapes")
    assert code == 0 and "encoding utf-16-le" in out and set(seen) == {b"\xff\xfe"}, out
    seen.clear()
    env.mac.input_reads_ansi = True
    code, out = env.run("--read-shapes", "--encoding", "ansi")
    assert code == 0 and "encoding ansi" in out and set(seen) == {b"GC"}, out
    assert "All 21 read shapes passed" in out


def test_read_shapes_says_fail_when_row_1s_vial_isnt_a_number_it_compares(env, monkeypatch):
    """A Vial read that isn't a plain number is a FAIL line, never a traceback."""
    env.start()
    monkeypatch.setattr(mp, "_shape_read", lambda link, expr, expect=None: (
        (True, "1e+005") if expr.text.endswith('"Vial")') and expr.text.startswith("TabVal(")
        else (True, "1")))
    code, out = env.run("--read-shapes")
    assert code == 1
    assert any(ln.startswith("FAIL  GCHubEq(TabVal(") and "1e+005" in ln
               for ln in out.splitlines()), out


# ── GC-2 on 6d0b69f, A11b: the block pasted twice would have started a second real run ─
@pytest.mark.parametrize("typed", [None, [""], ["af26"], ["y"],
                                   ["%PY% -B -m gc_agent.chemstation.macroprobe --run-test "
                                    "--i-am-at-the-pc --qc-name AF26"]])
def test_run_test_starts_only_when_the_qc_name_is_typed(env, typed):
    env.start()
    assert env.run("--write-test-table", "--i-am-at-the-pc", "--qc-name", "AF26",
                   "--method", "SIMDISTB.M")[0] == 0
    before = list(env.cs.typed)
    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", typed=typed)
    assert code == 1
    assert env.prompts and "AF26" in env.prompts[0] and "REAL" in env.prompts[0]
    assert "Not started" in out and "Nothing was sent" in out
    assert env.cs.typed == before and env.cs.seq_on == 0          # nothing reached ChemStation


def test_run_test_takes_the_typed_name_with_spaces_around_it(env):
    env.start()
    env.run("--write-test-table", "--i-am-at-the-pc", "--qc-name", "AF26", "--method",
            "SIMDISTB.M")
    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", "--no-follow",
                        typed=["  AF26 "])
    assert code == 0 and env.cs.seq_on == 1, out


# ── GC-2 on 6d0b69f, findings 3 and 4: the follower ─────────────────────────
def _test_table(env):
    env.start()
    code, out = env.run("--write-test-table", "--i-am-at-the-pc", "--qc-name", "AF26",
                        "--method", "SIMDISTB.M")
    assert code == 0, out


def _names(out):
    line = next(ln for ln in out.splitlines() if ln.startswith("New data-file names"))
    return [n.strip() for n in line.split(":", 1)[1].rstrip(".").split(",")]


def test_the_follower_ignores_injections_from_before_it_started(env):
    _test_table(env)
    code, first = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", typed=["AF26"])
    assert code == 0, first
    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", typed=["AF26"])
    assert code == 0, out
    injected = [ln for ln in out.splitlines() if ln.strip().startswith("injected")]
    assert len(injected) == 2, out                       # this run's two, never the last one's


def test_each_data_file_is_said_when_its_own_line_appears(env):
    """A11c paired the blank with the run before's data file: on GC-2 a run's data
    line comes after its injection, so the name is said when its own line is read."""
    _test_table(env)
    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", typed=["AF26"])
    assert code == 0, out
    said = [ln.split("data file ", 1)[1].split()[0] for ln in out.splitlines()
            if ln.strip().startswith("data file ")]
    assert said == [n + ".D" for n in _names(out)], out
    assert not any("injected" in ln and "data file" in ln for ln in out.splitlines())


def test_the_end_line_says_a_natural_end(env):
    _test_table(env)
    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", typed=["AF26"])
    assert code == 0
    assert "ended the test table by itself after its 2 injections" in out


def test_the_end_line_tells_a_stop_from_a_natural_end(env):
    """A11c: StopMethod (--stop-test) ended it during the blank, and the follower said
    ChemStation stopped by itself after the test table."""
    _test_table(env)
    real, stopped = env.cs.tick, []

    def tick():
        real()
        if len(env.cs.injections) == 1 and env.cs.phase == "run" and not stopped:
            stopped.append(1)
            env.cs.stop_method()                           # --stop-test, from another window
    env.cs.tick = tick
    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", typed=["AF26"])
    assert code == 1, out
    assert "by itself" not in out
    assert "stopped" in out and "after 1 of 2 injections" in out


def test_the_end_line_says_an_early_end_with_no_stop_in_the_log(env):
    _test_table(env)
    real, ended = env.cs.tick, []

    def tick():
        real()
        if len(env.cs.injections) == 1 and env.cs.phase == "postrun" and not ended:
            ended.append(1)
            env.cs._end()                                   # the sequence just went off
    env.cs.tick = tick
    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", typed=["AF26"])
    assert code == 1, out
    assert "by itself after its 2" not in out and "after 1 of 2 injections" in out
    assert "early" in out


# ── v9.5.1: where a read line's time goes (GC-2: ~55 ms a read line) ──────────
def test_bench_times_reads_and_their_check_alone_read_only(env):
    env.start()
    code, out = env.run("--bench")
    assert code == 0, out
    for shape in ('1', 'TabVal(_SEQUENCE[1], "SeqTable1", 1, "Vial")',
                  'TabText$(_SEQUENCE[1], "SeqTable1", 1, "SampleName")'):
        assert shape in out, shape
    for n in (25, 75, 150):
        assert (" %3d " % n) in out
    assert "per read line" in out and "its check (pass 1)" in out
    assert "An empty command file there and back" in out
    assert "checks a file of reads once" in out             # v9.5.1's macro
    assert "Only read: nothing in ChemStation was changed" in out
    assert env.mac.ran == []                                  # no command ever ran
    assert all(t.startswith("Print #") for t in env.cs.typed)


def test_bench_only_on_an_idle_gc(env):
    env.start()
    env.cs.run_sequence()
    env.mac.advance(2)
    code, out = env.run("--bench")
    assert code == 1 and "idle" in out and env.cs.typed == []
