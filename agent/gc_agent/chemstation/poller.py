"""Status reads and the events they raise (spec §4 poller, §5 events).

``read_status`` reads the status set over the transport; nothing here ever
executes a command. ``Watcher`` turns successive reads into events. Events
carry ``at`` as clock seconds; the outbox numbers and dates them."""
from __future__ import annotations

import os
import time

from . import rules
from .transport import TOPIC_CPNOWAIT, TOPIC_SYSTEM

STATUS_ITEMS = (
    ("acq_status", "ACQSTATUS$"),
    ("method_on", "_MethodOn"),
    ("sequence_on", "_SequenceOn"),
    ("meth_path", "_MethPath$"),
    ("method", "_MethFile$"),
    ("data_path", "_DataPath$"),
    ("data_file", "_DataFile$"),
    ("sample", "_SAMPLE$"),
    ("inst_name", "_InstName$"),
)
INT_KEYS = ("method_on", "sequence_on")
MAX_TEXT = 200
MAX_METHODS = 500
IDLE_STATES = ("STANDBY", "NOTREADY")
ERROR_STATES = ("ERROR", "BREAK")
EVENT_KINDS = ("state", "pre-run", "post-run", "method-loaded", "cs-closed", "stuck", "error",
               "no-injection", "external-run")
PROBLEM_KINDS = ("stuck", "error", "no-injection", "external-run")


def _text(raw):
    if raw is None:
        return None
    s = str(raw).replace("\0", "").strip()
    return s[:MAX_TEXT] if s else None


def _flag(raw):
    s = _text(raw)
    if s is None:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if v == 0:
        return 0
    if v == 1:
        return 1
    return None


def read_status(t):
    """A fresh read of SYSTEM Status and every STATUS_ITEMS variable.
    DdeError propagates (the caller decides what a failed read means)."""
    cp = _text(t.request(TOPIC_SYSTEM, "Status"))
    st = {"cp_status": cp.upper() if cp else None}
    for key, item in STATUS_ITEMS:
        raw = t.request(TOPIC_CPNOWAIT, item)
        st[key] = _flag(raw) if key in INT_KEYS else _text(raw)
    if st["acq_status"]:
        st["acq_status"] = st["acq_status"].upper()
    return st


def is_running(st):
    """A run is going on: INJECTING or RUN, or PRERUN/POSTRUN with _MethodOn 1."""
    acq = st.get("acq_status")
    return acq in ("INJECTING", "RUN") or (acq in ("PRERUN", "POSTRUN") and st.get("method_on") == 1)


def is_idle(st):
    """No run and no method on: STANDBY or NOTREADY with _MethodOn 0."""
    return st.get("acq_status") in IDLE_STATES and st.get("method_on") == 0


def not_ready(st):
    """Idle but not ready (spec §4 "wait"): NOTREADY, or PRERUN with _MethodOn 0."""
    return st.get("method_on") == 0 and st.get("acq_status") in ("NOTREADY", "PRERUN")


def list_methods(meth_path):
    """The *.M method folders in *meth_path* (sorted, valid names only, at
    most 500; a lower-case ``.m`` is given as ``.M``), or None when the
    folder cannot be read."""
    if not meth_path or not os.path.isdir(meth_path):
        return None
    names = set()
    try:
        with os.scandir(meth_path) as it:
            for e in it:
                try:
                    if not e.is_dir():
                        continue
                except OSError:
                    continue
                n = e.name
                if n[-2:] == ".m":
                    n = n[:-2] + ".M"
                if rules.valid_method(n):
                    names.add(n)
    except OSError:
        return None
    return sorted(names)[:MAX_METHODS]


def event(at, kind, frm=None, to=None, method=None, data_file=None, detail=None):
    return {"at": at, "kind": kind, "from": frm, "to": to, "method": method,
            "data_file": data_file, "detail": detail}


