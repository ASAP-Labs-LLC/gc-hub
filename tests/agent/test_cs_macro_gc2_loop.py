"""The macro against what phase 0 found on GC-2 (92d582e, 2026-12-05 ~20:30),
and the stage-2 review's probes (ported):

* ``Val$(Time())`` printed "1.79653e+009": six significant digits (about
  ±10,000 s). Every time the macro writes now has every digit (``FLOOR``).
* Typing ``GCHubStop`` at the PC didn't stop the loop. The help says every
  command processor shares global variables, so the flag should have been
  seen; whatever the cause, GCHubStop (and ChemStation closing) now also
  write a stop file the loop checks every pass, and say so on the message
  line.
* ChemStation may give file names in capitals: the macro finds its command
  files in any case.
* One heartbeat Open that fails (another program holding the file) doesn't
  end the loop; five in a row do. A claim whose answer name is taken is set
  aside (``.lost``, with a ``.why`` note) and the loop carries on."""
from __future__ import annotations

import os

import pytest

from fakes import macro_interp as mx
from test_cs_macro_loop import Env, env  # noqa: F401 (fixture)

GC2_TIME = 1796531234.6          # GC-2's Time() that evening (1.79653e+009)


def test_val_prints_six_significant_digits_as_on_gc2():
    assert mx.val_s(GC2_TIME) == "1.79653e+009"
    assert mx.val_s(26.0) == "26" and mx.val_s(37.1) == "37.1"


def test_the_heartbeat_and_stopped_file_carry_time_with_every_digit(tmp_path, clock):
    env = Env(tmp_path, clock, minutes=60)
    env.mac.time_offset = GC2_TIME - clock()
    env.start()
    env.mac.advance(3)
    hb = env.heartbeat()
    now = GC2_TIME + 3
    assert hb[4].isdigit() and abs(int(hb[4]) - now) <= 2, hb[4]
    assert hb[7].isdigit() and abs(int(hb[7]) - (GC2_TIME + 3600)) <= 3, hb[7]
    (env.box / "stop.txt").write_text("stop")
    env.mac.advance(3)
    st = env.stopped()
    assert st[3].isdigit() and abs(int(st[3]) - (now + 3)) <= 3, st[3]


@pytest.mark.parametrize("t", [3.4, 99999.7, 100000.0, 1796500000.0, 1796599999.9, GC2_TIME])
def test_every_digit_near_the_edges(tmp_path, clock, t):
    env = Env(tmp_path, clock, minutes=60)
    env.mac.time_offset = t - clock()
    env.start()
    assert abs(int(env.heartbeat()[4]) - t) <= 1


def test_command_files_are_found_when_chemstation_lists_names_in_capitals(env):
    env.mac.findfile_upper = True
    env.start()
    env.write(3, ["Q _InstName$"])
    ans = env.answer(3)
    assert ["L0001", "D7096"] == [x.strip() for x in ans[1][:2]]


def test_gchubstop_writes_its_stop_file_and_says_so(env):
    env.start()
    env.mac.advance(3)
    env.mac.paste("GCHubStop")
    assert env.mac.message_line == ("GC Hub macro stopping - GCHubStop was typed at the PC, "
                                    "the loop ends within 2 s")
    assert env.has("stop-pc.txt")
    env.mac.advance(3)
    assert not env.mac.busy("GCHUB") and env.stopped()[2] == "GCHubStop was typed at the PC"
    assert env.has("stop-pc.done") and not env.has("stop-pc.txt")
    assert env.mac.message_line == "GC Hub macro stopped - GCHubStop was typed at the PC"


def test_gchubstop_stops_the_loop_even_if_its_flag_isnt_seen(env):
    """GC-2: the flag alone didn't stop it. The stop file does, whatever the flag."""
    env.start()
    env.mac.paste("GCHubStop")
    env.mac.globals["gchubrun"] = 1.0                        # as if the loop never saw the 0
    env.mac.advance(3)
    assert not env.mac.busy("GCHUB") and "GCHubStop" in env.stopped()[2]


