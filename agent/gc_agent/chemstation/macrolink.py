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
ORPHAN_S = 30.0              # an unclaimed cmd file this old has no writer waiting: taken back
MAX_TEXT = 200               # "0001 Q " + the text: at most 207, so the macro's readback
                             # string (26 more) stays under 255 characters
MODES = {"direct": "DIRECT", "cp": "CPMAIN"}
LEFTOVER_S = 600.0           # leftovers older than this are cleared when a link starts
HB_RETRY_S = 0.2             # a heartbeat caught mid-write (no END line) is read again after this


def answer_wait(lines):
    """Seconds to wait for an answer once the macro claimed a file of ``lines``."""
    return ANSWER_TIMEOUT_S + PER_LINE_S * lines
NOT_RUNNING = "the GC Hub macro isn't running in ChemStation (%s)"
HB_NAME, STOPPED, STOP, STOP_DONE = "heartbeat.txt", "stopped.txt", "stop.txt", "stop.done"
SEQ_RE = re.compile(r"(?:cmd|ans)-(\d{6})\.(?:txt|tmp|run|done|gone|lost)\Z")
CMD_EXTS = (".txt", ".tmp", ".run", ".done", ".gone", ".lost")
HALF_WRITTEN = ("its heartbeat file was only half written, twice %d ms apart (ChemStation may be "
                "stuck writing it)" % int(HB_RETRY_S * 1000))

# the macro's own line check (gchub.mac GCHubLineWhy$, GCHubCWhy$, GCHubQWhy$)
C_EXACT = ("RunSequence", "PauseSequence", "ResumeSequence", "StopMethod",
           'DelTabRow _SEQUENCE[1], "SeqTable1", -1', 'InsTabRow _SEQUENCE[1], "SeqTable1"')
C_STARTS = ('SetTabVal _SEQUENCE[1], "SeqTable1", ', 'SetTabText _SEQUENCE[1], "SeqTable1", ')
Q_EXACT = tuple(cb.READ_VARIABLES) + ("(1 = 1)", "(1 = 2)")
Q_STARTS = ("TabHdrVal(_SEQUENCE[1], ", 'TabVal(_SEQUENCE[1], "SeqTable1", ',
            'TabText$(_SEQUENCE[1], "SeqTable1", ', 'TabColName$(_SEQUENCE[1], "SeqTable1", ',
            'TabColType(_SEQUENCE[1], "SeqTable1", ', '(TabVal(_SEQUENCE[1], "SeqTable1", ')
C_OUTSIDE = set("0123456789 ,-.")
Q_OUTSIDE = set("0123456789 ,-.)=")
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
              "cps", "mode", "version", "offline", "skew")

    def __init__(self, age, text, mtime):
        self.age, self.mtime = age, mtime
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


