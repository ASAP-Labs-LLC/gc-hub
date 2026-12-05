"""The command line's allowlist (v9.4, spec §27): the ONLY place a
ChemStation command-line command is built. Stdlib only, no I/O.

Every builder takes validated fields (rules.py's name, file and vial rules,
plus this module's own) and refuses anything else with ``BadArgument``
before a string is formatted. Text goes in double quotes, a double quote
inside entered twice (ChemStation's help: QuotationMarksforStrings.htm,
EnteringCommandsCorrectly.htm), though no field this module accepts can hold
one: names are letters, digits, space, ``_ . -``. Nothing from the hub
becomes command text: the hub sends fields (a run's vial, name, method,
data file), never commands.

``Command`` and ``Expr`` objects can only be made here (a private token),
and ``allowed(text)`` is the full grammar the transport checks every
command against right before it types it: anything else is refused.

The commands (help pages in brackets):
* read back through a file: ``Open "<file>" For Output As #n`` [Open],
  ``Print #n, "L<k>", Chr$(9), <expr>, ...`` [Print0 = Print#, Chr],
  ``Print #n, "END <nonce>"``, ``Close #n`` [Close]; the expressions are
  allowlisted variables, ``TabHdrVal(_SEQUENCE[1], "SeqTable1",
  "NumberOfRows")`` [TabHdrVal], ``TabVal(...)``/``TabText$(...)`` [TabVal,
  TabText];
* the sequence table ``_SEQUENCE[1]`` "SeqTable1": ``DelTabRow ..., -1``
  [DelTabRow: all rows], ``InsTabRow ...`` [InsTabRow: one row at the end],
  ``SetTabVal``/``SetTabText`` [SetTabVal, SetTabText] on the columns below;
* ``RunSequence`` [RunSequence0], ``PauseSequence``, ``ResumeSequence``,
  ``StopMethod``; ``CmdLine ON`` [CmdLine]; ``LoadMethod _MethPath$,
  "<NAME>.M"``.
"""
from __future__ import annotations

import re

from . import rules

MAX_COMMAND = 250            # the box takes more; DDE's limit was 255: stay under it
MAX_ROWS = 200               # a hub sequence holds at most 200 runs
SEQ_REG = "_SEQUENCE[1]"
SEQ_TABLE = "SeqTable1"
TEXT_COLUMNS = ("SampleName", "Method", "DataFile", "Comment")
NUMBER_COLUMNS = ("Vial", "Inj", "SampleType")
COLUMNS = ("Vial", "SampleName", "Method", "Inj", "SampleType", "DataFile", "Comment")
FILE_NUMBERS = range(71, 80)  # high numbers: ChemStation's own macros use #3..#7
# variable -> True when numeric (help: StringVariables.htm; ACQSTATUS$ and the
# _...On flags are what the log names)
READ_VARIABLES = {
    "ACQSTATUS$": False, "_SequenceOn": True, "_MethodOn": True, "_InstName$": False,
    "_MethFile$": False, "_MethPath$": False, "_DataPath$": False, "_DataFile$": False,
    "_SeqFile$": False, "_SeqPath$": False,
}
NONCE_RE = re.compile(r"[0-9a-f]{16}")
PLAIN_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")      # a method's name without .M
COMMENT_RE = re.compile(r"[A-Za-z0-9 _.\-]{0,40}")
FOLDER_RE = re.compile(r"[A-Za-z]:\\[A-Za-z0-9 _.\-\\()]{1,180}")
ANSWER_NAME = "gchub-%s.txt"

_TOKEN = object()


class BadArgument(ValueError):
    """A field the allowlist does not take; nothing was built."""


class Command:
    """One command-line command, made only by this module's builders.
    ``changes``: it changes ChemStation's state (the table, a run, the
    sequence), not only a file of the agent's."""

    __slots__ = ("text", "kind", "changes")

    def __init__(self, token, text, kind, changes):
        if token is not _TOKEN:
            raise TypeError("commands are made by cmdbuild's builders only")
        self.text, self.kind, self.changes = text, kind, changes

    def __repr__(self):
        return "Command(%r)" % self.text


class Expr:
    """An expression a readback prints (``number``: ChemStation gives a number)."""

    __slots__ = ("text", "number")

    def __init__(self, token, text, number):
        if token is not _TOKEN:
            raise TypeError("expressions are made by cmdbuild's builders only")
        self.text, self.number = text, number

    def __repr__(self):
        return "Expr(%r)" % self.text


