"""v9.5 (spec §28): ``macrolink.MacroLink``, the agent's transport to the GC
Hub macro, end to end against the REAL ``gchub.mac`` (``fakes/macro_interp``)
and the v9.4 fake ChemStation.

It has v9.4's command-line transport's surface (send, ask, same_window, find, status)
and raises its exceptions, so seqtable, phase0 and seqrunner run on it
unchanged. Liveness is the heartbeat (under 15 s); consent is asked before
every command file; the refusal names the real cause, the macro first: it
never says "Allow remote control is off" when the macro isn't running."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from fakes import fake_cmdline as fk
from fakes.macro_interp import MacroChemStation, on_disk, read_text
from gc_agent.chemstation import cmdbuild as cb
from gc_agent.chemstation import cmderrors as ce, macroinstall as mi, macrolink as ml, phase0, seqtable

AGENT = "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent"
BOX = AGENT + "\\cs-mailbox"


class Kit:
    def __init__(self, tmp_path, clock, mode="direct", minutes=0, **kw):
        self.clock = clock
        self.consent = True
        self.agent = tmp_path / "gc-agent"
        self.box = self.agent / "cs-mailbox"
        self.box.mkdir(parents=True)
        self.cs = fk.FakeCmdChemStation(clock, log_path=tmp_path / "HPCORELOG-ONLINE.TXT", rows=[
            {"Vial": 1, "SampleName": "Blank", "Method": "SIMDISTB"},
            {"Vial": 7, "SampleName": "42100", "Method": "SIMDISTB"}])
        self.mac = MacroChemStation(self.cs, clock, {AGENT: str(self.agent)})
        (self.agent / "gchub-probe.mac").write_bytes(
            mi.render_macro(BOX, kind="probe", max_minutes=minutes, version="9.5.0"))
        self.sent = []
        self.link = ml.MacroLink(str(self.box), consent_fn=lambda: self.consent, clock=clock,
                                 sleep=self.mac.advance, mode=mode, on_sent=self.sent.append, **kw)

    def start(self):
        self.mac.paste('Macro "%s\\gchub-probe.mac", go' % AGENT)
        self.mac.advance(0.5)

    def files(self):
        return sorted(os.listdir(str(self.box)))


@pytest.fixture
def kit(tmp_path, clock):
    k = Kit(tmp_path, clock)
    k.start()
    return k


# ── the same surface as the command line ─────────────────────────────────
def test_it_has_every_part_of_cmdlines_surface_the_logic_uses(tmp_path):
    for name in ("send", "ask", "same_window", "find", "status"):
        assert callable(getattr(ml.MacroLink, name))
    link = ml.MacroLink(str(tmp_path / "gc-agent" / "cs-mailbox"))
    # phase 0 keeps the lab's tables in the agent's folder, as with the command line
    assert phase0.backup_dir(link) == str(tmp_path / "gc-agent" / "cs-table-backups")
    with link.same_window():
        pass


def test_status_ok_and_find_from_the_heartbeat(kit):
    assert kit.link.status() == ("ok", None)
    found = kit.link.find()
    assert found.inst_name == "D7096" and found.enabled and not found.hidden
    assert found.cp == "GCHUB" and found.kind == "probe"


def test_find_says_not_enabled_when_chemstations_own_processor_doesnt_answer(kit):
    """Review A1: the macro's real check for a dialog: CP must run a no-op."""
    kit.mac.cps["cp"].blocked = True
    found = kit.link.find()
    assert found.enabled is False and "dialog" in found.busy_why
    with pytest.raises(seqtable.NotReady) as e:
        seqtable.check_ready(kit.link, "D7096")
    assert "didn't answer" in e.value.reason
    kit.mac.cps["cp"].blocked = False
    kit.mac.advance(3)
    assert kit.link.find().enabled is True


def test_status_says_why_the_macro_isnt_running(tmp_path, clock):
    k = Kit(tmp_path, clock)
    state, why = k.link.status()
    assert state == "not-running" and "never started" in why
    k.start()
    k.mac.cps["gchub"].blocked = True                    # stuck in a command, or ChemStation hung
    k.mac.advance(20)
    state, why = k.link.status()
    assert state == "not-running" and "no heartbeat for 2" in why
    k.mac.cps["gchub"].blocked = False
    k.mac.advance(3)
    assert k.link.status() == ("ok", None)
    (k.box / "stop.txt").write_text("x")
    k.mac.advance(3)
    state, why = k.link.status()
    assert state == "not-running" and "stopped" in why and "the stop file" in why
    with pytest.raises(ce.Unavailable) as e:
        k.link.find()
    assert e.value.reason == ml.NOT_RUNNING % why


