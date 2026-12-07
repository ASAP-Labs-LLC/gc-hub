"""Phase 0 on GC-2 (2026-12-05, A4): after the start line was pasted,
ChemStation's message line said "Deleted ...\\cs-mailbox\\heartbeat.txt" and
stayed on it: ChemStation echoes every ``Delete`` there, even with
``DONTASK``, and the loop deleted the old heartbeat every 2 s. The lab
couldn't see ChemStation's own messages while the macro ran.

So the macro never calls ``Delete`` in routine operation (``Rename`` is
silent): the heartbeat is written in place (``Open ... For Output``
truncates), answers are written as ``.tmp`` and renamed ``.txt`` (the name
is never there before), a claimed ``.run`` becomes ``.done``, the start
sweep renames to ``.gone``/``.lost``, and the stop file becomes
``stop.done``. The agent deletes ``.done``, ``.gone``, ``stop.done`` and the
answers it read. After its start line the loop prints nothing until it
stops, so the message line is ChemStation's again. The fake interpreter
echoes every Delete on the message line as ChemStation does."""
from __future__ import annotations

import os

from fakes.macro_pc import MacroPC
from gc_agent.chemstation import cmdbuild as cb
from fakes.macro_interp import read_text
from test_cs_macro_loop import BOX, env  # noqa: F401 (fixture)

START = "GC Hub macro started (probe) - mailbox"


def _said(env):
    return [t for _cp, t in env.mac.messages]


def test_the_interpreter_echoes_a_delete_as_chemstation_does(env):
    (env.box / "x.txt").write_text("x")
    env.mac.paste('Delete "%s\\x.txt", DONTASK' % BOX)
    assert env.mac.message_line.startswith("Deleted ") and env.mac.message_line.endswith("x.txt")


def test_after_many_beats_the_message_line_is_still_the_start_line(env):
    env.start()
    env.mac.advance(60)                                    # 30 beats
    assert env.mac.message_line.startswith(START), env.mac.message_line
    assert not any(t.startswith("Deleted") for t in _said(env))
    assert len(_said(env)) == 1                            # nothing after the start line


def test_commands_a_stop_and_a_restart_print_nothing_but_their_own_lines(env):
    env.start()
    for seq in (1, 2, 3):
        env.write(seq, ["Q ACQSTATUS$", "C InsTabRow _SEQUENCE[1], \"SeqTable1\""])
        env.answer(seq)
        env.mac.advance(3)
    assert len(_said(env)) == 1 and env.mac.message_line.startswith(START)
    (env.box / "stop.txt").write_text("stop")
    env.mac.advance(3)
    assert _said(env)[1:] == ["GC Hub macro stopped - the stop file"]
    env.start()                                            # at once: the stop explains the beat
    env.mac.advance(6)
    assert _said(env)[2].startswith(START) and len(_said(env)) == 3
    assert not any(t.startswith("Deleted") for t in _said(env))


def test_the_mailbox_after_routine_work(env):
    """What the macro leaves for the agent to clear, all renamed, nothing deleted."""
    env.start()
    env.write(7, ["Q ACQSTATUS$"])
    env.answer(7)
    env.mac.advance(3)
    names = sorted(n.lower() for n in os.listdir(str(env.box)))      # ChemStation: capitals
    assert "cmd-000007.done" in names and "cmd-000007.run" not in names
    assert "ans-000007.txt" in names and not any(n.endswith(".tmp") for n in names)
    hb = read_text(env.file("heartbeat.txt")).split("\n")
    assert hb[0].startswith("GCHUB-HB\t1\t") and hb[1].strip() == "END"   # written in place
    (env.box / "stop.txt").write_text("stop")
    env.mac.advance(3)
    assert env.has("stop.done") and not env.has("stop.txt")
    # the heartbeat stays (no Delete); stopped.txt, written after it, says the loop ended
    assert env.has("heartbeat.txt")
    assert os.stat(str(env.file("stopped.txt"))).st_mtime >= \
        os.stat(str(env.file("heartbeat.txt"))).st_mtime
    assert env.stopped()[0:3] == ["GCHUB-STOPPED", "1", "the stop file"]


def test_the_start_sweep_renames_and_never_deletes(env):
    env.write(5, ["C RunSequence"])
    (env.box / "cmd-000004.run").write_text("left by a stopped loop")
    env.start()
    env.mac.advance(3)
    assert env.has("cmd-000005.gone") and env.has("cmd-000004.lost")
    assert not any(t.startswith("Deleted") for t in _said(env)) and env.mac.ran == []


