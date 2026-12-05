"""ChemStation's command line as the agent's transport (v9.4, spec §27). No
DDE (it stays locked for good, ``rules.BRIDGE_LOCKED``).

``find()`` locates ChemStation's online window (owned by ChemMain.exe, title
``<InstName> (online): ...``, exactly one) and its command-line box: the one
``WindowsForms10.EDIT`` child in the window's bottom 60 px that is wide
(over 800 px, or most of the window). Never coordinates; anything other than
exactly one is refused with a plain reason, and finding sends no message.

``send(cmd)`` types one ``cmdbuild`` command: the window must take input (no
dialog in front: IsWindowEnabled) and, inside ``same_window()``, be the very
window and box the first command found; the box must be empty (nobody
typing), WM_SETTEXT (abort-if-hung), the text read back, Enter posted to the
box (no focus, no mouse), then the box must clear (ChemStation took it)
within ``take_timeout_s``; else the box is cleared and ``NotTaken`` raised.
One command at a time (a lock). Consent (``consent_fn``) is asked right
before every command. A hidden box (the command line off) is turned on first
with ``CmdLine ON`` typed into that same box.

``ask(exprs)`` reads values back through a file, many commands in one go:
``Open`` a fresh answer file in the agent's folder ``For Output As #n``
(71-79), then, only once that file exists on disk (``OPEN_WAIT_S``), the
``Print #n`` lines (the expressions, tab-separated, tagged per line), an END
line and one ``Close #n``; the agent reads the file (``answer_timeout_s``) and
deletes it. A file that never appears means the Open failed (ChemStation may
hold #n itself): nothing more is typed with #n, ever (``FileInUse``), so a
Print or Close never reaches ChemStation's own file. A dialog or a changed
window mid-readback stops the typing at once, the Close too. The message
line can't be read (WinForms draws it)."""
from __future__ import annotations

import contextlib
import logging
import os
import secrets
import threading
import time

from . import cmdbuild as cb
from .cmdwin import NotWindows, RealWin32

log = logging.getLogger("gc_agent.chemstation.cmdline")

EXE = "chemmain.exe"
EDIT_PREFIX = "WindowsForms10.EDIT"
STRIP_PX = 60
WIDE_PX = 800
WIDE_SHARE = 0.7
TAKE_TIMEOUT_S = 10.0
ANSWER_TIMEOUT_S = 20.0
ASK_TOTAL_S = 120.0          # a whole readback, every command and the answer file
OPEN_WAIT_S = 10.0           # after Open: the answer file must exist before Print/Close
POLL_S = 0.05
MSG_TIMEOUT_MS = 2000
CONSENT_LOST = "remote control is off at this PC (tray: Allow remote control)"
FILE_IN_USE = "ChemStation's file #%d seems to be in use; nothing more was sent"
ALL_IN_USE = ("every file number the agent may use (#%d-#%d) seems to be in use in ChemStation; "
              "nothing was sent (restarting ChemStation frees them)")
DISABLED = ("ChemStation's window isn't taking input (a dialog is open); stopped typing: close "
            "the dialog at the PC")
CHANGED = "ChemStation's window or command line changed while the agent was typing; stopped"


class CmdError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Unavailable(CmdError):
    """The window or the box isn't there (exactly one); nothing was sent."""


class Refused(CmdError):
    """Not a built, allowlisted command, or consent is off; nothing was sent."""


class Busy(CmdError):
    """Someone is typing in ChemStation's command line; nothing was sent."""


class NotTaken(CmdError):
    """ChemStation did not take the command in time; the box was cleared."""


class AnswerMissing(CmdError):
    """A readback did not come back (complete) in time."""


class FileInUse(CmdError):
    """The answer file never appeared after Open: ChemStation may hold the file
    number itself, so nothing more was typed with it."""


class Found:
    def __init__(self, top, box, hidden, title, enabled=True):
        self.top, self.box, self.hidden, self.title = top, box, hidden, title
        self.enabled = enabled            # False: a modal dialog is in front of the window

    @property
    def inst_name(self):
        """ChemStation's instrument name, from the title "<InstName> (online): …"."""
        return self.title.split("(online)", 1)[0].strip()


