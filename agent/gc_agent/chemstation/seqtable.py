"""ChemStation's sequence table, the hub's way (v9.4, spec §27).

``write_and_check(cl, runs)`` writes the hub's runs (``/next``'s run shape,
each checked by ``runner.check_run`` before anything is typed) into
``_SEQUENCE[1]`` "SeqTable1": every row deleted, one row inserted per run,
then Vial, SampleName, Method (the name without ``.M``, as GC-2's DEF_GC1.S
holds it), Inj (1), SampleType (``SAMPLE_TYPE``), DataFile and Comment
("GC Hub run <id>") set. It then reads the whole table back and compares:
any difference raises ``Mismatch`` naming the row and column, and nothing
runs. It never writes while a sequence is running (the caller checks the
log; ChemStation also refuses, which the read-back shows).

The table's column names and SampleType's value for an ordinary sample are
from GC-2's DEF_GC1.S and are confirmed by phase 0's read-only ``--read-
table`` (``macroprobe`` CLI; v9.4: ``cmdline``) before anything is written."""
from __future__ import annotations

import contextlib

from . import cmdbuild as cb
from .cmderrors import CmdError
from .runner import check_run

SAMPLE_TYPE = 1          # "Sample" (to confirm in phase 0: --read-table shows today's rows)
INJ = 1
COMMENT = "GC Hub run %d"


class TableError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Mismatch(TableError):
    """ChemStation's table does not read back as written: nothing ran."""


# the hub's columns: the first name ChemStation has wins (discover)
HUB_COLUMNS = (("vial", ("Vial",), "number", True), ("name", ("SampleName",), "text", True),
               ("method", ("Method",), "text", True),
               ("file", ("DataFilename", "DataFile"), "text", True),
               ("inj", ("InjVial", "Inj"), "number", False),
               ("comment", ("Comment",), "text", False))
DEFAULT_MAP = {"vial": "Vial", "name": "SampleName", "method": "Method", "file": "DataFile",
               "inj": "Inj", "comment": "Comment"}
WORDS = {"vial": "vial", "name": "sample name", "method": "method", "file": "data file"}


def kind(code):
    """"number" | "text" for a TabColType code, None for one the agent never
    touches (5 a link, 6 internal, 99 none, anything else)."""
    if isinstance(code, str):                       # a copy kept before codes were kept
        return code if code in ("number", "text") else None
    if code in cb.NUMBER_TYPES:
        return "number"
    if isinstance(code, int) and code <= 0:
        return "text"
    return None


def _int_answer(raw, what):
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        raise TableError("ChemStation's %s reads %r" % (what, str(raw)[:40]))


def discover(cl):
    """``{column: TabColType code}`` for every column of SeqTable1, in
    ChemStation's order, by enumeration only (review fix 4: NumberOfCol,
    TabColName$, TabColType; nothing is asked that could fail on a column
    ChemStation lacks). A name outside cmdbuild.COLNAME_RE stops here, before
    any command uses it."""
    n = _int_answer(cl.ask([cb.table_dim("SeqTable1", "NumberOfCol")])[0], "column count")
    if not 1 <= n <= 99:
        raise TableError("ChemStation's sequence table has %d columns" % n)
    with phase(cl, "Finding the table's columns", "column", n, per=2):
        names = [x.strip() for x in cl.ask([cb.col_name(i) for i in range(1, n + 1)])]
        for nm in names:
            if not cb.COLNAME_RE.fullmatch(nm):
                raise TableError("ChemStation's sequence table has a column the agent won't name "
                                 "in a command (%r); nothing was written" % nm[:40])
        codes = cl.ask([cb.col_type(nm) for nm in names])
    return {nm: _int_answer(c, "type of column %s" % nm) for nm, c in zip(names, codes)}


def hub_columns(cols):
    """Where the hub's fields go: ``{field: column}`` among ``cols``
    (discover's); TableError naming what ChemStation's table lacks."""
    out, lacking = {}, []
    for key, names, want, needed in HUB_COLUMNS:
        name = next((n for n in names if kind(cols.get(n, cb.NO_COLUMN)) == want), None)
        if name is not None:
            out[key] = name
        elif needed:
            lacking.append(WORDS[key])
    if lacking:
        raise TableError("ChemStation's sequence table has no %s column the agent knows; nothing "
                         "was written" % " or ".join(lacking))
    return out


