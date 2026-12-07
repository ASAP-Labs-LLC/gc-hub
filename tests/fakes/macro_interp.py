"""A fake ChemStation that runs the REAL ``gchub.mac`` (v9.5, spec §28), for
tests on any OS.

``MacroChemStation`` interprets the part of ChemStation's macro language the
macro uses (Name/EndMacro, Parameter, Local, If/Else/EndIf, While/EndWhile,
Return, On Error, assignments, string slicing ``s$[a:b]``, Evaluate, Sleep,
Print, Open/Input Using "L"/Print #/Close #, FileStat, FindFile$, Delete,
Rename, CpStart/CpRequest/CpTerminate/CpName$, SetHook, Check, Time) with
command processors as generators on the test's clock: ``Sleep`` yields, and
``pump()`` runs every processor that is due. The sequence table, the
sequence and the readback values are ``fake_cmdline.FakeCmdChemStation``'s
(its ``execute`` and ``_value``), so the macro meets the same fake
ChemStation the v9.4 tests use.

Its semantics are this file's best reading of ChemStation's help (cited
inline); phase 0 on GC-2 checks the real thing. Where the help is silent it
is the stricter choice: ``Input Using "L"`` keeps a line's carriage return,
an ``Open`` of a number in use is an error, a bare ``Close`` or a path
outside the mapped folders fails the test outright, and ``Evaluate`` splits
a string on ``;`` (as ChemStation's own ``_abort$`` and ``evaluate "…;…"``
do), so a line with a ``;`` would run two statements."""
from __future__ import annotations

import fnmatch
import math
import ntpath
import os
import re
import shutil

from .fake_cmdline import _CsError

CS_COMMANDS = ("runsequence", "pausesequence", "resumesequence", "stopmethod", "deltabrow",
               "instabrow", "settabval", "settabtext")
NUMERIC_VARS = {"_sequenceon", "_methodon"}
TEXT_VARS = {"acqstatus$", "_instname$", "_methfile$", "_methpath$", "_datapath$", "_datafile$",
             "_seqfile$", "_seqpath$"}
MAX_STEPS = 200000


class MacroError(Exception):
    """A ChemStation error: an ``On Error`` trap catches it."""

    def __init__(self, msg, num=1):
        super().__init__(msg)
        self.msg, self.num = msg, num


class _Return(Exception):
    def __init__(self, value):
        self.value = value


class Reg:
    """A register reference such as ``_SEQUENCE[1]``."""

    def __init__(self, name, index=None):
        self.name, self.index = name, index

    def text(self):
        return "%s[%d]" % (self.name.upper(), self.index)


# ── parsing ───────────────────────────────────────────────────────────────
def _code(line):
    out, q = [], False
    for ch in line:
        if ch == '"':
            q = not q
        if ch == "!" and not q:
            break
        out.append(ch)
    return "".join(out).strip()


class Macro:
    def __init__(self, name):
        self.name = name
        self.params = []         # [(name, default expr or None)]
        self.locals = []
        self.lines = []          # statements
        self.returns_value = False   # a "Return <expression>": a function (help: Return.htm)
        self.jump = {}           # If -> Else|EndIf, Else -> EndIf, While -> EndWhile, EndWhile -> While


def parse_file(text):
    """{name (lower): Macro}, the order they were defined in, and the file's
    own statements outside any macro (a pseudo-macro run at load: help
    ExecutingaMacroDuringLoading.htm; user.mac is all such lines). A block
    that doesn't close is an error (help: Macro.htm, "All macros of file are
    syntactically checked")."""
    macros, order, cur = {}, [], None
    top = Macro("(file)")
    for raw in text.replace("\r\n", "\n").split("\n"):
        s = _code(raw)
        if not s:
            continue
        w = s.split()[0].lower()
        if w == "name":
            cur = Macro(s.split(None, 1)[1].strip())
            macros[cur.name.lower()] = cur
            order.append(cur.name)
            continue
        if w == "endmacro":
            _blocks(cur)
            cur = None
            continue
        if cur is None:
            top.lines.append(s)
            continue
        if w == "parameter" and not cur.lines:
            for part in _split_args(s.split(None, 1)[1]):
                m = re.match(r"(?i)(\w+\$?)(?:\s+default\s+(.*))?$", part.strip())
                cur.params.append((m.group(1), m.group(2)))
            continue
        if w == "local" and not cur.lines:
            cur.locals.extend(p.strip() for p in s.split(None, 1)[1].split(","))
            continue
        if w in ("parameter", "local"):
            # help (Parameter.htm, Local.htm): only first, right after Name (Local
            # also right after Parameter)
            raise MacroError("%s must come first in macro %s" % (s.split()[0], cur.name))
        if w == "return" and s.split(None, 1)[1:]:
            cur.returns_value = True
        cur.lines.append(s)
    if cur is not None:
        raise MacroError("macro %s has no EndMacro" % cur.name)
    _blocks(top)
    return macros, order, top