def default_answers_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "ASAPLabs", "gc-agent", "cs-answers")


class CmdLine:
    def __init__(self, win=None, answers_dir=None, clock=time.time, sleep=time.sleep,
                 consent_fn=None, take_timeout_s=TAKE_TIMEOUT_S,
                 answer_timeout_s=ANSWER_TIMEOUT_S, cs_answers_dir=None, ask_total_s=None):
        self._win = win
        self.answers_dir = answers_dir or default_answers_dir()
        # the same folder as ChemStation names it (tests on another OS map it)
        self.cs_answers_dir = cs_answers_dir or self.answers_dir
        self.clock, self.sleep = clock, sleep
        self.consent_fn = consent_fn
        self.take_timeout_s, self.answer_timeout_s = take_timeout_s, answer_timeout_s
        self.ask_total_s = ask_total_s or ASK_TOTAL_S
        self._lock = threading.Lock()
        self._next_file = 0
        self._suspect = set()        # file numbers whose Open didn't make the file: never again
        self._pins = {}              # thread -> [top, box] inside same_window()

    @property
    def win(self):
        if self._win is None:
            self._win = RealWin32()
        return self._win

    # ── finding ───────────────────────────────────────────────────────────
    def find(self):
        try:
            win = self.win
        except NotWindows as exc:
            raise Unavailable(str(exc))
        tops = [h for h in win.top_windows() if win.visible(h) and win.exe(h) == EXE
                and "(online)" in win.title(h)]
        if not tops:
            raise Unavailable("ChemStation's online window isn't open")
        if len(tops) > 1:
            raise Unavailable("%d ChemStation online windows are open; expected one" % len(tops))
        top = tops[0]
        if win.iconic(top):
            raise Unavailable("ChemStation's window is minimized; restore it")
        _l, _t, right, bottom = win.rect(top)
        width = right - _l

        def in_strip(h):
            l, t, r, b = win.rect(h)
            return t > bottom - STRIP_PX and b <= bottom and (r - l) > min(WIDE_PX,
                                                                           WIDE_SHARE * width)
        edits = [h for h in win.children(top) if win.class_name(h).startswith(EDIT_PREFIX)
                 and in_strip(h)]
        shown = [h for h in edits if win.visible(h)]
        if len(shown) > 1:
            raise Unavailable("found %d boxes at the bottom of ChemStation's window; expected one"
                              % len(shown))
        if shown:
            return Found(top, shown[0], False, win.title(top), win.enabled(top))
        if len(edits) == 1:
            return Found(top, edits[0], True, win.title(top), win.enabled(top))
        raise Unavailable("ChemStation's command line isn't on: turn it on in ChemStation "
                          "(View, Command Line)")

    def status(self):
        """``("ok", None)`` or ``("not-found", why)``: the heartbeat's words."""
        try:
            self.find()
        except Unavailable as exc:
            return "not-found", exc.reason
        return "ok", None

    # ── sending ───────────────────────────────────────────────────────────
    @contextlib.contextmanager
    def same_window(self):
        """Commands typed inside go only to the window and box the first one
        found; another (ChemStation restarted, a second window) stops them
        with ``Unavailable``. Nested: the outer one counts."""
        me = threading.get_ident()
        if me in self._pins:
            yield
            return
        self._pins[me] = []
        try:
            yield
        finally:
            self._pins.pop(me, None)

    def _target(self):
        """The window and box to type into now (A2: before every command)."""
        found = self.find()
        if not found.enabled:
            raise Unavailable(DISABLED)
        pin = self._pins.get(threading.get_ident())
        if pin is not None:
            if not pin:
                pin.extend((found.top, found.box))
            elif (found.top, found.box) != tuple(pin):
                raise Unavailable(CHANGED)
        return found

    def send(self, cmd):
        with self._lock:
            self._deliver(cmd)

    def _check(self, cmd):
        if not cb.is_command(cmd) or not cb.allowed(cmd.text):
            raise Refused("not an allowlisted command")
        # review fix 8: consent is asked before every command, reads included, so turning
        # it off at the PC stops all typing after the command in hand
        if (cmd.changes or self.consent_fn is not None) and not (
                self.consent_fn is not None and self.consent_fn()):
            log.warning("not typing %s: %s", cmd.text, CONSENT_LOST)
            raise Refused(CONSENT_LOST)

    def _deliver(self, cmd):
        self._check(cmd)
        found = self._target()
        if found.hidden:
            self._type(found.box, cb.cmdline_on())
            found = self._target()
            if found.hidden:
                raise Unavailable("ChemStation's command line stayed off after CmdLine ON; turn "
                                  "it on in ChemStation (View, Command Line)")
        self._check(cmd)                     # consent again, right before it is typed
        self._type(found.box, cmd)

    def _type(self, box, cmd):
        win = self.win
        now = win.get_text(box, MSG_TIMEOUT_MS)
        if now is None:
            raise CmdError("ChemStation's command line did not answer")
        if now != "":
            raise Busy("someone is typing in ChemStation's command line")
        if not win.set_text(box, cmd.text, MSG_TIMEOUT_MS) or \
                win.get_text(box, MSG_TIMEOUT_MS) != cmd.text:
            win.set_text(box, "", MSG_TIMEOUT_MS)
            raise CmdError("ChemStation's command line did not take the text")
        log.info("command line: %s", cmd.text)
        win.post_enter(box)
        deadline = self.clock() + self.take_timeout_s
        while True:
            if win.get_text(box, MSG_TIMEOUT_MS) == "":
                return
            if self.clock() >= deadline:
                win.set_text(box, "", MSG_TIMEOUT_MS)
                log.warning("command line: ChemStation did not take %s within %d s; cleared it",
                            cmd.text, self.take_timeout_s)
                raise NotTaken("ChemStation did not take the command within %d s"
                               % self.take_timeout_s)
            self.sleep(POLL_S)

    # ── reading back through a file ───────────────────────────────────────
    def _file_number(self):
        free = [n for n in cb.FILE_NUMBERS if n not in self._suspect]
        if not free:
            raise FileInUse(ALL_IN_USE % (cb.FILE_NUMBERS[0], cb.FILE_NUMBERS[-1]))
        n = free[self._next_file % len(free)]
        self._next_file += 1
        return n

    def _appears(self, path, deadline):
        """True once ``path`` exists (ChemStation's Open made it), by ``deadline``."""
        while True:
            if os.path.exists(path):
                return True
            if self.clock() >= deadline:
                return False
            self.sleep(POLL_S)

    def _lines(self, n, exprs, per_line=False):
        """Pack ``exprs`` into Print # commands that fit the box: ``[(cmd, exprs)]``
        (``per_line``: one each, so one that fails loses only its own line)."""
        if per_line:
            return [(cb.print_line(n, i, [e]), [e]) for i, e in enumerate(exprs, 1)]
        out, cur = [], []
        for e in exprs:
            trial = cur + [e]
            try:
                cb.print_line(n, len(out) + 1, trial)
            except cb.BadArgument:
                if not cur:
                    raise
                out.append((cb.print_line(n, len(out) + 1, cur), cur))
                trial = [e]
            cur = trial
        if cur:
            out.append((cb.print_line(n, len(out) + 1, cur), cur))
        return out

    def ask(self, exprs, tolerant=False):
        """The values of ``exprs`` (cmdbuild expressions), as text, in order.
        ``tolerant``: one Print line each, and None for one ChemStation could
        not read (a column it lacks) instead of AnswerMissing."""
        exprs = list(exprs)
        if not exprs:
            return []
        nonce = secrets.token_hex(8)
        try:
            cs_path = cb.answer_file(self.cs_answers_dir, nonce)
        except cb.BadArgument as exc:
            raise Refused(str(exc))
        path = os.path.join(self.answers_dir, cb.ANSWER_NAME % nonce)
        with self._lock, self.same_window():
            n = self._file_number()
            lines = self._lines(n, exprs, per_line=tolerant)
            os.makedirs(self.answers_dir, exist_ok=True)
            if os.path.exists(path):
                raise Refused("an answer file with this name is already there; nothing was sent")
            deadline = self.clock() + self.ask_total_s      # review fix 8: a cap on the whole
            try:
                self._deliver(cb.open_file(cs_path, n))
                # round 3, A1: Print and Close only once the fresh file exists: it is the
                # agent's own #n then, never one of ChemStation's
                if not self._appears(path, min(deadline, self.clock() + OPEN_WAIT_S)):
                    self._suspect.add(n)
                    log.warning("command line: the answer file never appeared after Open #%d; "
                                "typing nothing more with #%d", n, n)
                    raise FileInUse(FILE_IN_USE % n)
                self._print_and_close(n, nonce, lines, deadline)
                text = self._wait_for(path, nonce, deadline)
            finally:
                _remove(path)
        return self._parse(text, lines, tolerant)

    def _print_and_close(self, n, nonce, lines, deadline):
        stopped = False
        try:
            for cmd, _e in lines:
                if self.clock() > deadline:
                    raise AnswerMissing("reading back took longer than %d s; stopped"
                                        % self.ask_total_s)
                try:
                    self._deliver(cmd)
                except (NotTaken, Busy, Refused, Unavailable):
                    raise
                except CmdError:
                    pass                         # a line that fails is named below
            self._deliver(cb.print_end(n, nonce))
        except (Refused, Unavailable):
            # consent off, a dialog, another window: nothing more is typed, the Close
            # neither; #n may stay open in ChemStation, so it is never used again
            stopped = True
            self._suspect.add(n)
            raise
        finally:
            if not stopped:
                try:
                    self._deliver(cb.close_file(n))
                except (Refused, Unavailable):
                    self._suspect.add(n)

    def _wait_for(self, path, nonce, cap=None):
        deadline = self.clock() + self.answer_timeout_s
        if cap is not None:
            deadline = min(deadline, max(cap, self.clock() + 1))
        end = "END %s" % nonce
        while True:
            try:
                with open(path, "rb") as fh:
                    text = fh.read().decode("cp1252", "replace")
            except OSError:
                text = ""
            if any(line.strip() == end for line in text.splitlines()):
                return text
            if self.clock() >= deadline:
                raise AnswerMissing("ChemStation did not write the answer within %d s"
                                    % self.answer_timeout_s)
            self.sleep(POLL_S)

    @staticmethod
    def _parse(text, lines, tolerant=False):
        got = {}
        for raw in text.splitlines():
            parts = [p.strip() for p in raw.split("\t")]
            tag = parts[0]
            if tag.startswith("L") and tag[1:].isdigit():
                got[int(tag[1:])] = parts[1:]
        out = []
        for i, (_cmd, exprs) in enumerate(lines, 1):
            vals = got.get(i)
            if (vals is None or len(vals) != len(exprs)) and tolerant:
                vals = [None] * len(exprs)
            elif vals is None or len(vals) != len(exprs):
                raise AnswerMissing("ChemStation could not read %s"
                                    % ", ".join(e.text for e in exprs))
            out.extend(vals)
        return out


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