def second_table_rows(cl):
    """SeqTable2's rows (the second injector's): 0 before any RunSequence."""
    return _int_answer(cl.ask([cb.table_dim("SeqTable2", "NumberOfRows")])[0],
                       "second table's row count")


def rows_from_runs(runs, comment=COMMENT, cmap=None):
    """The table rows for the hub's runs (``TableError`` for a bad one), keyed
    by ChemStation's column names (``cmap``: hub_columns', else the defaults);
    ``comment`` is the Comment column's format (the run id goes in)."""
    cmap = DEFAULT_MAP if cmap is None else cmap
    runs = list(runs)
    if not runs or len(runs) > cb.MAX_ROWS:
        raise TableError("a sequence table holds 1 to %d rows, not %d" % (cb.MAX_ROWS, len(runs)))
    rows = []
    for i, r in enumerate(runs, 1):
        why = check_run(r)
        if why:
            raise TableError("run %d of the hub's list: %s" % (i, why))
        vals = {"vial": r["vial"], "name": r["name"], "method": r["method"][:-2],
                "file": r["data_file"], "inj": INJ, "comment": comment % r["id"]}
        rows.append({cmap[k]: v for k, v in vals.items() if k in cmap})
    return rows


def _cell_cmd(i, col, v):
    return cb.set_number(i, col, v) if isinstance(v, int) else cb.set_text(i, col, v)


def write(cl, rows, kinds=None, every=False, words="Writing ChemStation's table"):
    """Make ChemStation's table ``rows`` (every command built first: a bad value
    types nothing). The cells left as an inserted row held them: [(row, column)]."""
    cmds = [[_cell_cmd(i, col, v) for col, v in row.items()] for i, row in enumerate(rows, 1)]
    return put_rows(cl, rows, cmds, kinds, every, words=words)


def _sender(cl):
    many = getattr(cl, "send_many", None)
    if many is not None:
        return many
    return lambda cmds: [cl.send(c) for c in cmds]


def _number(kinds, col, v):
    if kinds and col in kinds:
        return kind(kinds[col]) == "number"
    return isinstance(v, (int, float))


def _inserted(cl, n, cols, kinds):
    """What an inserted row holds, READ (GC-2's restore, finding 5: only the cells
    that differ are set, so nothing is assumed): row 1, and row ``n`` when there
    are more; None when the two differ (then every cell is set)."""
    def row(i):
        return dict(zip(cols, cl.ask([cb.cell(i, c, number=_number(kinds, c, None) if
                                              kinds and c in kinds else None) for c in cols])))
    first = row(1)
    if n > 1 and row(n) != first:
        return None
    return first


ALWAYS_WRITTEN = ("Method",)     # never left as inserted (the review of 25a9af7)