def _blocks(m):
    stack = []
    for i, s in enumerate(m.lines):
        w = s.split()[0].lower()
        if w == "if":
            stack.append(("if", i))
        elif w == "else":
            kind, at = stack[-1]
            if kind != "if":
                raise MacroError("Else without If in %s" % m.name)
            m.jump[at] = i
            stack[-1] = ("else", i)
        elif w == "endif":
            kind, at = stack.pop()
            if kind not in ("if", "else"):
                raise MacroError("EndIf without If in %s" % m.name)
            m.jump[at] = i
        elif w == "while":
            stack.append(("while", i))
        elif w == "endwhile":
            kind, at = stack.pop()
            if kind != "while":
                raise MacroError("EndWhile without While in %s" % m.name)
            m.jump[at], m.jump[i] = i, at
    if stack:
        raise MacroError("an open block in %s" % m.name)


def _split_args(text):
    """Split on commas outside quotes and brackets (empty parts kept)."""
    out, cur, depth, q = [], "", 0, False
    for ch in text:
        if ch == '"':
            q = not q
        elif not q and ch in "([":
            depth += 1
        elif not q and ch in ")]":
            depth -= 1
        if ch == "," and not q and depth == 0:
            out.append(cur.strip())
            cur = ""
            continue
        cur += ch
    out.append(cur.strip())
    return out


def _split_semicolons(text):
    out, cur, q = [], "", False
    for ch in text:
        if ch == '"':
            q = not q
        if ch == ";" and not q:
            out.append(cur)
            cur = ""
            continue
        cur += ch
    out.append(cur)
    return [p.strip() for p in out if p.strip()]


_TOKEN = re.compile(r'\s*(?:(\d+(?:\.\d*)?|\.\d+)|("(?:[^"]|"")*")|([A-Za-z_][A-Za-z0-9_]*\$?)'
                    r"|(<>|<=|>=|[-+*/()\[\],:=<>]))")


def _tokens(text):
    out, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise MacroError("syntax error near %r" % text[pos:pos + 20])
        num, s, ident, op = m.groups()
        if num is not None:
            out.append(("num", float(num)))
        elif s is not None:
            out.append(("str", s[1:-1].replace('""', '"')))
        elif ident is not None:
            out.append(("id", ident))
        else:
            out.append(("op", op))
        pos = m.end()
    return out


def val_s(v):
    """Val$ as ChemStation B.04.03 formats a number: six significant digits,
    a three-digit exponent (GC-2's heartbeat: Time() as "1.79653e+009")."""
    s = "%.6g" % v
    m = re.fullmatch(r"(.*e[+-])(\d+)", s)
    return m.group(1) + m.group(2).zfill(3) if m else s


def on_disk(local):
    """``local`` as it is on disk, its name matched without regard to case as
    Windows does (any test's file system), or ``local`` itself when it isn't there."""
    folder, name = os.path.split(local)
    try:
        names = os.listdir(folder)
    except OSError:
        return local
    for n in names:
        if n.lower() == name.lower():
            return os.path.join(folder, n)
    return local


def created(local):
    """A file ChemStation renames gets its new name in capitals (GC-2: 92d582e's
    heartbeat.tmp and stopped.tmp became HEARTBEAT.TXT and STOPPED.TXT; a file
    Open makes keeps the case given, fcf3745's heartbeat.txt)."""
    folder, name = os.path.split(local)
    return os.path.join(folder, name.upper())


def chemstation_bytes(text):
    """What ChemStation (B.04.03 SP1, GC-2) writes: UTF-16 LE."""
    return text.encode("utf-16-le")


def read_text(path):
    """A file ChemStation wrote, as text (its BOM dropped), found in any case."""
    with open(on_disk(str(path)), "rb") as fh:
        data = fh.read()
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le")
    return data.decode("cp1252")


def fmt(v):
    """How Print shows a value: a number as Val$ does, six significant digits
    (help: Print.htm "free format"; GC-2: Time() as 1.79653e+009)."""
    if isinstance(v, float):
        return val_s(v)
    if isinstance(v, Reg):
        return v.text()
    return str(v)


# ── the processors ────────────────────────────────────────────────────────
class _Cp:
    def __init__(self, name):
        self.name = name
        self.queue = []          # statements requested (CpRequest), run in order
        self.gen = None
        self.wake = 0.0
        self.err_num, self.err_msg = 0, ""
        self.errors = []         # errors no trap caught: what ChemStation would show
        self.blocked = False     # a test's stand-in for "busy with something else"
        self.hold = set()        # requests starting with these stay queued (a test's dialog)


class _Frame:
    def __init__(self, macro, cp, nested=False):
        # nested: called by another macro. Help (Return.htm): "If there is no
        # calling macro, the Return does nothing" - a macro typed or pasted on a
        # command line, started by CpRequest or by Macro ..., go has none
        self.macro, self.cp, self.nested = macro, cp, nested
        self.vars = {}
        self.trap = None


