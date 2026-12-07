"""GC-2's B0 on fcf3745 (2026-12-06): every readback failed on the real
ChemStation. --ping stopped at "ChemStation could not read (1 = 1) (Syntax
Error in cmd/fct Evaluate.)", and the message line kept a red
'GCHUB: Print #93, "L0001", Chr$(9), (1 = 1)'. ChemStation's help (If.htm,
While.htm) defines =, <>, <, >, <=, >= and AND, OR, NOT only in If and
While conditions, never as a value; Print (Print.htm, Print0.htm: Print # is
"identical") separates items with a space and prints a number with six
significant digits. So:

* a readback is one assignment (``GCHubA = <expr>`` or ``GCHubA$ = <expr>``)
  and one string printed (``"L" + tag + Chr$(9) + text``), numbers through
  GCHubDec$ (every digit of the whole part, up to six decimals);
* a comparison is read back through the macro GCHubEq(a, b) (1 or 0), its
  ``If`` inside the macro;
* after a line ChemStation refused or the macro refused, the macro prints
  one plain line over ChemStation's red one.

The fake now follows the help in all of this (it let both mistakes through)."""
from __future__ import annotations

import pytest

from fakes import macro_interp as mx
from gc_agent.chemstation import cmdbuild as cb
from test_cs_macro_loop import Env, env  # noqa: F401 (fixture)

PLAIN = "GC Hub - ChemStation refused a remote command - the hub has the details"


# ── the fake follows the help ─────────────────────────────────────────────
def test_a_comparison_is_no_value_in_the_fake_as_on_gc2(env):
    env.start()
    env.mac.paste('x = (1 = 1)')
    assert env.mac.cps["cp"].errors and "syntax" in env.mac.cps["cp"].errors[-1].lower()


def test_gc2s_failing_readback_fails_in_the_fake_with_gc2s_words(env):
    """GC-2's exact statement, evaluated as the 92d582e..fcf3745 macro did."""
    env.start()
    env.mac.paste('Open "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent\\cs-mailbox\\t.txt"'
                  ' For Output As #93')
    env.mac.paste('Evaluate "Print #93, ""L0001"", Chr$(9), (1 = 1)"')
    assert env.mac.message_line == 'CP: Print #93, "L0001", Chr$(9), (1 = 1)'
    assert env.mac.cps["cp"].err_msg == "Syntax Error in cmd/fct Evaluate."


def test_print_joins_items_with_a_space_and_numbers_have_six_digits(env):
    env.start()
    env.mac.paste('Print "a", 1796531234.6, 2.5')
    assert env.mac.message_line == "a 1.79653e+009 2.5"


# ── the macro's readbacks ─────────────────────────────────────────────────
def _amount(env, value):
    """A numeric column Amount (GC-2's table has one) holding ``value`` in row 2."""
    env.cs.columns = dict(env.cs.columns, Amount=0.0)
    env.cs.numeric = tuple(env.cs.numeric) + ("Amount",)
    env.cs.table[1]["Amount"] = value

def _read(env, seq, exprs):
    env.write(seq, ["Q " + e for e in exprs])
    rows = env.answer(seq)
    vals = {r[0][1:]: r[1] for r in rows if r[0].startswith("L")}
    stats = {r[0][1:]: r[1:] for r in rows if r[0].startswith("S")}
    return vals, stats


def test_readbacks_are_exact_strings_with_no_padding(env):
    env.start()
    vals, stats = _read(env, 4, ["_InstName$", "GCHubEq(1, 1)", "GCHubEq(1, 2)", "1",
                                 'TabHdrVal(_SEQUENCE[1], "SeqTable1", "NumberOfRows")',
                                 'TabText$(_SEQUENCE[1], "SeqTable1", 1, "SampleName")',
                                 'TabVal(_SEQUENCE[1], "SeqTable1", 2, "Vial")'])
    assert vals == {"0001": "D7096", "0002": "1", "0003": "0", "0004": "1", "0005": "2",
                    "0006": "Blank", "0007": "7"}
    assert all(s == ["OK"] for s in stats.values())
    assert len(env.mac.messages) == 1                        # nothing printed: all fine


@pytest.mark.parametrize("value,text", [
    (2.5, "2.5"), (-1.0, "-1"), (0.1234567, "0.123457"), (12345678.25, "12345678.25"),
    (1796531234.0, "1796531234"), (0.0, "0"), (-0.0000001, "0"), (99.9999996, "100")])
