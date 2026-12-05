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


def rows_from_runs(runs, comment=COMMENT):
    """The table rows for the hub's runs (``TableError`` for a bad one);
    ``comment`` is the Comment column's format (the run id goes in)."""
    runs = list(runs)
    if not runs or len(runs) > cb.MAX_ROWS:
        raise TableError("a sequence table holds 1 to %d rows, not %d" % (cb.MAX_ROWS, len(runs)))
    rows = []
    for i, r in enumerate(runs, 1):
        why = check_run(r)
        if why:
            raise TableError("run %d of the hub's list: %s" % (i, why))
        rows.append({"Vial": r["vial"], "SampleName": r["name"], "Method": r["method"][:-2],
                     "Inj": INJ, "SampleType": SAMPLE_TYPE, "DataFile": r["data_file"],
                     "Comment": comment % r["id"]})
    return rows


def write(cl, rows):
    """Type the commands that make ChemStation's table ``rows`` (built first:
    a bad value types nothing)."""
    cmds = [cb.clear_rows()] + [cb.add_row() for _ in rows]
    for i, row in enumerate(rows, 1):
        for col in cb.COLUMNS:
            v = row[col]
            cmds.append(cb.set_number(i, col, v) if col in cb.NUMBER_COLUMNS
                        else cb.set_text(i, col, v))
    for c in cmds:
        cl.send(c)


def row_count(cl):
    raw = cl.ask([cb.row_count()])[0]
    try:
        return int(float(raw))
    except ValueError:
        raise TableError("ChemStation's row count reads %r" % raw[:40])


def read(cl, n=None, columns=cb.COLUMNS):
    """Every row of ChemStation's table as ``{column: text}``."""
    n = row_count(cl) if n is None else n
    if n <= 0:
        return []
    n = min(n, cb.MAX_ROWS)
    exprs = [cb.cell(i, c) for i in range(1, n + 1) for c in columns]
    vals = cl.ask(exprs)
    k = len(columns)
    return [dict(zip(columns, vals[i * k:(i + 1) * k])) for i in range(n)]


def _same(col, wrote, reads):
    if col in cb.NUMBER_COLUMNS:
        try:
            return float(reads) == float(wrote)
        except ValueError:
            return False
    if col == "Method":
        base = reads.strip()
        if base.upper().endswith(".M"):
            base = base[:-2]
        return base.casefold() == str(wrote).casefold()
    return reads == wrote


def compare(rows, got):
    """Plain differences between what was written and what reads back."""
    out = []
    if len(got) != len(rows):
        out.append("ChemStation's table has %d rows; the hub wrote %d" % (len(got), len(rows)))
    for i, (row, g) in enumerate(zip(rows, got), 1):
        for col in cb.COLUMNS:
            reads = (g.get(col) or "").strip() if col in cb.NUMBER_COLUMNS else g.get(col, "")
            if not _same(col, row[col], reads):
                out.append("row %d %s: wrote %s, reads %s" % (i, col, row[col], reads or "nothing"))
    return out


def write_and_check(cl, runs, comment=COMMENT):
    """Write the hub's ``runs`` and read them back; ``Mismatch`` on any difference."""
    rows = rows_from_runs(runs, comment)
    try:
        write(cl, rows)
        n = row_count(cl)
        if n != len(rows):
            raise Mismatch("ChemStation's table has %d rows after writing %d; nothing was run"
                           % (n, len(rows)))
        diffs = compare(rows, read(cl, n))
    except CmdError as exc:
        raise TableError("writing the sequence table failed: %s" % exc.reason)
    if diffs:
        raise Mismatch("the sequence table did not read back as written (%s); nothing was run"
                       % "; ".join(diffs[:5]))
    return rows
