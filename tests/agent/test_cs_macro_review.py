"""v9.5 review fixes (spec §28), ported from the blind review's probes.

B2: the macro's checks fail closed. A check helper that stops on an error
(a B.04.03 difference in any construct it uses) must refuse the line, in
pass 1, in pass 2 and for the header, never let it run.

A4: stale command files never run. A command file left in the mailbox
(its agent died before taking it back) is set aside when a loop starts,
however old; a ``.run`` a stopped loop left is marked ``.lost``; the agent
takes its orphans back when it starts.

Cost: what one full readback file costs the macro, in statements, so a
file stays well inside the answer wait on a slow ChemStation."""
from __future__ import annotations

import os

import pytest

from fakes import macro_interp as mx
from gc_agent.chemstation import macroinstall as mi
from gc_agent.chemstation import macrolink as ml
from test_cs_macro_loop import BOX, Env, NONCE  # noqa: F401


def _mutated(env, old, new):
    data = mi.render_macro(BOX, kind="probe", max_minutes=0, version="9.5.0").decode("ascii")
    assert old in data, old
    (env.agent / "gchub-probe.mac").write_bytes(data.replace(old, new, 1).encode("ascii"))


def _forbidden(env, seq=6):
    env.write(seq, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "AF26"',
                    'C DelTabRow _SEQUENCE[1], "SeqTable1", 1',
                    'C Print "PWNED-BY-AN-UNCHECKED-LINE"'])
    return _answer_or_none(env, seq)


def _answer_or_none(env, seq):
    """The answer, or None when the macro never took the file (also closed)."""
    env.mac.advance(10)
    p = env.box / ("ans-%06d.txt" % seq)
    return env.answer(seq) if p.exists() else None


def _nothing_ran(env):
    assert not any("PWNED" in t for _cp, t in env.mac.messages)
    assert env.mac.ran == [] and env.cs.table[0]["SampleName"] == "Blank"


def test_the_unmutated_macro_refuses(tmp_path, clock):
    env = Env(tmp_path, clock)
    env.start()
    ans = _forbidden(env)
    assert any(r[0] == "R" for r in ans)
    _nothing_ran(env)


# each helper on the check path hits a runtime error on its first statement
HELPER_ERRORS = [
    ("GCHubOnly", "  Local ix, ok\r\n  ok = 1\r\n", "  Local ix, ok\r\n  ok = GCHubNoSuchFn(1)\r\n"),
    ("GCHubRest", "  ok = 1\r\n  q = 0\r\n", "  ok = GCHubNoSuchFn(1)\r\n  q = 0\r\n"),
    ("GCHubTrim$", "  nb = Len(s$)\r\n", "  nb = GCHubNoSuchFn(1)\r\n"),
    ("GCHubAfter", "  nb = Len(pf$)\r\n", "  nb = GCHubNoSuchFn(1)\r\n"),
    ("GCHubCWhy$", '  os$ = "0123456789 ,-."\r\n', "  os$ = GCHubNoSuchFn$(1)\r\n"),
    ("GCHubLineWhy$", "  If Len(ln$) < 8 Then\r\n", "  If GCHubNoSuchFn(ln$) < 8 Then\r\n"),
    ("GCHubHeadWhy$", "  If Len(hd$) <> 47 Then\r\n", "  If GCHubNoSuchFn(hd$) <> 47 Then\r\n"),
]