def test_numbers_are_read_with_every_digit(env, value, text):
    _amount(env, value)
    env.start()
    vals, _s = _read(env, 5, ['TabVal(_SEQUENCE[1], "SeqTable1", 2, "Amount")'])
    assert vals["0001"] == text


def test_the_comparison_is_read_through_gchubeq(env):
    _amount(env, 2.5)
    env.start()
    vals, _s = _read(env, 6, ['GCHubEq(TabVal(_SEQUENCE[1], "SeqTable1", 2, "Amount"), 2.5)',
                              'GCHubEq(TabVal(_SEQUENCE[1], "SeqTable1", 2, "Amount"), 2.4)'])
    assert vals == {"0001": "1", "0002": "0"}


def test_a_comparison_as_a_value_is_refused_before_anything_runs(env):
    env.start()
    env.write(7, ["Q (1 = 1)"])
    rows = env.answer(7)
    assert rows[1][0] == "R" and env.mac.message_line == PLAIN


def test_after_chemstations_error_the_message_line_is_plain(env):
    env.start()
    vals, stats = _read(env, 8, ['TabVal(_SEQUENCE[1], "SeqTable1", 200, "Vial")', "_InstName$"])
    assert stats["0001"][0] == "ERR" and vals == {"0002": "D7096"}
    assert env.mac.message_line == PLAIN                     # not ChemStation's red echo


def test_the_agents_reads_are_shapes_the_macro_takes():
    from gc_agent.chemstation import macrolink as ml
    for e in (cb.compare_probe(1), cb.compare_probe(2), cb.number_probe(),
              cb.same_number(2, "Amount", "2.5")):
        assert ml.carried("Q", e.text) is None, e.text
    assert cb.compare_probe(1).text == "GCHubEq(1, 1)"
    assert cb.same_number(2, "Amount", "2.5").text == \
        'GCHubEq(TabVal(_SEQUENCE[1], "SeqTable1", 2, "Amount"), 2.5)'
    assert ml.carried("Q", "(1 = 1)") is not None
    assert ml.carried("Q", '(TabVal(_SEQUENCE[1], "SeqTable1", 2, "Vial") = 7)') is not None


# ── GCHubStop says it ran, step by step ───────────────────────────────────
def test_gchubstop_prints_first_then_its_steps(env):
    env.start()
    env.mac.paste("GCHubStop")
    said = [t for _cp, t in env.mac.messages]
    assert said[1] == "GC Hub macro stopping - typed at the PC"
    # GC-2 on 6d0b69f (finding 8): the first line is overwritten within the same second,
    # so the line that stays says why (a ';' is never in the macro's own text: static rule)
    assert said[-1] == "GC Hub macro stopping - GCHubStop was typed at the PC, the loop ends within 2 s"


def test_gchubstop_says_which_step_failed(env):
    env.start()
    env.mac.open_fails = {94}                                # its stop file can't be written
    env.mac.paste("GCHubStop")
    said = [t for _cp, t in env.mac.messages]
    assert said[1] == "GC Hub macro stopping - typed at the PC"
    assert said[-1].startswith("GC Hub macro stop - writing stop-pc.txt failed - ")


def test_a_text_read_back_keeps_its_spaces(tmp_path, clock):
    """A readback is one exact string now (no Print padding), so the agent keeps
    a value as read: a lab's text with spaces at its ends is put back as it was."""
    from fakes.macro_pc import MacroPC
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": 1, "SampleName": " Blank  "}])
    got = pc.link().ask([cb.cell(1, "SampleName", number=False)])
    assert got == [" Blank  "]


def test_no_expression_the_agent_builds_compares_as_a_value():
    """Help (If.htm, While.htm): relational and AND/OR/NOT operators belong in
    conditions only. Every read the agent builds is free of them (outside
    quoted text), and the grammar no longer takes the old "(a = b)" forms."""
    import re
    exprs = [cb.number_probe(), cb.compare_probe(1), cb.compare_probe(2), cb.row_count(),
             cb.same_number(1, "Vial", "7"), cb.cell(0, "Vial", number=True),
             cb.cell(1, "SampleName", number=False), cb.col_name(1), cb.col_type("Vial"),
             cb.table_dim("SeqTable2", "NumberOfCol")]
    exprs += [cb.var(name) for name in cb.READ_VARIABLES]
    for e in exprs:
        bare = re.sub(r'"[^"]*"', '""', e.text)
        assert not re.search(r"[=<>]|\b(?:AND|OR|NOT)\b", bare, re.I), e.text
    for old in ('Print #71, "L1", Chr$(9), (1 = 1)',
                'Print #71, "L1", Chr$(9), (TabVal(_SEQUENCE[1], "SeqTable1", 1, "Vial") = 7)'):
        assert not cb.allowed(old), old
    assert cb.allowed('Print #71, "L1", Chr$(9), GCHubEq(1, 1)')


