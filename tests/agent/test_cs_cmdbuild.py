"""v9.4 (spec §27): the command line's allowlist. Every command the agent can
type into ChemStation's command line is built here from validated fields,
quoted by ChemStation's rule (help: QuotationMarksforStrings.htm, a double
quote inside a string is entered twice), and checked again against the
allowlist grammar (``cmdbuild.allowed``) before the transport sends it."""
from __future__ import annotations

import pytest

from gc_agent.chemstation import cmdbuild as cb

PATH = "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent\\cs-answers"


# ── exact strings ───────────────────────────────────────────────────────────
def test_sequence_commands_exact():
    assert cb.run_sequence().text == "RunSequence"
    assert cb.pause_sequence().text == "PauseSequence"
    assert cb.resume_sequence().text == "ResumeSequence"
    assert cb.stop_method().text == "StopMethod"
    assert cb.cmdline_on().text == "CmdLine ON"


def test_table_commands_exact():
    assert cb.clear_rows().text == 'DelTabRow _SEQUENCE[1], "SeqTable1", -1'
    assert cb.add_row().text == 'InsTabRow _SEQUENCE[1], "SeqTable1"'
    assert cb.set_number(3, "Vial", 13).text == 'SetTabVal _SEQUENCE[1], "SeqTable1", 3, "Vial", 13'
    assert cb.set_text(1, "SampleName", "26-1183 A").text == (
        'SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "26-1183 A"')
    assert cb.set_text(2, "Method", "D2887").text == (
        'SetTabText _SEQUENCE[1], "SeqTable1", 2, "Method", "D2887"')
    assert cb.set_text(2, "DataFile", "GC2_R000417").text == (
        'SetTabText _SEQUENCE[1], "SeqTable1", 2, "DataFile", "GC2_R000417"')


def test_load_method_exact():
    assert cb.load_method("D2887.M").text == 'LoadMethod _MethPath$, "D2887.M"'


def test_file_commands_exact():
    f = cb.answer_file(PATH, "0123456789abcdef")
    assert f == PATH + "\\gchub-0123456789abcdef.txt"
    assert cb.open_file(f, 71).text == 'Open "%s" For Output As #71' % f
    assert cb.close_file(71).text == "Close #71"
    assert cb.print_line(71, 3, [cb.var("ACQSTATUS$"), cb.row_count()]).text == (
        'Print #71, "L3", Chr$(9), ACQSTATUS$, Chr$(9), '
        'TabHdrVal(_SEQUENCE[1], "SeqTable1", "NumberOfRows")')
    assert cb.print_end(71, "0123456789abcdef").text == 'Print #71, "END 0123456789abcdef"'


def test_cells_pick_tabval_or_tabtext():
    assert cb.cell(4, "Vial").text == 'TabVal(_SEQUENCE[1], "SeqTable1", 4, "Vial")'
    assert cb.cell(4, "SampleName").text == 'TabText$(_SEQUENCE[1], "SeqTable1", 4, "SampleName")'
    assert cb.cell(4, "Vial").number is True and cb.cell(4, "Method").number is False


def test_every_built_command_is_allowed():
    f = cb.answer_file(PATH, "0123456789abcdef")
    built = [cb.run_sequence(), cb.pause_sequence(), cb.resume_sequence(), cb.stop_method(),
             cb.cmdline_on(), cb.clear_rows(), cb.add_row(), cb.set_number(200, "Inj", 1),
             cb.set_number(1, "SampleType", 1), cb.set_text(1, "Comment", "GC Hub run 417"),
             cb.load_method("D2887.M"), cb.open_file(f, 79), cb.close_file(79),
             cb.print_line(79, 1, [cb.cell(1, c) for c in ("Vial", "SampleName", "Inj")]),
             cb.print_end(79, "0123456789abcdef")]
    for c in built:
        assert cb.allowed(c.text), c.text
        assert cb.is_command(c)


def test_kinds_say_what_changes_chemstation():
    assert not cb.open_file(cb.answer_file(PATH, "0" * 16), 71).changes
    assert not cb.print_end(71, "0" * 16).changes and not cb.close_file(71).changes
    assert not cb.cmdline_on().changes
    for c in (cb.run_sequence(), cb.pause_sequence(), cb.resume_sequence(), cb.stop_method(),
              cb.clear_rows(), cb.add_row(), cb.set_number(1, "Vial", 1),
              cb.set_text(1, "SampleName", "x"), cb.load_method("A.M")):
        assert c.changes, c.text


# ── injection attempts: refused before anything is formatted ────────────────
HOSTILE_TEXT = [
    'a"b', 'x", 1; RunSequence', "a;b", "a:b", "C:\\evil", "a!b", "a\nb", "a\rb", "a\tb",
    "a\0b", "Macro \"x.mac\", go", "x\\", "", " lead", "trail ", "é", "a" * 41, None, 5,
    "Evaluate x", "a,b", "a(b)", "a[1]", "a+b", "a#b", "a$", "a|b",
]


