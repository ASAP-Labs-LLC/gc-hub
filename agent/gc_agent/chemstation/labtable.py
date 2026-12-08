"""v9.5.2: ChemStation's table, emptied on a person's word from the hub, and put back.

Ryan's first hub sequence on GC-2 was refused: the lab's 60-row table was back in
ChemStation (the trial had put it back). The rule stays: the agent never writes over
someone's table on its own. A person can now have it emptied from the hub
("Empty ChemStation's table (a copy is kept)"): the table must still be the one they
were shown (its row count and first rows), a copy is kept first (as phase 0 keeps the
lab's table, in a file of its own: ``emptied-table-<stamp>.json`` beside phase 0's,
never phase 0's newest kept table), and it is emptied only after the checks before any
write (``seqtable.check_ready``: the window takes input, no ChemStation window open,
no sequence on, idle), again right before DelTabRow. The copy goes back only into an
empty table ("Put that table back"), read back and compared. Stdlib only, Python 3.9."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime

from . import cmdbuild as cb
from . import seqtable

log = logging.getLogger("gc_agent.chemstation.labtable")

PREFIX = "emptied-table-"
FIRST_N = 3                     # the first rows a person is shown, by sample name
CHANGED = ("ChemStation's table changed since it was shown (now %d rows: %s; it showed %d: "
           "%s): nothing was emptied")
NOT_EMPTY = ("ChemStation's table isn't empty (%d rows): the copy is never put back over a "
             "table; nothing was written")
NO_COPY = "there is no emptied table to put back"
ALREADY = "the table emptied on %s was already put back on %s"
STILL = "ChemStation's table still has %d rows after DelTabRow; the copy is kept"


def _p0():
    from . import phase0              # phase0 imports this module: late, no cycle
    return phase0


def first_names(cl, n, k=FIRST_N):
    """The sample names of the first ``k`` rows, as ChemStation holds them."""
    m = min(n, k)
    if m <= 0:
        return []
    return list(cl.ask([cb.cell(i, "SampleName", number=False) for i in range(1, m + 1)]))


def summary(cl):
    """What a person is shown before emptying: {count, first, seq_on}."""
    n = seqtable.row_count(cl)
    seq_on = seqtable._num_or_none(cl.ask([cb.var("_SequenceOn")])[0].strip())
    return {"count": n, "first": first_names(cl, n), "seq_on": seq_on == 1}


def _names(xs):
    return ", ".join(xs) if xs else "none"


def copies(cl):
    try:
        d = _p0().backup_dir(cl)
        names = sorted(n for n in os.listdir(d) if n.startswith(PREFIX) and n.endswith(".json"))
    except OSError:
        return []
    return [os.path.join(d, n) for n in names]


def _new_path(cl):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(_p0().backup_dir(cl), PREFIX + stamp)
    path, n = base + ".json", 1
    while os.path.exists(path):
        n += 1
        path = "%s-%d.json" % (base, n)
    return path


def empty(cl, inst, count, first, by):
    """Keep a copy, then empty the table: {emptied, rows, first, kept}. Refusal when the
    table isn't the one shown; NotReady/TableError from the checks (nothing emptied)."""
    p0 = _p0()
    with cl.same_window():
        seqtable.check_ready(cl, inst)
        n = seqtable.row_count(cl)
        names = first_names(cl, n)
        if n != count or names != list(first)[:len(names)] or len(first) != len(names):
            raise p0.Refusal(CHANGED % (n, _names(names), count, _names(first)))
        if n == 0:
            return {"emptied": False, "rows": 0, "first": [], "kept": None}
        cols = seqtable.discover(cl)
        bad = p0._uncopyable(cols)
        if bad:
            raise seqtable.TableError("ChemStation's table has a column the agent can't copy: "
                                      "%s; nothing was emptied" % ", ".join(bad))
        rows = seqtable.read(cl, n, columns=tuple(cols), kinds=cols,
                             words="Keeping a copy of ChemStation's table")
        k = {"saved_at": datetime.now().isoformat(timespec="seconds"), "columns": dict(cols),
             "rows": rows, "kind": "emptied", "inst_name": inst, "emptied_by": by,
             "emptied_at": None}
        try:
            p0._carried(cl, p0._put_back_cmds(k))
        except cb.BadArgument as exc:
            raise seqtable.TableError("ChemStation's table has a value the agent couldn't put "
                                      "back exactly (%s); nothing was emptied" % exc)
        p0._exact(cl, k, "ChemStation's table")
        path = _new_path(cl)
        p0._write_json(path, k)
        seqtable.check_ready(cl, inst)            # again, right before DelTabRow
        cl.send(cb.clear_rows())
        left = seqtable.row_count(cl)
        if left != 0:
            raise seqtable.TableError(STILL % left)
        k["emptied_at"] = datetime.now().isoformat(timespec="seconds")
        p0._write_json(path, k)
    log.warning("ChemStation's table (%d rows) emptied for %s; a copy is kept in %s", n, by,
                os.path.basename(path))
    return {"emptied": True, "rows": n, "first": names, "kept": os.path.basename(path)}


def put_back(cl, inst):
    """The newest copy, into an empty table, read back and compared: the row count."""
    p0 = _p0()
    paths = copies(cl)
    if not paths:
        raise p0.Refusal(NO_COPY)
    path = paths[-1]
    with open(path, encoding="utf-8") as fh:
        k = json.load(fh)
    if k.get("restored_at"):
        raise p0.Refusal(ALREADY % (k.get("emptied_at") or k.get("saved_at"), k["restored_at"]))
    with cl.same_window():
        seqtable.check_ready(cl, inst)
        n = seqtable.row_count(cl)
        if n != 0:
            raise p0.Refusal(NOT_EMPTY % n)
        try:
            p0._carried(cl, p0._put_back_cmds(k))
            cells = p0._put_back_cells(k)
        except cb.BadArgument as exc:
            raise seqtable.TableError("the copy has a value the agent couldn't put back exactly "
                                      "(%s); nothing was written" % exc)
        seqtable.put_rows(cl, k["rows"], cells, k["columns"], words="Putting the table back")
        p0._check_put_back(cl, k)
    k["restored_at"] = datetime.now().isoformat(timespec="seconds")
    p0._write_json(path, k)
    return len(k["rows"])
