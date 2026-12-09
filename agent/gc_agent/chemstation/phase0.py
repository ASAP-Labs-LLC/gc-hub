"""Phase 0 for remote control (v9.4, spec §27; v9.5: over the GC Hub macro, §28),
as control requests from the hub's Setup page (part 3) and as the CLI's
steps (``macroprobe`` main; v9.4: ``cmdline``). The hub
sends an op and fields, never command text:

* ``read-table``: read the variables and every column of the sequence table
  back through the answer file: only Open/Print #/Close are typed, but tens
  to hundreds of them (several readbacks), so only on an idle GC;
* ``write-test-table`` {qc_name, method}: write and read back vial 1 Blank,
  vial 2 the QC sample (data files GCHUB_<time>_1/_2), run nothing;
* ``run-test`` {qc_name}: new data-file names for this run (step 4 never
  reuses step 3's), then RunSequence on the test block (someone at the GC,
  vials 1 and 2 loaded); done when the log shows both rows injected and the
  sequence off: ChemStation stopped by itself after the block, as every
  production block relies on. The report says whether an edit-collision line
  followed RunSequence and whether the log named the table's data files;
* ``abort-test`` {qc_name}: RunSequence on the test block again and, once
  the log shows the blank (vial 1) injected, StopMethod; done when the log
  shows the sequence off with vial 2 never injected; then the lab's table is
  put back;
* ``restore-table``: put the lab's table back (on request).

The lab's table is never lost: before the test table is written, the table
in ChemStation is read back in full (every column the agent finds) and kept
in the agent's folder (``cs-table-backups/lab-table-<time>.json``, never
overwritten: while the newest one hasn't been put back, the test table
can't be written again); a value the agent could not
type back exactly stops the write. It is written back and read back to
compare after the last step and on request. Nothing saves a sequence file:
no save command is in the allowlist, so DEF_GC1.S on disk is never touched.

Refusals (the CLI's): the tray's Allow remote control on, the macro running, no
hub sequence on this GC, an idle GC per the log for every step (the read
too; an unknown state is not idle), the test table in ChemStation to run,
and running to pause. The outcome
goes back on the request's report: plain words in ``detail``/``error``, the
table read back in ``result``."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime

from . import cmdbuild as cb
from . import cswindows, rules, seqtable
from .cmderrors import CONSENT_OFF as CONSENT_LOST, AnswerMissing, CmdError, NotTaken, Unavailable

log = logging.getLogger("gc_agent.chemstation.phase0")

OPS = ("read-table", "write-test-table", "run-test", "abort-test", "restore-table",
       "clear-kept-table",                  # v10.2.1: reset pending restore without overwriting
       "empty-table", "put-table-back")     # v9.5.2: a person's word from the hub (labtable)
ARGS = {"read-table": set(), "write-test-table": {"qc_name", "method", "inst_name"},
        "run-test": {"qc_name", "inst_name"}, "abort-test": {"qc_name", "inst_name"},
        "restore-table": {"inst_name"}, "clear-kept-table": set(),
        "empty-table": {"inst_name", "count", "first"}, "put-table-back": {"inst_name"}}
BACKUP_DIR = "cs-table-backups"            # lab-table-<YYYYmmdd-HHMMSS>[-n].json, all kept
NOT_BACK = ("The lab's table kept on %s hasn't been put back yet: press Put the lab's table "
            "back first (CLI: --restore-table); nothing was written")
TEST_PREFIX = "GCHUB_"       # the test table's data files: GCHUB_<yymmddHHMMSS>_1 and _2
SETTLE_S = 5                 # after new data-file names: the log catches up before RunSequence
TEST_COMMENT = "GC Hub test %d"
START_WAIT_S = 120
# v9.5.2 (Ryan, GC-2's step 4: "it didn't return the vial on the abort"): StopMethod about
# 2 s after the injection landed in the autosampler's after-injection steps and the vial
# stayed in the turret. ChemStation's log has no clear "autosampler idle" line, so an
# abort waits this long after the injection (the hub's per-GC abort_wait_s; seqrunner too)
ALS_WAIT_S = 60.0
ALS_WAITING = "Stopping once the autosampler has put %s back (%s left)"


def left_words(seconds):
    """65 -> "1:05"."""
    s = max(0, int(seconds + 0.999))
    return "%d:%02d" % divmod(s, 60)


def injected_at(iso):
    """The log's injection time (a local ISO text) as the agent's clock reads it."""
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else None
    except (TypeError, ValueError):
        return None
BLOCK_WAIT_S = 3 * 3600      # the 2-row test block, start to its end
BLANK_WAIT_S = 3600          # the blank's injection (ChemStation may wait to be ready)
# GC-1 (2026-12-08, 6890 classic driver, SIMDISTB.M) runs a 2.00-min hardware POSTRUN
# (~137 s with teardown) after StopMethod and can show a modal "Sampler Module Error Report"
# prompt until answered at the PC. 5 min covers post-run; 15 min when an open prompt waits
# on a person walking over to the GC PC.
STOP_WAIT_S = 300
STOP_DIALOG_WAIT_S = 900
RESTORE_WAIT_S = 30          # wait briefly when CP is busy reloading the method after seq_end
RESTORE_RETRY_S = 5
RID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")
NOT_IDLE = ("The GC is not idle per ChemStation's log (a run or a sequence is on, or the log "
            "shows no state yet); nothing was sent")
NOT_TEST = "ChemStation's table isn't the test table: write the test table first; nothing was sent"
KV_PENDING = "cs_phase0_pending"         # the step in hand, so a restart can say so
KV_TABLE_OP = "cs_table_op"              # v9.5.2: an empty-table/put-table-back in hand
TABLE_RESTARTED = ("the agent restarted while %s; check ChemStation's table at the PC%s")
ALREADY_BACK = ("the lab's table kept on %s was already put back (%s); nothing was written, so "
                "nothing done in ChemStation since is lost")
NOT_TEST_NOW = ("the lab's table wasn't put back: ChemStation's table has changed since the test "
                "table was written")     # the kept copy stays in the agent's folder: nothing lost
OWED_QUICK_RETRY_S = 15      # first owed retry (catches post-sequence LoadMethod CP busy)
OWED_RETRY_S = 600           # later owed put-back retries wait 10 min
PUT_BACK_SOON = (". The lab's table goes back by itself once ChemStation is idle (and remote "
                 "control is on), if ChemStation still holds the test table")
OWED_TRIES = 3
RESTARTED = ("unknown: the agent restarted during this step (%s); it may or may not have "
             "finished: check ChemStation at the PC")

def _table_args_ok(args):
    """v9.5.2: empty-table's count (a whole number) and first (up to three sample
    names as ChemStation holds them)."""
    if "count" in args and (not isinstance(args["count"], int) or isinstance(args["count"], bool)
                            or not 0 <= args["count"] <= 10000):
        return False
    if "first" in args:
        f = args["first"]
        # compared with what ChemStation holds, never typed: any text but control characters
        if not isinstance(f, list) or len(f) > 3 or not all(
                isinstance(x, str) and len(x) <= 100 and not any(ord(c) < 32 for c in x)
                for x in f):
            return False
    return True


class Refusal(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


idle = seqtable.idle            # the log shows it idle (an unknown state never is)


def test_files(stamp):
    """Round 3, B8: the test table's two data-file names for one run (``stamp``:
    a datetime), so step 4 never reuses step 3's."""
    s = stamp.strftime("%y%m%d%H%M%S")
    return ("%s%s_1" % (TEST_PREFIX, s), "%s%s_2" % (TEST_PREFIX, s))