@pytest.mark.parametrize("value", HOSTILE_TEXT)
def test_sample_names_refuse_hostile_text(value):
    if isinstance(value, str) and value and cb.rules.valid_sample_name(value):
        pytest.skip("a valid sample name (letters, digits, space, _ . -)")
    with pytest.raises(cb.BadArgument):
        cb.set_text(1, "SampleName", value)


@pytest.mark.parametrize("value", ['A"B', "A;B", "A:B", "A B", "A.M", "A\nB", "", "A" * 33, None])
def test_method_and_data_file_refuse_hostile_text(value):
    with pytest.raises(cb.BadArgument):
        cb.set_text(1, "Method", value)
    with pytest.raises(cb.BadArgument):
        cb.set_text(1, "DataFile", value)


@pytest.mark.parametrize("column", ["Vial ", "vial2", "SampleName\"", "Macro", "Bogus",
                                    "SeqTable1", "", None, 1])
def test_columns_outside_the_allowlist_are_refused(column):
    """The hub's fields go only into its own columns; a read or a put-back may
    name any column ChemStation has, if the name is a plain identifier."""
    with pytest.raises(cb.BadArgument):
        cb.set_text(1, column, "x")
    with pytest.raises(cb.BadArgument):
        cb.set_number(1, column, 1)
    if isinstance(column, str) and cb.COLNAME_RE.fullmatch(column):
        assert cb.cell(1, column).text.endswith('"%s")' % column)
    else:
        with pytest.raises(cb.BadArgument):
            cb.cell(1, column)


def test_text_and_number_columns_do_not_mix():
    with pytest.raises(cb.BadArgument):
        cb.set_text(1, "Vial", "13")
    with pytest.raises(cb.BadArgument):
        cb.set_number(1, "SampleName", 13)


@pytest.mark.parametrize("row", [0, -1, 201, True, 1.0, "1", None])
def test_rows_are_1_to_200(row):
    with pytest.raises(cb.BadArgument):
        cb.set_number(row, "Vial", 1)
    with pytest.raises(cb.BadArgument):
        cb.set_text(row, "SampleName", "x")
    with pytest.raises(cb.BadArgument):
        cb.put_back_text(row, "SampleInfo", "x")
    if row != 0:                                   # a read may take row 0 (initial values)
        with pytest.raises(cb.BadArgument):
            cb.cell(row, "Vial")
    else:
        assert cb.cell(0, "Vial").text == 'TabVal(_SEQUENCE[1], "SeqTable1", 0, "Vial")'


def test_kept_columns_are_read_and_put_back_but_never_written_by_the_hub():
    assert cb.cell(3, "Dilution").number is True and cb.cell(3, "SampleInfo").number is False
    assert cb.cell(3, "SampleType", number=False).text.startswith("TabText$(")
    assert cb.put_back_number(2, "Dilution", "1.000000").text.endswith('"Dilution", 1.000000')
    assert cb.put_back_text(2, "SampleInfo", "AF26, lot 7").text.endswith('"AF26, lot 7"')
    for bad in ('a"b', "a;b", "a!b", "a\\b", "x" * 61, "\u00e9"):
        with pytest.raises(cb.BadArgument):
            cb.put_back_text(2, "SampleInfo", bad)
    for bad in ("1e5", "1,0", "--1", "", "1.1234567"):
        with pytest.raises(cb.BadArgument):
            cb.put_back_number(2, "Amount", bad)
    with pytest.raises(cb.BadArgument):
        cb.set_text(1, "SampleInfo", "x")          # the hub writes only its own columns
    with pytest.raises(cb.BadArgument):
        cb.set_number(1, "Dilution", 1)


@pytest.mark.parametrize("value", [0, -1, 151, True, 1.5, "13", None])
def test_vials_are_1_to_150(value):
    with pytest.raises(cb.BadArgument):
        cb.set_number(1, "Vial", value)


@pytest.mark.parametrize("value", [0, 10, True])
def test_inj_and_sample_type_are_small_whole_numbers(value):
    with pytest.raises(cb.BadArgument):
        cb.set_number(1, "Inj", value)
    with pytest.raises(cb.BadArgument):
        cb.set_number(1, "SampleType", value)


@pytest.mark.parametrize("name", ["_InstName", "Evaluate", "ACQSTATUS$;RunSequence", "_ERRMSG$x",
                                  "_ABORT$", "", None, "acqstatus$ "])
def test_variables_outside_the_allowlist_are_refused(name):
    with pytest.raises(cb.BadArgument):
        cb.var(name)


def test_allowlisted_variables():
    assert cb.var("_InstName$").text == "_InstName$"
    assert cb.var("_SequenceOn").number is True
    assert cb.var("ACQSTATUS$").number is False