def is_command(c):
    return isinstance(c, Command)


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def quote(text):
    """``text`` as a ChemStation string literal: printable ASCII only, a double
    quote entered twice (help: QuotationMarksforStrings.htm)."""
    if not isinstance(text, str) or any(not (" " <= ch <= "~") for ch in text):
        raise BadArgument("text ChemStation can't take safely: %r" % (text,))
    return '"%s"' % text.replace('"', '""')


def _make(text, kind, changes):
    if len(text) > MAX_COMMAND:
        raise BadArgument("the command is longer than %d characters" % MAX_COMMAND)
    cmd = Command(_TOKEN, text, kind, changes)
    if not allowed(text):                       # every builder's output fits the grammar
        raise BadArgument("not an allowlisted command: %r" % text)
    return cmd


def _row(row):
    if not (_int(row) and 1 <= row <= MAX_ROWS):
        raise BadArgument("row must be a whole number from 1 to %d, got %r" % (MAX_ROWS, row))
    return row


def _column(column, kinds):
    if not isinstance(column, str) or column not in kinds:
        raise BadArgument("column %r is not one the hub writes" % (column,))
    return column


def _table():
    return "%s, %s" % (SEQ_REG, quote(SEQ_TABLE))


# ── sequence control ──────────────────────────────────────────────────────
def run_sequence():
    return _make("RunSequence", "run", True)


def pause_sequence():
    return _make("PauseSequence", "pause", True)


def resume_sequence():
    return _make("ResumeSequence", "resume", True)


def stop_method():
    return _make("StopMethod", "stop", True)


def cmdline_on():
    return _make("CmdLine ON", "cmdline", False)


def load_method(method):
    if not rules.valid_method(method):
        raise BadArgument("bad method name %r" % (method,))
    return _make("LoadMethod _MethPath$, %s" % quote(method), "method", True)


# ── the sequence table ────────────────────────────────────────────────────
def clear_rows():
    return _make("DelTabRow %s, -1" % _table(), "table", True)


def add_row():
    return _make("InsTabRow %s" % _table(), "table", True)


def _number_value(column, value):
    top = rules.TRAY_MAX if column == "Vial" else 9
    if not (_int(value) and 1 <= value <= top):
        raise BadArgument("%s must be a whole number from 1 to %d, got %r" % (column, top, value))
    return value


def _text_value(column, value):
    ok = {"SampleName": rules.valid_sample_name, "DataFile": rules.valid_data_file,
          "Method": lambda v: isinstance(v, str) and PLAIN_NAME_RE.fullmatch(v) is not None,
          "Comment": lambda v: isinstance(v, str) and COMMENT_RE.fullmatch(v) is not None}[column]
    if not ok(value):
        raise BadArgument("bad %s %r" % (column, value))
    return value


def set_number(row, column, value):
    _row(row)
    _column(column, NUMBER_COLUMNS)
    _number_value(column, value)
    return _make("SetTabVal %s, %d, %s, %d" % (_table(), row, quote(column), value), "table", True)


def set_text(row, column, value):
    _row(row)
    _column(column, TEXT_COLUMNS)
    _text_value(column, value)
    return _make("SetTabText %s, %d, %s, %s" % (_table(), row, quote(column), quote(value)),
                 "table", True)


# ── expressions for a readback ────────────────────────────────────────────
def var(name):
    if not isinstance(name, str) or name not in READ_VARIABLES:
        raise BadArgument("variable %r is not one the agent reads" % (name,))
    return Expr(_TOKEN, name, READ_VARIABLES[name])


def row_count():
    return Expr(_TOKEN, "TabHdrVal(%s, %s)" % (_table(), quote("NumberOfRows")), True)


def cell(row, column):
    _row(row)
    _column(column, COLUMNS)
    number = column in NUMBER_COLUMNS
    fn = "TabVal" if number else "TabText$"
    return Expr(_TOKEN, "%s(%s, %d, %s)" % (fn, _table(), row, quote(column)), number)


# ── the answer file ───────────────────────────────────────────────────────
def _nonce(nonce):
    if not isinstance(nonce, str) or NONCE_RE.fullmatch(nonce) is None:
        raise BadArgument("bad nonce %r" % (nonce,))
    return nonce