def _in_macro(f):
    """The frame is a macro's (not a command line's, nor a file's own lines)."""
    return f.macro is not None and f.macro.name != "(file)"


class _File:
    def __init__(self, path, local, mode, lines=None):
        self.path, self.local, self.mode = path, local, mode
        self.lines = lines or []
        self.at = 0


class MacroChemStation:
    """``cs`` is a ``FakeCmdChemStation``; ``folders`` maps ChemStation's names
    for folders (``C:\\Users\\lab\\...``) to the test's local folders. Every
    other path the macro touches fails the test."""

    def __init__(self, cs, clock, folders, base_cps=("CP", "CP2", "CP3", "CPGui")):
        self.cs, self.clock = cs, clock
        self.folders = {k.rstrip("\\").lower(): v for k, v in folders.items()}
        self.macros, self.order = {}, []
        self.globals = {}
        self.cps = {}
        for n in base_cps:
            self.cps[n.lower()] = _Cp(n)
        self.files = {}
        self.hooks = {}
        self.messages = []       # (processor, text) of everything on the message line: every
        #                          Print, and every Delete's "Deleted <path>" (phase 0 on GC-2:
        #                          ChemStation echoes each Delete there, even with DONTASK)
        self.ran = []            # (processor, statement) of every ChemStation command run
        self.findfile_reverse = False
        self.open_fails = set()  # file numbers ChemStation already uses (Open is an error)
        self.input_strips_cr = False
        self.offline = 0.0       # _Offline: 0 in the online session
        self.autopath = "C:\\Chem32\\CORE\\"   # _AUTOPATH$: where Macro finds a bare name
        self.deleted_dirs = []   # folders a Delete removed (it removes them, help: Delete.htm)
        self.slow = {}           # command (lower case) -> seconds its processor is busy first
        #                          (once: the entry goes when used)
        self.lost = {}           # command -> seconds busy, then dropped unrun (once)
        self.time_offset = 0.0   # ChemStation's Time() against the file system's clock
        # GC-2 (B.04.03 SP1): Print # writes UTF-16 LE with a BOM and Input # reads it;
        # whether Input # also reads an ANSI file isn't known, so it doesn't unless a test
        # says so (no test passes on that assumption)
        self.input_reads_ansi = False
        # GC-2's A10 (6d0b69f): a claimed read file went unanswered for over 70 s, cause
        # unknown. Stand-ins: ``stall_reads = (k, s)`` - the k-th readback from now holds its
        # processor s seconds (its answer stays half written, the heartbeat stops meanwhile);
        # ``lose_answers`` - command numbers ("000007") whose finished answer vanishes
        self.stall_reads = None
        self.lose_answers = set()
        # the review of 25a9af7: ``rename_fails`` {file name: n} - its next n Renames fail (a
        # program holding it without sharing delete); ``on_open_input(path, local)`` - called
        # as a file is opened for input (a test changes a claimed file between the passes)
        self.rename_fails = {}
        self.on_open_input = None
        # the re-review of a07ae33: ``rename_lies`` {file name: n} - its next n Renames rename
        # it and then report an error anyway; ``rename_calls`` - every Rename's file name
        self.rename_lies = {}
        self.rename_calls = []
        self.findfile_upper = False      # FindFile$ gives the names in capitals

    @property
    def message_line(self):
        """What ChemStation's message line shows now: the last thing put there."""
        return self.messages[-1][1] if self.messages else ""

    # ── paths ──
    def local(self, path):
        p = str(path).replace("/", "\\")
        low = p.lower()
        for cs_dir, loc in self.folders.items():
            if low == cs_dir:
                return loc
            if low.startswith(cs_dir + "\\"):
                rest = p[len(cs_dir) + 1:]
                return os.path.join(loc, *[x for x in rest.split("\\") if x])
        raise AssertionError("the macro touched a path outside the test's folders: %r" % path)

    # ── the command line ──
    def paste(self, line):
        """What a person pastes into ChemStation's command line (runs in CP)."""
        self.cps["cp"].queue.append(line)
        self.pump()

    def _load(self, f, path, go):
        """``Macro <file>[, go]`` (help: Macro.htm): every macro of the file is
        checked and loaded, its own statements run (as user.mac's do), then
        with ``go`` its last macro. A bare name is under _AUTOPATH$."""
        path = str(path)
        if not re.match(r"[A-Za-z]:\\", path):
            path = self.autopath + path
        try:
            with open(self.local(path), "rb") as fh:
                text = fh.read().decode("cp1252")
        except OSError:
            raise MacroError("macro file not found: %s" % path)
        macros, order, top = parse_file(text)
        self.macros.update(macros)
        self.order = order
        if top.lines:
            yield from self._block(_Frame(top, f.cp))
        if go:
            if not order:
                raise MacroError("no macro to run in %s" % path)
            yield from self._call(order[-1], [], f.cp, nested=_in_macro(f), statement=True)

    def close_app(self):
        """ChemStation closing: its CloseApp hooks run in CP (CORE_top.mac)."""
        for macro in self.hooks.get("closeapp", []):
            self.cps["cp"].queue.append(macro)
        self.pump()

    # ── running ──
    def pump(self):
        """Run every processor that is due until each sleeps or is idle."""
        steps = 0
        progressed = True
        while progressed:
            progressed = False
            for cp in list(self.cps.values()):
                if cp.blocked:
                    continue
                if cp.gen is None and cp.queue:
                    if any(cp.queue[0].startswith(h) for h in cp.hold):
                        continue                         # FIFO: nothing behind it runs either
                    cp.gen = self._request(cp, cp.queue.pop(0))
                    cp.wake = self.clock()
                if cp.gen is None or cp.wake > self.clock():
                    continue
                try:
                    secs = next(cp.gen)
                    cp.wake = self.clock() + max(0.0, secs)
                except StopIteration:
                    cp.gen = None
                progressed = True
                steps += 1
                if steps > MAX_STEPS:
                    raise AssertionError("the macro ran %d steps without sleeping" % MAX_STEPS)

    def advance(self, dt, step=0.1):
        """The test's clock moves on by ``dt`` (in ``step`` slices: the fake
        ChemStation's runs move too)."""
        end = self.clock() + dt
        while self.clock() < end:
            self.clock.advance(min(step, end - self.clock()))
            self.cs.tick()
            self.pump()

    def busy(self, name):
        cp = self.cps.get(name.lower())
        return cp is not None and (cp.gen is not None or bool(cp.queue))

    def _request(self, cp, stmt):
        frame = _Frame(None, cp)
        try:
            yield from self._stmt(frame, stmt)
        except MacroError as e:
            cp.err_num, cp.err_msg = e.num, e.msg
            cp.errors.append("%s: %s" % (stmt, e.msg))
        except _Return:
            pass

    # ── macros ──
    def _call(self, name, args, cp, nested=True, statement=False):
        if name.lower() == "gchubeq" and getattr(self.cs, "broken_compare", False):
            return 1.0                       # a ChemStation whose comparison can't be trusted
            yield                            # (a generator, like every call)
        m = self.macros[name.lower()]
        if statement and m.returns_value:
            # help (Return.htm): it "acts like a function ... and therefore, like a
            # function, cannot be called by its name alone"
            raise MacroError("%s returns a value: it cannot be called by its name alone"
                             % m.name)
        f = _Frame(m, cp, nested)
        if len(args) > len(m.params):
            raise MacroError("too many parameters for %s" % m.name)
        for i, (p, default) in enumerate(m.params):
            v = args[i] if i < len(args) and args[i] is not None else (
                self._eval(f, default) if default is not None else ("" if p.endswith("$") else 0.0))
            f.vars[p.lower()] = v
        for loc in m.locals:
            f.vars[loc.lower()] = "" if loc.endswith("$") else 0.0
        try:
            yield from self._block(f)
        except _Return as r:
            return r.value
        return None

    def _call_now(self, name, args, cp):
        """A macro called as a function: it must not sleep."""
        gen = self._call(name, args, cp)
        try:
            next(gen)
        except StopIteration as stop:
            return stop.value
        raise AssertionError("macro %s slept inside an expression" % name)

    def _block(self, f):
        m = f.macro
        pc = 0
        while pc < len(m.lines):
            s = m.lines[pc]
            w = s.split()[0].lower()
            try:
                if w == "if":
                    cond = self._eval(f, re.sub(r"(?i)\s+then$", "", s[2:].strip()), cond=True)
                    if not _true(cond):
                        j = m.jump[pc]
                        pc = j + 1
                        continue
                elif w == "else":
                    pc = m.jump[pc] + 1
                    continue
                elif w == "endif":
                    pass
                elif w == "while":
                    cond = self._eval(f, re.sub(r"(?i)\s+do$", "", s[5:].strip()), cond=True)
                    if not _true(cond):
                        pc = m.jump[pc] + 1
                        continue
                elif w == "endwhile":
                    pc = m.jump[pc]
                    continue
                else:
                    yield from self._stmt(f, s)
            except MacroError as e:
                # help (On_Error.htm): the trap runs and execution continues with the
                # next line; without a trap the error returns to the caller
                f.cp.err_num, f.cp.err_msg = e.num, e.msg
                if f.trap is None:
                    raise
                for _ in self._stmt(f, f.trap):
                    raise AssertionError("a trap slept")
            pc += 1

    # ── statements ──
    def _stmt(self, f, s):
        s = s.strip()
        w = re.match(r"[A-Za-z_]\w*\$?", s)
        if not w:
            raise MacroError("syntax error: %s" % s)
        word, rest = w.group(0), s[w.end():].strip()
        low = word.lower()
        if re.match(r"=(?!=)", rest) and low not in ("if", "while"):
            self._assign(f, word, self._eval(f, rest[1:]))
            return
        if low == "return":
            if not rest and not f.nested:
                return                       # no calling macro: it does nothing (Return.htm)
            raise _Return(self._eval(f, rest) if rest else None)
        if low == "on":
            m = re.match(r"(?i)error\b\s*(.*)$", rest)
            f.trap = m.group(1).strip() or None
            return
        if low == "sleep":
            yield self._num(self._eval(f, rest or "1"))
            return
        if low == "evaluate":
            text = self._eval(f, rest)
            m = re.fullmatch(r"(?i)GCHubA\$?\s*=\s*(.+)", str(text).strip())
            if m:                                     # a readback, counted as v9.4's tests do
                self.cs.typed.append("Print #93, %s" % m.group(1))
                if self.stall_reads is not None:
                    k, secs = self.stall_reads
                    self.stall_reads = (k - 1, secs) if k > 1 else None
                    if k <= 1:
                        yield secs                    # held: nothing else runs in it
            try:
                for part in _split_semicolons(str(text)):
                    yield from self._stmt(f, part)
            except MacroError as e:
                # GC-2: an Evaluate that fails leaves "<processor>: <its text>" on the
                # message line (red), trap or not; a syntax error is ChemStation's words
                self.messages.append((f.cp.name, "%s: %s" % (f.cp.name, text)))
                if "syntax" in e.msg.lower():
                    raise MacroError("Syntax Error in cmd/fct Evaluate.", e.num)
                raise
            return
        if low == "print":
            return self._print(f, rest)
        if low == "open":
            return self._open(f, rest)
        if low == "close":
            if not rest:
                raise AssertionError("a bare Close: it closes every file in ChemStation")
            for part in _split_args(rest):
                n = self._filenum(f, part)
                if n not in self.files:
                    raise MacroError("Close to a non-existing file number #%d" % n)
                self.files.pop(n)
            return
        if low == "input":
            return self._input(f, rest)
        if low == "delete":
            args = _split_args(rest)
            if len(args) != 2 or args[1].upper() != "DONTASK":
                raise AssertionError("Delete without DONTASK asks the person: %s" % s)
            name = str(self._eval(f, args[0]))
            path = on_disk(self.local(name))
            self.messages.append((f.cp.name, "Deleted " + name))    # GC-2, A4: echoed
            if os.path.isdir(path):                 # help: Delete.htm removes a folder too
                self.deleted_dirs.append(path)
                shutil.rmtree(path)
                return
            if not os.path.isfile(path):
                raise MacroError("cannot delete %s" % path)
            os.remove(path)
            return
        if low == "rename":
            a, b = (self._eval(f, x) for x in _split_args(rest))
            la, lb = on_disk(self.local(a)), self.local(b)
            if not os.path.exists(la) or os.path.exists(on_disk(lb)):
                raise MacroError("cannot rename %s to %s" % (a, b))
            held = ntpath.basename(a).lower()
            self.rename_calls.append(held)
            if self.rename_fails.get(held):
                self.rename_fails[held] -= 1
                raise MacroError("cannot rename %s: it is in use by another program" % a)
            if ntpath.dirname(a).lower() != ntpath.dirname(b).lower():
                raise MacroError("Rename does not move a file")
            os.rename(la, created(lb))                # GC-2: the new name in capitals
            if self.rename_lies.get(held):
                self.rename_lies[held] -= 1
                raise MacroError("cannot rename %s (but it was renamed)" % a)
            lost = re.fullmatch(r"(?i)ans-(\d{6})\.txt", ntpath.basename(b))
            if lost and lost.group(1) in self.lose_answers:
                os.remove(on_disk(created(lb)))       # a test's stand-in: the answer vanished
            return
        if low == "cpstart":
            name = str(self._eval(f, rest))
            if name.lower() in self.cps:
                raise MacroError("a command processor %s is already started" % name)
            self.cps[name.lower()] = _Cp(name)
            return
        if low == "cprequest":
            a, b = _split_args(rest)
            name, text = str(self._eval(f, a)), str(self._eval(f, b))
            cp = self.cps.get(name.lower())
            if cp is None:
                raise MacroError("no command processor %s" % name)
            cp.queue.append(text)
            return
        if low == "cpterminate":
            name = str(self._eval(f, rest)).lower()
            cp = self.cps.get(name)
            if cp is None:
                raise MacroError("no command processor %s" % name)
            if cp.gen is not None or cp.queue:
                raise MacroError("a busy command processor cannot be terminated")
            if name == "cp":
                raise MacroError("the initial command processor cannot be terminated")
            del self.cps[name]
            return
        if low == "macro":
            args = _split_args(rest)
            go = len(args) > 1 and args[1].strip().lower() == "go"
            yield from self._load(f, self._eval(f, args[0]), go)
            return
        if low == "sethook":
            a, b, *_ = _split_args(rest)
            self.hooks.setdefault(str(self._eval(f, a)).lower(), []).append(str(self._eval(f, b)))
            return
        if low in CS_COMMANDS:
            if self.lost.get(low):
                yield self.lost.pop(low)              # busy with it, then it never runs
                return
            if self.slow.get(low):
                yield self.slow.pop(low)              # the processor is busy with it meanwhile
            self.ran.append((f.cp.name, s))
            if self.cs.on_command is not None:        # a test's hook, as v9.4's box called it
                self.cs.on_command(s)
            self.cs.typed.append(s)                   # what reached ChemStation, as v9.4's fake
            try:
                self.cs.execute(s)
            except _CsError as e:
                raise MacroError(str(e), 2)
            return
        if low in self.macros:
            args = [self._eval(f, a) if a else None for a in _split_args(rest)] if rest else []
            yield from self._call(word, args, f.cp, nested=_in_macro(f), statement=True)
            return
        raise MacroError("unknown command %s" % word)

    def _assign(self, f, name, value):
        key = name.lower()
        if key.startswith("_"):
            raise MacroError("a system variable can't be changed: %s" % name)
        if name.endswith("$") != isinstance(value, str):
            raise MacroError("type mismatch assigning %s" % name)
        if key in f.vars:
            f.vars[key] = value
        else:
            self.globals[key] = value

    def _filenum(self, f, text):
        m = re.fullmatch(r"#\s*(.+)", text.strip())
        if not m:
            raise MacroError("a file number must start with #")
        return int(self._num(self._eval(f, m.group(1))))

    def _print(self, f, rest):
        if rest.startswith("#"):
            parts = _split_args(rest)
            n = self._filenum(f, parts[0])
            h = self.files.get(n)
            if h is None or h.mode != "output":
                raise MacroError("file #%d is not open for output" % n)
            vals = [fmt(self._eval(f, p)) for p in parts[1:]]
            with open(h.local, "ab") as fh:
                fh.write(chemstation_bytes(" ".join(vals) + "\r\n"))
            t = self.clock()
            os.utime(h.local, (t, t))
            return
        vals = [fmt(self._eval(f, p)) for p in _split_args(rest)] if rest else []
        self.messages.append((f.cp.name, " ".join(vals)))

    def _open(self, f, rest):
        m = re.fullmatch(r"(?i)(.+?)\s+for\s+(output|input|append)\s+as\s+(#.+)", rest)
        if not m:
            raise MacroError("Open needs FOR OUTPUT, INPUT or APPEND")
        path = str(self._eval(f, m.group(1)))
        mode = m.group(2).lower()
        n = self._filenum(f, m.group(3))
        if n in self.files or n in self.open_fails:
            raise MacroError("file number #%d is in use" % n)
        local = on_disk(self.local(path))
        if mode == "input":
            if self.on_open_input is not None:
                self.on_open_input(path, local)
            if not os.path.isfile(local):
                raise MacroError("file not found: %s" % path)
            with open(local, "rb") as fh:
                raw = fh.read()
            if raw.startswith(b"\xff\xfe"):
                data = raw[2:].decode("utf-16-le", "replace")
            elif self.input_reads_ansi:
                data = raw.decode("cp1252")
            else:                                    # an ANSI file read as UTF-16: garbage
                data = raw.decode("utf-16-le", "replace")
            lines = data.split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            self.files[n] = _File(path, local, "input", lines)
            return
        if not os.path.isdir(os.path.dirname(local)):
            raise MacroError("no such folder: %s" % path)
        if os.path.isdir(local):
            raise MacroError("%s is a folder" % path)
        new = not os.path.exists(local)            # GC-2: a new file keeps the case given
                                                    # (heartbeat.txt); Rename gives capitals
        with open(local, "wb" if mode == "output" else "ab") as fh:
            if mode == "output" or new:
                fh.write(b"\xff\xfe")             # GC-2: UTF-16 LE with a BOM
        t = self.clock()
        os.utime(local, (t, t))
        self.files[n] = _File(path, local, "output")

    def _input(self, f, rest):
        m = re.fullmatch(r'(?i)using\s+(#[^,]+),\s*"L"\s*,\s*(\w+\$)', rest)
        if not m:
            raise MacroError("only Input Using #n, \"L\", a$ is used")
        n = self._filenum(f, m.group(1))
        h = self.files.get(n)
        if h is None or h.mode != "input":
            raise MacroError("file #%d is not open for input" % n)
        if h.at >= len(h.lines):
            raise MacroError("end of file #%d" % n)
        line = h.lines[h.at]
        h.at += 1
        if self.input_strips_cr:
            line = line.rstrip("\r")
        self._assign(f, m.group(2), line)

    # ── expressions ──
    def _eval(self, f, text, cond=False):
        """A value, or (``cond``) an If/While condition: help (If.htm, While.htm)
        defines =, <>, <, >, <=, >= and AND, OR, NOT only there, never as a value
        (GC-2: "(1 = 1)" printed was "Syntax Error in cmd/fct Evaluate.")."""
        toks = _tokens(text)
        p = _Parser(self, f, toks, cond)
        v = p.expr()
        if p.i != len(toks):
            raise MacroError("syntax error in %r" % text)
        return v

    @staticmethod
    def _num(v):
        if not isinstance(v, float):
            raise MacroError("a number was expected, not %r" % (v,))
        return v

    def var(self, f, name):
        key = name.lower()
        if key in f.vars:
            return f.vars[key]
        if key in self.globals:
            return self.globals[key]
        if key == "_error":
            return float(f.cp.err_num)
        if key == "_errmsg$":
            return f.cp.err_msg
        if key == "_sequence":
            return Reg("_SEQUENCE")
        if key == "_offline":
            return float(self.offline)
        if key == "_autopath$":
            return self.autopath
        if key in NUMERIC_VARS or key in TEXT_VARS:
            canon = {"acqstatus$": "ACQSTATUS$", "_sequenceon": "_SequenceOn",
                     "_methodon": "_MethodOn", "_instname$": "_InstName$",
                     "_methfile$": "_MethFile$"}.get(key)
            if canon is None:
                return "" if key.endswith("$") else 0.0
            try:
                v = self.cs._value(canon)
            except _CsError as e:                    # ChemStation's own error: trapped
                raise MacroError(str(e), 3)
            return float(v) if key in NUMERIC_VARS else v
        raise MacroError("undefined variable %s" % name)

    def function(self, f, name, args):
        low = name.lower()
        if low == "len":
            return float(len(args[0]))
        if low == "instr":
            return float(args[0].find(args[1]) + 1)
        if low == "asc":
            if not args[0]:
                raise MacroError("Asc of an empty string")
            return float(ord(args[0][0]))
        if low == "chr$":
            return chr(int(args[0]))
        if low == "val":
            try:
                return float(args[0])
            except ValueError:
                return 0.0
        if low == "val$":
            return val_s(self._num(args[0]))
        if low == "floor":
            return float(math.floor(self._num(args[0])))
        if low == "time":
            return float(self.clock() + self.time_offset)
        if low == "cpname$":
            i = int(args[0])
            if i == 0:
                return f.cp.name
            names = [cp.name for cp in self.cps.values()]
            return names[i - 1] if 1 <= i <= len(names) else ""
        if low == "findfile$":
            pattern, _attr, sep = (args + [None, None, None])[:3]
            folder, pat = ntpath.split(pattern)
            if any(ch in folder for ch in "*?"):
                return ""
            local = self.local(folder)
            names = sorted(n for n in os.listdir(local) if fnmatch.fnmatch(n.lower(), pat.lower()))
            if self.findfile_upper:
                names = [n.upper() for n in names]
            if self.findfile_reverse:
                names.reverse()
            return (sep if sep is not None else "|").join(names)
        if low == "startsequenceallowed":
            return float(self.cs._value("StartSequenceAllowed()"))
        if low in ("tabval", "tabtext$", "tabhdrval", "tabcolname$", "tabcoltype"):
            return self._table(name, args)
        if low in self.macros:
            return self._call_now(name, args, f.cp)
        raise MacroError("unknown function %s" % name)

    def _table(self, name, args):
        canon = {"tabval": "TabVal", "tabtext$": "TabText$", "tabhdrval": "TabHdrVal",
                 "tabcolname$": "TabColName$", "tabcoltype": "TabColType"}[name.lower()]
        parts = []
        for a in args:
            if isinstance(a, Reg):
                parts.append(a.text())
            elif isinstance(a, float):
                parts.append("%d" % a)
            else:
                parts.append('"%s"' % a)
        text = "%s(%s)" % (canon, ", ".join(parts))
        try:
            v = self.cs._value(text, raw=True)   # a number as stored, never pre-printed
        except _CsError as e:
            raise MacroError(str(e), 3)
        return v if canon in ("TabText$", "TabColName$") else float(v)