def test_closing_chemstation_stops_the_loop_through_its_stop_file(env):
    env.start()
    env.mac.close_app()
    env.mac.globals["gchubrun"] = 1.0
    env.mac.advance(4)
    assert "gchub" not in env.mac.cps and env.stopped()[2] == "ChemStation is closing"


def test_a_start_sets_old_stop_files_aside(env):
    for n in ("stop-pc.txt", "stop-close.txt"):
        (env.box / n).write_text("left from before")
    env.start()
    env.mac.advance(6)
    assert env.mac.busy("GCHUB") and env.has("stop-pc.done") and env.has("stop-close.done")


# ── the stage-2 review's probes (test_zz_review3.py), ported ─────────────
def _flaky_heartbeat_open(monkeypatch, fails):
    real = mx.MacroChemStation._open
    left = {"n": fails}

    def flaky(self, f, rest):
        if left["n"] and "#91" in rest and "hb$" in rest:
            left["n"] -= 1
            raise mx.MacroError("sharing violation (simulated: another program has the file)")
        return real(self, f, rest)
    monkeypatch.setattr(mx.MacroChemStation, "_open", flaky)
    return left


def test_one_heartbeat_open_that_fails_doesnt_stop_the_loop(env, monkeypatch):
    env.start()
    env.mac.advance(5)
    _flaky_heartbeat_open(monkeypatch, 1)
    env.mac.advance(12)
    assert env.mac.busy("GCHUB") and not env.has("stopped.txt")
    before = int(env.heartbeat()[3])
    env.mac.advance(4)
    assert int(env.heartbeat()[3]) > before                   # beating again


def test_five_failed_heartbeat_opens_in_a_row_stop_it(env, monkeypatch):
    env.start()
    env.mac.advance(3)
    _flaky_heartbeat_open(monkeypatch, 5)
    env.mac.advance(20)
    assert not env.mac.busy("GCHUB") and "heartbeat file could not be written" in env.stopped()[2]


def test_an_answer_name_already_taken_sets_the_claim_aside_and_carries_on(env):
    """A second writer reused a number (the lock now prevents it between agents)."""
    env.start()
    env.write(7, ["Q _InstName$"])
    env.answer(7)                                            # ans-000007.txt, unread
    env.write(7, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "X"'])
    env.mac.advance(6)
    assert not env.has("stopped.txt") and env.mac.busy("GCHUB")
    assert env.has("cmd-000007.lost") and env.mac.ran == []
    why = mx.read_text(env.file("cmd-000007.why"))
    assert "answer" in why and "000007" in why
    env.write(8, ["Q _InstName$"])                           # the loop carries on
    assert [x.strip() for x in env.answer(8)[1][:2]] == ["L0001", "D7096"]


def test_the_agent_says_why_its_command_was_set_aside(tmp_path, clock):
    """The macro claimed number 7 and set it aside (.lost, with its .why note):
    the agent's wait ends at once with the macro's words."""
    from gc_agent.chemstation import cmderrors as ce, macrolink as ml
    box = tmp_path / "box"
    box.mkdir()
    link = ml.MacroLink(str(box), clock=clock, sleep=clock.advance)
    (box / "CMD-000007.LOST").write_bytes(b"x")
    (box / "CMD-000007.WHY").write_bytes(b"\xff\xfe" + (
        "GCHUB-WHY\t1\t000007\tits answer's name ans-000007 is already taken\r\n"
    ).encode("utf-16-le"))
    with pytest.raises(ce.Unavailable) as e:
        link._wait("000007", "0123456789abcdef", str(box / "cmd-000007.txt"), clock(), None, 1)
    assert e.value.reason == ("the GC Hub macro set the command aside without running it "
                              "(its answer's name ans-000007 is already taken)")
