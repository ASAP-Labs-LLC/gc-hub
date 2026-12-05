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

    def run(self, *argv):
        out = io.StringIO()

        def link_for(consent, mode):
            return ml.MacroLink(str(self.box), consent_fn=lambda: consent, clock=self.clock,
                                sleep=self.mac.advance, mode=mode)
        code = mp.main(list(argv), out=out, link_for=link_for, log_path=str(self.log),
                       clock=self.clock, sleep=self.mac.advance, mailbox=str(self.box),
                       cs_mailbox=BOX, clipboard=lambda s: self.clip.append(s) or True,
                       locate_fn=lambda: self.found, record=str(self.record))
        return code, out.getvalue()

    def start(self):
        code, out = self.run("--stage")
        assert code == 0, out
        self.mac.paste(self.clip[-1])
        self.mac.advance(0.5)


@pytest.fixture
def env(tmp_path, clock):
    return Env(tmp_path, clock)


def test_usage_and_the_flag(env):
    assert env.run()[0] == 2
    assert env.run("--status", "--ping")[0] == 2
    for op in ("--write-test-table", "--run-test", "--stop", "--restore-table", "--stop-macro",
               "--install", "--uninstall"):
        code, out = env.run(op)
        assert code == 2 and "--i-am-at-the-pc" in out, op
    assert env.cs.typed == [] and env.mac.ran == []


def test_stage_puts_the_probe_beside_the_mailbox_and_the_line_on_the_clipboard(env):
    code, out = env.run("--stage", "--minutes", "20")
    assert code == 0
    probe = env.agent / "gchub-probe.mac"
    assert probe.read_bytes() == mi.render_macro(BOX, kind="probe", max_minutes=20,
                                                 version=mp.agent_version())
    assert env.box.is_dir()
    assert env.clip == ['Macro "%s\\gchub-probe.mac", go' % AGENT]
    assert "Ctrl+V" in out and "command line" in out and env.clip[0] in out
    assert "user.mac" in out and "nothing was changed in chemstation" in out.lower()
    env.mac.paste(env.clip[0])
    env.mac.advance(1)
    assert env.mac.busy("GCHUB")


def test_stage_without_a_clipboard_prints_the_line(env, tmp_path):
    out = io.StringIO()
    mp.main(["--stage"], out=out, mailbox=str(env.box), cs_mailbox=BOX, clipboard=lambda s: False,
            record=str(tmp_path / "r.txt"))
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


def test_ping_times_three_round_trips_and_shows_the_error_coming_back(env):
    env.start()
    code, out = env.run("--ping")
    assert code == 0, out
    assert len(re.findall(r"\d+\.\d s", out)) >= 3
    assert "empty" in out and "(1 = 1)" in out and "row 200" in out
    assert "out of range" in out                         # ChemStation's own words came back
    assert "mode DIRECT" in out
    assert env.mac.ran == []


def test_read_table_only_reads(env):
    env.start()
    code, out = env.run("--read-table")
    assert code == 0, out
    assert "2 rows" in out and "AF26" in out and "SIMDISTB" in out
    assert env.mac.ran == []
    assert "Only read" in out and "readback" in out.lower()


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
    assert code == 0, out
    assert "sent: DelTabRow" in out and "sent: SetTabText" in out
    assert [r["SampleName"] for r in env.cs.table] == ["Blank", "AF26"]

    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26")
    assert code == 0, out
    assert "sent: RunSequence" in out and "round trip" in out
    assert "vial 1" in out and "vial 2" in out
    assert "stopped by itself" in out and "heartbeat" in out and "round trip took" in out
    assert "not beating" not in out                    # the pings kept the probe alive
    assert [i[1] for i in env.cs.injections] == [1, 2] and env.cs.seq_on == 0

    code, out = env.run("--run-test", "--i-am-at-the-pc", "--qc-name", "AF26", "--no-follow")
    assert code == 0 and env.cs.seq_on == 1
    while len(env.cs.injections) < 3:
        env.mac.advance(5, step=1)
    code, out = env.run("--stop", "--i-am-at-the-pc", "--qc-name", "AF26")
    assert code == 0, out
    assert "sent: StopMethod" in out and "Put the lab's table back" in out
    assert [i[1] for i in env.cs.injections] == [1, 2, 1]
    assert [(r["Vial"], r["SampleName"]) for r in env.cs.table] == [(1, "Blank"), (2, "AF26")]


def test_cp_mode_is_said_and_used(env):
    env.start()
    code, out = env.run("--write-test-table", "--i-am-at-the-pc", "--mode", "cp")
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
    code, out = env.run("--install", "--i-am-at-the-pc")
    assert code == 0, out
    assert "Backed up user.mac" in out and "restart ChemStation" in out
    assert (g.core / "user.mac").read_bytes().startswith(GC2_USER_MAC)
    env.found = g.locate()
    code, out = env.run("--uninstall", "--i-am-at-the-pc")
    assert code == 0 and (g.core / "user.mac").read_bytes() == GC2_USER_MAC


def test_locate_says_why_it_cant_install(env, tmp_path):
    from test_cs_macroinstall import GC2
    (tmp_path / "pc").mkdir()
    g = GC2(tmp_path / "pc", ini=False)
    env.found = g.locate()
    code, out = env.run("--locate")
    assert code == 1 and "wasn't found" in out
    code, out = env.run("--install", "--i-am-at-the-pc")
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