# ── the fake follows Return.htm: no calling macro, the Return does nothing ─
def test_a_bare_return_does_nothing_in_a_macro_with_no_caller(tmp_path, clock):
    from fakes.macro_interp import MacroError, parse_file
    from fakes.macro_pc import MacroPC
    pc = MacroPC(tmp_path, clock)
    mac = pc.mac
    mac.macros.update(parse_file(
        'Name T1\n  Print "one"\n  Return\n  Print "two"\nEndMacro\n'
        'Name T2\n  T1\n  Print "three"\nEndMacro\n'
        'Name T3\n  Return 5\nEndMacro\n')[0])
    mac.paste("T1")
    assert mac.message_line == "two"            # typed: the Return did nothing
    mac.paste("T2")
    assert mac.message_line == "three"          # nested: T1 returned after "one"
    assert [t for _cp, t in mac.messages][-2:] == ["one", "three"]
    mac.paste("T3")                             # a function called by its name alone
    assert "cannot be called by its name alone" in mac.cps["cp"].err_msg
    with pytest.raises(MacroError):
        parse_file('Name T4\n  Print "x"\n  Local a\nEndMacro\n')


# ── the coordinator's re-review of af938e3 ────────────────────────────────
TOO_LARGE = "number too large to read exactly"


@pytest.mark.parametrize("value,text", [
    (9999999999.0, "9999999999"), (-9999999999.0, "-9999999999"), (0.0, "0"),
    (9999999999.5, "9999999999.5"), (99999.0, "99999"), (100000.0, "100000"),
    (1000000000.0, "1000000000")])
def test_a_number_below_ten_billion_reads_with_every_digit(env, value, text):
    """GCHubNum$ prints two parts of up to five digits each through Val$ (six
    significant digits), so every whole number below 10^10 is exact."""
    _amount(env, value)
    env.start()
    vals, stats = _read(env, 8, ['TabVal(_SEQUENCE[1], "SeqTable1", 2, "Amount")'])
    assert vals["0001"] == text and stats["0001"] == ["OK"]


@pytest.mark.parametrize("value", [10000000000.0, -10000000000.0, 123456789012.0, 1e300])
def test_a_number_of_ten_billion_or_more_is_an_error_never_wrong_digits(env, value):
    """Re-review: 123456789012 read back "1.23457e+00689012" with status OK (Val$ of
    the upper part). From 10^10 up a read answers ERR and prints nothing."""
    _amount(env, value)
    env.start()
    vals, stats = _read(env, 9, ['TabVal(_SEQUENCE[1], "SeqTable1", 2, "Amount")'])
    assert "0001" not in vals
    assert stats["0001"][0] == "ERR" and stats["0001"][-1] == TOO_LARGE
    assert env.mac.message_line == PLAIN


def test_a_too_large_number_is_refused_by_the_agent_with_the_macros_words(tmp_path, clock):
    from fakes.macro_pc import MacroPC
    from gc_agent.chemstation.cmderrors import CmdError
    pc = MacroPC(tmp_path, clock, rows=[{"Vial": 123456789012}])
    with pytest.raises(CmdError) as exc:
        pc.link().ask([cb.cell(1, "Vial", number=True)])
    assert TOO_LARGE in exc.value.reason


def test_a_loop_started_in_an_offline_session_touches_nothing(env):
    """Re-review: GCHubStart refuses offline, but a loop started another way
    (CpRequest typed in an offline session sharing the mailbox) swept the
    mailbox first - renaming the online loop's waiting and claimed files - and
    wrote stopped.txt over it. Offline, the loop only says so."""
    env.mac.offline = 1.0
    env.start()                                          # GCHubStart refuses
    waiting = env.write(11, ["Q ACQSTATUS$"])
    claimed = env.write(10, ["Q ACQSTATUS$"], name="cmd-000010.run")
    before = sorted(p.name for p in env.box.iterdir())
    env.mac.paste('CpStart "GCHUB"')
    env.mac.paste('CpRequest "GCHUB", "GCHubLoop"')
    env.mac.advance(6)
    assert sorted(p.name for p in env.box.iterdir()) == before
    assert waiting.exists() and claimed.exists()
    assert not env.has("stopped.txt") and not env.has("heartbeat.txt")
    assert env.mac.message_line == ("GC Hub macro not started - this is an offline "
                                    "ChemStation session")
    assert not env.mac.busy("GCHUB")