# ── phase 0 on a GC PC (spec §27): python -m gc_agent.chemstation.cmdline ────
# The same steps the hub's Setup page sends as control requests (phase0.py,
# which holds the refusals both share); kept for diagnosis at the PC.
AT_PC = "--i-am-at-the-pc"
USAGE = """usage: python -m gc_agent.chemstation.cmdline OP [--i-am-at-the-pc] [options]
  --check              find ChemStation's window and its command line; sends nothing
  --read-table         read the sequence table back through a file; changes nothing, but
                       types many readback commands (Open, Print #, Close), so only while
                       ChemStation's log shows the GC idle
  --write-test-table   write the 2-line test table (vial 1 Blank, vial 2 the QC sample)
                       and read it back; runs nothing (needs --i-am-at-the-pc, an idle GC)
  --run-test           RunSequence on the test table (needs --i-am-at-the-pc, an idle GC,
                       vials loaded)
  --pause / --resume   PauseSequence / ResumeSequence on the running test table
  --stop               StopMethod (stops the run and the sequence), then puts the lab's
                       table back when the test table was running
  --restore-table      put the lab's table back (kept when the test table was written)
Writing the test table first keeps the lab's table in the agent's folder; nothing ever saves
a sequence file. options: --qc-name AF26  --method D2887.M  --instrument 1  --inst-name D7096"""
OPS_CLI = ("--check", "--read-table", "--write-test-table", "--run-test", "--pause", "--resume",
           "--stop", "--restore-table")
