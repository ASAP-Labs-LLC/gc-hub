"""The GC Hub macro as the agent's transport (v9.5, spec §28). Stdlib only,
Python 3.9. No DDE, no window messages: the agent and ``gchub.mac`` (running
inside ChemStation, in its own command processor GCHUB) talk only through
files in a mailbox folder.

``MacroLink`` has the surface v9.4's command line had (``CmdLine``, gone in
v9.5), so ``seqtable``, ``phase0`` and ``seqrunner`` run on it unchanged,
and raises ``cmderrors``' exceptions:

* ``send(cmd)``: one ``cmdbuild`` command in one command file;
* ``ask(exprs, tolerant)``: the values, one ``Q`` line each, up to
  ``MAX_LINES`` a file;
* ``same_window()``: a harmless context (there is no window);
* ``find()``: what the heartbeat says (``inst_name`` from ``_InstName$``;
  ``enabled`` is always true: no window is looked at);
* ``status()``: ``("ok", None)`` while the heartbeat is under ``FRESH_S``
  old, else ``("not-running", why)``.

Before every command file, the macro must be running (else ``Unavailable``,
"the GC Hub macro isn't running in ChemStation (…)") and only then consent
is asked (else ``Refused``, "Allow remote control is off at this PC
(tray)"): the second is never said when the first is true. A file is
written whole and renamed (``cmd-N.tmp`` → ``cmd-N.txt``); one the macro
doesn't claim within ``PICKUP_S`` is taken back (renamed ``.gone``: it then
never runs, ``Unavailable``); one claimed but not answered in time is
``NotTaken`` (it may have run: ChemStation's log decides). ``carried`` is the
macro's own line check, so a line it would refuse is never written.

The macro never deletes a file as it runs (phase 0 on GC-2: ChemStation shows
every ``Delete`` on its message line, even with ``DONTASK``). It writes its
heartbeat in place (its last line ``END``: one read without it is read again
after ``HB_RETRY_S``), renames a claim ``.run`` → ``.done``, sets stale files
aside as ``.gone``/``.lost`` and acts on ``stop.txt`` by renaming it
``stop.done``. The agent clears those: ``.done``, ``.gone``, ``stop.done`` and
every answer it read, and never reuses a number whose files are still there."""
from __future__ import annotations

import contextlib
import logging
import os
import re
import secrets
import sys
import threading
import time

from . import cmdbuild as cb
from .cmderrors import CONSENT_OFF, AnswerMissing, Busy, CmdError, NotTaken, Refused, Unavailable

log = logging.getLogger("gc_agent.chemstation.macrolink")

PROTOCOL = 1
FRESH_S = 15.0               # a heartbeat older than this: the macro isn't running
PICKUP_S = 10.0              # the macro claims a file within this (it polls every 2 s)
ANSWER_TIMEOUT_S = 45.0      # after the claim (CP mode waits up to 30 s in the macro)
ASK_TOTAL_S = 120.0          # a whole readback, every file
POLL_S = 0.05
MAX_LINES = 100              # a file; the macro takes up to 500, but checks cost statements:
STATEMENT_BUDGET = 20000     # ...a full readback file is at most this many (both passes)
PER_LINE_S = 0.25            # the answer wait grows with the lines (a slow ChemStation)
PER_C_S = 3.0                # ...and with each command (CPMAIN: CP's no-op, then its run)
BATCH_C = 20                 # commands to a file (GC-2's restore: one a file, 16.7 min for 60
                             # rows); the macro skips every line after one that failed
ORPHAN_S = 30.0              # an unclaimed cmd file this old has no writer waiting: taken back
MAX_TEXT = 200               # "0001 Q " + the text: at most 207, so the macro's readback
                             # string (26 more) stays under 255 characters
MODES = {"direct": "DIRECT", "cp": "CPMAIN"}
LEFTOVER_S = 600.0           # leftovers older than this are cleared when a link starts
HB_RETRY_S = 0.2             # a heartbeat caught mid-write (no END line) is read again after this
HB_TRIES = 3                 # ...at most this many reads in all (an unreadable one too)
GONE_KEEP_S = 60.0           # a .gone file outside a round trip is kept this long (a waiter)
LOCK_NAME = "agent.lock"     # one writer at a time across processes (the agent, the phase-0 tool)
LATE_WAIT_S = 60.0           # a claimed file unanswered in time: its answer is awaited this much more
LATE_POLL_S = 0.25
WINDOW_RECHECK_S = 1.0       # a window that blocks is read again this much later
REBEAT_S = 10.0              # after a stall: how long the macro gets to beat again (it beats
                             # every 2 s once back in its loop) before the next file
LOCK_WAIT_S = 200.0          # the longest one command file takes (pickup + a full batch's
                             # answer + the late wait), and a margin
# phase 0 decides (GC-2 writes UTF-16 LE; whether its Input # reads ANSI isn't known)
CMD_ENCODINGS = ("utf-16-le", "ansi")


def decode(data):
    """A mailbox file's text, whatever ChemStation wrote it in. GC-2 (B.04.03
    SP1) writes UTF-16 LE with a BOM; an ANSI file reads as cp1252."""
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", "replace")
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", "replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    odd = data[1::2]
    if odd and odd.count(0) * 2 >= len(odd):              # no BOM, but NULs in the odd bytes
        return data.decode("utf-16-le", "replace")
    return data.decode("cp1252", "replace")


def _try_lock(fh):
    """An exclusive, non-blocking lock on an open file (released when it closes,
    or when the process ends)."""
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fh):
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def read_shared(path):
    """A file's bytes, opened so its writer can still rename or delete it meanwhile (the
    review of 25a9af7: Python's open() shares no delete access on Windows, so the
    macro's Rename of a half-written answer the agent was reading would fail and stop
    its loop). Windows: CreateFileW with FILE_SHARE_READ|WRITE|DELETE; else open()."""
    if sys.platform != "win32":
        with open(path, "rb") as fh:
            return fh.read()
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                             ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    generic_read, share_all, open_existing = 0x80000000, 0x1 | 0x2 | 0x4, 3
    h = k32.CreateFileW(path, generic_read, share_all, None, open_existing, 0x80, None)
    if h in (None, ctypes.c_void_p(-1).value):
        raise OSError(ctypes.get_last_error(), "the file couldn't be opened", path)
    try:
        out, buf, got = [], ctypes.create_string_buffer(65536), wintypes.DWORD()
        while True:
            if not k32.ReadFile(h, buf, len(buf), ctypes.byref(got), None):
                raise OSError(ctypes.get_last_error(), "the file couldn't be read", path)
            if got.value == 0:
                return b"".join(out)
            out.append(buf.raw[:got.value])
    finally:
        k32.CloseHandle(h)