@pytest.mark.parametrize("name,old,new", HELPER_ERRORS, ids=[h[0] for h in HELPER_ERRORS])
def test_a_check_helper_that_stops_on_an_error_refuses(tmp_path, clock, name, old, new):
    env = Env(tmp_path, clock)
    _mutated(env, old, new)
    env.start()
    ans = _forbidden(env)
    assert ans is None or [r[0] for r in ans if r[0] == "R"] == ["R"], ans
    _nothing_ran(env)
    env.write(7, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "a" + _InstName$'])
    ans = _answer_or_none(env, 7)
    assert ans is None or ans[1][0] == "R", ans
    _nothing_ran(env)


def test_pass_twos_check_failing_alone_runs_nothing(tmp_path, clock, monkeypatch):
    """Pass 1 passes the file, then the check stops on an error in pass 2."""
    env = Env(tmp_path, clock)
    env.start()
    real = mx.MacroChemStation.function

    def failing(self, f, name, args):
        if name.lower() == "gchublinewhy$" and f.macro is not None \
                and f.macro.name == "GCHubRunFile":
            raise mx.MacroError("a B.04.03 difference")
        return real(self, f, name, args)
    monkeypatch.setattr(mx.MacroChemStation, "function", failing)
    env.write(8, ['C SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "AF26"',
                  "C RunSequence"])
    ans = env.answer(8)
    st = [r for r in ans if r[0].startswith("S")]
    assert [r[1] for r in st] == ["REFUSED", "REFUSED"], ans
    assert env.mac.ran == [] and env.cs.seq_on == 0


# ── A4: stale command files ──────────────────────────────────────────────
def test_a_three_day_old_command_never_runs_when_a_loop_starts(tmp_path, clock):
    env = Env(tmp_path, clock)
    p = env.write(5, ["C RunSequence"])
    old = clock() - 3 * 86400
    os.utime(str(p), (old, old))
    env.start()                                    # e.g. user.mac at ChemStation's next start
    env.mac.advance(5)
    assert env.mac.ran == [] and env.cs.seq_on == 0
    assert not p.exists() and (env.box / "cmd-000005.gone").exists()


def test_a_fresh_one_left_before_the_loop_started_never_runs_either(tmp_path, clock):
    env = Env(tmp_path, clock)
    env.write(5, ["C RunSequence"])
    env.start()
    env.mac.advance(5)
    assert env.mac.ran == [] and (env.box / "cmd-000005.gone").exists()


def test_a_run_left_by_a_stopped_loop_is_marked_lost(tmp_path, clock):
    env = Env(tmp_path, clock)
    (env.box / "cmd-000004.run").write_text("x")
    env.start()
    env.mac.advance(3)
    assert (env.box / "cmd-000004.lost").exists() and not (env.box / "cmd-000004.run").exists()
    assert env.mac.ran == []


def test_the_agent_takes_its_orphans_back_when_it_starts(tmp_path, clock):
    env = Env(tmp_path, clock)
    p = env.write(5, ["C RunSequence"])
    old = clock() - 3 * 86400
    os.utime(str(p), (old, old))
    ml.MacroLink(str(env.box), clock=clock)
    assert not p.exists()
    assert (env.box / "cmd-000005.gone").exists()


def test_a_file_written_seconds_ago_is_left_for_its_writer(tmp_path, clock):
    env = Env(tmp_path, clock)
    p = env.write(5, ["Q ACQSTATUS$"])
    os.utime(str(p), (clock() - 5, clock() - 5))
    ml.MacroLink(str(env.box), clock=clock)
    assert p.exists()


# ── cost ─────────────────────────────────────────────────────────────────
def test_a_full_readback_file_stays_inside_its_statement_budget(tmp_path, clock, capsys):
    """MAX_LINES readback lines cost the macro at most BUDGET statements (both
    passes). Phase 0's --read-table duration measures what one costs on GC-2."""
    env = Env(tmp_path, clock)
    env.start()
    env.mac.advance(3)
    n = {"stmts": 0}
    orig = mx.MacroChemStation._stmt

    def counting(self, f, s):
        n["stmts"] += 1
        return orig(self, f, s)
    mx.MacroChemStation._stmt = counting
    try:
        lines = ['Q TabText$(_SEQUENCE[1], "SeqTable1", %d, "SampleName")' % (1 + i % 2)
                 for i in range(ml.MAX_LINES)]
        env.write(1, lines)
        env.answer(1, wait=60)
    finally:
        mx.MacroChemStation._stmt = orig
    per_line = n["stmts"] / ml.MAX_LINES
    with capsys.disabled():
        print("\n%d-line readback file: %d macro statements (%.0f a line)"
              % (ml.MAX_LINES, n["stmts"], per_line))
    assert n["stmts"] <= ml.STATEMENT_BUDGET
    assert ml.answer_wait(ml.MAX_LINES) >= ml.ANSWER_TIMEOUT_S
