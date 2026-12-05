"""Phase 0 for the command line (v9.4, spec §27), as control requests from the
hub's Setup page (part 3) and as the CLI's steps (``cmdline`` main). The hub
sends an op and fields, never command text:

* ``read-table``: read the variables and every column of the sequence table
  back through the answer file (only Open/Print #/Close are typed);
* ``write-test-table`` {qc_name, method}: write and read back vial 1 Blank,
  vial 2 the QC sample (data files GCHUB_TEST_1/2), run nothing;
* ``run-test`` {qc_name}: RunSequence on the test table (someone at the GC,
  vials 1 and 2 loaded); done when the log shows the sequence on;
* ``pause-resume-stop`` {qc_name}: PauseSequence, ResumeSequence, then
  StopMethod on the running test table; done when the log shows it off.

Refusals (the CLI's): the tray's Allow remote control on, the box found, no
hub sequence on this GC (except a read), an idle GC per the log to write or
run, the test table in ChemStation to run, and running to pause. The outcome
goes back on the request's report: plain words in ``detail``/``error``, the
table read back in ``result``."""
from __future__ import annotations

import logging
import re
import time

from . import cmdbuild as cb
from . import rules, seqtable
from .cmdline import CONSENT_LOST, AnswerMissing, CmdError, Unavailable

log = logging.getLogger("gc_agent.chemstation.phase0")

OPS = ("read-table", "write-test-table", "run-test", "pause-resume-stop")
ARGS = {"read-table": set(), "write-test-table": {"qc_name", "method"},
        "run-test": {"qc_name"}, "pause-resume-stop": {"qc_name"}}
TEST_FILES = ("GCHUB_TEST_1", "GCHUB_TEST_2")
TEST_COMMENT = "GC Hub test %d"
START_WAIT_S = 120
STOP_WAIT_S = 120
GAP_S = 5
RID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")
NOT_IDLE = "The GC is not idle (a run or a sequence is on); nothing was sent"
NOT_TEST = "ChemStation's table isn't the test table: write the test table first; nothing was sent"
LEFT_IN_MEMORY = ("ChemStation's sequence in memory now holds these 2 rows; the sequence file on "
                  "disk is unchanged: load it again in ChemStation to get the lab's table back.")