def _status_error(text, st):
    """None when a command's status is OK, else the error ``send`` raises for it."""
    if not st:
        return NotTaken("the GC Hub macro's answer has no line for %s" % text)
    if st[0] == "OK":
        return None
    if st[0] == "ERR":
        return CmdError("ChemStation reported an error for %s: %s"
                        % (text, (st[2] if len(st) > 2 else "").strip() or "no message"))
    if st[0] == "WITHDRAWN":
        return Busy("ChemStation's own processor (CP) hadn't started %s after 30 s, so the "
                    "macro withdrew it: it never runs" % text)
    if st[0] == "RUNNING":
        return NotTaken("ChemStation's own processor (CP) started %s in time and it was still "
                        "running after 30 s; it goes on (ChemStation's log decides)" % text)
    if st[0] == "BUSY":
        return Busy("%s; %s was not sent" % (CP_BUSY, text))
    if st[0] == "SKIPPED":
        return Refused("the GC Hub macro skipped %s (a command before it in its file failed); "
                       "it never ran" % text)
    return Refused("the GC Hub macro refused %s (%s); nothing was run" % (text, st[0]))


def _age(s):
    return "missing" if s is None else "%.1f s old" % s


def _no_answer_words(f, used):
    """One line for a claimed file the macro didn't answer in time."""
    got = {"none": "no answer file yet",
           "unreadable": "an answer file that couldn't be read (in use)"}.get(
        f["answer_file"], "%d line(s) answered, the last %s" % (f["s_lines"], f["last_tag"])
        if f["s_lines"] else "an answer file with no line answered yet")
    words = ("the GC Hub macro took command file %s but didn't answer within %d s (then: its "
             "heartbeat %s, %s)" % (f["seq"], f["waited"], _age(f["hb_age"]), got))
    late = f["late_answer"]
    if late is not None:
        status = ", ".join("%s %s" % (tag, st[0]) for tag, st in sorted(late.status.items()))
        words += "; it answered %d s late%s" % (f["late_s"], " (%s)" % status if status and
                                                 len(late.status) <= 3 else "")
        if used:
            words += ", and its values were used"
    elif f.get("set_aside"):
        words += "; the macro started again and set it aside"
    else:
        words += "; no answer in %d s more (heartbeat then %s)" % (f["late_waited"],
                                                                  _age(f["hb_age_after"]))
    return words


def answer_wait(lines):
    """Seconds to wait for an answer once the macro claimed a file of ``lines``."""
    return ANSWER_TIMEOUT_S + PER_LINE_S * lines
NOT_RUNNING = "the GC Hub macro isn't running in ChemStation (%s)"
HB_NAME, STOPPED, STOP, STOP_DONE = "heartbeat.txt", "stopped.txt", "stop.txt", "stop.done"
# ChemStation writes its file names in capitals (GC-2: HEARTBEAT.TXT): every name is
# matched without regard to case
SEQ_RE = re.compile(r"(?:cmd|ans)-(\d{6})\.(?:txt|tmp|run|done|gone|lost|why)\Z", re.I)
CMD_EXTS = (".txt", ".tmp", ".run", ".done", ".gone", ".lost", ".why")
STOP_DONES = ("stop.done", "stop-pc.done", "stop-close.done")
HALF_WRITTEN = ("its heartbeat file was only half written, %d times %d ms apart (ChemStation may "
                "be stuck writing it)" % (HB_TRIES, int(HB_RETRY_S * 1000)))
UNREADABLE = ("its heartbeat file couldn't be read (another program, an antivirus perhaps, had it "
              "open: %s)")

# the macro's own line check (gchub.mac GCHubLineWhy$, GCHubCWhy$, GCHubQWhy$)
C_EXACT = ("RunSequence", "PauseSequence", "ResumeSequence", "StopMethod",
           'DelTabRow _SEQUENCE[1], "SeqTable1", -1', 'InsTabRow _SEQUENCE[1], "SeqTable1"')
C_STARTS = ('SetTabVal _SEQUENCE[1], "SeqTable1", ', 'SetTabText _SEQUENCE[1], "SeqTable1", ')
# (GC-2's B0: a comparison is read through the macro's GCHubEq, never as "(a = b)")
Q_EXACT = tuple(cb.READ_VARIABLES) + ("GCHubEq(1, 1)", "GCHubEq(1, 2)", "1")
Q_STARTS = ("TabHdrVal(_SEQUENCE[1], ", 'TabVal(_SEQUENCE[1], "SeqTable1", ',
            'TabText$(_SEQUENCE[1], "SeqTable1", ', 'TabColName$(_SEQUENCE[1], "SeqTable1", ',
            'TabColType(_SEQUENCE[1], "SeqTable1", ',
            'GCHubEq(TabVal(_SEQUENCE[1], "SeqTable1", ')
C_OUTSIDE = set("0123456789 ,-.")
Q_OUTSIDE = set("0123456789 ,-.)")
INSIDE = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 _.,/()#+%&-")
NEVER = {";": "a ';' (a statement separator)", ":": "a ':' (a label mark)",
         "!": "a '!' (a comment mark)"}


def _rest_ok(rest, outside):
    if not rest:
        return False
    quoted = False
    for ch in rest:
        if ch == '"':
            quoted = not quoted
        elif ch not in (INSIDE if quoted else outside):
            return False
    return not quoted


def carried(kind, text):
    """None when the macro runs this ``Q`` (readback) or ``C`` (command) line,
    else why not: the macro's own check, done before anything is written."""
    if not isinstance(text, str) or not 0 < len(text) <= MAX_TEXT or any(
            not (" " <= ch <= "~") for ch in text):
        return "a line the GC Hub macro can't take"
    for ch, words in NEVER.items():
        if ch in text:
            return "the GC Hub macro never runs a line with %s" % words
    if kind == "P":
        return None if text == "CPIDLE" else "not a probe the GC Hub macro runs"
    exact, starts, outside = ((C_EXACT, C_STARTS, C_OUTSIDE) if kind == "C" else
                              (Q_EXACT, Q_STARTS, Q_OUTSIDE) if kind == "Q" else (None,) * 3)
    if exact is None:
        return "a line is neither P, Q nor C"
    if text in exact or any(text.startswith(s) and _rest_ok(text[len(s):], outside)
                            for s in starts):
        if kind == "C" and '"DataFile' in text and ("/" in text or "\\" in text or ".." in text):
            return "a data-file name with a folder in it"
        return None
    return ("not a command the GC Hub macro runs" if kind == "C"
            else "not a value the GC Hub macro reads")


