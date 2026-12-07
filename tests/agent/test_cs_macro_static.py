"""v9.5 (spec §28): a static check of ``gchub.mac`` itself, the macro that
runs inside ChemStation. It can't be run on a Mac, so its text is held to
the rules here (``fakes/macro_interp.py`` then runs it):

* every command and readback it lets through is one ``cmdbuild`` would
  build (its allowlist is a subset of the agent's), and it never saves;
* every ``Close`` names its number (a bare Close closes ChemStation's own
  files), and it uses only #91-#93 (GC-2's macros use #3-#10, #20, #33, #42;
  v9.4 used #71-#79);
* ``Evaluate`` runs only a line ``GCHubLineWhy$`` has just passed;
* every ``Open`` is preceded by a ``FileStat`` of the same file;
* no ``;``, ``:`` or ``!`` inside its own string literals, CRLF, ASCII,
  short lines, and only statements GC-2's own macros or the help use."""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from gc_agent.chemstation import cmdbuild as cb

REPO = Path(__file__).resolve().parents[2]
MAC = REPO / "agent" / "gc_agent" / "chemstation" / "macro" / "gchub.mac"


def _raw():
    return MAC.read_bytes()


def _text():
    return _raw().decode("ascii")


def _code(line):
    """The line without its comment (a ``!`` outside quotes)."""
    out, q = [], False
    for ch in line:
        if ch == '"':
            q = not q
        if ch == "!" and not q:
            break
        out.append(ch)
    return "".join(out).rstrip()


def _statements():
    """``[(macro name, statement)]`` in order, comments and blank lines dropped."""
    out, cur = [], None
    for raw in _text().split("\r\n"):
        s = _code(raw).strip()
        if not s:
            continue
        m = re.match(r"(?i)name\s+(\w+\$?)$", s)
        if m:
            cur = m.group(1)
        out.append((cur, s))
        if re.match(r"(?i)endmacro$", s):
            cur = None
    return out


def _macro(name):
    return [s for m, s in _statements() if m == name]


def _literals(stmt):
    """The string literals in a statement, ``""`` read as one quote."""
    return [m.replace('""', '"') for m in re.findall(r'"((?:[^"]|"")*)"', stmt)]


# ── the file ─────────────────────────────────────────────────────────────
def test_the_macro_is_ascii_with_crlf_and_short_lines():
    raw = _raw()
    raw.decode("ascii")
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    assert b"\t" not in raw
    for line in _text().split("\r\n"):
        assert len(line) <= 120, line


def test_the_header_names_the_protocol_and_the_settings_block_is_marked():
    t = _text()
    assert "! gchub.mac protocol 1\r\n" in t
    assert "! --- settings: written by the GC Hub installer, never edited by hand ---" in t
    assert "! --- end settings ---" in t
    settings = _macro("GCHubSettings")
    assert any(s.startswith("GCHubDir$ = ") for s in settings)


def test_gchubstart_is_the_last_macro_so_macro_go_runs_it():
    names = [m.group(1) for m in re.finditer(r"(?im)^name\s+(\w+\$?)\s*$", _text())]
    assert names[-1] == "GCHubStart"
    assert len(names) == len(set(n.lower() for n in names))


def test_blocks_are_balanced_in_every_macro():
    depth = {"if": 0, "while": 0}
    current = None
    for m, s in _statements():
        w = s.split()[0].lower()
        if w == "name":
            assert current is None, "Name inside %s" % current
            current = m
        elif w == "endmacro":
            assert depth == {"if": 0, "while": 0}, current
            current = None
        elif w == "if":
            assert re.search(r"(?i)\bthen$", s), s          # always the block form
            depth["if"] += 1
        elif w == "endif":
            depth["if"] -= 1
        elif w == "while":
            depth["while"] += 1
        elif w == "endwhile":
            depth["while"] -= 1
        assert min(depth.values()) >= 0, s
    assert current is None


# ── files ────────────────────────────────────────────────────────────────
def test_every_close_names_its_number_and_only_91_to_94_are_used():
    """#94 only for the stop files ChemStation's own processor writes
    (GCHubStop, closing), so it never meets the loop's #91-#93."""
    closes = [s for _m, s in _statements() if re.match(r"(?i)close\b", s)]
    assert closes
    for s in closes:
        assert re.fullmatch(r"Close #9[1-4]", s), s
    assert {m for m, s in _statements() if "#94" in s} == {"GCHubWriteStop", "GCHubStopPc"}
    nums = set()
    for _m, s in _statements():
        for lit in _literals(s):
            s = s.replace(lit, "")
        nums.update(int(n) for n in re.findall(r"#\s*(\d+)", s))
    # the evaluated readback names #93 inside a literal: counted too
    for _m, s in _statements():
        for lit in _literals(s):
            nums.update(int(n) for n in re.findall(r"#\s*(\d+)", lit))
    assert nums == {91, 92, 93, 94}
    assert not nums & ({3, 4, 5, 6, 7, 8, 9, 10, 20, 33, 42} | set(cb.FILE_NUMBERS))