def test_runs(qc_name, method, inst, files=None):
    files = files or test_files(datetime.now())
    return [{"id": i, "vial": i, "name": n, "kind": k, "method": method, "data_file": f,
             "instrument_name": inst}
            for i, n, k, f in ((1, "Blank", "blank", files[0]),
                               (2, qc_name, "qc", files[1]))]


def backup_dir(cl):
    """The kept tables: in the agent's folder, beside its answer folder."""
    return os.path.join(os.path.dirname(cl.answers_dir.rstrip("/\\")), BACKUP_DIR)


def backup_path(cl):
    """The newest kept table's file, or None."""
    try:
        names = sorted(n for n in os.listdir(backup_dir(cl))
                       if n.startswith("lab-table-") and n.endswith(".json"))
    except OSError:
        return None
    return os.path.join(backup_dir(cl), names[-1]) if names else None


def _new_backup_path(cl):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(backup_dir(cl), "lab-table-" + stamp)
    path, n = base + ".json", 1
    while os.path.exists(path):
        n += 1
        path = "%s-%d.json" % (base, n)
    return path


def _write_json(path, k):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(k, fh, indent=1)
    os.replace(path + ".tmp", path)


TYPE_WORDS = {5: "a link to another table", 6: "internal information", 99: "no column"}


def _missing(cols):
    out = []
    for _key, names, want, needed in seqtable.HUB_COLUMNS:
        if needed and not any(seqtable.kind(cols.get(n, cb.NO_COLUMN)) == want for n in names):
            out.append(" or ".join(names))
    return out


def _uncopyable(cols):
    return ["%s (%s)" % (n, TYPE_WORDS.get(c, "type %s" % c)) for n, c in cols.items()
            if seqtable.kind(c) is None]


def read_table(cl):
    """The variables and every column of ChemStation's table (enumerated:
    ``columns`` maps each to its TabColType code; ``uncopyable``: link or
    internal ones, not read; ``missing_columns``: the hub's columns it lacks)."""
    with cl.same_window():                       # round 3, A2: one window throughout
        return _read_table(cl)


def _read_table(cl):
    inst, acq, seq_on, method = cl.ask([cb.var("_InstName$"), cb.var("ACQSTATUS$"),
                                        cb.var("_SequenceOn"), cb.var("_MethFile$")])
    cols = seqtable.discover(cl)
    n = seqtable.row_count(cl)
    names = tuple(c for c, code in cols.items() if seqtable.kind(code) is not None)
    rows = seqtable.read(cl, n, columns=names, kinds=cols) if names else []
    return {"inst_name": inst, "acq_status": acq, "sequence_on": seq_on, "method": method,
            "count": n, "columns": cols, "rows": rows, "missing_columns": _missing(cols),
            "uncopyable": _uncopyable(cols)}


def is_test_table(cl, qc_name):
    cols = seqtable.discover(cl)
    try:
        f = seqtable.hub_columns(cols)["file"]
    except seqtable.TableError:
        return False
    got = seqtable.read(cl, None, columns=("Vial", "SampleName", f), kinds=cols)
    want = [("1", "Blank"), ("2", qc_name)]
    return [(g["Vial"].split(".")[0].strip(), g["SampleName"]) for g in got] == want and all(
        g[f].startswith(TEST_PREFIX) for g in got)


def fresh_test_files(cl, stamp):
    """Round 3, B8: before each trial run, new data-file names in the test
    table's two rows (typed on an idle GC, read back): step 4 never reuses
    step 3's, so ChemStation never asks about, or writes over, a data file."""
    with cl.same_window():
        cols = seqtable.discover(cl)
        f = seqtable.hub_columns(cols)["file"]
        names = test_files(stamp)
        for i, n in enumerate(names, 1):
            cl.send(cb.set_text(i, f, n))
        got = [g[f] for g in seqtable.read(cl, 2, columns=(f,), kinds=cols)]
    if got != list(names):
        raise seqtable.Mismatch("the test table's new data-file names read back as %s; nothing "
                                "was run" % ", ".join(got))
    return names


def _base(name):
    name = (name or "").strip()
    return name[:-2] if name.upper().endswith(".D") else name


def _pair_data_file(files, last_inj, st):
    """B8: a run's data file is the first one ChemStation's log names at or after its
    injection. GC-2 (6d0b69f, A11c) logs a run's "load Data from file" line after its
    injection, so the name in the log at the injection is the run before's: never paired."""
    at = getattr(st, "data_file_at", None)
    if not files or files[-1] is not None or at is None or not last_inj:
        return
    if at >= datetime.fromisoformat(last_inj):
        files[-1] = st.data_file