def default_mailbox(env=None):
    env = os.environ if env is None else env
    base = env.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "ASAPLabs", "gc-agent", "cs-mailbox")


class Heartbeat:
    """The macro's heartbeat file: its age (s, from the file's time) and fields."""

    FIELDS = ("tag", "protocol", "kind", "counter", "cs_time", "cp", "inst_name", "deadline",
              "cps", "mode", "version", "offline", "skew", "caps")

    def __init__(self, age, text, mtime, unreadable=None):
        self.age, self.mtime = age, mtime
        self.unreadable = unreadable      # why it couldn't be read (an OS error), else None
        lines = [ln.rstrip("\r") for ln in text.split("\n")]
        # written in place: whole only once its END line is there
        self.complete = len(lines) >= 2 and "END" in [ln.strip() for ln in lines[1:]]
        parts = (lines[0] if lines else "").split("\t")
        self.ok = len(parts) >= 3 and parts[0] == "GCHUB-HB"
        vals = dict(zip(self.FIELDS, parts))
        self.protocol = vals.get("protocol", "")
        self.kind = vals.get("kind", "")
        self.counter = _num(vals.get("counter"))
        self.cs_time = _num(vals.get("cs_time"))
        self.cp = vals.get("cp", "")
        self.inst_name = vals.get("inst_name", "")
        self.deadline = _num(vals.get("deadline"))
        self.cps = [c for c in vals.get("cps", "").split(",") if c]
        self.mode = vals.get("mode", "")
        self.version = vals.get("version", "")
        self.offline = _num(vals.get("offline"))    # _Offline: 0 is the online session
        # Time() less FileStat TIME of the heartbeat it last wrote, measured by the macro
        self.skew = _num(vals.get("skew"))
        # what the running macro does that an older one may not (the review of 25a9af7: a
        # 6d0b69f macro, still loaded until ChemStation restarts, says nothing): "skip"
        self.caps = [c for c in vals.get("caps", "").split(",") if c]


def _num(raw):
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


class NoAnswer(NotTaken):
    """GC-2's A10 (6d0b69f): a claimed file went unanswered in time, cause unknown.
    ``facts``: the wait, the heartbeat's age then, how far the macro got (the
    half-written answer's S lines and last tag), and whether its answer came late
    (``late_s``, ``late_answer``) or not at all, with the heartbeat's age then."""

    def __init__(self, reason, facts):
        super().__init__(reason)
        self.facts = facts
        self.tags = []


class NoSkip(Refused):
    """A file of several commands for a macro whose heartbeat (the one judged under
    agent.lock) doesn't say "skip": nothing was written (the re-review of a07ae33)."""


NO_SKIP = ("the GC Hub macro running doesn't skip the commands after a failed one (an older "
           "macro, loaded until ChemStation restarts): one command a file; nothing was sent")


CP_BUSY = ("ChemStation's own processor (CP) didn't answer within 3 s: a dialog may be open, or "
           "something is running in it")


class MacroFound:
    """``find()``'s answer: what the heartbeat says (no window is looked at),
    and ``enabled``: ChemStation's own processor ran a no-op within 3 s
    (review A1: no dialog in it, nothing running in it)."""

    hidden = False

    def __init__(self, hb, enabled=True):
        self.enabled = enabled
        self.busy_why = None if enabled else CP_BUSY
        self.inst_name = hb.inst_name.strip()
        self.title = "%s (GC Hub macro)" % self.inst_name
        self.kind, self.cp, self.mode, self.counter = hb.kind, hb.cp, hb.mode, hb.counter
        self.age, self.version = hb.age, hb.version


class _Answer:
    def __init__(self):
        self.mode = None
        self.refused = None       # (tag, why)
        self.status = {}          # tag -> [status, ...]
        self.values = {}          # tag -> text