CHANGES = OPS_CLI[2:]


def _args(argv):
    ops = [a for a in argv if a in OPS_CLI]
    opts = {"--qc-name": "AF26", "--method": None, "--instrument": "1", "--inst-name": None}
    rest = [a for a in argv if a not in OPS_CLI and a != AT_PC]
    while rest:
        k = rest.pop(0)
        if k not in opts or not rest:
            return None
        opts[k] = rest.pop(0)
    if len(ops) != 1 or not opts["--instrument"].isdigit():
        return None
    return ops[0], AT_PC in argv, opts


def _log_state(log_path, instrument):
    from . import corelog
    path = log_path or corelog.log_path(int(instrument))
    st = corelog.LogState()
    try:
        for line in corelog.LogTail(path).start():
            st.feed(line)
    except OSError as exc:
        return None, "ChemStation's log can't be read (%s): %s" % (path, exc)
    return st, None


def _say_table(say, t):
    say("ChemStation: %s, ACQSTATUS$ %s, sequence on %s, method %s"
        % (t["inst_name"], t["acq_status"], t["sequence_on"], t["method"]))
    say("ChemStation's sequence table (_SEQUENCE[1] SeqTable1): %d rows" % t["count"])
    for i, row in enumerate(t["rows"], 1):
        say("  row %d: %s" % (i, ", ".join("%s=%s" % kv for kv in row.items())))
    say("Columns (TabColType): %s" % ", ".join("%s %s" % kv for kv in t["columns"].items()))
    for c in t["missing_columns"]:
        say("ChemStation's table has no %s column (the hub needs one)" % c)
    for c in t.get("uncopyable", []):
        say("Not read, and the lab's table can't be kept while it is there: %s" % c)