# ── reading back ─────────────────────────────────────────────────────────
def test_ask_reads_values_back_in_order(kit):
    got = kit.link.ask([cb.var("ACQSTATUS$"), cb.row_count(), cb.cell(2, "SampleName"),
                        cb.cell(2, "Vial"), cb.compare_probe(1), cb.compare_probe(2),
                        cb.var("_InstName$")])
    assert got == ["PRERUN", "2", "42100", "7", "1", "0", "D7096"]
    assert [f for f in kit.files() if f.startswith(("cmd-", "ans-"))] == []
    assert kit.sent[-1]["lines"] == 7 and kit.sent[-1]["mode"] == "DIRECT"


def test_a_value_chemstation_cant_read(kit):
    exprs = [cb.cell(1, "SampleName"), cb.cell(1, "NoSuchColumn"), cb.var("ACQSTATUS$")]
    assert kit.link.ask(exprs, tolerant=True) == ["Blank", None, "PRERUN"]
    with pytest.raises(ce.AnswerMissing) as e:
        kit.link.ask(exprs)
    assert "NoSuchColumn" in e.value.reason


def test_a_long_readback_goes_in_several_files(kit):
    exprs = [cb.cell(1 + i % 2, "SampleName") for i in range(1203)]
    got = kit.link.ask(exprs)
    assert len(got) == 1203 and got[:2] == ["Blank", "42100"]
    assert [s["lines"] for s in kit.sent[-13:]] == [100] * 12 + [3]


# ── commands ─────────────────────────────────────────────────────────────
def test_send_runs_a_command_in_gchub(kit):
    kit.link.send(cb.set_text(1, "SampleName", "AF26"))
    assert kit.cs.table[0]["SampleName"] == "AF26"
    assert kit.mac.ran[-1][0] == "GCHUB"
    assert kit.sent[-1]["commands"] == ['SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", '
                                        '"AF26"']


def test_cp_mode_runs_it_in_chemstations_own_processor(tmp_path, clock):
    k = Kit(tmp_path, clock, mode="cp")
    k.start()
    k.link.send(cb.set_number(2, "Vial", 9))
    assert k.cs.table[1]["Vial"] == 9 and k.mac.ran[-1][0] == "CP"
    assert k.sent[-1]["mode"] == "CPMAIN"
    k.mac.advance(3)
    assert k.link.find().mode == "CPMAIN"


def test_chemstations_error_comes_back_as_a_cmderror(kit):
    with pytest.raises(ce.CmdError) as e:
        kit.link.send(cb.set_text(9, "SampleName", "AF26"))
    assert "out of range" in e.value.reason and "SetTabText" in e.value.reason
    assert not isinstance(e.value, (ce.Refused, ce.Unavailable, ce.NotTaken))


def test_seqtable_writes_and_reads_back_over_the_macro(kit):
    runs = [{"id": 1, "vial": 3, "name": "AF26", "kind": "qc", "method": "SIMDISTB.M",
             "data_file": "GCHUB_1", "instrument_name": "D7096"}]
    rows = seqtable.write_and_check(kit.link, runs)
    assert rows[0]["SampleName"] == "AF26" and kit.cs.table[0]["Vial"] == 3
    assert len(kit.cs.table) == 1


def test_run_sequence_and_stop_method(kit):
    kit.cs.table = kit.cs.table[:1]
    kit.link.send(cb.run_sequence())
    assert kit.cs.seq_on == 1
    kit.link.send(cb.stop_method())
    assert kit.cs.seq_on == 0


# ── refusals: the real cause, the macro first ────────────────────────────
def test_consent_off_is_asked_before_every_file_reads_too(kit):
    kit.consent = False
    for call in (lambda: kit.link.send(cb.run_sequence()),
                 lambda: kit.link.ask([cb.var("ACQSTATUS$")])):
        with pytest.raises(ce.Refused) as e:
            call()
        assert e.value.reason == ml.CONSENT_OFF == "Allow remote control is off at this PC (tray)"
    assert kit.cs.seq_on == 0 and not [f for f in kit.files() if f.startswith("cmd-")]