def test_every_open_follows_a_filestat_of_the_same_file():
    for name in {m for m, _s in _statements() if m}:
        body = _macro(name)
        for i, s in enumerate(body):
            m = re.match(r"(?i)open\s+(\w+\$)\s+for\s+(output|input)\s+as\s+#9[1-4]$", s)
            if re.match(r"(?i)open\b", s):
                assert m, s
                var = m.group(1)
                assert any("FileStat(MODE, %s)" % var in b for b in body[:i]), (name, s)


FILE_VARS = ("tmp$", "hb$", "rf$", "cf$", "nf$", "ans$", "df$", "sp$", "sf$", "sd$", "lf$")


def test_nothing_saves_and_no_file_is_written_outside_the_mailbox():
    for _m, s in _statements():
        code = s
        for lit in _literals(s):
            code = code.replace('"%s"' % lit.replace('"', '""'), '""')
        assert not re.search(r"(?i)\bsave\w*", code), s
        assert not re.search(r"(?i)\b(copy|mkdir|setprivateprofilestring|writetologbook)\b", code), s
    # every file the macro opens, renames or deletes is under GCHubBox$
    for _m, s in _statements():
        m = re.match(r"(?i)(open|delete|rename)\s+(.*)$", s)
        if m:
            args = m.group(2)
            for v in re.findall(r"\b(\w+\$)", args):
                assert v in FILE_VARS + ("GCHubBox$",), s
    for name in {m for m, _s in _statements() if m}:
        for s in _macro(name):
            m = re.match(r"(\w+\$) = (.*)$", s)
            if m and m.group(1) in FILE_VARS:
                assert m.group(2).startswith("GCHubBox$ + "), s


def test_no_statement_separator_or_comment_mark_inside_its_own_literals():
    for _m, s in _statements():
        for lit in _literals(s):
            if s.startswith("GCHubDir$ = "):           # the mailbox: only its drive's colon
                assert re.fullmatch(r"[A-Za-z]:\\[^;:!\"]+", lit), s
                continue
            assert not set(lit) & set(";:!"), s


# ── what it lets through ─────────────────────────────────────────────────
def _allowlist(name):
    """The exact texts and the fixed starts a ...Why$ macro accepts."""
    body = _macro(name)
    exact = [lit for s in body if re.match(r'If bd\$ = "', s) for lit in _literals(s)]
    starts = [lit for s in body if re.match(r'pf\$ = "', s) for lit in _literals(s)]
    sets = [lit for s in body if re.match(r'os\$ = "', s) for lit in _literals(s)]
    return exact, starts, sets


def test_its_commands_are_a_subset_of_cmdbuilds_and_never_a_save():
    exact, starts, sets = _allowlist("GCHubCWhy$")
    assert sorted(exact) == sorted([
        "RunSequence", "PauseSequence", "ResumeSequence", "StopMethod",
        'DelTabRow _SEQUENCE[1], "SeqTable1", -1', 'InsTabRow _SEQUENCE[1], "SeqTable1"'])
    for c in exact:
        assert cb.allowed(c), c
    assert starts == ['SetTabVal _SEQUENCE[1], "SeqTable1", ',
                      'SetTabText _SEQUENCE[1], "SeqTable1", ']
    assert cb.allowed(starts[0] + '2, "Vial", 7')
    assert cb.allowed(starts[1] + '1, "SampleName", "AF26"')
    assert sets == ["0123456789 ,-."]
    verbs = {c.split()[0] for c in exact + starts}
    assert not any(v.lower().startswith("save") for v in verbs)
    assert verbs <= {"RunSequence", "PauseSequence", "ResumeSequence", "StopMethod", "DelTabRow",
                     "InsTabRow", "SetTabVal", "SetTabText"}