@pytest.mark.parametrize("method", ["D2887", "D 2887.M", 'A".M', "a.m", "X;Y.M", None])
def test_load_method_refuses_bad_names(method):
    with pytest.raises(cb.BadArgument):
        cb.load_method(method)


@pytest.mark.parametrize("folder", ['C:\\a"b', "C:\\a;b", "relative\\x", "C:\\é", "\\\\server\\x",
                                    "C:\\a\nb", "C:\\" + "a" * 200, "", None])
def test_answer_folders_must_be_plain(folder):
    with pytest.raises(cb.BadArgument):
        cb.answer_file(folder, "0123456789abcdef")


@pytest.mark.parametrize("nonce", ["0123", "0123456789ABCDEF", "0123456789abcdeg", None, "x" * 16])
def test_nonces_are_16_hex(nonce):
    with pytest.raises(cb.BadArgument):
        cb.answer_file(PATH, nonce)
    with pytest.raises(cb.BadArgument):
        cb.print_end(71, nonce)


@pytest.mark.parametrize("n", [0, 1, 70, 80, True, "71", None])
def test_file_numbers_are_71_to_79(n):
    with pytest.raises(cb.BadArgument):
        cb.close_file(n)
    with pytest.raises(cb.BadArgument):
        cb.open_file(cb.answer_file(PATH, "0" * 16), n)


def test_open_takes_only_an_answer_file():
    with pytest.raises(cb.BadArgument):
        cb.open_file("C:\\Chem32\\1\\METHODS\\D2887.M\\x.txt", 71)


def test_print_lines_take_only_expressions_and_fit_the_box():
    with pytest.raises(cb.BadArgument):
        cb.print_line(71, 1, ["ACQSTATUS$"])            # a plain string is no expression
    with pytest.raises(cb.BadArgument):
        cb.print_line(71, 1, [])
    with pytest.raises(cb.BadArgument):
        cb.print_line(71, 1, [cb.cell(r, "SampleName") for r in range(1, 10)])   # too long
    with pytest.raises(cb.BadArgument):
        cb.print_line(71, 0, [cb.var("ACQSTATUS$")])


def test_commands_cannot_be_made_outside_the_builder():
    with pytest.raises(TypeError):
        cb.Command("RunSequence", "run", True)
    with pytest.raises(TypeError):
        cb.Expr("ACQSTATUS$", False)
    assert not cb.is_command("RunSequence")


# ── the grammar check (the transport's last word) ───────────────────────────
@pytest.mark.parametrize("text", [
    "RunSequence; Macro x", "RunSequence ", "runsequence;", "Macro \"x.mac\", go", "Evaluate a$",
    'SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleName", "a""b"',
    'SetTabText _SEQUENCE[1], "SeqTable1", 0, "SampleName", "a"',
    'SetTabVal _SEQUENCE[1], "SeqTable1", 1, "Bad Name", 5',
    'SetTabVal _SEQUENCE[1], "SeqTable2", 1, "Vial", 5',
    'SetTabVal _SEQUENCE[1], "SeqTable1", 1, "Amount", 1e5',
    'SetTabText _SEQUENCE[1], "SeqTable1", 1, "SampleInfo", "a;b"',
    'DelTabRow _SEQUENCE[1], "SeqTable2", -1', "CmdLine OFF", "Close #3", "Print \"x\"",
    'Open "C:\\Chem32\\1\\x.txt" For Output As #71', "StopMethod\r\nRunSequence", "",
    "A" * 300, "RunSequence\x00",
    'Print #71, "L1", Chr$(9), TabText$(_SEQUENCE[1], "SeqTable1", 1, "a;b")',
    'Print #71, "L1", Chr$(9), (TabVal(_SEQUENCE[1], "SeqTable1", 1, "Vial") = 1e5)',
    'Print #71, "L1", Chr$(9), TabColType(_SEQUENCE[1], "SeqTable1", "a b")',
    'Print #71, "L1", Chr$(9), _ERRMSG$', 'Print #71, "L1"',
])
def test_the_grammar_refuses_anything_else(text):
    assert not cb.allowed(text)


def test_a_close_always_names_one_of_the_agents_file_numbers():
    """Round 3, A1: a bare Close (every file ChemStation has open) can't be built
    or typed; nor can a Close of one of ChemStation's own numbers."""
    with pytest.raises(TypeError):
        cb.close_file()                                # noqa: the number is required
    for bad in (None, 0, 3, 7, 10, 20, 33, 42, 70, 80, "71", 71.0, True):
        with pytest.raises(cb.BadArgument):
            cb.close_file(bad)
    for text in ("Close", "Close ", "Close #", "Close #3", "Close #42", "Close #71, #72",
                 "Close #71 #72", "Close 71", "Reset"):
        assert not cb.allowed(text), text
    assert all(cb.allowed("Close #%d" % n) for n in cb.FILE_NUMBERS)
