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