def test_its_readbacks_are_a_subset_of_cmdbuilds():
    exact, starts, sets = _allowlist("GCHubQWhy$")
    # GC-2's B0: a comparison is read through GCHubEq, never "(a = b)" (help: If.htm)
    assert sorted(exact) == sorted(list(cb.READ_VARIABLES) + ["GCHubEq(1, 1)", "GCHubEq(1, 2)",
                                                              "1"])
    assert sets == ["0123456789 ,-.)"]
    samples = {
        "TabHdrVal(_SEQUENCE[1], ": '"SeqTable2", "NumberOfRows")',
        'TabVal(_SEQUENCE[1], "SeqTable1", ': '3, "Vial")',
        'TabText$(_SEQUENCE[1], "SeqTable1", ': '0, "SampleName")',
        'TabColName$(_SEQUENCE[1], "SeqTable1", ': "12)",
        'TabColType(_SEQUENCE[1], "SeqTable1", ': '"DataFilename")',
        'GCHubEq(TabVal(_SEQUENCE[1], "SeqTable1", ': '2, "Vial"), 7)',
    }
    assert sorted(starts) == sorted(samples)
    from gc_agent.chemstation import macrolink as ml
    for start, rest in samples.items():
        assert ml.carried("Q", start + rest) is None, start


def test_inside_quotes_only_what_cmdbuilds_values_hold():
    inq = [lit for s in _macro("GCHubRest") if s.startswith("iq$ = ") for lit in _literals(s)]
    assert len(inq) == 1
    assert set(inq[0]) == set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
                              " _.,/()#+%&-")


def test_a_line_with_a_separator_or_comment_mark_is_refused_first():
    body = "\n".join(_macro("GCHubLineWhy$"))
    for code in (59, 58, 33):                     # ; : !
        assert "Instr(ln$, Chr$(%d)) > 0" % code in body


# ── Evaluate only after the check ────────────────────────────────────────
def test_evaluate_runs_only_a_line_gchublinewhy_just_passed():
    evals = [(m, s) for m, s in _statements() if re.match(r"(?i)evaluate\b", s)]
    assert {m for m, _s in evals} == {"GCHubRunFile", "GCHubCpRun"}
    run = _macro("GCHubRunFile")
    check = next(i for i, s in enumerate(run) if s == 'wy$ = GCHubLineWhy$(ln$)')
    assert run[check - 2:check] == ['wy$ = "the line check did not finish"', "GCHubE = 0"]
    assert run[check + 1:check + 5] == [
        "If GCHubE <> 0 Then", 'wy$ = "the line check stopped on an error (" + _ErrMsg$ + ")"',
        "EndIf", 'If wy$ <> "" Then']
    for i, s in enumerate(run):
        if re.match(r"(?i)evaluate\b", s) or s.startswith("GCHubViaCp "):
            assert i > check + 4, s                  # inside the branch taken only when it passed
    assert _macro("GCHubCpRun").count("Evaluate GCHubCpLine$") == 1
    sets = [(m, s) for m, s in _statements() if s.startswith("GCHubCpLine$ = ")]
    assert sets == [("GCHubViaCp", "GCHubCpLine$ = bd$")]
    calls = [(m, s) for m, s in _statements() if s.startswith("GCHubViaCp ")]
    assert calls == [("GCHubRunFile", "GCHubViaCp bd$")]
    # GC-2's B0: a readback is one assignment, then one string printed (never a
    # comparison as a value, never Print's space-separated items)
    q = [s for s in run if s.startswith("Evaluate ")]
    assert q == ['Evaluate "GCHubA$ = " + bd$', 'Evaluate "GCHubA = " + bd$', "Evaluate bd$"]
    assert 'Print #93, "L" + tg$ + Chr$(9) + GCHubA$' in run
    assert 'Print #93, "L" + tg$ + Chr$(9) + GCHubDec$(GCHubA)' in run


# ── review B2: the checks fail closed ────────────────────────────────────
CHECK_HELPERS = ("GCHubOnly", "GCHubTrim$", "GCHubRest", "GCHubAfter", "GCHubCWhy$", "GCHubQWhy$",
                 "GCHubLineWhy$", "GCHubHeadWhy$")


@pytest.mark.parametrize("name", CHECK_HELPERS)
def test_a_check_helper_has_no_trap_so_its_error_reaches_the_caller(name):
    """An error in a macro with no On Error returns at once to its caller
    (help: On_Error.htm), whose assignment of the verdict then never happens."""
    assert not any(s.lower().startswith("on error") for s in _macro(name)), name


