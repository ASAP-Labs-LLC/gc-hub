"""v9.5.1: faster reads (GC-2 on v9.5.0: about 55 ms a read line; reading a 60-row
table took about 75 s).

Each Q line was checked in full twice: in pass 1 (so "a file with one bad line
runs nothing") and again right before it ran. A read changes nothing, so a file
of reads only (Q) now gets a quick pass 1 (its header, each line's kind, its
END line) and the full check once, right before each line runs; its first
refused line stops the file, answered "R" with that line's tag, as a refused
file always was. A file with any other line (C, P) is checked whole first, as
before; and in a file passed as reads only, a line that is no read runs nothing.
These run the real gchub.mac in fakes/macro_interp."""
from __future__ import annotations

from fakes import macro_interp as mx
from test_cs_macro_loop import Env, _status, _value, env  # noqa: F401

TABVAL = 'Q TabVal(_SEQUENCE[1], "SeqTable1", %d, "Vial")'
TABTEXT = 'Q TabText$(_SEQUENCE[1], "SeqTable1", %d, "SampleName")'


def _counted(env, fn):
    """The macro's statements and its If/While conditions (each costs ChemStation time)."""
    n = {"stmts": 0}
    stmt, ev = mx.MacroChemStation._stmt, mx.MacroChemStation._eval

    def counting(self, f, s):
        n["stmts"] += 1
        return stmt(self, f, s)

    def conds(self, f, text, *a, **kw):
        if kw.get("cond"):
            n["stmts"] += 1
        return ev(self, f, text, *a, **kw)
    mx.MacroChemStation._stmt, mx.MacroChemStation._eval = counting, conds
    try:
        out = fn()
    finally:
        mx.MacroChemStation._stmt, mx.MacroChemStation._eval = stmt, ev
    return n["stmts"], out


def _read_file(env, seq, lines):
    env.write(seq, lines)
    return env.answer(seq, wait=120)


def test_a_file_of_reads_costs_the_macro_about_half_what_it_did(tmp_path, clock, capsys):
    """v9.5.0 (both checks on every line): in the fake's count of statements and
    conditions, about 465 a TabVal line and 550 a TabText$ line; the full check once
    and the table reads first: well under two thirds of that."""
    env = Env(tmp_path, clock)
    env.start()
    env.mac.advance(3)
    for seq, shape in ((1, TABVAL), (2, TABTEXT)):
        lines = [shape % (1 + i % 2) for i in range(75)]
        n, ans = _counted(env, lambda: _read_file(env, seq, lines))
        with capsys.disabled():
            print("\n75 reads (%s): %d macro statements, %.0f a line" % (shape[2:9], n, n / 75))
        assert n / 75 < (280 if shape is TABVAL else 360), n / 75
        assert [r for r in ans if r[0].startswith("S")] == [["S%04d" % i, "OK"] for i in range(1, 76)]


def test_a_file_of_reads_answers_exactly_as_before(env):
    env.start()
    env.mac.advance(3)
    ans = _read_file(env, 1, [TABVAL % 1, TABTEXT % 2, "Q _SeqFile$", "Q 1", "Q GCHubEq(1, 2)"])
    assert ans[0][:4] == ["GCHUB-ANS", "1", "000001", "0123456789abcdef"]
    assert [_value(ans, "%04d" % i) for i in range(1, 6)][:2] == ["1", "42100"]
    assert _value(ans, "0004") == "1" and _value(ans, "0005") == "0"
    assert all(_status(ans, "%04d" % i) == ["OK"] for i in range(1, 6))
    assert not any(r[0] == "R" for r in ans)


def test_a_bad_read_stops_a_file_of_reads_and_refuses_it_with_its_tag(env):
    env.start()
    env.mac.advance(3)
    ans = _read_file(env, 1, ["Q 1", "Q _SeqFile$", "Q SaveSequence()", "Q 1"])
    refused = [r for r in ans if r[0] == "R"]
    assert refused == [["R", "0003", "not a value the GC Hub macro reads"]]
    assert not any(r[0] in ("S0004", "L0004") for r in ans)       # nothing after it


def test_a_file_with_a_command_is_still_checked_whole_before_anything_runs(env):
    env.start()
    env.mac.advance(3)
    ans = _read_file(env, 1, ["Q 1", "C RunSequence", "Q SaveSequence()"])
    assert [r for r in ans if r[0] == "R"] == [["R", "0003", "not a value the GC Hub macro reads"]]
    assert not any(r[0].startswith(("L", "S")) for r in ans[1:-1])   # nothing ran, nothing read
    assert not env.cs.seq_on


def test_a_line_that_is_no_read_in_a_file_passed_as_reads_runs_nothing(env):
    """The claimed file changed between the passes (never, as only the agent writes
    the mailbox; still): a command where pass 1 saw a read is never run."""
    env.start()
    env.mac.advance(3)
    orig = mx.MacroChemStation._call

    def swapping(self, name, args, cp, nested=True, statement=False):
        if name.lower() == "gchubrunfile":
            run = env.file("cmd-000001.run")
            text = run.read_bytes().decode("utf-16-le")
            run.write_bytes(text.replace("0002 Q 1", "0002 C RunSequence").encode("utf-16-le"))
        return orig(self, name, args, cp, nested, statement)
    mx.MacroChemStation._call = swapping
    try:
        ans = _read_file(env, 1, ["Q _SeqFile$", "Q 1", "Q 1"])
    finally:
        mx.MacroChemStation._call = orig
    assert [r[:2] for r in ans if r[0] == "R"] == [["R", "0002"]]
    assert not env.cs.seq_on
    assert not any(r[0] in ("S0002", "S0003") for r in ans)


def test_the_heartbeat_says_the_macro_checks_a_read_once(env):
    env.start()
    env.mac.advance(3)
    assert env.heartbeat()[-1].split(",") == ["skip", "qonce"]