def _file_words(p):
    """B8: the data files ChemStation's log named against the table's."""
    got, want = p.get("files") or [], list(p.get("names") or [])[:len(p.get("files") or [])]
    bad = [(w, g) for w, g in zip(want, got) if _base(g).casefold() != w.casefold()]
    if not bad:
        return ("Its log named the data files the table gave (%s)." % ", ".join(want)), False
    w, g = bad[0]
    return ("ChemStation's log named data file %s, not %s: RunSequence didn't use the table's "
            "data-file names, so the hub's runs would be linked by name and time (spec §8)."
            % (g or "nothing", w)), True


def table_words(t):
    words = "ChemStation's sequence table holds %d row%s" % (t["count"],
                                                            "" if t["count"] == 1 else "s")
    if t["missing_columns"]:
        words += "; it has no column %s" % ", ".join(t["missing_columns"])
    return words + " (ChemStation %s, method %s). Only read: nothing was changed." % (
        t["acq_status"], t["method"])


def _kept(cl):
    """The newest kept table (with its ``path``), or None."""
    path = backup_path(cl)
    if path is None:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            k = json.load(fh)
    except (OSError, ValueError):
        return None
    if not (isinstance(k, dict) and isinstance(k.get("rows"), list)):
        return None
    k["path"] = path
    return k


def _put_back_cells(k):
    """Per row, the command that sets each kept cell back (BadArgument: a value
    the agent can't type back exactly, or a fixed-length text too long)."""
    out = []
    for i, row in enumerate(k["rows"], 1):
        cells = []
        for col, v in row.items():
            code = k["columns"].get(col)
            if seqtable.kind(code) == "number":
                cells.append(cb.put_back_number(i, col, v))
            else:
                if isinstance(code, int) and code < 0 and len(v) > -code:
                    raise cb.BadArgument("%s %r is longer than its column" % (col, v))
                cells.append(cb.put_back_text(i, col, v))
        out.append(cells)
    return out


def _put_back_cmds(k):
    """Every command that writes the kept table back (all checked before the first)."""
    return ([cb.clear_rows()] + [cb.add_row() for _ in k["rows"]]
            + [c for cells in _put_back_cells(k) for c in cells])


def _carried(cl, cmds):
    """v9.5 (spec §28): a transport that can't carry a command says so before
    any is sent (the GC Hub macro never runs a line with ':'); BadArgument
    names it. A transport without ``carries`` carries them all."""
    carries = getattr(cl, "carries", None)
    if carries is not None:
        for c in cmds:
            why = carries(c)
            if why:
                raise cb.BadArgument("%s: %s" % (why, c.text))
    return cmds


def _trust_compare(cl):
    """GCHubEq(1, 1) must read 1 and GCHubEq(1, 2) 0 before the macro's
    comparison of a kept number is trusted."""
    if [x.strip() for x in cl.ask([cb.compare_probe(1), cb.compare_probe(2)])] != ["1", "0"]:
        raise seqtable.TableError("ChemStation didn't compare two numbers as expected, so the "
                                  "lab's table can't be checked exactly; nothing was written")


def _exact(cl, k, what):
    """Every kept number reads back equal in ChemStation (it compares them);
    TableError naming the first that doesn't."""
    checks = [(i, col, v) for i, row in enumerate(k["rows"], 1) for col, v in row.items()
              if seqtable.kind(k["columns"].get(col)) == "number"]
    if not checks:
        return
    _trust_compare(cl)
    with seqtable.phase(cl, "Checking every number", "number", len(checks)):
        got = cl.ask([cb.same_number(i, col, v) for i, col, v in checks])
    for (i, col, v), g in zip(checks, got):
        if g.strip() != "1":
            raise seqtable.TableError("%s: row %d %s isn't exactly %s in ChemStation; nothing "
                                      "was written" % (what, i, col, v))


def keep_lab_table(cl, qc_name, inst_name=None, test_rows=None):
    """Before the test table: keep the table in ChemStation in a new
    timestamped file. Refused while the newest kept one hasn't been put back
    (review fix 2: what is in ChemStation then may be a half-written test
    table, never "the lab's"). Returns words."""
    k = _kept(cl)
    if k is not None and not k.get("restored_at"):
        raise Refusal(NOT_BACK % k.get("saved_at", "an earlier day"))
    cols = seqtable.discover(cl)
    bad = _uncopyable(cols)
    if bad:
        raise seqtable.TableError("the lab's table has a column the agent can't copy: %s; "
                                  "nothing was written" % ", ".join(bad))
    n = seqtable.row_count(cl)
    if n > cb.MAX_ROWS:               # the review of 32cb3c6: never a copy cut at MAX_ROWS
        raise Refusal("the lab's table has %d rows, more than the %d the agent can copy and "
                      "put back: empty it at the PC first; nothing was written" % (n, cb.MAX_ROWS))
    names = tuple(cols)
    rows = seqtable.read(cl, n, columns=names, kinds=cols,
                         words="Keeping a copy of the lab's table") if n > 0 else []
    if len(rows) != n:
        raise seqtable.TableError("the copy holds %d of the lab's %d rows; nothing was written"
                                  % (len(rows), n))
    k = {"saved_at": datetime.now().isoformat(timespec="seconds"), "columns": dict(cols),
         "rows": rows, "qc_name": qc_name, "inst_name": inst_name, "test_written": False,
         "test_rows": test_rows}
    try:
        _carried(cl, _put_back_cmds(k))
    except cb.BadArgument as exc:
        raise seqtable.TableError("the lab's table has a value the agent couldn't put back "
                                  "exactly (%s); nothing was written" % exc)
    _exact(cl, k, "the lab's table")
    _write_json(_new_backup_path(cl), k)
    return "The lab's table (%d rows) was read back and kept in the agent's folder first." % len(rows)


def restore(cl, expected_inst):
    """Write the kept table back and read it back to compare: the row count."""
    with cl.same_window():                       # round 3, A2: one window throughout
        return _restore(cl, expected_inst)


def clear_kept(cl):
    """Mark the newest un-restored lab-table backup as dismissed so Step 2 can
    run again without overwriting ChemStation's current table (v10.2.1). The
    backup JSON file stays on disk in the agent's folder."""
    k = _kept(cl)
    if k is None or k.get("restored_at"):
        return None
    saved = k.get("saved_at", "an earlier day")
    k["restored_at"] = datetime.now().isoformat(timespec="seconds")
    k["dismissed"] = True
    _write_json(k.pop("path"), k)
    return saved


