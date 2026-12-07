"""A fake ChemStation's command processor (v9.4, spec §27; since v9.5 driven
by the GC Hub macro, ``macro_interp``, v9.4's command-line window side is
gone), for tests on any OS: ``FakeCmdChemStation.execute`` parses ONLY the
allowlisted grammar (anything else is an error), keeps
``_SEQUENCE[1]`` "SeqTable1", writes readback files, runs the table on the
test's clock and appends ChemStation's own log lines (UTF-16 LE, CRLF), so
``corelog``/``logrules`` see RUN, POSTRUN, PRERUN as on GC-2."""
from __future__ import annotations

import os
import re
from datetime import datetime

COLUMNS = {"Vial": 1, "SampleName": "", "Method": "D2887", "Inj": 1, "SampleType": 1,
           "DataFile": "", "Comment": ""}
NUM = ("Vial", "Inj", "SampleType")
# what GC-2's DEF_GC1.S header suggests (v9.4: the agent finds the names itself)
GC2_COLUMNS = {"Vial": 1, "SampleName": "", "Method": "SIMDISTB", "InjVial": 1, "SampleType": 1,
               "DataFilename": "", "InjVolume": -1.0, "Amount": 0.0, "Multiplier": 1.0,
               "Dilution": 1.0, "CalLevel": 0, "SampleInfo": ""}
GC2_NUM = ("Vial", "InjVial", "SampleType", "InjVolume", "Amount", "Multiplier", "Dilution",
           "CalLevel")
_T = r'_SEQUENCE\[1\], "SeqTable1"'