def test_every_check_call_presets_a_refusal_and_checks_for_an_error():
    calls = 0
    for name in ("GCHubCheck", "GCHubRunFile"):
        body = _macro(name)
        for i, s in enumerate(body):
            m = re.match(r"wy\$ = (GCHubLineWhy\$|GCHubHeadWhy\$)\(", s)
            if not m:
                continue
            calls += 1
            assert re.fullmatch(r'wy\$ = "the (line|header) check did not finish"', body[i - 2]), s
            assert body[i - 1] == "GCHubE = 0" and body[i + 1] == "If GCHubE <> 0 Then", s
    assert calls == 3                               # the header, pass 1, pass 2


# ── only statements ChemStation knows ────────────────────────────────────
KNOWN = {
    # macro control (help: MacroControl.htm; all used in GC-2's own macros)
    "name", "endmacro", "parameter", "local", "if", "else", "endif", "while", "endwhile",
    "return", "on", "evaluate", "sleep", "print", "cpstart", "cprequest", "cpterminate",
    "sethook",
    # files (help: File Manipulation commands; CORE_AsapAIA.mac, CORE_startcht.mac)
    "open", "close", "input", "delete", "rename",
}


def test_only_statements_chemstation_knows():
    macros = {m.lower() for m, _s in _statements() if m}
    for _m, s in _statements():
        w = re.match(r"[A-Za-z_]\w*\$?", s).group(0).lower()
        if re.match(r"[A-Za-z_]\w*\$? = ", s):
            continue                               # an assignment
        assert w in KNOWN or w in macros, s


def test_the_trap_is_the_one_gc2s_own_macros_use():
    traps = {s for _m, s in _statements() if s.lower().startswith("on error")}
    # GCHubPcE: what runs in ChemStation's own processor (GCHubStop, closing) never
    # touches the loop's GCHubE
    assert traps == {"On Error GCHubE = _Error", "On Error GCHubCpErr = _Error",
                     "On Error GCHubPcE = _Error"}


@pytest.mark.parametrize("name", ["GCHubLoop", "GCHubBeat", "GCHubCheck", "GCHubRunFile",
                                  "GCHubDoFile", "GCHubEnd", "GCHubStartGo", "GCHubOldest$",
                                  "GCHubViaCp", "GCHubOnClose", "GCHubStopPc", "GCHubWriteStop",
                                  "GCHubStopFile$", "GCHubSetStop", "GCHubLostNote",
                                  "GCHubClearStop"])
def test_every_macro_that_touches_files_or_processors_traps_errors(name):
    body = _macro(name)
    assert any(s.startswith("On Error ") for s in body[:6]), name


def test_every_delete_is_right_after_a_check_that_it_is_a_file():
    """Delete removes a folder with everything in it (help: Delete.htm), so the
    line before every Delete checks FileStat(MODE, <the same path>) = 1."""
    stmts = [s for _m, s in _statements()]
    deletes = 0
    for i, s in enumerate(stmts):
        m = re.match(r"Delete (.+), DONTASK$", s)
        if s.lower().startswith("delete"):
            assert m, s
            deletes += 1
            assert stmts[i - 1] == "If FileStat(MODE, %s) = 1 Then" % m.group(1), (stmts[i - 1], s)
    assert deletes == 1
    assert not any("<> -1 Then" in s and i + 1 < len(stmts) and stmts[i + 1].startswith("Delete")
                   for i, s in enumerate(stmts))


