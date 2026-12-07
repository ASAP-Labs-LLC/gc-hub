"""The stage-2 review at 2842da2, items 4-6 on the agent's side:

* a heartbeat read that fails with an OS error (another program holding the
  file a moment) is read again, and never mistaken for no heartbeat, so an
  old stopped.txt can't make a running macro read as stopped;
* "half written" is said as such, never "no heartbeat for 0 s";
* one writer at a time across processes (the agent and the phase-0 tool):
  an exclusive lock on agent.lock in the mailbox for each round trip;
* in DIRECT mode, with the dialog check on, a CP no-op goes before every
  command file (v9.4 checked the window before every command)."""
from __future__ import annotations

import builtins
import os

import pytest

from fakes.macro_pc import MacroPC
from gc_agent.chemstation import cmdbuild as cb, cmderrors as ce, macrolink as ml
from gc_agent.chemstation import macrostate as ms


@pytest.fixture
def pc(tmp_path, clock):
    p = MacroPC(tmp_path, clock)
    p.advance(3)
    return p


def _deny_heartbeat(monkeypatch, times):
    real = builtins.open
    left = {"n": times}

    def guarded(path, *a, **kw):
        if left["n"] and os.path.basename(str(path)).lower() == "heartbeat.txt":
            left["n"] -= 1
            raise PermissionError(13, "The process cannot access the file because it is "
                                      "being used by another process")
        return real(path, *a, **kw)
    monkeypatch.setattr(builtins, "open", guarded)


def test_a_heartbeat_held_by_another_program_is_read_again(pc, monkeypatch):
    link = pc.link()
    _deny_heartbeat(monkeypatch, 1)
    assert link.status() == ("ok", None)


def test_a_heartbeat_that_stays_unreadable_never_reads_as_stopped(pc, monkeypatch):
    link = pc.link()
    old = pc.box / "STOPPED.TXT"                         # from a loop long ago
    old.write_bytes(b"\xff\xfe" + "GCHUB-STOPPED\t1\tthe stop file\t1\r\n".encode("utf-16-le"))
    os.utime(str(old), (pc.clock() - 3600, pc.clock() - 3600))
    _deny_heartbeat(monkeypatch, 99)
    state, why = link.status()
    assert state == "not-running" and "couldn't be read" in why and "stopped" not in why


def test_half_written_is_said_never_no_heartbeat_for_0_s(pc):
    link = pc.link()
    pc.freeze()                                          # no beat rewrites it meanwhile
    hb = [n for n in os.listdir(str(pc.box)) if n.lower() == "heartbeat.txt"][0]
    (pc.box / hb).write_bytes(b"\xff\xfe" + "GCHUB-HB\t1\tins".encode("utf-16-le"))
    os.utime(str(pc.box / hb), (pc.clock(), pc.clock()))
    s = ms.read(link, running=True)
    assert s.state == "stale" and "half written" in s.detail and "for 0 s" not in s.detail


def test_one_writer_at_a_time_across_processes(pc, monkeypatch):
    a, b = pc.link(), pc.link()
    monkeypatch.setattr(ml, "LOCK_WAIT_S", 2.0)
    with a._one_writer():
        with pytest.raises(ce.Unavailable) as e:
            b.ask([cb.var("ACQSTATUS$")])
    assert "another program" in e.value.reason and "nothing was sent" in e.value.reason
    assert b.ask([cb.var("ACQSTATUS$")])                  # free again


def test_direct_mode_checks_for_a_dialog_before_every_command_file(pc):
    link = pc.link(mode="direct")
    pc.dialog(True)                                      # a dialog holds ChemStation's CP
    with pytest.raises(ce.Busy) as e:
        link.send(cb.run_sequence())
    assert "RunSequence was not sent" in e.value.reason and "RunSequence" not in pc.cs.typed
    assert link.ask([cb.var("ACQSTATUS$")])               # reads need no check
    off = pc.link(mode="direct", cp_guard=False)          # phase 0 may turn the check off
    pc.cs.table = pc.cs.table[:1] or [dict(pc.cs.columns, Vial=1)]
    try:
        off.send(cb.run_sequence())
    except ce.CmdError:
        pass
    assert "RunSequence" in pc.cs.typed


# ── the re-review: an OS error around the mailbox is the transport's error ──
def _deny(monkeypatch, name):
    real = builtins.open

    def guarded(path, *a, **kw):
        if os.path.basename(str(path)).lower().startswith(name):
            raise PermissionError(13, "Access is denied")
        return real(path, *a, **kw)
    monkeypatch.setattr(builtins, "open", guarded)


@pytest.mark.parametrize("name", ["agent.lock", "cmd-"])
def test_a_lock_or_command_file_that_cant_be_opened_is_unavailable(pc, monkeypatch, name):
    """seqtable, seqrunner and phase0 catch CmdError (a block write then takes its
    "cleared part-way" path); an OSError would have escaped them."""
    link = pc.link()
    _deny(monkeypatch, name)
    with pytest.raises(ce.Unavailable) as e:
        link.send(cb.run_sequence())
    assert isinstance(e.value, ce.CmdError) and "nothing was sent" in e.value.reason
    assert "Access is denied" in e.value.reason and "RunSequence" not in pc.cs.typed


def test_a_mailbox_folder_gone_says_the_macro_isnt_running(pc, tmp_path):
    link = pc.link()
    os.rename(str(pc.box), str(tmp_path / "moved-away"))
    with pytest.raises(ce.Unavailable) as e:
        link.send(cb.run_sequence())
    assert "isn't running" in e.value.reason
