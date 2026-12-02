"""Status reads and the events they raise (spec §4 poller, §5 events).

``read_status`` reads the status set over the transport; nothing here ever
executes a command. ``Watcher`` turns successive reads into events. Events
carry ``at`` as clock seconds; the outbox numbers and dates them."""
from __future__ import annotations

import os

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