class Refusal(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def idle(st):
    return st.sequence_on != 1 and st.acq_status not in ("RUN", "POSTRUN", "INJECTING")


def test_runs(qc_name, method, inst):
    return [{"id": i, "vial": i, "name": n, "kind": k, "method": method, "data_file": f,
             "instrument_name": inst}
            for i, n, k, f in ((1, "Blank", "blank", TEST_FILES[0]),
                               (2, qc_name, "qc", TEST_FILES[1]))]


def read_table(cl):
    """The variables and every column of ChemStation's table: one column at a
    time, so a column it lacks is named and the others still read."""
    inst, acq, seq_on, method = cl.ask([cb.var("_InstName$"), cb.var("ACQSTATUS$"),
                                        cb.var("_SequenceOn"), cb.var("_MethFile$")])
    n = seqtable.row_count(cl)
    cols, missing = {}, []
    for c in cb.COLUMNS:
        try:
            cols[c] = [r[c] for r in seqtable.read(cl, n, columns=(c,))]
        except AnswerMissing:
            missing.append(c)
    rows = [{c: cols[c][i] for c in cols} for i in range(min(n, cb.MAX_ROWS))]
    return {"inst_name": inst, "acq_status": acq, "sequence_on": seq_on, "method": method,
            "count": n, "rows": rows, "missing_columns": missing}


def is_test_table(cl, qc_name):
    got = seqtable.read(cl, None, columns=("Vial", "SampleName", "DataFile"))
    want = [("1", "Blank", TEST_FILES[0]), ("2", qc_name, TEST_FILES[1])]
    return [(g["Vial"].split(".")[0].strip(), g["SampleName"], g["DataFile"]) for g in got] == want


def table_words(t):
    words = "ChemStation's sequence table holds %d row%s" % (t["count"],
                                                            "" if t["count"] == 1 else "s")
    if t["missing_columns"]:
        words += "; it has no column %s" % ", ".join(t["missing_columns"])
    return words + " (ChemStation %s, method %s). Only read: nothing was changed." % (
        t["acq_status"], t["method"])


def write_test(cl, qc_name, method):
    inst = cl.ask([cb.var("_InstName$")])[0].strip()
    rows = seqtable.write_and_check(cl, test_runs(qc_name, method, inst), comment=TEST_COMMENT)
    return [{k: str(v) for k, v in r.items()} for r in rows]


class Phase0:
    """The four steps as control requests, on the log bridge's thread."""

    def __init__(self, cmd, outbox, client_fn, consent_fn, block_fn, busy_fn, inst_name_fn,
                 clock=time.time):
        self.cmd, self.outbox, self.client_fn = cmd, outbox, client_fn
        self.consent_fn, self.block_fn, self.busy_fn = consent_fn, block_fn, busy_fn
        self.inst_name_fn, self.clock = inst_name_fn, clock
        self.pending = None

    def busy(self):
        return self.pending is not None

    # ── a request ────────────────────────────────────────────────────────
    def _checks(self, op, args, st):
        if not self.consent_fn():
            raise Refusal(CONSENT_LOST)
        if self.pending is not None:
            raise Refusal("another phase-0 step is still running")
        if op != "read-table" and self.busy_fn():
            raise Refusal("the hub's sequence is running on this GC; nothing was sent")
        try:
            self.cmd.find()
        except Unavailable as exc:
            raise Refusal(exc.reason)
        if op in ("write-test-table", "run-test") and not idle(st):
            raise Refusal(NOT_IDLE)
        if op == "pause-resume-stop" and st.sequence_on != 1:
            raise Refusal("No sequence is on in ChemStation's log: nothing to pause; nothing was "
                          "sent")

    def handle(self, req, st):
        if not isinstance(req, dict) or not isinstance(req.get("id"), str) \
                or not RID_RE.fullmatch(req["id"]):
            return "ignored"
        rid, op, args = req["id"], req.get("op"), req.get("args") or {}
        if op not in OPS or not isinstance(args, dict) or set(args) != ARGS[op] or any(
                not rules.valid_sample_name(args[k]) for k in args if k == "qc_name") or (
                "method" in args and not rules.valid_method(args["method"])):
            return self._final(rid, "refused", error="bad arguments")
        try:
            self._checks(op, args, st)
        except Refusal as exc:
            return self._final(rid, "refused", error=exc.reason)
        if not self._accept(rid):
            return "not-accepted"
        log.info("phase 0 from the hub: %s (%s)", op, rid)
        try:
            return getattr(self, "_" + op.replace("-", "_"))(rid, args)
        except Refusal as exc:
            return self._final(rid, "refused", error=exc.reason)
        except (CmdError, seqtable.TableError) as exc:
            return self._final(rid, "failed", error=exc.reason)

    def _read_table(self, rid, args):
        t = read_table(self.cmd)
        return self._final(rid, "done", detail=table_words(t), result=t)

    def _write_test_table(self, rid, args):
        rows = write_test(self.cmd, args["qc_name"], args["method"])
        return self._final(rid, "done", result={"rows": rows}, detail=(
            "Wrote the 2-line test table and read it back: row 1 vial 1 Blank, row 2 vial 2 %s. "
            "Nothing was run. %s" % (args["qc_name"], LEFT_IN_MEMORY)))

    def _run_test(self, rid, args):
        if not is_test_table(self.cmd, args["qc_name"]):
            raise Refusal(NOT_TEST)
        self.cmd.send(cb.run_sequence())
        self.pending = {"rid": rid, "op": "run-test", "since": self.clock(), "stage": "run"}
        return "sent"

    def _pause_resume_stop(self, rid, args):
        if not is_test_table(self.cmd, args["qc_name"]):
            raise Refusal("ChemStation's table isn't the test table: nothing was paused")
        self.cmd.send(cb.pause_sequence())
        self.pending = {"rid": rid, "op": "pause-resume-stop", "since": self.clock(),
                        "stage": "paused"}
        return "sent"

    # ── what the log shows afterwards ────────────────────────────────────
    def step(self, st):
        p = self.pending
        if p is None:
            return
        now, rid = self.clock(), p["rid"]
        try:
            if p["stage"] == "run":
                if st.sequence_on == 1:
                    self.pending = None
                    self._final(rid, "done", detail="Typed RunSequence: ChemStation started the "
                                                    "test table (sequence on).")
                elif now - p["since"] > START_WAIT_S:
                    self.pending = None
                    self._final(rid, "failed", error="ChemStation did not start the test table "
                                                     "within %d s" % START_WAIT_S)
            elif p["stage"] in ("paused", "resumed") and now - p["since"] >= GAP_S:
                nxt = cb.resume_sequence() if p["stage"] == "paused" else cb.stop_method()
                self.cmd.send(nxt)
                p["stage"], p["since"] = ("resumed" if p["stage"] == "paused" else "stopped"), now
            elif p["stage"] == "stopped":
                if st.sequence_on != 1:
                    self.pending = None
                    self._final(rid, "done", detail="Typed PauseSequence, ResumeSequence and "
                                                    "StopMethod: ChemStation's log shows the test "
                                                    "sequence stopped.")
                elif now - p["since"] > STOP_WAIT_S:
                    self.pending = None
                    self._final(rid, "failed", error="ChemStation's sequence was still on %d s "
                                                     "after StopMethod" % STOP_WAIT_S)
        except CmdError as exc:
            self.pending = None
            self._final(rid, "failed", error="%s was not taken: %s" % (
                "ResumeSequence" if p["stage"] == "paused" else "StopMethod", exc.reason))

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