class Watcher:
    """Successive status reads -> events. ``state`` on every ACQSTATUS$
    change (not on the first read), ``error`` on entering ERROR/BREAK,
    ``external-run`` once per run the runner does not own, ``stuck`` once
    per episode of idle-and-not-ready (unless the runner holds a go) or
    SYSTEM BUSY lasting ``stuck_minutes``, and, unless a hook log supplies
    them (``emit_method_and_close`` False), ``method-loaded`` and
    ``cs-closed``."""

    def __init__(self, clock):
        self.clock = clock
        self.emit_method_and_close = True
        self.last = None
        self.connected = False
        self.acq_since = None
        self.busy_since = None
        self.not_ready_since = None
        self.external = False
        self._raised = set()

    def busy_for(self):
        return self.clock() - self.busy_since if self.busy_since is not None else 0.0

    def observe(self, st, owns_run=False, holds_go=False, stuck_minutes=10):
        now = self.clock()
        ev = []
        if st is None:
            if self.connected and self.emit_method_and_close:
                ev.append(event(now, "cs-closed", detail="ChemStation stopped answering DDE"))
            self.connected = False
            self.last = None
            self.acq_since = self.busy_since = self.not_ready_since = None
            self.external = False
            self._raised.clear()
            return ev
        prev = self.last
        acq = st.get("acq_status")
        before = prev.get("acq_status") if prev is not None else None
        if prev is None or before != acq:
            self.acq_since = now
            if prev is not None:
                ev.append(event(now, "state", frm=before, to=acq, method=st.get("method"),
                                data_file=st.get("data_file")))
            if acq in ERROR_STATES:
                ev.append(event(now, "error", frm=before, to=acq, method=st.get("method"),
                                data_file=st.get("data_file"),
                                detail="ChemStation is in %s" % acq))
        if (prev is not None and self.emit_method_and_close and st.get("method")
                and st.get("method") != prev.get("method")):
            ev.append(event(now, "method-loaded", method=st.get("method")))
        if is_running(st):
            if not self.external and not owns_run:
                ev.append(event(now, "external-run", frm=before, to=acq, method=st.get("method"),
                                data_file=st.get("data_file"),
                                detail="a run was started at the PC"))
                self.external = True
        else:
            self.external = False
        limit = stuck_minutes * 60
        if not_ready(st) and not owns_run and not holds_go:
            if self.not_ready_since is None:
                self.not_ready_since = now
            if now - self.not_ready_since >= limit and "not-ready" not in self._raised:
                ev.append(event(now, "stuck", to=acq, method=st.get("method"),
                                detail="idle and not ready (%s) for %d min" % (acq, stuck_minutes)))
                self._raised.add("not-ready")
        else:
            self.not_ready_since = None
            self._raised.discard("not-ready")
        if st.get("cp_status") == "BUSY":
            if self.busy_since is None:
                self.busy_since = now
            if now - self.busy_since >= limit and "busy" not in self._raised:
                ev.append(event(now, "stuck", to=acq,
                                detail="ChemStation's command processor busy for %d min"
                                % stuck_minutes))
                self._raised.add("busy")
        else:
            self.busy_since = None
            self._raised.discard("busy")
        self.connected = True
        self.last = dict(st)
        return ev


HOOK_KINDS = {"prerun": "pre-run", "postrun": "post-run", "loadmethod": "method-loaded",
              "closeapp": "cs-closed"}
HOOK_READ_MAX = 64 * 1024
HOOK_OFFSET_KEY = "cs_hook_offset"
HOOK_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S", "%d.%m.%Y %H:%M:%S",
                     "%d-%b-%y %H:%M:%S", "%m/%d/%y %H:%M:%S")


class HookLog:
    """The optional hook macro's log (hooks/asap_hooks.mac): one line per
    ChemStation hook, tab-separated: <date time>, <hook>, <_MethFile$>,
    <_DataFile$>. Read from the offset kept in ledger kv (committed by
    commit() once the events are queued); on first sight it starts at the
    end (no history); a shorter file is read again from the start; only
    complete lines are read, at most 64 KiB a call. A time it cannot read is
    the time the line was read."""

    def __init__(self, path, ledger, clock=time.time):
        self.path = str(path)
        self.ledger = ledger
        self.clock = clock
        self._pending = None

    def exists(self):
        return os.path.isfile(self.path)

    def read_new(self):
        self._pending = None
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        raw = self.ledger.get_kv(HOOK_OFFSET_KEY)
        if raw is None:
            self.ledger.set_kv(HOOK_OFFSET_KEY, size)
            return []
        try:
            off = int(raw)
        except ValueError:
            off = 0
        if size < off:
            off = 0
        if size == off:
            return []
        try:
            with open(self.path, "rb") as fh:
                fh.seek(off)
                data = fh.read(HOOK_READ_MAX)
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            if len(data) >= HOOK_READ_MAX:
                self._pending = off + len(data)          # one huge line: skip it
            return []
        self._pending = off + end + 1
        out = []
        for line in data[:end + 1].split(b"\n"):
            ev = self._parse(line.decode("cp1252", "replace").strip("\r\n"))
            if ev is not None:
                out.append(ev)
        return out

    def commit(self):
        if self._pending is not None:
            self.ledger.set_kv(HOOK_OFFSET_KEY, self._pending)
            self._pending = None

    def _parse(self, line):
        parts = line.split("\t")
        if len(parts) < 2:
            return None
        kind = HOOK_KINDS.get(parts[1].strip().replace(" ", "").casefold())
        if kind is None:
            return None
        method = _text(parts[2]) if len(parts) > 2 else None
        data_file = _text(parts[3]) if len(parts) > 3 else None
        return event(self._time(parts[0].strip()), kind, method=method, data_file=data_file,
                     detail="ChemStation hook")

    def _time(self, s):
        for fmt in HOOK_TIME_FORMATS:
            try:
                return time.mktime(time.strptime(s, fmt))
            except (ValueError, OverflowError):
                continue
        return self.clock()