def _still_ours(cl, k):
    """Round 3, B7: ChemStation still holds what the agent put there: the test
    table (once written and read back), an empty table (0 rows: nothing to
    overwrite), or what a write that stopped part-way left (``_part_written``)."""
    if seqtable.row_count(cl) == 0:
        return True
    if k.get("test_written"):
        return bool(k.get("qc_name")) and is_test_table(cl, k["qc_name"])
    return _part_written(cl, k)


def _same_cell(reads, want, code):
    if seqtable.kind(code) == "number":
        try:
            return float(reads) == float(want)
        except (TypeError, ValueError):
            return False
    return (reads or "") == ("" if want is None else str(want))


def _part_written(cl, k):
    """The third review: after step 2's write stopped part-way, ChemStation's
    table is the agent's only if it is empty, or if each row is one of the
    leading rows of the test table being written: its vial, sample name and
    data-file name each as written, or still ChemStation's initial value (a
    cell the write hadn't reached yet). A person's own sequence, of any
    length, is not."""
    want = k.get("test_rows")
    n = seqtable.row_count(cl)
    if n == 0:
        return True
    if not isinstance(want, list) or not want or n > len(want):
        return False
    try:
        cmap = seqtable.hub_columns(k.get("columns") or {})
    except seqtable.TableError:
        return False
    cols = {key: cmap[key] for key in ("vial", "name", "file")}
    kinds = {c: k["columns"][c] for c in cols.values()}
    got = seqtable.read(cl, n, columns=tuple(cols.values()), kinds=kinds)
    init = dict(zip(cols.values(), cl.ask(
        [cb.cell(0, c, number=seqtable.kind(kinds[c]) == "number") for c in cols.values()])))
    for g, w in zip(got, want):
        for key, c in cols.items():
            if not (_same_cell(g[c], w.get(key), kinds[c])
                    or _same_cell(g[c], init[c], kinds[c])):
                return False
    return True