def answer_file(folder, nonce):
    """The file a readback writes: ``<folder>\\gchub-<nonce>.txt``. The folder
    is the agent's own (a plain local path ChemStation can open)."""
    if not isinstance(folder, str) or FOLDER_RE.fullmatch(folder.rstrip("\\")) is None:
        raise BadArgument("the agent's answer folder %r has characters ChemStation can't use"
                          % (folder,))
    return folder.rstrip("\\") + "\\" + ANSWER_NAME % _nonce(nonce)


def _file_number(n):
    if not (_int(n) and n in FILE_NUMBERS):
        raise BadArgument("file number must be %d-%d, got %r"
                          % (FILE_NUMBERS[0], FILE_NUMBERS[-1], n))
    return n


def open_file(path, n):
    if not isinstance(path, str) or not _ANSWER_PATH_RE.fullmatch(path):
        raise BadArgument("only an answer file can be opened, not %r" % (path,))
    return _make("Open %s For Output As #%d" % (quote(path), _file_number(n)), "file", False)


def print_line(n, line_no, exprs):
    _file_number(n)
    if not (_int(line_no) and 1 <= line_no <= 9999):
        raise BadArgument("bad line number %r" % (line_no,))
    if not exprs or not all(isinstance(e, Expr) for e in exprs):
        raise BadArgument("a readback prints expressions made here")
    parts = ['"L%d"' % line_no] + [e.text for e in exprs]
    return _make("Print #%d, %s" % (n, ", Chr$(9), ".join(parts)), "file", False)


def print_end(n, nonce):
    return _make('Print #%d, "END %s"' % (_file_number(n), _nonce(nonce)), "file", False)


def close_file(n):
    return _make("Close #%d" % _file_number(n), "file", False)


# ── the grammar every command is checked against ──────────────────────────
_T = re.escape(SEQ_REG) + r', "SeqTable1"'
_ROW = r"(?:[1-9]|[1-9][0-9]|1[0-9][0-9]|200)"
_NUM_COL = "|".join(NUMBER_COLUMNS)
_TXT_COL = "|".join(TEXT_COLUMNS)
_VARS = "|".join(re.escape(v) for v in READ_VARIABLES)
_EXPR = (r"(?:%s|TabHdrVal\(%s, \"NumberOfRows\"\)|TabVal\(%s, %s, \"(?:%s)\"\)"
         r"|TabText\$\(%s, %s, \"(?:%s)\"\))" % (_VARS, _T, _T, _ROW, _NUM_COL, _T, _ROW, _TXT_COL))
_FILE_N = r"#7[1-9]"
_ANSWER_PATH = (r"[A-Za-z]:\\[A-Za-z0-9 _.\-\\()]{1,180}\\gchub-[0-9a-f]{16}\.txt")
_ANSWER_PATH_RE = re.compile(_ANSWER_PATH)
_GRAMMAR = re.compile("|".join("(?:%s)" % g for g in (
    r"RunSequence", r"PauseSequence", r"ResumeSequence", r"StopMethod", r"CmdLine ON",
    r"LoadMethod _MethPath\$, \"[A-Za-z0-9_-]{1,32}\.M\"",
    r"DelTabRow %s, -1" % _T,
    r"InsTabRow %s" % _T,
    r"SetTabVal %s, %s, \"(?:%s)\", [1-9][0-9]{0,2}" % (_T, _ROW, _NUM_COL),
    r"SetTabText %s, %s, \"(?:%s)\", \"[A-Za-z0-9 _.\-]{0,40}\"" % (_T, _ROW, _TXT_COL),
    r"Open \"%s\" For Output As %s" % (_ANSWER_PATH, _FILE_N),
    r"Print %s, \"L[1-9][0-9]{0,3}\"(?:, Chr\$\(9\), %s)+" % (_FILE_N, _EXPR),
    r"Print %s, \"END [0-9a-f]{16}\"" % _FILE_N,
    r"Close %s" % _FILE_N,
)))


def allowed(text):
    """True only for a command this module builds (the transport's last check)."""
    return (isinstance(text, str) and 0 < len(text) <= MAX_COMMAND
            and all(" " <= ch <= "~" for ch in text) and _GRAMMAR.fullmatch(text) is not None)