def _num(raw):
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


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
                 on_sent=None, cp_guard=True):
        if mode not in MODES:
            raise ValueError("mode is one of %s" % ", ".join(MODES))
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
        self._lock = threading.Lock()
        self.in_flight = None        # after a wait stopped: "taken-back" (never runs) or "claimed"
        self.last_seq = self._tidy()

    # ── the mailbox ───────────────────────────────────────────────────────
    def _path(self, name):
        return os.path.join(self.mailbox, name)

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
            if n.endswith(".run"):
                continue
            if n.startswith("cmd-") and n.endswith(".txt"):
                try:
                    if now - os.stat(self._path(n)).st_mtime > ORPHAN_S:
                        os.rename(self._path(n), self._path(n[:-4] + ".gone"))
                        log.warning("GC Hub macro: took back an orphan command file %s", n)
                except OSError:
                    pass
                continue
            if n.startswith("ans-") or n.endswith((".tmp", ".lost")):
                try:
                    if now - os.stat(self._path(n)).st_mtime > LEFTOVER_S:
                        os.remove(self._path(n))
                except OSError:
                    pass
        self._clear(names)
        return top

    def _clear(self, names=None):
        """Remove what the macro renamed for the agent to clear (it never
        deletes, phase 0 on GC-2): claims it finished (``.done``), files set
        aside (``.gone``) and a stop it acted on (``stop.done``)."""
        if names is None:
            try:
                names = os.listdir(self.mailbox)
            except OSError:
                return
        for n in names:
            if n == STOP_DONE or (SEQ_RE.match(n) and n.endswith((".done", ".gone"))):
                try:
                    os.remove(self._path(n))
                except OSError:
                    pass

    def heartbeat(self):
        """The heartbeat (``Heartbeat``) or None. The macro writes it in place,
        so a read may catch it half written (no ``END`` line): it is read once
        more after ``HB_RETRY_S`` before it is judged; its age is always the
        file's time."""
        hb = self._read_heartbeat()
        if hb is not None and not hb.complete:
            self.sleep(HB_RETRY_S)
            hb = self._read_heartbeat()
        return hb

    def _read_heartbeat(self):
        p = self._path(HB_NAME)
        try:
            st = os.stat(p)
            with open(p, "rb") as fh:
                text = fh.read(4096).decode("cp1252", "replace")
        except OSError:
            return None
        return Heartbeat(self.clock() - st.st_mtime, text, st.st_mtime)

    def stopped(self):
        """``(why, when)`` from the macro's stopped.txt, or None."""
        try:
            with open(self._path(STOPPED), "rb") as fh:
                first = fh.read(4096).decode("cp1252", "replace").split("\n")[0]
            parts = first.rstrip("\r").split("\t")
            mtime = os.stat(self._path(STOPPED)).st_mtime
        except OSError:
            return None
        if len(parts) < 3 or parts[0] != "GCHUB-STOPPED":
            return None
        return parts[2], mtime

    # ── the command line's surface ────────────────────────────────────────
    def status(self):
        hb = self.heartbeat()
        stop = self.stopped()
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

    def send(self, cmd):
        why = self.carries(cmd) if cb.is_command(cmd) else "not an allowlisted command"
        if why:
            raise Refused(why)
        ans, _lines = self._roundtrip([("C", cmd.text)], cmd.changes)
        st = ans.status.get("0001")
        if not st:
            raise NotTaken("the GC Hub macro's answer has no line for %s" % cmd.text)
        if st[0] == "OK":
            return
        if st[0] == "ERR":
            raise CmdError("ChemStation reported an error for %s: %s"
                           % (cmd.text, (st[2] if len(st) > 2 else "").strip() or "no message"))
        if st[0] == "WITHDRAWN":
            raise Busy("ChemStation's own processor (CP) hadn't started %s after 30 s, so the "
                       "macro withdrew it: it never runs" % cmd.text)
        if st[0] == "RUNNING":
            raise NotTaken("ChemStation's own processor (CP) started %s in time and it was still "
                           "running after 30 s; it goes on (ChemStation's log decides)" % cmd.text)
        if st[0] == "BUSY":
            raise Busy("%s; %s was not sent" % (CP_BUSY, cmd.text))
        raise Refused("the GC Hub macro refused %s (%s); nothing was run" % (cmd.text, st[0]))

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
            ans, tags = self._roundtrip([("Q", e.text) for e in chunk], False, deadline)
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
    def _ready(self, changes):
        """The macro first (the real cause), then consent; both right before a file."""
        state, why = self.status()
        if state != "ok":
            raise Unavailable(NOT_RUNNING % why)
        if (changes or self.consent_fn is not None) and not (
                self.consent_fn is not None and self.consent_fn()):
            raise Refused(CONSENT_OFF)

    def _next_seq(self):
        for _ in range(1000):
            self.last_seq = self.last_seq % 999999 + 1
            stem = "cmd-%06d" % self.last_seq
            # never a number whose files are still there: the macro then never finds
            # an answer's name taken (it doesn't delete)
            if not any(os.path.exists(self._path(stem + ext)) for ext in CMD_EXTS) and not any(
                    os.path.exists(self._path("ans-%06d%s" % (self.last_seq, ext)))
                    for ext in (".txt", ".tmp")):
                return "%06d" % self.last_seq
        raise CmdError("the mailbox has no free file number")

    def _roundtrip(self, lines, changes, cap=None):
        with self._lock:
            self._clear()
            self._ready(changes)
            seq, nonce = self._next_seq(), secrets.token_hex(8)
            tags = ["%04d" % i for i in range(1, len(lines) + 1)]
            body = ["GCHUB-CMD %d %s %s %s %04d" % (PROTOCOL, seq, nonce, MODES[self.mode],
                                                    len(lines))]
            body += ["%s %s %s" % (t, k, text) for t, (k, text) in zip(tags, lines)]
            body.append("END %s" % nonce)
            tmp, txt = self._path("cmd-%s.tmp" % seq), self._path("cmd-%s.txt" % seq)
            with open(tmp, "wb") as fh:
                fh.write(("\r\n".join(body) + "\r\n").encode("ascii"))
            os.replace(tmp, txt)
            t0 = self.clock()
            self.in_flight = None
            commands = [text for k, text in lines if k == "C"]
            for c in commands:
                log.info("GC Hub macro: %s (%s)", c, MODES[self.mode])
            try:
                ans = self._wait(seq, nonce, txt, t0, cap, len(lines))
            except BaseException:
                # review A4: whatever stops the wait (a timeout, Ctrl+C, an error),
                # a file the macro hasn't claimed is taken back: it never runs
                self.in_flight = "taken-back" if self._take_back(seq, txt) else "claimed"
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
        if self.on_sent is not None:
            try:
                self.on_sent(rec)
            except Exception:                       # a report hook never stops a command
                log.exception("on_sent failed")

    def _wait(self, seq, nonce, txt, t0, cap, nlines):
        ans_path = self._path("ans-%s.txt" % seq)
        gone = self._path("cmd-%s.gone" % seq)
        wait = self.answer_timeout_s + PER_LINE_S * nlines
        claimed = False
        deadline = t0 + self.pickup_s
        while True:
            if os.path.exists(ans_path):
                got = self._read_answer(ans_path, seq, nonce)
                if got is not None:
                    return got
            if not claimed and not os.path.exists(txt):
                if os.path.exists(gone):
                    # the macro's start sweep set it aside: a loop (re)started
                    raise Unavailable("the GC Hub macro started again and set the command aside; "
                                      "it never ran")
                claimed = True
                deadline = self.clock() + wait
                if cap is not None:
                    deadline = min(deadline, max(cap, self.clock() + 1))
            now = self.clock()
            if now >= deadline:
                if not claimed:
                    if not self._take_back(seq, txt):
                        claimed = True                 # the macro took it meanwhile: wait on
                        deadline = now + wait
                        continue
                    raise Unavailable("the GC Hub macro didn't pick up the command within %d s "
                                      "(ChemStation may be busy); it was taken back and never runs"
                                      % self.pickup_s)
                raise NotTaken("the GC Hub macro took the command but didn't answer within %d s; "
                               "it may have run (ChemStation's log decides)" % wait)
            self.sleep(POLL_S)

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
                ans.values[tag[1:]] = parts[1].strip()
        return ans

    def _read_answer(self, path, seq, nonce):
        try:
            with open(path, "rb") as fh:
                text = fh.read().decode("cp1252", "replace")
        except OSError:
            return None
        ans = self._parse(text, seq, nonce)
        for p in (path, self._path("cmd-%s.done" % seq)):     # read: the agent clears them
            try:
                os.remove(p)
            except OSError:
                pass
        if ans is None:
            log.warning("GC Hub macro: an answer file for %s wasn't this command's; ignored", seq)
        return ans