def test_a_stopped_macro_is_never_called_consent(tmp_path, clock):
    k = Kit(tmp_path, clock)
    k.consent = False                                   # both are true: the macro is named
    for call in (lambda: k.link.send(cb.run_sequence()),
                 lambda: k.link.ask([cb.var("ACQSTATUS$")])):
        with pytest.raises(ce.Unavailable) as e:
            call()
        assert e.value.reason.startswith("the GC Hub macro isn't running in ChemStation (")
        assert "remote control" not in e.value.reason
    k.consent = True
    with pytest.raises(ce.Unavailable):
        k.link.send(cb.run_sequence())


def test_without_a_consent_function_reads_go_and_changes_dont(tmp_path, clock):
    k = Kit(tmp_path, clock)
    k.link.consent_fn = None
    k.start()
    assert k.link.ask([cb.var("ACQSTATUS$")]) == ["PRERUN"]
    with pytest.raises(ce.Refused):
        k.link.send(cb.run_sequence())


def test_a_line_the_macro_would_refuse_is_never_written(kit):
    cmd = cb.put_back_text(1, "Comment", "12:30")          # cmdbuild takes it; the macro won't
    assert kit.link.carries(cmd) is not None
    with pytest.raises(ce.Refused) as e:
        kit.link.send(cmd)
    assert "':'" in e.value.reason or "colon" in e.value.reason
    assert not [f for f in kit.files() if f.startswith("cmd-")]
    for c in (cb.cmdline_on(), cb.load_method("D2887.M")):
        with pytest.raises(ce.Refused):
            kit.link.send(c)
    with pytest.raises(ce.Refused):
        kit.link.send("RunSequence")


def test_the_macros_own_refusal_runs_nothing(kit, monkeypatch):
    monkeypatch.setattr(ml, "carried", lambda kind, text: None)    # the agent's check skipped
    with pytest.raises(ce.Refused) as e:
        kit.link.send(cb.put_back_text(1, "Comment", "12:30"))
    assert "the GC Hub macro refused" in e.value.reason and "nothing was run" in e.value.reason
    assert kit.mac.ran == []


def test_a_file_the_macro_doesnt_pick_up_is_taken_back_and_never_runs(kit):
    kit.mac.cps["gchub"].blocked = True
    with pytest.raises(ce.Unavailable) as e:
        kit.link.send(cb.run_sequence())
    assert "didn't pick up" in e.value.reason and "never runs" in e.value.reason
    assert [f for f in kit.files() if f.startswith("cmd-")] == ["cmd-000001.gone"]
    kit.mac.cps["gchub"].blocked = False
    kit.mac.advance(5)
    assert kit.cs.seq_on == 0 and kit.mac.ran == []


def test_cp_mode_sends_nothing_while_cp_is_busy(tmp_path, clock):
    k = Kit(tmp_path, clock, mode="cp")
    k.start()
    k.mac.cps["cp"].blocked = True
    with pytest.raises(ce.Busy) as e:
        k.link.send(cb.set_text(1, "SampleName", "AF26"))
    assert "was not sent" in e.value.reason
    k.mac.cps["cp"].blocked = False
    k.mac.advance(3)
    assert k.cs.table[0]["SampleName"] == "Blank" and k.mac.ran == []


def test_a_command_cp_never_started_is_withdrawn_and_never_runs(tmp_path, clock):
    k = Kit(tmp_path, clock, mode="cp")
    k.start()
    k.mac.cps["cp"].hold = {"GCHubCpRun"}
    with pytest.raises(ce.Busy) as e:
        k.link.send(cb.set_text(1, "SampleName", "AF26"))
    assert "withdrew it" in e.value.reason and "never runs" in e.value.reason
    k.mac.cps["cp"].hold = set()
    k.mac.advance(3)
    assert k.cs.table[0]["SampleName"] == "Blank" and k.mac.ran == []