def _text(v):
    """A value as ChemStation reads it back (the macro's GCHubDec$ for a number)."""
    if isinstance(v, bool):
        v = int(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        s = ("%.6f" % v).rstrip("0").rstrip(".")
        return "0" if s in ("", "-0") else s
    return v


def put_rows(cl, rows, cmds, kinds=None, every=False, words="Writing ChemStation's table"):
    """Make ChemStation's table ``rows`` ([{column: value}]) with ``cmds`` (per row,
    per column in order: the command that sets that cell). GC-2 on 6d0b69f
    (finding 5): one command a file, 60 rows took 16.7 min. Now the rows are inserted
    and the cells set through ``send_many`` (several to a command file), and a cell is
    left only when what an inserted row holds (``_inserted``: read) is EXACTLY the text
    wanted, never by the readback's lenient compare, and never Method (the review of
    25a9af7); ``every``: every cell. The caller's readback compare decides. Returns the
    cells left: [(row, column)]."""
    send = _sender(cl)
    n = len(rows)
    with phase(cl, words + " (making its rows)", "row", n, per=1):
        send([cb.clear_rows()] + [cb.add_row() for _ in rows])
    held = None
    if rows and not every:
        held = _inserted(cl, len(rows), tuple(rows[0]), kinds)
    out, left, row_of = [], [], []
    for i, (row, row_cmds) in enumerate(zip(rows, cmds), 1):
        for (col, v), c in zip(row.items(), row_cmds):
            if (held is not None and col in held and col not in ALWAYS_WRITTEN
                    and held[col] == _text(v)):
                left.append((i, col))
                continue
            out.append(c)
            row_of.append(i)
    if out:
        # its progress in rows: the commands go row by row ("<words>: row 20 of 60"); a
        # row is said once its last command is in
        with phase(cl, words, "row", n, per=1) as ph:
            if ph is not None:
                ph["rows_of"] = row_of
            send(out)
    return left


def diff_cells(rows, got, kinds=None):
    """The cells that read back differently: [(row, column)] (``compare``'s rule)."""
    out = []
    for i, (row, g) in enumerate(zip(rows, got), 1):
        for col, wrote in row.items():
            number = kind((kinds or {}).get(col, "number" if isinstance(wrote, int)
                                            else "text")) == "number"
            reads = (g.get(col) or "").strip() if number else g.get(col, "")
            if not _same(number, col, wrote, reads):
                out.append((i, col))
    return out


def fix_left(cl, rows, kinds, left, expected_inst, set_cells, check):
    """A readback that differed after cells were left as inserted. InsTabRow copies
    row 0 (help: InsTabRow.htm), so a left cell that differs means someone or
    something touched the table: never a rewrite (the review of 25a9af7). ChemStation
    must be ready again (``check_ready``: windows, no sequence, idle); then, only if
    every differing cell is one this write left, those cells are set (``set_cells``,
    no DelTabRow) and ``check`` compares again; otherwise Mismatch. It always ends with
    ``check``: when this lenient re-read finds nothing, the caller's strict compare
    failed on something it can't see (a number past six decimals, Method's case, a
    comparison that can't be trusted), so every cell left is set, they are the
    agent's own (the re-review of a07ae33), and ``check`` decides."""
    check_ready(cl, expected_inst)
    n = row_count(cl)
    if n != len(rows):
        raise Mismatch("ChemStation's table has %d rows after writing %d; nothing was run"
                       % (n, len(rows)))
    got = read(cl, n, columns=tuple(rows[0]) if rows else (), kinds=kinds)
    diffs = diff_cells(rows, got, kinds)
    if not diffs:
        set_cells(list(left))
        check()
        return
    if not set(diffs) <= set(left):
        raise Mismatch("the sequence table did not read back as written (%s); someone or "
                       "something changed it; nothing was run"
                       % "; ".join(compare(rows, got, kinds)[:5]))
    set_cells(diffs)
    check()


def row_count(cl):
    raw = cl.ask([cb.row_count()])[0]
    try:
        return int(float(raw))
    except ValueError:
        raise TableError("ChemStation's row count reads %r" % raw[:40])


def phase(cl, words, unit, total, per=1):
    """v9.5.1: ``cl.phase`` (a step's progress, said as files come back), or nothing for
    a link without one."""
    ph = getattr(cl, "phase", None)
    return ph(words, unit, total, per) if ph is not None else contextlib.nullcontext()


def read(cl, n=None, columns=cb.COLUMNS, kinds=None, words="Reading ChemStation's table"):
    """Every row of ChemStation's table as ``{column: text}`` (``kinds``:
    ``{column: TabColType code or "number"/"text"}``, else each column's guess).
    ``words``: what its progress says ("Reading ChemStation's table: row 23 of 60")."""
    n = row_count(cl) if n is None else n
    if n <= 0:
        return []
    n = min(n, cb.MAX_ROWS)
    kinds = kinds or {}
    exprs = [cb.cell(i, c, number=(kind(kinds[c]) == "number") if c in kinds else None)
             for i in range(1, n + 1) for c in columns]
    with phase(cl, words, "row", n, per=max(1, len(columns))):
        vals = cl.ask(exprs)
    k = len(columns)
    return [dict(zip(columns, vals[i * k:(i + 1) * k])) for i in range(n)]


def _same(number, col, wrote, reads):
    if number:
        try:
            return float(reads) == float(wrote)
        except (TypeError, ValueError):
            return False
    if col == "Method":
        base = reads.strip()
        if base.upper().endswith(".M"):
            base = base[:-2]
        return base.casefold() == str(wrote).casefold()
    return reads == wrote


def compare(rows, got, kinds=None):
    """Plain differences between what was written and what reads back."""
    out = []
    if len(got) != len(rows):
        out.append("ChemStation's table has %d rows; the hub wrote %d" % (len(got), len(rows)))
    for i, (row, g) in enumerate(zip(rows, got), 1):
        for col, wrote in row.items():
            number = kind((kinds or {}).get(col, "number" if isinstance(wrote, int)
                                            else "text")) == "number"
            reads = (g.get(col) or "").strip() if number else g.get(col, "")
            if not _same(number, col, wrote, reads):
                out.append("row %d %s: wrote %s, reads %s" % (i, col, wrote, reads or "nothing"))
    return out


def check_back(cl, rows, kinds=None, what="the sequence table"):
    """Read ``rows``' columns back and compare: ``Mismatch`` on any difference."""
    n = row_count(cl)
    if n != len(rows):
        raise Mismatch("ChemStation's table has %d rows after writing %d; nothing was run"
                       % (n, len(rows)))
    cols = tuple(rows[0]) if rows else ()
    diffs = compare(rows, read(cl, n, columns=cols, kinds=kinds, words="Reading it back"),
                    kinds) if rows else []
    if diffs:
        raise Mismatch("%s did not read back as written (%s); nothing was run"
                       % (what, "; ".join(diffs[:5])))


def write_and_check(cl, runs, comment=COMMENT, expected_inst=None,
                    words="Writing the hub's block"):
    """Find the table's columns, write the hub's ``runs`` into them and read
    them back; ``Mismatch`` on any difference. First ``check_ready`` (the
    window named ``expected_inst``, else the runs' instrument name)."""
    return write_block(cl, runs, comment, expected_inst, words)[0]


def write_block(cl, runs, comment=COMMENT, expected_inst=None, words="Writing the hub's block"):
    """``write_and_check`` returning ``(rows, kinds)``: the rows as written, by
    ChemStation's column names, and those columns' TabColType codes. A
    TableError carries ``wrote``: True once a command that changes the table
    was typed (the table may then hold part of ``rows``)."""
    rows = rows_from_runs(runs, comment)                # a bad run types nothing at all
    wrote = False
    try:
        with cl.same_window():                          # round 3, A2: one window throughout
            check_ready(cl, expected_inst or runs[0]["instrument_name"])
            cols = discover(cl)
            rows = rows_from_runs(runs, comment, hub_columns(cols))
            for col in rows[0]:
                code = cols[col]
                longest = max(len(str(r[col])) for r in rows)
                if isinstance(code, int) and code < 0 and longest > -code:
                    raise TableError("ChemStation's %s column holds at most %d characters; the "
                                     "hub's list needs %d; nothing was written"
                                     % (col, -code, longest))
            kinds = {c: cols[c] for c in rows[0]}
            wrote = True
            left = write(cl, rows, kinds, words=words)
            try:
                check_back(cl, rows, kinds)
            except Mismatch:
                if not left:
                    raise
                fix_left(cl, rows, kinds, left, expected_inst or runs[0]["instrument_name"],
                         lambda diffs: _sender(cl)([_cell_cmd(i, c, rows[i - 1][c])
                                                    for i, c in diffs]),
                         lambda: check_back(cl, rows, kinds))
    except CmdError as exc:
        err = TableError("writing the sequence table failed: %s" % exc.reason)
        err.wrote = wrote
        err.block = (rows, kinds) if wrote else None      # what it was writing
        raise err
    except TableError as exc:
        exc.wrote = wrote
        exc.block = (rows, kinds) if wrote else None
        raise
    return rows, kinds


def holds_part(cl, rows, kinds):
    """True when ChemStation's table is empty, or each of its rows is one of ``rows``'
    leading rows, every cell as written or still ChemStation's initial value (row 0): a
    block written part-way is the agent's own (phase0's _part_written, for the hub's
    blocks; the re-review of a07ae33). A person's sequence, of any length, isn't."""
    n = row_count(cl)
    if n == 0:
        return True
    if not rows or n > len(rows):
        return False
    cols = tuple(rows[0])

    def number(c, v=None):
        return _number(kinds, c, v)
    got = read(cl, n, columns=cols, kinds=kinds)
    init = dict(zip(cols, cl.ask([cb.cell(0, c, number=number(c) if kinds and c in kinds
                                          else None) for c in cols])))
    for row, g in zip(rows, got):
        for c in cols:
            num = number(c, row[c])
            reads = (g.get(c) or "").strip() if num else g.get(c, "")
            first = (init[c] or "").strip() if num else init[c]
            if not (_same(num, c, row[c], reads) or reads == first):
                return False
    return True


def holds(cl, rows, kinds):
    """True when ChemStation's table reads back as exactly ``rows`` (their
    columns compared, ``kinds`` their TabColType codes)."""
    n = row_count(cl)
    if n != len(rows) or not rows:
        return False
    return not compare(rows, read(cl, n, columns=tuple(rows[0]), kinds=kinds), kinds)


TABLE2_TEXT = ("ChemStation's second injector table (SeqTable2) has %d row%s; the hub runs only "
               "the first: empty it at the PC first; nothing was run")


def check_second_table(cl):
    """TableError unless SeqTable2 is empty (review fix 3: before any RunSequence)."""
    n = second_table_rows(cl)
    if n != 0:
        raise TableError(TABLE2_TEXT % (n, "" if n == 1 else "s"))


# ── ready to change ChemStation (review fix 5) ───────────────────────────
IDLE_ACQ = ("PRERUN", "STANDBY", "NOTREADY")      # idle: ready, or the oven cooling
RUNNING_ACQ = ("RUN", "POSTRUN", "INJECTING")


class NotReady(TableError):
    """ChemStation isn't in a state to change its table or start a sequence;
    nothing was typed that changes it."""


def idle(st):
    """The log shows ChemStation idle: no sequence and a known idle state. An
    unknown state is never idle."""
    return st is not None and st.sequence_on == 0 and st.acq_status in IDLE_ACQ


def check_ready(cl, expected_inst):
    """Before writing the table and before every RunSequence: bring ChemStation
    to the front (v10.2.1), verify the window takes input (no dialog open, not
    minimized) and is the GC's (its title names ``expected_inst``), and
    ChemStation itself says, read back through the file, that a sequence may
    start (StartSequenceAllowed() 1), none is on (_SequenceOn 0) and it is idle
    (ACQSTATUS$). NotReady otherwise."""
    ensure_focus = getattr(cl, "ensure_focus", None)
    focus = ensure_focus() if ensure_focus is not None else None
    if isinstance(focus, dict) and focus.get("status") == "minimized" and focus.get("detail"):
        raise NotReady("%s; nothing was written" % focus["detail"])
    found = cl.find()
    window_why = getattr(cl, "window_why", None)
    if not found.enabled:
        # Check window state first so an open dialog or minimized window is named directly
        why = None
        if window_why is not None:
            try:
                why = window_why(recheck=False)
            except TypeError:
                why = window_why()
        if why:
            raise NotReady("%s; nothing was written" % why)
        if isinstance(focus, dict) and focus.get("status") == "not_foreground":
            raise NotReady("ChemStation is not in focus on the GC PC and didn't answer: click "
                           "ChemStation on the GC PC to bring it to the front (and close any "
                           "open dialog), then retry; nothing was written")
        # v9.5: the macro's own reason (ChemStation's processor didn't answer a no-op)
        raise NotReady("%s: close it first; nothing was written" % (
            getattr(found, "busy_why", None)
            or "a dialog is open in ChemStation (its window takes no input)"))
    # GC-2 on 6d0b69f (finding 6): with the Sequence Table window open CP still ran the
    # no-op; ChemStation's own windows say it (read only), and an OK there could write
    # its table over the hub's
    why = window_why() if window_why is not None else None
    if why:
        raise NotReady("%s; nothing was written" % why)
    if not isinstance(expected_inst, str) or \
            found.inst_name.casefold() != expected_inst.strip().casefold():
        raise NotReady("ChemStation's window is for %r, not %r; nothing was written"
                       % (found.inst_name, expected_inst))
    allowed, seq_on, acq = (x.strip() for x in cl.ask(
        [cb.var("StartSequenceAllowed()"), cb.var("_SequenceOn"), cb.var("ACQSTATUS$")]))
    if _num_or_none(seq_on) != 0:
        raise NotReady("a sequence is on in ChemStation (_SequenceOn %s); nothing was written"
                       % seq_on)
    if acq not in IDLE_ACQ:
        raise NotReady("ChemStation is %s, not idle; nothing was written" % (acq or "silent"))
    if _num_or_none(allowed) != 1:
        raise NotReady("ChemStation says a sequence can't start now (a sequence table or "
                       "sequence parameters window may be open); nothing was written")


def _num_or_none(raw):
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None