def main(argv=None, out=None, cmd_for=None, log_path=None, clock=time.time, sleep=time.sleep):
    import sys
    from datetime import datetime
    from . import phase0, seqtable
    out = out or sys.stdout
    say = lambda s: out.write(s + "\n")   # noqa: E731
    parsed = _args(list(sys.argv[1:] if argv is None else argv))
    if parsed is None:
        say(USAGE)
        return 2
    op, at_pc, opts = parsed
    if op in CHANGES and not at_pc:
        say("%s changes ChemStation: run it with %s, with someone at the GC." % (op, AT_PC))
        return 2
    consent = at_pc or op in ("--check", "--read-table")      # reads: the person runs it at the PC
    cl = (cmd_for or (lambda c: CmdLine(consent_fn=lambda: c, clock=clock, sleep=sleep)))(consent)
    try:
        found = cl.find()
    except Unavailable as exc:
        say("ChemStation's command line can't be used: %s. Nothing was sent." % exc.reason)
        return 1
    if op == "--check":
        state = "hidden (the agent turns it on with CmdLine ON)" if found.hidden else "on"
        say("Found ChemStation's command line in %r; it is %s." % (found.title.strip(), state))
        say("Nothing was sent to ChemStation.")
        return 0
    qc = opts["--qc-name"]

    def expected_inst():
        """The GC's ChemStation name: --inst-name, else ChemStation.ini's InstName for
        --instrument, else what ChemStation itself reports."""
        if opts["--inst-name"]:
            return opts["--inst-name"]
        from . import corelog
        return corelog.inst_name(int(opts["--instrument"])) or \
            cl.ask([cb.var("_InstName$")])[0].strip()
    try:
        st, why = _log_state(log_path, opts["--instrument"])
        if st is None:
            say(why + ". Nothing was sent.")
            return 1
        say("ChemStation's log: %s, sequence %s." % (
            st.acq_status or "no state yet",
            {1: "on", 0: "off"}.get(st.sequence_on, "not shown yet")))
        if op == "--read-table":
            # round 3, A3: a read types tens to hundreds of readback commands (Open,
            # Print #, Close): only while the log shows ChemStation idle
            if not phase0.idle(st):
                say(phase0.NOT_IDLE + ".")
                return 1
            t = phase0.read_table(cl)
            _say_table(say, t)
            say("Only read: nothing in ChemStation was changed.")
            return 1 if t["missing_columns"] or t.get("uncopyable") else 0
        if op == "--stop":
            test = st.sequence_on == 1 and phase0.is_test_table(cl, qc)
            cl.send(cb.stop_method())
            say("Typed StopMethod: the run and the sequence stop.")
            if not test:
                return 0
            deadline = clock() + 120
            while st is None or st.sequence_on == 1:
                if clock() >= deadline:
                    say("The log still shows the sequence on: run --restore-table when it is off.")
                    return 1
                sleep(2)
                st, _w = _log_state(log_path, opts["--instrument"])
            op = "--restore-table"
        if op == "--restore-table":
            if not phase0.idle(st):
                say(phase0.NOT_IDLE + ".")
                return 1
            n = phase0.restore(cl, expected_inst())
            say("Put the lab's table back: %d rows, read back and compared." % n)
            return 0
        if op in ("--write-test-table", "--run-test") and not phase0.idle(st):
            say(phase0.NOT_IDLE + ".")
            return 1
        if op == "--write-test-table":
            method = opts["--method"] or cl.ask([cb.var("_MethFile$")])[0].strip()
            _rows, kept = phase0.write_test(cl, qc, method, expected_inst(),
                                            stamp=datetime.fromtimestamp(clock()))
            say(kept)
            say("Wrote the test table and read it back: row 1 vial 1 Blank, row 2 vial 2 %s "
                "(method %s). Nothing was run, and no sequence file was saved." % (qc, method))
            say("--stop puts the lab's table back after the test; --restore-table does it now.")
            return 0
        if not phase0.is_test_table(cl, qc):
            say("ChemStation's table isn't the test table: run --write-test-table first. "
                "Nothing was sent.")
            return 1
        if op == "--run-test":
            seqtable.check_second_table(cl)
            seqtable.check_ready(cl, expected_inst())
            names = phase0.fresh_test_files(cl, datetime.fromtimestamp(clock()))   # B8
            say("New data-file names for this run: %s." % ", ".join(names))
            seqtable.check_ready(cl, expected_inst())                # again, right before
            cl.send(cb.run_sequence())
            deadline = clock() + 60
            while True:
                st, _w = _log_state(log_path, opts["--instrument"])
                if st is not None and st.sequence_on == 1 or clock() >= deadline:
                    break
                sleep(2)
            on = st is not None and st.sequence_on == 1
            say("Typed RunSequence; the log shows the sequence %s." % ("on" if on else "not on yet"))
            say("Next: --pause while vial 1 runs (ChemStation stops after it), then --resume, "
                "then --stop.")
            return 0 if on else 1
        if st.sequence_on != 1:
            say("No sequence is on in ChemStation's log: nothing to %s. Nothing was sent."
                % op[2:])
            return 1
        cl.send(cb.pause_sequence() if op == "--pause" else cb.resume_sequence())
        say("Typed %s." % ("PauseSequence: ChemStation stops after the run in progress"
                           if op == "--pause" else "ResumeSequence"))
        return 0
    except (CmdError, seqtable.TableError, phase0.Refusal) as exc:
        say("Stopped: %s." % exc.reason)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