def _restore(cl, expected_inst):
    k = _kept(cl)
    if k is None:
        raise Refusal("there is no kept table to put back")
    if k.get("restored_at"):
        raise Refusal(ALREADY_BACK % (k.get("saved_at", "an earlier day"), k["restored_at"]))
    seqtable.check_ready(cl, expected_inst)
    if not _still_ours(cl, k):
        # v10.2.1: if ChemStation already holds the exact kept lab's table (e.g.
        # ChemStation closed without saving the test table and reopened its own),
        # mark the restore complete instead of soft-locking Step 2.
        try:
            _check_put_back(cl, k)
        except seqtable.TableError:
            raise Refusal(NOT_TEST_NOW)
        k["restored_at"] = datetime.now().isoformat(timespec="seconds")
        _write_json(k.pop("path"), k)
        return len(k["rows"])
    try:
        _carried(cl, _put_back_cmds(k))           # v9.5: all of it, before the first DelTabRow
        cells = _put_back_cells(k)
    except cb.BadArgument as exc:
        raise seqtable.TableError("the lab's table has a value the agent couldn't put back "
                                  "exactly (%s); nothing was written" % exc)
    # GC-2 on 6d0b69f (finding 5): only the cells an inserted row doesn't already hold
    # exactly (read, not assumed), several commands to a file; the compare decides. If it
    # differs after cells were left, never a rewrite (the review of 25a9af7): readiness
    # again, then only differing cells this write left are set and compared again
    left = seqtable.put_rows(cl, k["rows"], cells, k["columns"],
                             words="Putting the lab's table back")
    try:
        _check_put_back(cl, k)
    except seqtable.TableError:
        if not left:
            raise
        order = {i: list(row) for i, row in enumerate(k["rows"], 1)}
        seqtable.fix_left(
            cl, k["rows"], k["columns"], left, expected_inst,
            lambda diffs: seqtable._sender(cl)([cells[i - 1][order[i].index(c)]
                                                for i, c in diffs]),
            lambda: _check_put_back(cl, k))
    k["restored_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(k.pop("path"), k)
    return len(k["rows"])


def _check_put_back(cl, k):
    """The kept table read back as kept: its row count, every text, every number exact."""
    n = seqtable.row_count(cl)
    if n != len(k["rows"]):
        raise seqtable.Mismatch("ChemStation's table has %d rows after putting back the lab's %d"
                                % (n, len(k["rows"])))
    texts = [c for c, code in k["columns"].items() if seqtable.kind(code) == "text"]
    if k["rows"] and texts:
        got = seqtable.read(cl, n, columns=tuple(texts), kinds=k["columns"],
                            words="Reading it back")
        for i, (row, g) in enumerate(zip(k["rows"], got), 1):
            for c in texts:
                if g[c] != row[c]:
                    raise seqtable.Mismatch("the lab's table did not read back as kept (row %d "
                                            "%s: kept %r, reads %r)" % (i, c, row[c], g[c]))
    try:
        _exact(cl, k, "the lab's table put back")
    except seqtable.TableError as exc:
        raise seqtable.Mismatch(exc.reason)


def write_test(cl, qc_name, method, expected_inst, stamp=None):
    """Keep the lab's table, then write and read back the test table (only on
    a ready ChemStation whose window is ``expected_inst``'s)."""
    files = test_files(stamp or datetime.now())
    test_rows = [{"vial": 1, "name": "Blank", "file": files[0]},
                 {"vial": 2, "name": qc_name, "file": files[1]}]
    with cl.same_window():                       # round 3, A2: one window throughout
        seqtable.check_ready(cl, expected_inst)
        kept = keep_lab_table(cl, qc_name, expected_inst, test_rows)
        rows = seqtable.write_and_check(cl, test_runs(qc_name, method, expected_inst, files),
                                        comment=TEST_COMMENT, expected_inst=expected_inst,
                                        words="Writing the test table")
    k = _kept(cl)
    if k is not None and not k.get("restored_at"):
        k["test_written"] = True                 # B7: from now on, only over the test table
        _write_json(k.pop("path"), k)
    return [{k: str(v) for k, v in r.items()} for r in rows], kept


def _collision_words(p):
    if p.get("start_collision"):
        return ("ChemStation logged an edit-collision line as it started (GC-2 logs one at most "
                "starts; the hub's blocks count only later ones as a person's edit).")
    return "Its log showed no edit-collision line after RunSequence."


def _open_dialog():
    """Read-only check for a ChemStation modal dialog at the PC (None when no
    dialog is open, when ChemStation is minimized/absent, or on non-Windows)."""
    try:
        return cswindows.open_dialog(cswindows.list_windows())
    except cswindows.WindowsUnavailable:
        return None


def _dialog_phrase(why):
    """Strip the trailing ': close it first' from cswindows.blocking's text."""
    s = (why or "").strip()
    suffix = ": close it first"
    return s[:-len(suffix)] if s.endswith(suffix) else s


class Phase0:
    """The four steps as control requests, on the log bridge's thread."""

    def __init__(self, cmd, outbox, client_fn, consent_fn, block_fn, busy_fn, inst_name_fn,
                 clock=time.time, ledger=None, consent_why_fn=None, table_busy_fn=None,
                 dialog_fn=None):
        self.cmd, self.outbox, self.client_fn = cmd, outbox, client_fn
        self.consent_fn, self.block_fn, self.busy_fn = consent_fn, block_fn, busy_fn
        # v9.5: why consent is off, the real cause first (the macro, then the tray)
        self.consent_why_fn = consent_why_fn
        self.inst_name_fn, self.clock = inst_name_fn, clock
        self.ledger = ledger if ledger is not None else getattr(outbox, "ledger", None)
        self.abort_wait_s = ALS_WAIT_S          # the hub's abort_wait_s (logbridge)
        # v9.5.2: emptying or putting back a table waits only on a hub block in ChemStation
        # (the hub's sequence is paused on the refusal it answers)
        self.table_busy_fn = table_busy_fn or busy_fn
        self.dialog_fn = dialog_fn or _open_dialog
        self._pending = None
        self._recovered = False
        self.owed = None          # B7: the lab's table to put back once it is safe
        self.note = None          # why it wasn't put back (the hub's block: table_note)
        self.run_typed_at = None  # v10.2: when phase 0 last typed RunSequence (its clock)

    # round 3, B5: the step in hand is kept in the ledger; a restarted agent
    # reports it ("unknown") instead of leaving the hub's request open
    @property
    def pending(self):
        return self._pending

    @pending.setter
    def pending(self, p):
        self._pending = p
        if self.ledger is not None:
            self.ledger.set_kv(KV_PENDING, json.dumps(p) if p is not None else "")

    def _recover(self):
        self._recovered = True
        k = _kept(self.cmd)
        if k is not None and not k.get("restored_at"):
            self._owe("the agent restarted with the lab's table kept and not put back")
        raw = self.ledger.get_kv(KV_TABLE_OP) if self.ledger is not None else None
        if raw:
            try:
                op = json.loads(raw)
            except ValueError:
                op = None
            self._table_op(None)
            if isinstance(op, dict) and isinstance(op.get("rid"), str):
                kept = op.get("kept")
                if kept and not os.path.exists(os.path.join(backup_dir(self.cmd), kept)):
                    kept = None                    # the restart came before it was written
                doing = ("emptying ChemStation's table" if op.get("op") == "empty-table"
                         else "putting the emptied table back")
                self._final(op["rid"], "failed", result={"kept": kept}, error=TABLE_RESTARTED % (
                    doing, "; a copy is kept (%s)" % kept if kept else ""))
        raw = self.ledger.get_kv(KV_PENDING) if self.ledger is not None else None
        if not raw:
            return
        try:
            p = json.loads(raw)
        except ValueError:
            p = None
        self.pending = None
        if isinstance(p, dict) and isinstance(p.get("rid"), str):
            log.warning("phase 0: the agent restarted during %s (%s): reporting it unknown",
                        p.get("op"), p["rid"])
            self._final(p["rid"], "failed", error=RESTARTED % p.get("op"))

    def busy(self):
        return self.pending is not None

    # ── round 3, B7: the lab's table back on every safe way out ──────────
    def _owe(self, why):
        if self.owed is None:
            self.owed = {"why": why, "next": 0.0, "tries": 0}
            log.info("phase 0: the lab's table goes back once ChemStation is idle (%s)", why)

    def _pay(self, st, now):
        """Put the owed lab's table back when it is safe: no step in hand, the
        log idle, consent on, no hub sequence; only over the test table (or a
        write of the agent's that stopped part-way), and never twice."""
        o = self.owed
        if o is None or self.pending is not None or now < o["next"]:
            return
        if not (idle(st) and self.consent_fn() and not self.busy_fn()):
            return
        k = _kept(self.cmd)
        if k is None or k.get("restored_at"):
            self.owed = None
            return
        try:
            n = restore(self.cmd, k.get("inst_name") or self.inst_name_fn())
        except Refusal as exc:
            self.owed = None
            if exc.reason == NOT_TEST_NOW:
                self.note = exc.reason           # the hub shows it on the Setup page
            log.warning("phase 0: the lab's table was not put back: %s", exc.reason)
            return
        except (CmdError, seqtable.TableError) as exc:
            o["tries"] += 1
            if o["tries"] >= OWED_TRIES:
                self.owed = None
                log.warning("phase 0: putting the lab's table back failed %d times (%s); use "
                            "Put the lab's table back on the Setup page", o["tries"], exc.reason)
            else:
                delay = OWED_QUICK_RETRY_S if o["tries"] == 1 else OWED_RETRY_S
                o["next"] = now + delay
                log.warning("phase 0: putting the lab's table back failed (%s); trying again "
                            "in %s", exc.reason,
                            "%d s" % delay if delay < 60 else "%d min" % (delay // 60))
            return
        self.owed = self.note = None
        log.warning("phase 0: put the lab's table back (%s): %d rows, read back and compared",
                    o["why"], n)

    # ── a request ────────────────────────────────────────────────────────
    def _consent_words(self):
        why = self.consent_why_fn() if self.consent_why_fn is not None else None
        return why or CONSENT_LOST

    def _checks(self, op, args, st):
        if not self.consent_fn():
            raise Refusal(self._consent_words())
        if self.pending is not None:
            raise Refusal("another phase-0 step is still running")
        busy = self.table_busy_fn if op in ("empty-table", "put-table-back") else self.busy_fn
        if busy():                         # review fix 8: not even a read
            raise Refusal("the hub's sequence is running on this GC; nothing was sent")
        if op == "clear-kept-table":
            return
        # round 3, A3: every step, the read too (it types tens to hundreds of readback
        # commands), only while the log shows ChemStation idle; unknown is not idle
        if not idle(st):
            raise Refusal(NOT_IDLE)
        try:
            # only "is the macro running": a read never asks ChemStation's own processor
            # (GC-2's A10), and a write step checks it itself right before writing
            (getattr(self.cmd, "alive", None) or self.cmd.find)()
        except Unavailable as exc:
            raise Refusal(exc.reason)
        if op == "restore-table" and _kept(self.cmd) is None:
            raise Refusal("there is no kept table to put back")

    def handle(self, req, st):
        if not self._recovered:
            self._recover()                  # before this request can be the step in hand
        if not isinstance(req, dict) or not isinstance(req.get("id"), str) \
                or not RID_RE.fullmatch(req["id"]):
            return "ignored"
        rid, op, args = req["id"], req.get("op"), req.get("args") or {}
        by = req.get("issued_by")
        self._by = by[:100] if isinstance(by, str) and by.strip() else None
        if op not in OPS or not isinstance(args, dict) or set(args) != ARGS.get(op) or not \
                _table_args_ok(args) or any(
                not rules.valid_sample_name(args[k]) for k in args if k in ("qc_name",
                                                                         "inst_name")) or (
                "method" in args and not rules.valid_method(args["method"])):
            return self._final(rid, "refused", error="bad arguments")
        try:
            self._checks(op, args, st)
        except Refusal as exc:
            return self._final(rid, "refused", error=exc.reason)
        if not self._accept(rid):
            return "not-accepted"
        self._st = st                     # the log's state now: a test run's baseline
        log.info("phase 0 from the hub: %s (%s)", op, rid)
        poster = self._poster(rid)        # v9.5.1: what it is doing, while it does it
        if hasattr(self.cmd, "progress"):
            self.cmd.progress = poster
        try:
            return getattr(self, "_" + op.replace("-", "_"))(rid, args)
        except (Refusal, seqtable.NotReady) as exc:
            return self._final(rid, "refused", error=exc.reason)
        except (CmdError, seqtable.TableError) as exc:
            if op in ("run-test", "abort-test"):              # B7: a start that failed
                self._owe("the test run did not start")
                return self._final(rid, "failed", error=exc.reason + PUT_BACK_SOON)
            return self._final(rid, "failed", error=exc.reason)
        finally:
            if hasattr(self.cmd, "progress"):
                self.cmd.progress = None
            poster.close()

    def _poster(self, rid):
        """v9.5.1: posts the step's progress to the hub ("accepted", with the words),
        in the background: never waited on, never relied on."""
        from . import progress

        def post(text):
            client = self.client_fn()
            if client is not None:
                client.cs_control_report(rid, {"state": "accepted", "detail": None,
                                               "error": None, "status_after": None,
                                               "progress": text})
        return progress.Poster(post)

    def _read_table(self, rid, args):
        t = read_table(self.cmd)
        return self._final(rid, "done", detail=table_words(t), result=t)

    def _write_test_table(self, rid, args):
        self.note = None                          # a new kept copy: an old note is moot
        rows, kept = write_test(self.cmd, args["qc_name"], args["method"], args["inst_name"],
                                stamp=datetime.fromtimestamp(self.clock()))
        return self._final(rid, "done", result={"rows": rows}, detail=(
            "%s Wrote the 2-line test table and read it back: row 1 vial 1 Blank, row 2 vial 2 "
            "%s. Nothing was run, and no sequence file was saved." % (kept, args["qc_name"])))

    def _table_op(self, rec):
        """The empty/put-back in hand (the review of 32cb3c6: a restart says so)."""
        if self.ledger is not None:
            self.ledger.set_kv(KV_TABLE_OP, json.dumps(rec) if rec is not None else "")

    def _empty_table(self, rid, args):
        """v9.5.2: a person asked from the hub (admin password, a confirmation naming the
        rows): a copy kept, then ChemStation's table emptied (labtable.empty)."""
        from . import labtable
        rec = {"rid": rid, "op": "empty-table", "kept": None}
        self._table_op(rec)

        def kept(name):
            rec["kept"] = name
            self._table_op(rec)
        try:
            out = labtable.empty(self.cmd, args["inst_name"], args["count"], args["first"],
                                 self._by or "the hub", on_kept=kept)
        except Exception:                         # an answer follows (refused/failed)
            self._table_op(None)
            raise
        self._table_op(None)
        if not out["emptied"]:
            return self._final(rid, "done", result=out,
                               detail="ChemStation's table was already empty; nothing was changed.")
        return self._final(rid, "done", result=out, detail=(
            "Emptied ChemStation's table (%d rows); a copy is kept in the agent's folder "
            "(%s)." % (out["rows"], out["kept"])))

    def _put_table_back(self, rid, args):
        from . import labtable
        self._table_op({"rid": rid, "op": "put-table-back", "kept": None})
        try:
            n = labtable.put_back(self.cmd, args["inst_name"])
        finally:
            self._table_op(None)
        return self._final(rid, "done", result={"restored": True, "rows": n}, detail=(
            "Put the emptied table back: %d rows, read back and compared." % n))

    def _restore_table(self, rid, args):
        n = restore(self.cmd, args["inst_name"])
        self.owed = self.note = None
        return self._final(rid, "done", result={"restored": True, "rows": n}, detail=(
            "Put the lab's table back: %d rows, read back and compared." % n))

    def _clear_kept_table(self, rid, args):
        saved = clear_kept(self.cmd)
        self.owed = self.note = None
        if saved is None:
            return self._final(rid, "done", result={"cleared": True}, detail=(
                "No pending lab's table restore was waiting; you can run Step 2 now."))
        return self._final(rid, "done", result={"cleared": True, "saved_at": saved}, detail=(
            "Cleared the pending restore (kept on %s; the copy stays in the agent's folder). "
            "ChemStation's current table was left as-is; you can run Step 2 now." % saved))

    def _start_test(self, rid, op, args):
        """The test block, after the same checks as a hub block: new data-file
        names for this run (B8), then, once the log has caught up (SETTLE_S),
        ``step`` takes the log's baselines and types RunSequence."""
        if not is_test_table(self.cmd, args["qc_name"]):
            raise Refusal(NOT_TEST)
        try:
            seqtable.check_second_table(self.cmd)
            seqtable.check_ready(self.cmd, args["inst_name"])
        except seqtable.TableError as exc:
            raise Refusal(exc.reason)                   # nothing was typed that runs
        names = fresh_test_files(self.cmd, datetime.fromtimestamp(self.clock()))
        self.pending = {"rid": rid, "op": op, "since": self.clock(), "stage": "settle",
                        "go_at": self.clock() + SETTLE_S, "unsure": False, "injected": [],
                        "files": [], "names": list(names), "last_inj": None,
                        "inst_name": args["inst_name"], "qc_name": args["qc_name"],
                        "collisions": 0, "start_collision": None}
        return "sent"

    def _go(self, p, st, now):
        """RunSequence, right after the readiness checks again; the log's
        baselines (injections, edit collisions) are taken now (B1)."""
        p["last_inj"] = st.last_injection.isoformat() if st.last_injection is not None else None
        p["collisions"] = getattr(st, "edit_collisions", 0)
        try:
            seqtable.check_second_table(self.cmd)
            seqtable.check_ready(self.cmd, p["inst_name"])
        except (seqtable.TableError, CmdError) as exc:
            self.pending = None
            self._owe("the test run did not start")
            return self._final(p["rid"], "refused", error=exc.reason + PUT_BACK_SOON)
        self.run_typed_at = self.clock()         # v10.2: a late start is never "at the GC"
        try:
            self.cmd.send(cb.run_sequence())
        except NotTaken:
            p["unsure"] = True         # review fix 6: it may have run; the log decides below
        except CmdError as exc:
            self.pending = None
            self._owe("RunSequence was not typed")
            return self._final(p["rid"], "failed",
                               error="RunSequence was not typed: %s" % exc.reason + PUT_BACK_SOON)
        p["stage"], p["since"] = "start", now

    def _run_test(self, rid, args):
        return self._start_test(rid, "run-test", args)

    def _abort_test(self, rid, args):
        return self._start_test(rid, "abort-test", args)

    # ── what the log shows afterwards ────────────────────────────────────
    def step(self, st):
        """The test block, followed in ChemStation's log (v9.5.1: and said to the hub as
        it goes: what is running, then the lab's table going back)."""
        p = self.pending
        if p is None or not self._recovered:
            return self._step(st)
        live = getattr(self, "_live", None)
        if live is None or live[0] != p["rid"]:
            if live is not None:
                live[1].close()
            live = self._live = (p["rid"], self._poster(p["rid"]))
        poster = live[1]
        poster(self._stage_words(p, self.clock()))
        if hasattr(self.cmd, "progress"):
            self.cmd.progress = poster
        try:
            return self._step(st)
        finally:
            if hasattr(self.cmd, "progress"):
                self.cmd.progress = None
            if self.pending is None:
                poster.close()
                self._live = None

    @staticmethod
    def _stage_words(p, now=None):
        """The test block's progress in plain words."""
        n = len(p.get("injected") or [])
        due = p.get("abort_due")
        if p["stage"] == "running" and p["op"] == "abort-test" and n == 1 and due is not None \
                and now is not None and now < due:
            return ALS_WAITING % ("the blank (vial 1)", left_words(due - now))
        if p["stage"] in ("settle", "start"):
            return "Starting the test table in ChemStation"
        if p["stage"] == "stopping":
            if p.get("dialog_why"):
                phrase = _dialog_phrase(p["dialog_why"])
                if "sampler module error report" in phrase.lower():
                    return ("Stopping it during the blank (vial 1) — Sampler Module Error Report "
                            "is open at the PC (autosampler asking to return the vial): answer it "
                            "at the GC PC so the stop can finish")
                return ("Stopping it during the blank (vial 1) — %s: answer it so the stop "
                        "can finish" % phrase)
            if p.get("acq_status") == "POSTRUN":
                return ("Stopping it during the blank (vial 1) — ChemStation is finishing its "
                        "post-run")
            return "Stopping it during the blank (vial 1), as asked"
        if p["stage"] == "restoring":
            return ("Stopped; waiting for ChemStation to finish reloading its method before "
                    "putting the lab's table back")
        if n == 0:
            return "The test table is on: waiting for the blank (vial 1) to be injected"
        if n == 1:
            return "The blank (vial 1) is running" + (
                "; it will be stopped once the autosampler has put it back"
                if p["op"] == "abort-test" else "")
        return "The QC sample (vial 2) is running; ChemStation stops by itself after it"

    def _step(self, st):
        if not self._recovered:
            self._recover()
        p = self.pending
        if p is None:
            return self._pay(st, self.clock())
        now, rid = self.clock(), p["rid"]
        if p["stage"] == "settle":
            if now >= p["go_at"]:
                self._go(p, st, now)
            return
        inj = st.last_injection.isoformat() if st.last_injection is not None else None
        if inj is not None and inj != p["last_inj"]:
            p["last_inj"] = inj
            p["injected"].append(st.vial)
            p["files"].append(None)              # B8: the log's name, once its own line is in
        _pair_data_file(p["files"], p["last_inj"], st)
        if p["stage"] == "start":
            if st.sequence_on == 1:
                p["stage"], p["since"] = "running", now
                # round 3, B1: did ChemStation log an edit collision as it started (as
                # GC-2 does at most starts)? The hub's blocks take their baseline here
                p["start_collision"] = getattr(st, "edit_collisions", 0) > p["collisions"]
            elif now - p["since"] > START_WAIT_S:
                self.pending = None
                why = "ChemStation did not start the test table within %d s" % START_WAIT_S
                if p["unsure"]:
                    why += " (the GC Hub macro took RunSequence but didn't answer in time)"
                self._owe("the test run did not start")
                self._final(rid, "failed", error=why + PUT_BACK_SOON)
            if p["stage"] == "start":
                return
        if p["stage"] == "running" and p["op"] == "abort-test" and p["injected"]:
            # v9.5.2: never inside the autosampler's after-injection steps
            if p.get("abort_due") is None:
                at = injected_at(p.get("last_inj"))
                p["abort_due"] = (at if at is not None else now) + self.abort_wait_s
            if now >= p["abort_due"]:
                self._abort_now(p, now)
                return
        if p["stage"] == "restoring":
            if now < p.get("next_restore", 0.0):
                return
            words, restored = self._put_back(p["inst_name"])
            if not restored and words.startswith("The lab's table could not") \
                    and now - p["since"] < RESTORE_WAIT_S:
                p["next_restore"] = now + RESTORE_RETRY_S
                return
            self.pending = None
            if not restored and words.startswith("The lab's table could not"):
                self._owe("putting it back after step 4 failed")
            files, mismatch = _file_words(p)
            self._final(rid, "done", result={
                "restored": restored, "data_files": {"table": p["names"], "log": p["files"]},
                "data_file_mismatch": mismatch}, detail=(
                "Started the test table again (new data-file names) and typed StopMethod "
                "during the blank (vial 1): ChemStation stopped, and vial 2 never ran. "
                + files + " " + words))
            return
        if st.sequence_on == 1:
            if p["stage"] == "stopping":
                p["acq_status"] = st.acq_status
                p["dialog_why"] = self.dialog_fn()
            limit = (BLANK_WAIT_S if p["stage"] == "running" and p["op"] == "abort-test"
                     else (STOP_DIALOG_WAIT_S if p.get("dialog_why") else STOP_WAIT_S)
                     if p["stage"] == "stopping" else BLOCK_WAIT_S)
            if now - p["since"] > limit:
                self.pending = None
                self._owe("the test run timed out")
                why = "ChemStation's test sequence was still on after %d min" % (limit // 60)
                if p["stage"] == "stopping" and p.get("dialog_why"):
                    why += " (%s; answer it at the PC)" % _dialog_phrase(p["dialog_why"])
                self._final(rid, "failed", error=why + PUT_BACK_SOON)
            return
        vials = [v for v in p["injected"] if v is not None]
        if p["op"] == "run-test":
            self.pending = None
            if p["injected"] and len(p["injected"]) == 2 and vials in ([1, 2], []):
                files, mismatch = _file_words(p)
                self._final(rid, "done", result={
                    "edit_collision_at_start": bool(p["start_collision"]),
                    "data_files": {"table": p["names"], "log": p["files"]},
                    "data_file_mismatch": mismatch}, detail=(
                    "ChemStation ran the 2-line test table (vial 1, then vial 2) and stopped by "
                    "itself after it, as it does after every block. " + _collision_words(p)
                    + " " + files))
            else:
                self._owe("the test run failed")
                self._final(rid, "failed", error="ChemStation's test sequence ended after %d "
                                                 "run(s) instead of 2" % len(p["injected"])
                            + PUT_BACK_SOON)
            return
        words, restored = self._put_back(p["inst_name"])
        if p["stage"] == "stopping" and len(p["injected"]) == 1:
            if not restored and words.startswith("The lab's table could not"):
                # GC-1 reloads SIMDISTB.M right after HandleEndPostSequence (~4 s), briefly
                # keeping CP busy: retry a few times before falling back to the 10-min owed path
                p["stage"], p["since"] = "restoring", now
                p["next_restore"] = now + RESTORE_RETRY_S
                return
            self.pending = None
            files, mismatch = _file_words(p)
            self._final(rid, "done", result={
                "restored": restored, "data_files": {"table": p["names"], "log": p["files"]},
                "data_file_mismatch": mismatch}, detail=(
                "Started the test table again (new data-file names) and typed StopMethod "
                "during the blank (vial 1): ChemStation stopped, and vial 2 never ran. "
                + files + " " + words))
        else:
            self.pending = None
            if not restored and words.startswith("The lab's table could not"):
                self._owe("putting it back after step 4 failed")            # tried again later
            self._final(rid, "failed", result={"restored": restored}, error=(
                "the test sequence ended after %d run(s) before the abort could be checked. %s"
                % (len(p["injected"]), words)))

    def _abort_now(self, p, now):
        """The blank is injected: StopMethod (once; the log decides if it took)."""
        try:
            self.cmd.send(cb.stop_method())
        except NotTaken:
            pass
        except CmdError as exc:
            self.pending = None
            self._owe("StopMethod was not typed")
            self._final(p["rid"], "failed", error="StopMethod was not typed: %s" % exc.reason
                        + PUT_BACK_SOON)
            return
        p["stage"], p["since"] = "stopping", now

    def _put_back(self, inst_name):
        """After the trial's last step: the lab's table back, in words."""
        try:
            n = restore(self.cmd, inst_name)
        except (Refusal, seqtable.NotReady) as exc:
            return "(%s.)" % exc.reason, False
        except (CmdError, seqtable.TableError) as exc:
            return ("The lab's table could not be put back: %s. Use \"Put the lab's table back\" "
                    "on the Setup page." % exc.reason), False
        return "The lab's table is back (%d rows, read back and compared)." % n, True

    # ── the hub ──────────────────────────────────────────────────────────
    def _accept(self, rid):
        client = self.client_fn()
        if client is None:
            return False
        try:
            r = client.cs_control_report(rid, {"state": "accepted", "detail": None,
                                               "error": None, "status_after": None})
        except Exception as exc:          # NetworkError and the like: never run it
            log.warning("request %s: the hub did not confirm it (%s); not running it", rid, exc)
            return False
        return r.status == 200

    def _final(self, rid, state, detail=None, error=None, result=None):
        body = {"state": state, "detail": detail, "error": error,
                "status_after": self.block_fn()}
        if result is not None:
            body["result"] = result
        self.outbox.add_control_report(rid, body)
        log.info("phase 0 request %s: %s%s", rid, state, (" (%s)" % (error or detail))
                 if (error or detail) else "")
        return state