def _true(v):
    return (v != 0.0) if isinstance(v, float) else bool(v)


class _Parser:
    def __init__(self, cs, f, toks, cond=False):
        self.cs, self.f, self.t, self.i = cs, f, toks, 0
        self.cond = cond                 # an If/While condition: comparisons allowed

    def peek(self, kind=None, value=None):
        if self.i >= len(self.t):
            return None
        k, v = self.t[self.i]
        if kind and k != kind:
            return None
        if value is not None and (str(v).lower() != value):
            return None
        return self.t[self.i]

    def take(self, kind=None, value=None):
        tok = self.peek(kind, value)
        if tok is None:
            raise MacroError("syntax error")
        self.i += 1
        return tok

    def expr(self):
        if not self.cond:
            return self.add()            # a value: no comparison, no AND/OR/NOT
        v = self.and_()
        while self.peek("id", "or"):
            self.take()
            w = self.and_()
            v = 1.0 if (_true(v) or _true(w)) else 0.0
        return v

    def and_(self):
        v = self.not_()
        while self.peek("id", "and"):
            self.take()
            w = self.not_()
            v = 1.0 if (_true(v) and _true(w)) else 0.0
        return v

    def not_(self):
        if self.peek("id", "not"):
            self.take()
            return 0.0 if _true(self.not_()) else 1.0
        return self.cmp()

    def cmp(self):
        v = self.add()
        tok = self.peek("op")
        if tok and tok[1] in ("=", "<>", "<", ">", "<=", ">="):
            op = self.take()[1]
            w = self.add()
            if isinstance(v, str) != isinstance(w, str):
                raise MacroError("a string compared with a number")
            if isinstance(v, str) and op not in ("=", "<>"):
                raise MacroError("only = and <> compare strings")
            return 1.0 if {"=": v == w, "<>": v != w, "<": v < w, ">": v > w,
                           "<=": v <= w, ">=": v >= w}[op] else 0.0
        return v

    def add(self):
        v = self.mul()
        while self.peek("op") and self.peek("op")[1] in ("+", "-"):
            op = self.take()[1]
            w = self.mul()
            if isinstance(v, str) or isinstance(w, str):
                if op != "+" or not (isinstance(v, str) and isinstance(w, str)):
                    raise MacroError("type mismatch in %s" % op)
                v = v + w
            else:
                v = v + w if op == "+" else v - w
        return v

    def mul(self):
        v = self.unary()
        while self.peek("op") and self.peek("op")[1] in ("*", "/"):
            op = self.take()[1]
            w = self.unary()
            v = MacroChemStation._num(v)
            w = MacroChemStation._num(w)
            v = v * w if op == "*" else v / w
        return v

    def unary(self):
        if self.peek("op", "-"):
            self.take()
            return -MacroChemStation._num(self.unary())
        return self.postfix()

    def postfix(self):
        v = self.primary()
        while self.peek("op", "["):
            self.take()
            a = self.expr()
            if self.peek("op", ":"):
                self.take()
                b = self.expr()
                self.take("op", "]")
                if not isinstance(v, str):
                    raise MacroError("only a string can be sliced")
                a, b = int(a), int(b)
                if a < 1 or b > len(v) or b < a:
                    raise MacroError("substring [%d:%d] out of range for %r" % (a, b, v))
                v = v[a - 1:b]
            else:
                self.take("op", "]")
                if not isinstance(v, Reg):
                    raise MacroError("an index needs a register")
                v = Reg(v.name, int(a))
        return v

    def primary(self):
        tok = self.peek()
        if tok is None:
            raise MacroError("syntax error: expression ends early")
        k, v = tok
        if k == "num":
            self.i += 1
            return v
        if k == "str":
            self.i += 1
            return v
        if k == "op" and v == "(":
            self.i += 1
            x = self.expr()
            self.take("op", ")")
            return x
        if k == "id":
            self.i += 1
            low = v.lower()
            if self.peek("op", "("):
                self.take()
                if low in ("filestat", "check"):
                    sel = self.take("id")[1].lower()
                    self.take("op", ",")
                    if low == "check":
                        name = self.take("id")[1].lower()
                        self.take("op", ")")
                        if sel == "variable":
                            return 1.0 if (name in self.f.vars or name in self.cs.globals
                                           or name in ("_offline", "_autopath$")) else 0.0
                        if sel == "macro":
                            return 1.0 if name in self.cs.macros else 0.0
                        raise MacroError("Check selector %s" % sel)
                    arg = self.expr()
                    self.take("op", ")")
                    return self.cs.filestat(sel, arg)
                args = []
                if self.peek("op", ")"):
                    self.take()
                else:
                    while True:
                        if self.peek("op", ",") or self.peek("op", ")"):
                            args.append(None)
                        else:
                            args.append(self.expr())
                        if self.peek("op", ","):
                            self.take()
                            continue
                        self.take("op", ")")
                        break
                return self.cs.function(self.f, v, args)
            if low in ("and", "or", "not"):
                raise MacroError("syntax error near %s" % v)
            if low in self.cs.macros:
                return self.cs.function(self.f, v, [])
            return self.cs.var(self.f, v)
        raise MacroError("syntax error near %r" % (v,))


def _filestat(self, sel, path):
    """help: FileStat.htm: MODE -1 none, 1 file, 2 folder; TIME the time in seconds."""
    local = on_disk(self.local(str(path)))
    if sel == "mode":
        if os.path.isdir(local):
            return 2.0
        return 1.0 if os.path.isfile(local) else -1.0
    if sel == "time":
        return float(int(os.stat(local).st_mtime)) if os.path.exists(local) else -1.0
    raise MacroError("FileStat selector %s" % sel)


MacroChemStation.filestat = _filestat