def test_a_claimed_command_with_no_answer_in_time_is_unknown(tmp_path, clock):
    k = Kit(tmp_path, clock, mode="cp", answer_timeout_s=5)
    k.start()
    k.mac.cps["cp"].hold = {"GCHubCpRun"}                  # the macro waits 30 s for CP
    with pytest.raises(ce.NotTaken) as e:
        k.link.send(cb.run_sequence())
    assert "didn't answer within 5 s" in e.value.reason


# ── the mailbox ──────────────────────────────────────────────────────────
def test_numbers_continue_after_files_already_there(tmp_path, clock):
    k = Kit(tmp_path, clock)
    (k.box / "cmd-000041.gone").write_text("x")
    (k.box / "ans-000040.txt").write_text("old")
    link = ml.MacroLink(str(k.box), consent_fn=lambda: True, clock=clock, sleep=k.mac.advance)
    k.start()
    link.ask([cb.var("ACQSTATUS$")])
    assert link.last_seq == 42


def test_old_leftovers_are_cleared_at_start(tmp_path, clock):
    """Old leftovers go; what the macro renamed for the agent to clear (it never
    deletes: phase 0 on GC-2) goes at once, however fresh."""
    k = Kit(tmp_path, clock)
    for n in ("cmd-000001.gone", "ans-000002.txt", "cmd-000003.tmp", "ans-000004.tmp",
              "cmd-000009.lost"):
        p = k.box / n
        p.write_text("x")
        os.utime(str(p), (clock() - 3600, clock() - 3600))
    for n in ("cmd-000005.gone", "cmd-000006.done", "stop.done", "cmd-000007.lost"):
        (k.box / n).write_text("fresh")
        os.utime(str(k.box / n), (clock(), clock()))
    ml.MacroLink(str(k.box), clock=clock, sleep=clock.advance)
    assert k.files() == ["cmd-000007.lost"]


# ── what the macro carries: everything the logic builds, nothing else ────
def test_every_command_and_readback_the_logic_builds_is_carried():
    link = ml.MacroLink("C:\\a\\cs-mailbox")
    cmds = [cb.run_sequence(), cb.pause_sequence(), cb.resume_sequence(), cb.stop_method(),
            cb.clear_rows(), cb.add_row(), cb.set_number(2, "Vial", 7),
            cb.set_number(1, "InjVial", 1), cb.set_text(1, "SampleName", "AF-26 x_1.5"),
            cb.set_text(1, "DataFilename", "GCHUB_261205_1"), cb.set_text(1, "Method", "SIMDISTB"),
            cb.set_text(1, "Comment", "GC Hub run 12"), cb.put_back_number(3, "InjVolume", "-1.000000"),
            cb.put_back_text(2, "SampleInfo", "lot 4/5 (A) #2 + 10% & B, c")]
    for c in cmds:
        assert link.carries(c) is None, c
    exprs = ([cb.var(v) for v in cb.READ_VARIABLES] + [cb.row_count(), cb.cell(0, "Vial"),
             cb.cell(200, "SampleName"), cb.table_dim("SeqTable2", "NumberOfRows"),
             cb.table_dim("SeqTable1", "NumberOfCol"), cb.col_name(99), cb.col_type("DataFilename"),
             cb.same_number(4, "Amount", "0.500000"), cb.compare_probe(1), cb.compare_probe(2)])
    for e in exprs:
        assert ml.carried("Q", e.text) is None, e
    for c in (cb.cmdline_on(), cb.load_method("D2887.M"), cb.close_file(71),
              cb.print_end(71, "0123456789abcdef")):
        assert link.carries(c) is not None, c


def test_ping_is_an_empty_file_there_and_back(kit):
    secs = kit.link.ping()
    assert 0 <= secs < 5 and kit.sent[-1]["lines"] == 0 and kit.mac.ran == []


def test_the_agent_refuses_what_the_macro_would_find_too_long():
    assert ml.carried("C", 'SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "%s"'
                      % ("x" * 160)) is not None
    assert ml.carried("C", 'SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "%s"'
                      % ("x" * 60)) is None