class FakeCmdChemStation:
    """ChemStation's command processor, as far as the hub's commands go."""

    PRERUN_S, RUN_S, POSTRUN_S, NOTREADY_S = 6.0, 700.0, 120.0, 300.0
    DATA_LINE_S = 15.0           # a run's data-file line, this long after its injection (GC-2)

    def __init__(self, clock, log_path=None, inst_name="D7096", rows=None, honor_data_file=True,
                 answers=None, columns=None, numeric=None):
        self.clock = clock
        self.columns = dict(columns or COLUMNS)
        self.numeric = tuple(numeric or NUM)
        self.types = {}              # column -> TabColType code overriding 1 (number) / 0 (text)
        self.table2 = []             # SeqTable2's rows (the second injector's)
        self.broken_compare = False  # (a = b) prints nonsense
        self.dialog_open = False     # the sequence table/parameters window: no start allowed
        self.edits_while_running = 0
        # GC-2's log: 67 of 75 sequence starts begin with this edit-collision line
        self.start_collision = True
        self.answers = answers       # (ChemStation's name for the folder, the local folder)
        self.log_path = str(log_path) if log_path else None
        self.inst_name = inst_name
        self.cmdline_visible = True
        self.typed = []              # every command executed, in order
        self.errors = []             # what the message line would show in red
        self.on_command = None       # a hook: called with each command before it runs
        self.honor_data_file = honor_data_file
        # GC-2 on 6d0b69f (A11c): a run's own "load Data from file" line comes after its
        # injection (the probe's follower, polling every 5 s, still saw the run before's
        # name right after RUN; when isn't known: DATA_LINE_S); False: the order this fake
        # used before (at PRERUN)
        self.data_line_after_injection = True
        self._data_logged = True
        self.bad_columns = set()     # TabVal/TabText$ on these fail (a column name ChemStation lacks)
        self.table = [dict(self.columns, **r) for r in (rows or [])]
        self.files = {}              # file number -> [path, lines]
        self.open_makes_file = True  # Open makes the file at once (False: the test makes it)
        self.acq = "PRERUN"
        self.method = "D2887.M"
        self.seq_on = 0
        self.paused = False
        self.pause_requested = False
        self.row = None              # index of the row running
        self.phase = None            # prerun | run | postrun | notready | between
        self.phase_at = None
        self.injections = []         # (row number, vial, data file)
        if self.log_path:
            with open(self.log_path, "wb") as fh:
                fh.write("\ufeff".encode("utf-16-le"))
            self.log("TOP", "entering application's message loop")
            self.log("ACQ", "AcqSetNewAcqCpStatus: PRERUN")
            self.log("ACQ", "Get _SEQUENCEON==0.000000")

    # ── the log ──
    def log(self, module, text):
        if not self.log_path:
            return
        at = datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        line = "Instr 1[%s]: %s: %s\r\n" % (at, module, text)
        with open(self.log_path, "ab") as fh:
            fh.write(line.encode("utf-16-le"))

    def _acq(self, state):
        if state != self.acq:
            self.acq = state
            self.log("ACQ", "AcqSetNewAcqCpStatus: %s" % state)

    # ── the command processor ──
    def execute(self, text):
        for rx, fn in self._grammar():
            m = re.fullmatch(rx, text)
            if m:
                return fn(*m.groups())
        raise _CsError("unknown command")

    def _grammar(self):
        return (
            (r"RunSequence", self.run_sequence),
            (r"PauseSequence", self.pause_sequence),
            (r"ResumeSequence", self.resume_sequence),
            (r"StopMethod", self.stop_method),
            (r"CmdLine ON", self._cmdline_on),
            (r'DelTabRow %s, -1' % _T, self._del_rows),
            (r'InsTabRow %s' % _T, self._ins_row),
            (r'SetTabVal %s, (\d+), "(\w+)", (-?[\d.]+)' % _T, self._set_val),
            (r'SetTabText %s, (\d+), "(\w+)", "((?:[^"]|"")*)"' % _T, self._set_text),
            (r'Open "([^"]+)" For Output As #(\d+)', self._open),
            (r'Print #(\d+), (.*)', self._print),
            (r"Close #(\d+)", self._close),
        )

    def _cmdline_on(self):
        self.cmdline_visible = True

    def _editable(self):
        """Like ChemStation (review fix 10): a running sequence's table takes edits
        (GC-2's log: "seqcmd_EditSeq ... there was an edit collision"); the
        AGENT must refuse to make them."""
        if self.seq_on:
            self.edits_while_running += 1
            self.log("SEQ", "seqcmd_EditSeq,  bEditComplete=1, there was an edit collision, "
                            "sending WMU_SEQ_EDITCOMPLETE")

    def _del_rows(self):
        self._editable()
        self.table = []

    def _ins_row(self):
        self._editable()
        self.table.append(dict(self.columns))

    def _type(self, col):
        if col not in self.columns:
            return 99
        return self.types.get(col, 1 if col in self.numeric else 0)

    def _cell_row(self, row, read=False):
        i = int(row)
        if read and i == 0:
            return self.columns                       # row 0: the initial values
        if not 1 <= i <= len(self.table):
            raise _CsError("row %s out of range" % row)
        return self.table[i - 1]

    def _set_val(self, row, col, value):
        self._editable()
        if col not in self.numeric or col not in self.columns:
            raise _CsError("no numeric column %s" % col)
        v = float(value)
        self._cell_row(row)[col] = int(v) if v == int(v) and "." not in value else v

    def _set_text(self, row, col, value):
        self._editable()
        if col in self.numeric or col not in self.columns:
            raise _CsError("no text column %s" % col)
        self._cell_row(row)[col] = value.replace('""', '"')

    def local_path(self, path):
        """ChemStation's name for a file, as the test's folder holds it (None:
        a folder the test didn't map; nothing is written there)."""
        if self.answers and path.startswith(self.answers[0] + "\\"):
            return os.path.join(self.answers[1], path[len(self.answers[0]) + 1:])
        return None

    def _open(self, path, n):
        if n in self.files:
            raise _CsError("file number in use")
        self.files[n] = [path, []]
        local = self.local_path(path)
        if self.open_makes_file and local:  # Open ... For Output makes the (empty) file
            open(local, "w").close()

    def _close(self, n):
        if n not in self.files:
            raise _CsError("no such file number")
        path, lines = self.files.pop(n)
        path = self.local_path(path)
        if path is None:
            return
        with open(path, "w", encoding="cp1252", newline="") as fh:
            fh.write("".join(line + "\r\n" for line in lines))

    def _print(self, n, rest):
        if n not in self.files:
            raise _CsError("no such file number")
        parts = _split_args(rest)
        out = []
        for p in parts:
            out.append(self._value(p))
        self.files[n][1].append(" ".join(out))      # Print: a space between expressions

    def _value(self, expr, raw=False):
        m = re.fullmatch(r'"([^"]*)"', expr)
        if m:
            return m.group(1)
        if expr == "Chr$(9)":
            return "\t"
        m = re.fullmatch(r'TabHdrVal\(_SEQUENCE\[1\], "SeqTable([12])", "(NumberOfRows|NumberOfCol)"\)',
                         expr)
        if m:
            rows = self.table if m.group(1) == "1" else self.table2
            return str(len(rows) if m.group(2) == "NumberOfRows" else len(self.columns))
        m = re.fullmatch(r'TabColName\$\(%s, (\d+)\)' % _T, expr)
        if m:
            names = list(self.columns)
            i = int(m.group(1))
            return names[i - 1] if 1 <= i <= len(names) else ""
        m = re.fullmatch(r'TabColType\(%s, "([^"]+)"\)' % _T, expr)
        if m:
            return str(self._type(m.group(1)))
        m = re.fullmatch(r'\(1 = ([12])\)', expr)
        if m:
            return "maybe" if self.broken_compare else ("1" if m.group(1) == "1" else "0")
        m = re.fullmatch(r'\(TabVal\(%s, (\d+), "(\w+)"\) = (-?[\d.]+)\)' % _T, expr)
        if m:
            row, col, lit = m.groups()
            if col not in self.columns or self._type(col) not in (1, 2, 3):
                raise _CsError("no numeric column %s" % col)
            v = self._cell_row(row)[col]
            return "maybe" if self.broken_compare else ("1" if float(v) == float(lit) else "0")
        m = re.fullmatch(r'Tab(Val|Text\$)\(%s, (\d+), "(\w+)"\)' % _T, expr)
        if m:
            fn, row, col = m.groups()
            if col in self.bad_columns or col not in self.columns or (
                    (fn == "Val") != (col in self.numeric)):
                raise _CsError("no column %s" % col)
            v = self._cell_row(row, read=True)[col]
            if fn != "Val":
                return str(v)
            if raw:
                return float(v)                   # the stored number (the macro's own read)
            return "%d" % v if isinstance(v, int) else "%.6f" % v
        variables = {"ACQSTATUS$": self.acq, "_SequenceOn": str(self.seq_on),
                     "_MethodOn": "1" if self.phase in ("run", "postrun") else "0",
                     "_InstName$": self.inst_name, "_MethFile$": self.method,
                     "StartSequenceAllowed()": "0" if (self.dialog_open or self.seq_on) else "1"}
        if expr in variables:
            return variables[expr]
        raise _CsError("bad expression %s" % expr)

    # ── the sequence ──
    def run_sequence(self):
        if self.seq_on:
            raise _CsError("a sequence is running")
        if not self.table:
            raise _CsError("the sequence table is empty")
        if self.start_collision:
            self.log("SEQ", "seqcmd_EditSeq,  bEditComplete=1, there was an edit collision, "
                            "sending WMU_SEQ_EDITCOMPLETE")
            self.log("SEQ", "ResumeSequence,  bStopped=0 wPaused=0 wPauseState=2")
        self.log("SEQ", "seqcmd_StartSequenceAllowed")
        self.log("SEQ", "seqcmd_StartSequence")
        self.seq_on, self.paused, self.pause_requested = 1, False, False
        self.log("SEQ", "HandleGMStart: sequence valid")
        self.log("ACQ", "Get _SEQUENCEON==1.000000")
        self._begin(0)

    def _begin(self, i):
        self.row = i
        r = self.table[i]
        self.phase, self.phase_at = "prerun", self.clock()
        self.log("SEQ", "SeqStartMethodRun, normal seq found run")
        self.log("TOP", "szVial for LBK entry = Vial %d" % r["Vial"])
        df = r.get("DataFile", r.get("DataFilename"))
        name = df if (self.honor_data_file and df) else "049F49%02d" % (i + 1)
        self._data_name = name
        self._data_logged = False
        if not self.data_line_after_injection:
            self._data_line()
        self._acq("PRERUN")

    def _data_line(self):
        self._data_logged = True
        self.log("MTH", "StartStateMachine, load Data from file C:\\Chem32\\1\\DATA\\%s.D\\RUN.M\\"
                 % self._data_name)

    def pause_sequence(self):
        if not self.seq_on:
            raise _CsError("no sequence")
        self.pause_requested = True
        self.log("SEQ", "SeqEngWndProc: GM_PAUSE")              # as GC-2's log (2026-06-29)
        self.log("SEQ", "HandleGMPause , bOverlap=0 bStopped=0 bSeqPostMacro=0")
        self.log("SEQ", "HandleGMPause PAUSESTATE1, setting status to eSTAT_SequencePausing")

    def resume_sequence(self):
        if not (self.seq_on and (self.paused or self.pause_requested)):
            raise _CsError("not paused")
        self.log("SEQ", "ResumeSequence,  bStopped=0 wPaused=%d wPauseState=2"
                 % (1 if self.paused else 0))
        self.pause_requested = False
        if self.paused:
            self.paused = False
            self._next_row()

    def stop_method(self):
        if self.phase in ("prerun", "run", "postrun"):
            self.log("SEQ", "HandleGMStop, bStopReq=1")
            self.log("SEQ", "HandleSeqRunDone RC_ERROR, bStopReq=1")
        if self.seq_on:
            self._end(stopped=True)
        self.phase = None
        self._acq("PRERUN")

    def _end(self, stopped=False):
        self.log("SEQ", "HandleEndPostSequence, bStopped=%d" % (1 if stopped else 0))
        self.log("ACQ", "Get _SEQUENCEON==0.000000")
        self.seq_on, self.paused, self.pause_requested, self.row = 0, False, False, None
        self.phase = None

    def _next_row(self):
        if self.row is not None and self.row + 1 < len(self.table):
            self._begin(self.row + 1)
        else:
            self._end()

    def tick(self):
        """Move the run on by the test's clock (call after clock.advance)."""
        for _ in range(10):
            now = self.clock()
            if self.phase == "prerun" and now - self.phase_at >= self.PRERUN_S:
                r = self.table[self.row]
                self.injections.append((self.row + 1, r["Vial"], self._data_name))
                self.phase, self.phase_at = "run", self.phase_at + self.PRERUN_S
                self._acq("RUN")
            elif (self.phase == "run" and not self._data_logged
                  and now - self.phase_at >= self.DATA_LINE_S):
                self._data_line()
            elif self.phase == "run" and now - self.phase_at >= self.RUN_S:
                self.phase, self.phase_at = "postrun", self.phase_at + self.RUN_S
                self._acq("POSTRUN")
            elif self.phase == "postrun" and now - self.phase_at >= self.POSTRUN_S:
                self.phase, self.phase_at = "notready", self.phase_at + self.POSTRUN_S
                self._acq("NOTREADY")
            elif self.phase == "notready" and now - self.phase_at >= self.NOTREADY_S:
                self.phase = "between"
                self.log("SEQ", "HandleSeqRunDone, bStopReq=0 wOverStop=0 wPaused=%d"
                         % (1 if self.pause_requested else 0))
                self._acq("PRERUN")
                if self.pause_requested and self.row + 1 < len(self.table):
                    self.paused, self.pause_requested, self.phase = True, False, None
                else:
                    self.pause_requested = False
                    self._next_row()
            else:
                return


class _CsError(Exception):
    pass


def _split_args(text):
    """Split a Print # argument list on commas outside quotes and brackets."""
    out, cur, depth, quoted = [], "", 0, False
    for ch in text:
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch in "([":
            depth += 1
        elif not quoted and ch in ")]":
            depth -= 1
        if ch == "," and not quoted and depth == 0:
            out.append(cur.strip())
            cur = ""
            continue
        cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


CS_ANSWERS = "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent\\cs-answers"


def answer_files(folder):
    return sorted(n for n in os.listdir(folder) if n.startswith("gchub-")) if os.path.isdir(folder) \
        else []
