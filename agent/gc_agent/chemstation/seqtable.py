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
table`` (``cmdline`` CLI) before anything is written."""
from __future__ import annotations

from . import cmdbuild as cb
from .cmdline import CmdError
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


def discover(cl):
    """``{column: "number" | "text"}`` for the columns ChemStation's table has
    (cmdbuild.KNOWN_COLUMNS), read-only from row 0 (the initial values, so an
    empty table works too); an "either" column is a number if TabVal reads it."""
    exprs, keys = [], []
    for c, kind in cb.KIND_GUESS.items():
        for number in ((True, False) if kind == "either" else (kind == "number",)):
            exprs.append(cb.cell(0, c, number=number))
            keys.append((c, "number" if number else "text"))
    out = {}
    for (c, kind), v in zip(keys, cl.ask(exprs, tolerant=True)):
        if v is not None and c not in out:
            out[c] = kind
    return out


def hub_columns(cols):
    """Where the hub's fields go: ``{field: column}`` among ``cols``
    (discover's); TableError naming what ChemStation's table lacks."""
    out, lacking = {}, []
    for key, names, kind, needed in HUB_COLUMNS:
        name = next((n for n in names if cols.get(n) == kind), None)
        if name is not None:
            out[key] = name
        elif needed:
            lacking.append(WORDS[key])
    if lacking:
        raise TableError("ChemStation's sequence table has no %s column the agent knows; nothing "
                         "was written" % " or ".join(lacking))
    return out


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


def write(cl, rows):
    """Type the commands that make ChemStation's table ``rows`` (built first:
    a bad value types nothing)."""
    cmds = [cb.clear_rows()] + [cb.add_row() for _ in rows]
    for i, row in enumerate(rows, 1):
        for col, v in row.items():
            cmds.append(cb.set_number(i, col, v) if isinstance(v, int)
                        else cb.set_text(i, col, v))
    for c in cmds:
        cl.send(c)


def row_count(cl):
    raw = cl.ask([cb.row_count()])[0]
    try:
        return int(float(raw))
    except ValueError:
        raise TableError("ChemStation's row count reads %r" % raw[:40])


def read(cl, n=None, columns=cb.COLUMNS, kinds=None):
    """Every row of ChemStation's table as ``{column: text}`` (``kinds``:
    ``{column: "number"|"text"}``, else each column's guess)."""
    n = row_count(cl) if n is None else n
    if n <= 0:
        return []
    n = min(n, cb.MAX_ROWS)
    kinds = kinds or {}
    exprs = [cb.cell(i, c, number=(kinds[c] == "number") if c in kinds else None)
             for i in range(1, n + 1) for c in columns]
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
            number = (kinds or {}).get(col, "number" if isinstance(wrote, int) else "text") == \
                "number"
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
    diffs = compare(rows, read(cl, n, columns=cols, kinds=kinds), kinds) if rows else []
    if diffs:
        raise Mismatch("%s did not read back as written (%s); nothing was run"
                       % (what, "; ".join(diffs[:5])))


def write_and_check(cl, runs, comment=COMMENT):
    """Find the table's columns, write the hub's ``runs`` into them and read
    them back; ``Mismatch`` on any difference."""
    rows = rows_from_runs(runs, comment)                # a bad run types nothing at all
    try:
        cols = discover(cl)
        rows = rows_from_runs(runs, comment, hub_columns(cols))
        write(cl, rows)
        check_back(cl, rows, {c: cols[c] for c in rows[0]})
    except CmdError as exc:
        raise TableError("writing the sequence table failed: %s" % exc.reason)
    return rows