def test_ctrl_c_while_waiting_takes_an_unclaimed_file_back(kit):
    """Review A4: any exception stops the wait, KeyboardInterrupt included; a
    file the macro hasn't claimed is renamed .gone and never runs."""
    kit.mac.cps["gchub"].blocked = True

    def interrupt(dt):
        raise KeyboardInterrupt
    kit.link.sleep = interrupt
    with pytest.raises(KeyboardInterrupt):
        kit.link.send(cb.run_sequence())
    assert kit.link.in_flight == "taken-back"
    assert [f for f in kit.files() if f.startswith("cmd-")] == ["cmd-000001.gone"]
    kit.mac.cps["gchub"].blocked = False
    kit.mac.advance(5)
    assert kit.mac.ran == [] and kit.cs.seq_on == 0


def test_ctrl_c_after_the_macro_claimed_it_says_so(kit):
    calls = {"n": 0}

    def claim_then_interrupt(dt):
        calls["n"] += 1
        if calls["n"] == 1:
            kit.mac.cps["gchub"].blocked = True
            src = kit.box / "cmd-000001.txt"
            src.rename(kit.box / "cmd-000001.run")         # the macro's claim
            return
        raise KeyboardInterrupt
    kit.link.sleep = claim_then_interrupt
    with pytest.raises(KeyboardInterrupt):
        kit.link.send(cb.run_sequence())
    assert kit.link.in_flight == "claimed"


def test_a_file_the_macros_start_sweep_set_aside_never_ran(kit):
    def swept(dt):
        p = kit.box / "cmd-000001.txt"
        if p.exists():
            p.rename(kit.box / "cmd-000001.gone")          # a loop (re)started meanwhile
    kit.link.sleep = swept
    with pytest.raises(ce.Unavailable) as e:
        kit.link.send(cb.run_sequence())
    assert "set the command aside" in e.value.reason and "never ran" in e.value.reason


def _heartbeat(kit, offline_field):
    hb = Path(on_disk(str(kit.box / "heartbeat.txt")))
    parts = read_text(hb).split("\n")[0].rstrip("\r").split("\t")
    parts = parts[:11] + ([offline_field] if offline_field is not None else [])
    hb.write_bytes(b"\xff\xfe" + ("\t".join(parts) + "\r\nEND\r\n").encode("utf-16-le"))
    os.utime(str(hb), (kit.clock(), kit.clock()))


@pytest.mark.parametrize("field,why", [("1", "offline"), (None, "online"), ("x", "online")])
def test_an_offline_or_unstated_session_is_refused(kit, field, why):
    kit.mac.cps["gchub"].blocked = True
    _heartbeat(kit, field)
    state, reason = kit.link.status()
    assert state == "not-running" and why in reason
    with pytest.raises(ce.Unavailable):
        kit.link.send(cb.run_sequence())


def test_a_cp_command_that_started_in_time_and_runs_long_is_still_running(tmp_path, clock):
    k = Kit(tmp_path, clock, mode="cp")
    k.mac.slow = {"runsequence": 45}
    k.start()
    k.cs.table = k.cs.table[:1]
    with pytest.raises(ce.NotTaken) as e:
        k.link.send(cb.run_sequence())
    assert "still running" in e.value.reason and "never ran" not in e.value.reason


def test_the_agent_refuses_a_data_file_name_with_a_folder_in_it():
    for v in ("GCHUB/1", "..x", "a..b"):
        assert ml.carried("C", 'SetTabText _SEQUENCE[1], "SeqTable1", 1, "DataFilename", "%s"'
                          % v) is not None
    assert ml.carried("C", 'SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "lot 4/5"') \
        is None
    assert ml.carried("C", 'SetTabText _SEQUENCE[1], "SeqTable1", 1, "DataFilename", '
                      '"GCHUB_261205_1"') is None


def test_status_reads_the_time_gap_the_macro_measured(kit):
    kit.mac.time_offset = 0
    kit.mac.advance(5)
    assert kit.link.heartbeat().skew is not None and abs(kit.link.heartbeat().skew) <= 1


def test_without_the_cp_guard_find_doesnt_ask_cp(tmp_path, clock):
    """A setting phase 0 decides: the guard on is the default."""
    k = Kit(tmp_path, clock, cp_guard=False)
    k.start()
    k.mac.cps["cp"].blocked = True
    n = len(k.sent)
    assert k.link.find().enabled is True and len(k.sent) == n
    assert ml.MacroLink(str(k.box)).cp_guard is True