def test_no_delete_in_the_routine_path():
    """Phase 0 on GC-2: ChemStation echoes every Delete on its message line,
    even with DONTASK, so the loop's Delete of the old heartbeat took the
    line over every 2 s. Only GCHubStart keeps one, for a rare leftover (a
    stop file it can't rename because the agent left stop.done), and its own
    start line follows it."""
    with_delete = {m for m, s in _statements() if s.lower().startswith("delete")}
    assert with_delete == {"GCHubClearStop"}
    assert {m for m, s in _statements() if s.startswith("GCHubClearStop ")} == {"GCHubStartGo"}
    routine = ("GCHubLoop", "GCHubBeat", "GCHubDoFile", "GCHubRunFile", "GCHubCheck",
               "GCHubSweep", "GCHubOldest$", "GCHubEnd", "GCHubViaCp", "GCHubCpRun",
               "GCHubCpIdle", "GCHubCpPing", "GCHubStopFile$", "GCHubSetStop",
               "GCHubLostNote", "GCHubNum$")
    called = {m for m, s in _statements() if m in routine}
    assert called == set(routine)                          # every name is still a macro
    for name in routine:
        assert not any(re.match(r"(?i)print\s+[^#\s]", s) for s in _macro(name)
                       if name not in ("GCHubEnd", "GCHubRunFile", "GCHubLoop")), name
    # GCHubLoop prints only when it never ran (an offline session: it ends at once, in place
    # of GCHubEnd, which would write stopped.txt into a mailbox an online session may use)
    loop = _macro("GCHubLoop")
    assert [s for s in loop if re.match(r"(?i)print\s+[^#]", s)] == [
        'Print "GC Hub macro not started - " + wy$']
    i = loop.index('Print "GC Hub macro not started - " + wy$')
    assert loop[i - 1] == "If GCHubOff <> 0 Then" and loop[i + 1:i + 4] == [
        "Else", "GCHubEnd wy$", "EndIf"]
    # ...but GCHubRunFile's one plain line after a refused line (GC-2's B0: ChemStation's red
    # "GCHUB: ..." stayed for the lab to see), only after an error
    plain = [s for s in _macro("GCHubRunFile") if re.match(r"(?i)print\s+[^#]", s)]
    assert plain == ['Print "GC Hub - ChemStation refused a remote command - the hub has '
                     'the details"']
    assert [s for s in _macro("GCHubEnd") if re.match(r"(?i)print\s+[^#]", s)] == [
        'Print "GC Hub macro stopped - " + wy$']


def test_cp_runs_a_line_only_while_gchub_still_waits_for_it():
    """Review: a CP-mode line GCHUB gave up on is withdrawn, never run late."""
    run = _macro("GCHubCpRun")
    # all of it inside the one If (CpRequest starts it with no calling macro, where a
    # Return does nothing: help Return.htm)
    assert run[1] == "If GCHubCpGo = 1 Then"
    assert run[-3:] == ["GCHubCpDone = 1", "EndIf", "EndMacro"]
    assert run.index("GCHubCpGo = 0") < run.index("Evaluate GCHubCpLine$")
    via = _macro("GCHubViaCp")
    assert via.index("GCHubCpIdle") < via.index('CpRequest "CP", "GCHubCpRun"')
    assert via.index("If GCHubIdle <> 1 Then") < via.index("GCHubCpLine$ = bd$")


def test_no_test_gives_macrolink_the_fake_clock_but_the_real_sleep():
    """The re-review: a link on the test's clock that sleeps for real loops forever
    (under a mutant) instead of failing. Every MacroLink(...) a test builds with
    ``clock=`` also passes ``sleep=``."""
    import glob
    root = REPO / "tests"
    bad = []
    for path in glob.glob(str(root / "**" / "*.py"), recursive=True):
        text = open(path, encoding="utf-8").read()
        for m in re.finditer(r"MacroLink\(", text):
            depth, i = 0, m.end() - 1
            while i < len(text):
                depth += {"(": 1, ")": -1}.get(text[i], 0)
                if depth == 0:
                    break
                i += 1
            call = text[m.start():i + 1]
            if "clock=" in call and "sleep=" not in call:
                bad.append("%s: %s" % (os.path.relpath(path, str(REPO)), call.splitlines()[0]))
    assert bad == []


# ── GC-2's B0 and help Return.htm: "If there is no calling macro, the Return does nothing"
ENTRY_MACROS = ("GCHubStart", "GCHubStop", "GCHubCpRun", "GCHubLoop", "GCHubOnClose",
                "GCHubCpPing")


def test_the_macros_run_with_no_calling_macro_have_no_return():
    """Typed or pasted (GCHubStop), Macro ..., go (GCHubStart, the file's last
    macro), CpRequest (GCHubLoop, GCHubCpRun, GCHubCpPing) or a hook
    (GCHubOnClose): none has a calling macro, so none ends early with Return;
    the steps that do are in macros they call."""
    names = [n for n in re.findall(r"(?m)^Name (\S+)", _text())]
    assert names[-1] == "GCHubStart"
    started = set(re.findall(r'(?:CpRequest "\w+", |SetHook "\w+", )"(\w+\$?)"', _text()))
    assert started <= set(ENTRY_MACROS) and "GCHubCpRun" in started
    for name in ENTRY_MACROS:
        assert not any(re.match(r"(?i)return\b", s) for s in _macro(name)), name
    assert _macro("GCHubStart")[1:-1] == ["GCHubStartGo"]
    assert _macro("GCHubStop")[1:-1] == ['Print "GC Hub macro stopping - typed at the PC"',
                                         "GCHubStopPc"]