class MacroLink:
    def __init__(self, mailbox=None, consent_fn=None, clock=time.time, sleep=time.sleep,
                 mode="direct", fresh_s=FRESH_S, pickup_s=PICKUP_S,
                 answer_timeout_s=ANSWER_TIMEOUT_S, ask_total_s=ASK_TOTAL_S, answers_dir=None,
                 on_sent=None, cp_guard=True, cmd_encoding="utf-16-le", windows_fn=None,
                 focus_fn=None):
        if mode not in MODES:
            raise ValueError("mode is one of %s" % ", ".join(MODES))
        if cmd_encoding not in CMD_ENCODINGS:
            raise ValueError("cmd_encoding is one of %s" % ", ".join(CMD_ENCODINGS))
        self.cmd_encoding = cmd_encoding
        self.mailbox = mailbox or default_mailbox()
        # phase0 keeps the lab's tables beside this folder (cs-table-backups)
        self.answers_dir = answers_dir or self.mailbox
        self.consent_fn = consent_fn
        self.clock, self.sleep = clock, sleep
        self.mode = mode
        self.fresh_s, self.pickup_s = fresh_s, pickup_s
        self.answer_timeout_s, self.ask_total_s = answer_timeout_s, ask_total_s
        self.on_sent = on_sent
        # stage 2: a setting phase 0 decides (the safe default on): find() asks
        # ChemStation's own processor to run a no-op (the dialog guard)
        self.cp_guard = cp_guard
        # GC-2 on 6d0b69f (finding 6): ChemStation's top-level windows, read only (None:
        # cswindows.chemstation_windows, looked up when used)
        self.windows_fn = windows_fn
        # v10.2.1: optional Win32 focus hook (None: cswindows.focus_hwnd on Windows)
        self.focus_fn = focus_fn
        self._last_focus = None
        self._lock = threading.Lock()
        self.in_flight = None        # after a wait stopped: "taken-back" (never runs) or "claimed"
        self.late_wait_s = LATE_WAIT_S
        self._facts = None           # the last file's timeout facts, for its record
        self._judged = None          # the heartbeat status() last judged "ok"
        # v9.5.1: a step's progress while it runs (Ryan on GC-2: a spinner for minutes looked
        # like an error). ``progress(text)``: said as each command file comes back, inside
        # a ``phase``; best effort, never relied on
        self.progress = None
        self._phases = []
        self._stall_s = 0.0          # ...and the seconds its stall took (a late answer used)
        self._retry_of = None        # a read sent again: the number it replaces
        self.last_seq = self._tidy()

    # ── the mailbox ───────────────────────────────────────────────────────
    def _path(self, name):
        return os.path.join(self.mailbox, name)

    def _names(self):
        """The mailbox's files by lower-case name -> the name on disk."""
        try:
            return {n.lower(): n for n in os.listdir(self.mailbox)}
        except OSError:
            return {}

    def _actual(self, name, names=None):
        """The path of ``name`` as it is on disk (any case), or None."""
        found = (self._names() if names is None else names).get(name.lower())
        return self._path(found) if found is not None else None

    def _encode_cmd(self, lines):
        """A command file's bytes: UTF-16 LE with a BOM, as ChemStation writes
        its own files (GC-2), or ANSI (``cmd_encoding``: phase 0 decides)."""
        text = "".join(ln + "\r\n" for ln in lines)
        if self.cmd_encoding == "ansi":
            return text.encode("ascii")
        return b"\xff\xfe" + text.encode("utf-16-le")

    def stop(self):
        """Ask the loop to end at its next pass (the stop file); the path written."""
        path = self._path(STOP)
        with open(path, "wb") as fh:
            fh.write(self._encode_cmd(["stop"]))
        return path

    @contextlib.contextmanager
    def _one_writer(self):
        """One command file at a time across processes (the agent and the phase-0
        tool on the same PC): an exclusive lock on ``agent.lock`` in the mailbox,
        held for the whole round trip. Unavailable after ``LOCK_WAIT_S``, or when
        the lock file can't be opened (an antivirus holding it, the folder gone):
        the logic catches CmdError, never an OSError (the re-review)."""
        try:
            fh = open(self._path(LOCK_NAME), "a+b")
        except OSError as exc:
            raise Unavailable("the GC Hub macro's mailbox can't be used (%s: %s); nothing was "
                              "sent" % (LOCK_NAME, exc.strerror or exc))
        try:
            deadline = self.clock() + LOCK_WAIT_S
            while not _try_lock(fh):
                if self.clock() >= deadline:
                    raise Unavailable("another program on this PC (the agent or the phase-0 tool) "
                                      "has been sending to the GC Hub macro for %d s; nothing was "
                                      "sent" % LOCK_WAIT_S)
                self.sleep(POLL_S * 4)
            try:
                yield
            finally:
                _unlock(fh)
        finally:
            fh.close()

    def _tidy(self):
        """The highest file number in the mailbox. An unclaimed command file
        older than ``ORPHAN_S`` has no writer waiting (a live one takes its file
        back after ``PICKUP_S``): it is taken back (``.gone``), never run.
        Leftovers nobody waits for any more (taken back, unread answers,
        half-written files) older than ``LEFTOVER_S`` are removed. A claimed
        ``.run`` is the macro's: never touched."""
        top = 0
        try:
            names = os.listdir(self.mailbox)
        except OSError:
            return 0
        now = self.clock()
        for n in names:
            m = SEQ_RE.match(n)
            if not m:
                continue
            top = max(top, int(m.group(1)))
            low = n.lower()
            if low.endswith(".run"):
                continue
            if low.startswith("cmd-") and low.endswith(".txt"):
                try:
                    if now - os.stat(self._path(n)).st_mtime > ORPHAN_S:
                        os.rename(self._path(n), self._path(n[:-4] + ".gone"))
                        log.warning("GC Hub macro: took back an orphan command file %s", n)
                except OSError:
                    pass
                continue
            if low.startswith("ans-") or low.endswith((".tmp", ".lost", ".why")):
                try:
                    if now - os.stat(self._path(n)).st_mtime > LEFTOVER_S:
                        os.remove(self._path(n))
                except OSError:
                    pass
        self._clear(names)
        return top

    def _clear(self, names=None, gone_after=None):
        """Remove what the macro renamed for the agent to clear (it never
        deletes, phase 0 on GC-2): claims it finished (``.done``), files set
        aside (``.gone``) and a stop it acted on (``stop.done``,
        ``stop-pc.done``, ``stop-close.done``). ``gone_after``: only a
        ``.gone`` at least this old (a sender in another process may still be
        waiting on a fresh one; under the lock, none is)."""
        if names is None:
            try:
                names = os.listdir(self.mailbox)
            except OSError:
                return
        now = self.clock()
        for n in names:
            low = n.lower()
            if low in STOP_DONES or (SEQ_RE.match(n) and low.endswith((".done", ".gone"))):
                try:
                    if gone_after is not None and low.endswith(".gone") and \
                            now - os.stat(self._path(n)).st_mtime < gone_after:
                        continue
                    os.remove(self._path(n))
                except OSError:
                    pass

    def clear_renamed(self):
        """The bridge's regular read: clear what the macro renamed, also while
        nothing is sent (re-review: else each ChemStation close left
        stop-close.done, and the next start's one Delete flashed on the message
        line). Files only; fresh ``.gone`` files wait ``GONE_KEEP_S``."""
        self._clear(gone_after=GONE_KEEP_S)

    def heartbeat(self):
        """The heartbeat (``Heartbeat``) or None (no heartbeat file). The macro
        writes it in place, in UTF-16 LE (GC-2), its name in capitals, so a
        read may catch it half written (no ``END`` line) or held by another
        program (an OS error): it is read again after ``HB_RETRY_S``,
        ``HB_TRIES`` times in all, before it is judged; its age is always the
        file's time. A file that is there is never taken for one that isn't."""
        hb = None
        for i in range(HB_TRIES):
            if i:
                self.sleep(HB_RETRY_S)
            hb = self._read_heartbeat()
            if hb is None or (hb.complete and hb.unreadable is None):
                return hb
        return hb

    def _read_heartbeat(self):
        p = self._actual(HB_NAME)
        if p is None:
            return None
        try:
            st = os.stat(p)
        except FileNotFoundError:
            return None
        except OSError as exc:
            return Heartbeat(0.0, "", None, unreadable=str(exc))
        try:
            with open(p, "rb") as fh:
                text = decode(fh.read(4096))
        except FileNotFoundError:
            return None
        except OSError as exc:
            return Heartbeat(self.clock() - st.st_mtime, "", st.st_mtime, unreadable=str(exc))
        return Heartbeat(self.clock() - st.st_mtime, text, st.st_mtime)

    def stopped(self):
        """``(why, when)`` from the macro's stopped.txt, or None."""
        p = self._actual(STOPPED)
        if p is None:
            return None
        try:
            with open(p, "rb") as fh:
                first = decode(fh.read(4096)).split("\n")[0]
            parts = first.rstrip("\r").split("\t")
            mtime = os.stat(p).st_mtime
        except OSError:
            return None
        if len(parts) < 3 or parts[0] != "GCHUB-STOPPED":
            return None
        return parts[2], mtime

    # ── the command line's surface ────────────────────────────────────────
    def status(self):
        self._judged = None
        hb = self.heartbeat()
        stop = self.stopped()
        if hb is not None and hb.unreadable is not None:
            return "not-running", UNREADABLE % hb.unreadable
        if hb is not None and stop is not None and stop[1] >= hb.mtime:
            hb = None
        if hb is None:
            if stop is not None:
                ago = max(0, int((self.clock() - stop[1]) // 60))
                return "not-running", "it stopped: %s, %d min ago" % (stop[0], ago)
            return "not-running", ("no heartbeat in %s: it was never started in ChemStation, or "
                                   "ChemStation was closed" % self.mailbox)
        if not hb.complete:
            return "not-running", HALF_WRITTEN
        if not hb.ok or hb.protocol != str(PROTOCOL):
            return "not-running", ("its heartbeat isn't protocol %d (install the GC Hub macro "
                                   "again and restart ChemStation)" % PROTOCOL)
        if hb.offline is None:
            return "not-running", ("its heartbeat doesn't say it runs in ChemStation's online "
                                   "session (install the GC Hub macro again)")
        if hb.offline != 0:
            return "not-running", ("it runs in an offline ChemStation session, which has no "
                                   "instrument")
        if hb.age > self.fresh_s:
            return "not-running", ("no heartbeat for %d s: ChemStation may be busy or closed, or "
                                   "the macro stopped" % hb.age)
        self._judged = hb                # the heartbeat this verdict was made on
        return "ok", None

    def find(self):
        state, why = self.status()
        if state != "ok":
            raise Unavailable(NOT_RUNNING % why)
        if not self.cp_guard:
            return MacroFound(self.heartbeat(), enabled=True)
        try:
            idle = self.cp_idle()
        except Refused as exc:
            raise Unavailable(exc.reason)
        return MacroFound(self.heartbeat(), enabled=idle)

    def ensure_focus(self):
        """Bring ChemStation's online main window to the front before operating
        on ChemStation (v10.2.1). Safe no-op on non-Windows or when tests inject
        ``windows_fn`` without a ``focus_fn``."""
        from . import cswindows
        if self.focus_fn is None and (self.windows_fn is not None or sys.platform != "win32"):
            return {"status": "skipped", "changed": False, "detail": None}
        res = cswindows.bring_to_front(windows_fn=self.windows_fn, focus_fn=self.focus_fn,
                                       sleep_fn=self.sleep)
        self._last_focus = res
        if res.get("changed"):
            log.info("GC Hub macro: brought ChemStation to the front")
        elif res.get("status") in ("minimized", "not_foreground"):
            log.warning("GC Hub macro: %s", res.get("detail") or res["status"])
        return res

    def window_why(self, recheck=True):
        """None when ChemStation shows only its online main window, enabled; else why
        not, naming the window (``cswindows.blocking``). A list that can't be read is
        a reason too: before a write or a run, unknown is not ready."""
        from . import cswindows
        fn = self.windows_fn or cswindows.chemstation_windows
        why = None
        for attempt in (1, 2):
            try:
                why = cswindows.blocking(fn())
            except OSError as exc:
                return "ChemStation's windows couldn't be listed (%s)" % (
                    getattr(exc, "strerror", None) or exc)
            if why is None:
                return None
            if attempt == 1 and not recheck:
                return why
            if attempt == 1:
                # the review of 25a9af7: a window that comes and goes (a flicker as one
                # closes) never refuses; one still there a second later does
                self.sleep(WINDOW_RECHECK_S)
        return why

    @contextlib.contextmanager
    def phase(self, words, unit, total, per=1):
        """While in it, each command file that comes back says how far it is: "<words>:
        row 23 of 60" (``unit`` "row") or "<words>: 20 of 45 commands" ("command");
        ``per``: lines or commands to one unit (a row's cells)."""
        ph = {"words": words, "unit": unit, "total": max(0, int(total)),
              "per": max(1, int(per)), "items": 0}
        self._phases.append(ph)
        try:
            yield ph
        finally:
            self._phases.remove(ph)

    def _advance(self, items):
        """``items`` more lines or commands came back: the innermost phase says so."""
        if not self._phases:
            return
        ph = self._phases[-1]
        ph["items"] += items
        done = min(ph["total"], ph["items"] // ph["per"])
        rows_of = ph.get("rows_of")
        if rows_of:              # commands row by row: a row once its last command is in
            k = min(ph["items"], len(rows_of))
            done = rows_of[k - 1] - (1 if k < len(rows_of) and rows_of[k] == rows_of[k - 1]
                                     else 0) if k else 0
        if ph["unit"] == "row":
            text = "%s: row %d of %d" % (ph["words"], done, ph["total"])
        else:
            text = "%s: %d of %d %ss" % (ph["words"], done, ph["total"], ph["unit"])
        if self.progress is not None:
            try:
                self.progress(text)
            except Exception:                    # a report never stops the step
                log.exception("progress report failed")

    def alive(self):
        """What the heartbeat says, without asking ChemStation's own processor (CP)
        anything: for whoever only needs the macro running. A read never touches CP
        (GC-2's A10: a typed line vanished during a read); writes and runs check CP
        themselves, right before (``find()`` in seqtable.check_ready)."""
        state, why = self.status()
        if state != "ok":
            raise Unavailable(NOT_RUNNING % why)
        return MacroFound(self.heartbeat(), enabled=True)

    def cp_idle(self):
        """True when ChemStation's own processor (CP) ran a no-op within 3 s."""
        ans, _tags = self._roundtrip([("P", "CPIDLE")], False)
        return (ans.status.get("0001") or ["?"])[0] == "OK"

    @contextlib.contextmanager
    def same_window(self):
        """No window: commands always go to the one mailbox."""
        yield

    def carries(self, cmd):
        """None when the macro runs this command, else why not."""
        if not cb.is_command(cmd) or not cb.allowed(cmd.text):
            return "not an allowlisted command"
        return carried("C", cmd.text)

    def _focus_busy_error(self, err, what):
        """Upgrade a generic Busy error to a focus error when the preceding
        ``ensure_focus`` saw ChemStation couldn't be brought to the front."""
        if isinstance(err, Busy) and isinstance(self._last_focus, dict) \
                and self._last_focus.get("status") == "not_foreground":
            return Busy("ChemStation is not in focus on the GC PC and didn't answer: click "
                        "ChemStation on the GC PC to bring it to the front, then retry; "
                        "%s was not sent" % what)
        return err

    def send(self, cmd):
        why = self.carries(cmd) if cb.is_command(cmd) else "not an allowlisted command"
        if why:
            raise Refused(why)
        ans, _lines = self._roundtrip([("C", cmd.text)], cmd.changes)
        err = _status_error(cmd.text, ans.status.get("0001"))
        if err is not None:
            raise self._focus_busy_error(err, cmd.text)

    def send_many(self, cmds):
        """Commands in order, up to ``BATCH_C`` to a command file (GC-2's restore: one a
        file took 16.7 min for 60 rows). The macro skips every line after one that
        wasn't OK (SKIPPED); the first that isn't OK stops here, as ``send`` would, its
        words saying how many ran before it, were skipped after it, and weren't sent."""
        cmds = list(cmds)
        for c in cmds:
            why = self.carries(c) if cb.is_command(c) else "not an allowlisted command"
            if why:
                raise Refused(why)
        done, at, one = 0, 0, False
        while at < len(cmds):
            # several to a file only for a macro that skips the rest after a failure (its
            # heartbeat says "skip"); an older one runs on, so it gets one a file. This read
            # only sizes the file: the heartbeat judged under agent.lock decides (NoSkip)
            hb = self.heartbeat()
            size = BATCH_C if not one and hb is not None and "skip" in hb.caps else 1
            chunk = cmds[at:at + size]
            try:
                ans, tags = self._roundtrip([("C", c.text) for c in chunk],
                                            any(c.changes for c in chunk))
            except NoSkip:
                one = True                       # the macro changed under it: one a file
                continue
            except CmdError as exc:
                if done:
                    exc.reason = "%s (%d commands ran in earlier files)" % (exc.reason, done)
                    exc.args = (exc.reason,)
                raise
            for i, (tag, c) in enumerate(zip(tags, chunk)):
                err = _status_error(c.text, ans.status.get(tag))
                if err is None:
                    done += 1
                    continue
                err = self._focus_busy_error(err, c.text)
                self._advance(i)
                skipped = sum(1 for t2 in tags[i + 1:]
                              if (ans.status.get(t2) or [""])[0] == "SKIPPED")
                raise type(err)("%s (%d of %d commands ran before it; %d skipped after it in its "
                                "file; %d not sent)" % (err.reason, done, len(cmds), skipped,
                                                       len(cmds) - at - len(chunk)))
            at += len(chunk)
            self._advance(len(chunk))

    def ask(self, exprs, tolerant=False):
        exprs = list(exprs)
        if not exprs:
            return []
        for e in exprs:
            if not isinstance(e, cb.Expr):
                raise Refused("a readback reads expressions cmdbuild made")
            why = carried("Q", e.text)
            if why:
                raise Refused("%s: %s" % (why, e.text))
        out = []
        deadline = self.clock() + self.ask_total_s
        for at in range(0, len(exprs), MAX_LINES):
            if self.clock() > deadline:
                raise AnswerMissing("reading back took longer than %d s; stopped" % self.ask_total_s)
            chunk = exprs[at:at + MAX_LINES]
            ans, tags, extra = self._ask_file([("Q", e.text) for e in chunk], deadline)
            deadline += extra                      # a stall's own time isn't the readback's
            self._advance(len(chunk))
            for tag, e in zip(tags, chunk):
                st = ans.status.get(tag) or ["MISSING"]
                if st[0] == "OK" and tag in ans.values:
                    out.append(ans.values[tag])
                elif tolerant:
                    out.append(None)
                else:
                    msg = (st[2] if st[0] == "ERR" and len(st) > 2 else st[0]).strip()
                    raise AnswerMissing("ChemStation could not read %s (%s)" % (e.text, msg))
        return out

    def _ask_file(self, lines, cap):
        """One read file: ``(ans, tags, seconds spent on a stall)``. A file the macro
        took but didn't answer in time (GC-2's A10) uses its late answer when one
        came (``_wait``); with none, it is read once more under a new number, only
        while the heartbeat is fresh (``_next_seq`` never reuses a number whose
        files remain, so two files never race on one). Commands are never sent again."""
        try:
            ans, tags = self._roundtrip(lines, False, cap)
            return ans, tags, self._stall_s
        except NoAnswer as exc:
            spent = exc.facts.get("waited", 0) + exc.facts.get("late_waited", 0)
            state, why = self.status()
            if state != "ok":
                raise NoAnswer("%s; not read again (the macro: %s)" % (exc.reason, why),
                               exc.facts)
            log.warning("GC Hub macro: no answer for read file %s; reading it again",
                        exc.facts.get("seq"))
            self._retry_of = exc.facts.get("seq")
            try:
                ans, tags = self._roundtrip(lines, False, None)
            except NoAnswer as again:
                raise NoAnswer("%s (the second try; the first, %s, had no answer either)"
                               % (again.reason, exc.facts.get("seq")), again.facts)
            finally:
                self._retry_of = None
            return ans, tags, spent + self._stall_s

    def raw(self, lines):
        """Phase 0's refusal probe (review B2): ``lines`` ([(kind, text)]) written
        as they are, WITHOUT the agent's own check (``carried``), so the macro's
        own check is what is tested. ("refused", why) when the macro refused
        the file, else ("ran", what it answered)."""
        try:
            ans, tags = self._roundtrip(list(lines), True)
        except Refused as exc:
            if exc.reason.startswith("the GC Hub macro refused"):
                return "refused", exc.reason
            raise
        return "ran", "; ".join("line %s: %s" % (t, " ".join(ans.status.get(t, ["no answer"])))
                                for t in tags)

    def ping(self):
        """An empty command file there and back (nothing runs in ChemStation):
        the seconds it took."""
        t0 = self.clock()
        self._roundtrip([], False)
        return self.clock() - t0

    # ── one command file ──────────────────────────────────────────────────
    def _ready(self, changes, ncmds=0):
        """The macro first (the real cause), then consent; both right before a file. A
        file of several commands only for a macro whose heartbeat, the one judged here,
        says "skip" (the re-review of a07ae33: never one read before agent.lock)."""
        state, why = self.status()
        if state != "ok":
            raise Unavailable(NOT_RUNNING % why)
        if ncmds > 1 and (self._judged is None or "skip" not in self._judged.caps):
            raise NoSkip(NO_SKIP)
        if (changes or self.consent_fn is not None) and not (
                self.consent_fn is not None and self.consent_fn()):
            raise Refused(CONSENT_OFF)

    def _next_seq(self):
        names = self._names()
        for _ in range(1000):
            self.last_seq = self.last_seq % 999999 + 1
            stem = "cmd-%06d" % self.last_seq
            # never a number whose files are still there (any case): the macro then never
            # finds an answer's name taken (it doesn't delete)
            if not any(stem + ext in names for ext in CMD_EXTS) and not any(
                    "ans-%06d%s" % (self.last_seq, ext) in names for ext in (".txt", ".tmp")):
                return "%06d" % self.last_seq
        raise CmdError("the mailbox has no free file number")

    def _roundtrip(self, lines, changes, cap=None):
        ncmds = sum(1 for k, _t in lines if k == "C")
        with self._lock:
            self._ready(changes, ncmds)          # the real cause first (no macro, no mailbox)
            with self._one_writer():
                self._clear()
                self._ready(changes, ncmds)      # under agent.lock: this one decides
                commands = [text for k, text in lines if k == "C"]
                if commands:
                    focus = self.ensure_focus()
                    if isinstance(focus, dict) and focus.get("status") == "minimized" and focus.get("detail"):
                        raise Busy("%s; %s was not sent" % (focus["detail"], ", ".join(commands)))
                if commands and self.mode == "direct" and self.cp_guard:
                    # stage-2 review: in DIRECT mode the macro runs a command in its own
                    # processor without asking CP, so the dialog check goes first, per file
                    # (v9.4 checked the window before every command)
                    ans, _t = self._file([("P", "CPIDLE")], None)
                    if (ans.status.get("0001") or ["?"])[0] != "OK":
                        if isinstance(self._last_focus, dict) and self._last_focus.get("status") == "not_foreground":
                            raise Busy("ChemStation is not in focus on the GC PC and didn't answer: "
                                       "click ChemStation on the GC PC to bring it to the front, "
                                       "then retry; %s was not sent" % ", ".join(commands))
                        raise Busy("%s; %s was not sent" % (CP_BUSY, ", ".join(commands)))
                return self._file(lines, cap)

    def _file(self, lines, cap):
        """One command file there and back (the caller holds both locks)."""
        seq, nonce = self._next_seq(), secrets.token_hex(8)
        tags = ["%04d" % i for i in range(1, len(lines) + 1)]
        body = ["GCHUB-CMD %d %s %s %s %04d" % (PROTOCOL, seq, nonce, MODES[self.mode],
                                                len(lines))]
        body += ["%s %s %s" % (t, k, text) for t, (k, text) in zip(tags, lines)]
        body.append("END %s" % nonce)
        tmp, txt = self._path("cmd-%s.tmp" % seq), self._path("cmd-%s.txt" % seq)
        try:
            with open(tmp, "wb") as fh:
                fh.write(self._encode_cmd(body))
            os.replace(tmp, txt)
        except OSError as exc:
            raise Unavailable("the command file couldn't be written in the GC Hub macro's "
                              "mailbox (%s); nothing was sent" % (exc.strerror or exc))
        t0 = self.clock()
        self.in_flight = None
        self._facts, self._stall_s = None, 0.0
        commands = [text for k, text in lines if k == "C"]
        for c in commands:
            log.info("GC Hub macro: %s (%s)", c, MODES[self.mode])
        reads = bool(lines) and all(k == "Q" for k, _t in lines)
        try:
            ans = self._wait(seq, nonce, txt, t0, cap, len(lines), use_late=reads,
                             ncmds=len(commands))
        except BaseException as exc:
            # review A4: whatever stops the wait (a timeout, Ctrl+C, an error),
            # a file the macro hasn't claimed is taken back: it never runs
            self.in_flight = "taken-back" if self._take_back(seq, txt) else "claimed"
            if isinstance(exc, NoAnswer):
                exc.tags = tags
            raise
        finally:
            self._note(seq, lines, commands, t0)
        if ans.refused is not None:
            tag, why = ans.refused
            raise Refused("the GC Hub macro refused line %s (%s); nothing was run" % (tag, why))
        return ans, tags

    def _take_back(self, seq, txt):
        """True when the unclaimed file was renamed ``.gone`` (it never runs);
        False when the macro had already claimed it."""
        try:
            os.rename(txt, self._path("cmd-%s.gone" % seq))
            return True
        except OSError:
            return False

    def _note(self, seq, lines, commands, t0):
        rec = {"seq": seq, "mode": MODES[self.mode], "lines": len(lines), "commands": commands,
               "seconds": round(self.clock() - t0, 2)}
        if self._facts is not None:
            rec["no_answer"] = self._facts["words"]
        if self._retry_of is not None:
            rec["retry_of"] = self._retry_of
        if self.on_sent is not None:
            try:
                self.on_sent(rec)
            except Exception:                       # a report hook never stops a command
                log.exception("on_sent failed")

    def _wait(self, seq, nonce, txt, t0, cap, nlines, use_late=False, ncmds=0):
        wait = self.answer_timeout_s + PER_LINE_S * nlines + PER_C_S * max(0, ncmds - 1)
        claimed = False
        claimed_at = t0
        capped = False                  # the readback's own budget, not this file's wait
        deadline = t0 + self.pickup_s
        while True:
            names = self._names()                    # ChemStation's names are in capitals
            ans_path = self._actual("ans-%s.txt" % seq, names)
            if ans_path is not None:
                got = self._read_answer(ans_path, seq, nonce)
                if got is not None:
                    return got
            lost = self._actual("cmd-%s.lost" % seq, names)
            if claimed and lost is not None:
                # the macro claimed it but set it aside unrun (its answer's name was taken)
                raise Unavailable("the GC Hub macro set the command aside without running it (%s)"
                                  % self._note_why(seq))
            if not claimed and not os.path.exists(txt):
                if self._actual("cmd-%s.gone" % seq, names) is not None:
                    # the macro's start sweep set it aside: a loop (re)started
                    raise Unavailable("the GC Hub macro started again and set the command aside; "
                                      "it never ran")
                claimed = True
                claimed_at = self.clock()
                deadline = self.clock() + wait
                if cap is not None and max(cap, self.clock() + 1) < deadline:
                    deadline, capped = max(cap, self.clock() + 1), True
            now = self.clock()
            if now >= deadline:
                if not claimed:
                    if not self._take_back(seq, txt):
                        claimed = True                 # the macro took it meanwhile: wait on
                        claimed_at = now
                        deadline = now + wait
                        continue
                    raise Unavailable("the GC Hub macro didn't pick up the command within %d s "
                                      "(ChemStation may be busy); it was taken back and never runs"
                                      % self.pickup_s)
                if capped:
                    # the review of 25a9af7: the readback's whole budget ran out, as before;
                    # no stall (the file's own wait didn't end)
                    raise AnswerMissing("reading back took longer than %d s; stopped (file %s "
                                        "was still being answered)" % (self.ask_total_s, seq))
                return self._no_answer(seq, nonce, now - claimed_at, use_late)
            self.sleep(POLL_S)

    def _no_answer(self, seq, nonce, waited, use_late):
        """A claimed file unanswered in time (GC-2's A10): what is known, then up to
        ``late_wait_s`` more for its answer. A read's late answer is returned (it is
        as good late); otherwise NoAnswer says it all (a command may have run)."""
        hb = self.heartbeat()
        facts = {"seq": seq, "waited": waited, "hb_age": hb.age if hb is not None else None}
        facts.update(self._partial(seq))
        t0 = self.clock()
        late = None
        while self.clock() - t0 < self.late_wait_s:
            names = self._names()
            p = self._actual("ans-%s.txt" % seq, names)
            if p is not None:
                late = self._read_answer(p, seq, nonce)
                if late is not None:
                    break
            if self._actual("cmd-%s.lost" % seq, names) is not None:
                facts["set_aside"] = True
                break
            self.sleep(LATE_POLL_S)
        facts["late_waited"] = self.clock() - t0
        hb2 = self.heartbeat()
        facts["hb_age_after"] = hb2.age if hb2 is not None else None
        facts["late_s"] = facts["late_waited"] if late is not None else None
        facts["late_answer"] = late
        used = use_late and late is not None and late.refused is None
        facts["words"] = _no_answer_words(facts, used)
        self._facts = facts
        if used:
            log.warning("GC Hub macro: read file %s answered %.0f s late; its values used", seq,
                        facts["late_s"])
            t1 = self.clock()
            while self.status()[0] != "ok" and self.clock() - t1 < REBEAT_S:
                self.sleep(LATE_POLL_S)                # back in its loop, it beats again
            self._stall_s = waited + (self.clock() - t0)
            return late
        log.warning("GC Hub macro: %s", facts["words"])
        raise NoAnswer(facts["words"] + "; it may have run (the readback or ChemStation's log "
                       "decides)", facts)

    def _partial(self, seq):
        """How far the macro got with a file: its half-written answer (``ans-<seq>.tmp``,
        UTF-16 or ANSI, any case), as the number of S lines and the last one's tag."""
        p = self._actual("ans-%s.tmp" % seq)
        if p is None:
            return {"answer_file": "none", "s_lines": 0, "last_tag": None}
        try:
            text = decode(read_shared(p))
        except OSError:
            return {"answer_file": "unreadable", "s_lines": 0, "last_tag": None}
        tags = [m.group(1) for m in re.finditer(r"(?m)^S(\d{4})\t", text)]
        return {"answer_file": "read", "s_lines": len(tags), "last_tag": tags[-1] if tags else None}

    @staticmethod
    def _parse(text, seq, nonce):
        lines = [ln for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
        if not lines or lines[-1].strip() != "END %s" % nonce:
            return None
        head = lines[0].split("\t")
        if head[:4] != ["GCHUB-ANS", str(PROTOCOL), seq, nonce]:
            return None
        ans = _Answer()
        ans.mode = head[4] if len(head) > 4 else None
        for raw in lines[1:-1]:
            parts = raw.split("\t")
            tag = parts[0].strip()
            if tag == "R":
                ans.refused = (parts[1] if len(parts) > 1 else "0000",
                               parts[2] if len(parts) > 2 else "no reason given")
            elif re.fullmatch(r"S\d{4}", tag):
                ans.status[tag[1:]] = parts[1:]
            elif re.fullmatch(r"L\d{4}", tag) and len(parts) >= 2:
                # one exact string since GC-2's B0 (no Print padding): kept as read
                ans.values[tag[1:]] = raw.split("\t", 1)[1]
        return ans

    def _note_why(self, seq):
        p = self._actual("cmd-%s.why" % seq)
        if p is None:
            return "no note"
        try:
            with open(p, "rb") as fh:
                first = decode(fh.read(1024)).split("\n")[0].rstrip("\r")
        except OSError:
            return "no note"
        parts = first.split("\t")                  # GCHUB-WHY, 1, the number, why
        return (parts[3] if len(parts) > 3 and parts[0] == "GCHUB-WHY" else first).strip() or \
            "no note"

    def _read_answer(self, path, seq, nonce):
        try:
            with open(path, "rb") as fh:
                text = decode(fh.read())
        except OSError:
            return None
        ans = self._parse(text, seq, nonce)
        done = self._actual("cmd-%s.done" % seq)
        for p in (path, done):                       # read: the agent clears them
            if p is None:
                continue
            try:
                os.remove(p)
            except OSError:
                pass
        if ans is None:
            log.warning("GC Hub macro: an answer file for %s wasn't this command's; ignored", seq)
        return ans