def test_a_stop_file_left_from_before_is_set_aside_at_start(env):
    (env.box / "stop.txt").write_text("an old stop")
    env.start()
    env.mac.advance(6)
    assert env.mac.busy("GCHUB") and env.has("stop.done")
    assert not any(t.startswith("Deleted") for t in _said(env))


def test_the_one_delete_left_is_the_rare_stop_file_at_start(env):
    """Both stop.txt and an uncleared stop.done at start: GCHubStart deletes
    the stop file (its one Delete), and its own start line then covers the echo."""
    (env.box / "stop.txt").write_text("an old stop")
    (env.box / "stop.done").write_text("an older one")
    env.start()
    env.mac.advance(6)
    assert env.mac.busy("GCHUB") and not env.has("stop.txt")
    assert [t.startswith("Deleted") for t in _said(env)] == [True, False]
    assert env.mac.message_line.startswith(START)


def test_the_agent_clears_what_the_macro_renamed(tmp_path, clock):
    pc = MacroPC(tmp_path, clock)
    link = pc.link()
    for _ in range(3):
        link.ask([cb.var("ACQSTATUS$")])
        pc.advance(1)
    link.ping()
    names = sorted(os.listdir(str(pc.box)))
    assert not any(n.endswith((".done", ".gone")) or n.startswith("ans-") for n in names
                   if not n.startswith("cmd-%06d" % link.last_seq)), names
    (pc.box / "stop.txt").write_text("stop")
    pc.advance(3)
    pc.link()                                                # a link that starts tidies up
    assert not (pc.box / "stop.done").exists()
    assert not any(t.startswith("Deleted") for _cp, t in pc.mac.messages)


# ── MacroLink reads a heartbeat written in place ─────────────────────────
def _hb_line(clock):
    return "GCHUB-HB\t1\tinstalled\t7\t%d\tGCHUB\tD7096\t0\tCP,GCHUB\tnone\t9.5.0\t0\t0" % clock()


def _put(path, text, clock):
    """The macro's write, its file time on the test's clock (as the interpreter's)."""
    path.write_bytes(text.encode())
    os.utime(str(path), (clock(), clock()))


def test_a_half_written_heartbeat_is_read_again_after_200_ms(tmp_path, clock):
    from gc_agent.chemstation import macrolink as ml
    box = tmp_path / "box"
    box.mkdir()
    hb = box / "heartbeat.txt"
    _put(hb, _hb_line(clock)[:20], clock)                    # caught mid-write
    slept = []

    def sleep(s):                                            # the macro finishes meanwhile
        slept.append(s)
        clock.advance(s)
        _put(hb, _hb_line(clock) + "\r\nEND\r\n", clock)
    link = ml.MacroLink(str(box), clock=clock, sleep=sleep)
    assert link.status() == ("ok", None) and slept == [ml.HB_RETRY_S]
    assert 0.1 <= ml.HB_RETRY_S <= 0.5


def test_a_heartbeat_still_half_written_says_so(tmp_path, clock):
    from gc_agent.chemstation import macrolink as ml
    box = tmp_path / "box"
    box.mkdir()
    for text in ("", _hb_line(clock)[:30], _hb_line(clock)):     # empty, cut, no END line
        _put(box / "heartbeat.txt", text, clock)
        link = ml.MacroLink(str(box), clock=clock, sleep=clock.advance)
        state, why = link.status()
        assert state == "not-running" and "half written" in why, why
    _put(box / "heartbeat.txt", _hb_line(clock) + "\r\nEND\r\n", clock)
    assert ml.MacroLink(str(box), clock=clock, sleep=clock.advance).status() == ("ok", None)


def test_the_agent_never_reuses_a_number_whose_files_are_still_there(tmp_path, clock):
    from gc_agent.chemstation import macrolink as ml
    box = tmp_path / "box"
    box.mkdir()
    link = ml.MacroLink(str(box), clock=clock, sleep=clock.advance)
    for n, name in enumerate(("ans-000001.tmp", "cmd-000002.done", "cmd-000003.lost",
                              "cmd-000004.run"), 1):
        (box / name).write_text("x")
    link.last_seq = 0
    assert link._next_seq() == "000005"
