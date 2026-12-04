"""An in-memory ChemStation behind the Transport interface (spec §19).

Time is virtual: the fake reads ``clock()`` on every call and moves a run
through PRERUN -> INJECTING -> RUN -> POSTRUN -> cooldown NOTREADY -> STANDBY
by the elapsed time (``Timing``). It accepts only the command strings ops.py
may send and raises ``FakeRejected`` for anything else, so a test proves
nothing else reached ChemStation. ``executed`` records every execute.

Scripted behaviours: ``fault`` for the next RunMethod ("error",
"stuck-prerun", "no-injection", "no-start"); ``start_external_run()`` (a run
started at the PC); ``quit()``/``launch()`` (ChemStation closed ->
DdeNoServer); ``set_cp_busy(seconds)``; ``dde_fault`` ("error" | "timeout")
for every call; ``force`` = (ACQSTATUS$, _MethodOn) to pin the status.

Its folders (``meth_path``, ``data_path``, ``seq_path``) are always in a
temp folder (``root``, else a new one), with a method folder for each of
``methods``: ops checks the method folder on disk, and on a GC PC the real
C:\\Chem32\\1\\METHODS exists (GC-2, 2026-12-03). A path outside the temp
folder is refused (``FakeRejected``), so a real-looking path never leaks.
Python 3.9, stdlib only (it runs in the agent CI)."""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import weakref
from pathlib import Path

_AGENT = Path(__file__).resolve().parents[2] / "agent"
if str(_AGENT) not in sys.path:
    sys.path.insert(0, str(_AGENT))

from gc_agent.chemstation.transport import (  # noqa: E402
    TOPIC_CPNOWAIT, TOPIC_CPWAIT, TOPIC_SYSTEM, DdeError, DdeNoServer, DdeTimeout, Transport,
    check_execute, check_request)

FAULTS = (None, "error", "stuck-prerun", "no-injection", "no-start")
LOAD_RE = re.compile(r'LoadMethod _MethPath\$, "([A-Za-z0-9_-]{1,32}\.M)"')
SAMPLE_RE = re.compile(r'_SAMPLE\$ = "([A-Za-z0-9 _.\-]{1,40})"')
RUN_RE = re.compile(r'RunMethod _DataPath\$,, "([A-Za-z0-9_-]{1,32})"')


class FakeRejected(AssertionError):
    """ChemStation was sent a command ops.py may never send."""


class Timing:
    def __init__(self, prerun=30.0, injecting=10.0, run=600.0, postrun=20.0, cooldown=120.0):
        self.prerun = prerun
        self.injecting = injecting
        self.run = run
        self.postrun = postrun
        self.cooldown = cooldown

    @property
    def total(self):
        return self.prerun + self.injecting + self.run + self.postrun


def _temp_only(path):
    """``path`` if it is a folder path inside the temp folder, else FakeRejected."""
    if path is None or path == "":
        return path
    tmp = os.path.realpath(tempfile.gettempdir())
    p = str(path)
    if (not os.path.isabs(p) or p.replace("/", "\\").lower().startswith("c:\\chem32")
            or not os.path.realpath(p).startswith(tmp + os.sep)):
        raise FakeRejected("the fake ChemStation's folders must be temp folders, not %r" % (p,))
    return p


class FakeChemStation(Transport):
    def __init__(self, clock, *, inst_name="GC2", method="DIESEL.M", root=None,
                 meth_path=None, data_path=None, seq_path=None,
                 timing=None, vial_variable="TESTVIAL", abort_command="TESTABORT"):
        self.clock = clock
        self.timing = timing or Timing()
        self.inst_name = inst_name
        self.method = method
        self.methods = {"DIESEL.M", "GASOLINE.M"}
        if root is None:
            root = tempfile.mkdtemp(prefix="fake-chemstation-")
            weakref.finalize(self, shutil.rmtree, root, True)
        root = Path(_temp_only(os.path.abspath(str(root))))
        for sub in ("METHODS", "DATA", "SEQUENCE"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        for m in self.methods:
            (root / "METHODS" / m).mkdir(exist_ok=True)
        self.meth_path = meth_path if meth_path is not None else str(root / "METHODS")
        self.data_path = data_path if data_path is not None else str(root / "DATA")
        self.seq_path = seq_path if seq_path is not None else str(root / "SEQUENCE")
        self.data_file = ""
        self.sample = ""
        self.vial = None
        self.vial_variable = vial_variable
        self.abort_command = abort_command
        self.load_seconds = 5.0
        self.sequence_on = 0
        self.running = True          # ChemStation is open
        self.dde_fault = None        # None | "error" | "timeout": every call fails
        self.fault = None            # applies to the next RunMethod (FAULTS)
        self.force = None            # (ACQSTATUS$, _MethodOn) that wins over the run
        self.ignore_sets = set()     # "sample" | "vial": accepted but not taken
        self.executed = []           # (topic, command, wait, timeout_s), rejected ones too
        self.requests = []           # (topic, item)
        self.runs = []               # every run started (RunMethod or at the PC)
        self.closes = 0
        self._run = None
        self._cool_until = None
        self._busy_until = None

    # ── its folders: temp only ────────────────────────────────────────────
    @property
    def meth_path(self):
        return self._meth_path

    @meth_path.setter
    def meth_path(self, value):
        self._meth_path = _temp_only(value)

    @property
    def data_path(self):
        return self._data_path

    @data_path.setter
    def data_path(self, value):
        self._data_path = _temp_only(value)

    @property
    def seq_path(self):
        return self._seq_path

    @seq_path.setter
    def seq_path(self, value):
        self._seq_path = _temp_only(value)

    # ── scripting ─────────────────────────────────────────────────────────
    def quit(self):
        self.running = False

    def launch(self):
        self.running = True

    def set_cp_busy(self, seconds):
        self._busy_until = self.clock() + seconds

    def executed_commands(self):
        return [c for _t, c, _w, _s in self.executed]

    # ── Transport ─────────────────────────────────────────────────────────
    def close(self):
        self.closes += 1

    def request(self, topic, item):
        check_request(topic, item)
        self._gate()
        self.requests.append((topic, item))
        if topic == TOPIC_SYSTEM:
            if item == "Status":
                return "BUSY" if self._cp_busy() else "READY"
            if item == "Topics":
                return "SYSTEM\tCPWAIT\tCPNOWAIT"
            if item == "SysItems":
                return "Topics\tSysItems\tStatus"
            raise DdeError("SYSTEM has no item %s" % item)
        values = self.values()
        if item not in values:
            raise DdeError("ChemStation has no variable %s" % item)
        return values[item]

    def execute(self, topic, command, wait, timeout_s):
        check_execute(topic, command, wait, timeout_s)
        self._gate()
        self.executed.append((topic, command, wait, timeout_s))
        self._tick()
        m = LOAD_RE.fullmatch(command)
        if m:
            if topic != TOPIC_CPWAIT:
                raise FakeRejected("LoadMethod must be sent with CPWAIT: %r" % (command,))
            return self._load(m.group(1), timeout_s)
        m = SAMPLE_RE.fullmatch(command)
        if m:
            if "sample" not in self.ignore_sets:
                self.sample = m.group(1)
            return None
        if self.vial_variable:
            m = re.fullmatch(re.escape(self.vial_variable) + r" = ([0-9]{1,3})", command)
            if m and 1 <= int(m.group(1)) <= 150:
                if "vial" not in self.ignore_sets:
                    self.vial = int(m.group(1))
                return None
        if topic != TOPIC_CPNOWAIT:
            raise FakeRejected("only LoadMethod, the sample name and the vial are sent with"
                               " CPWAIT: %r" % (command,))
        m = RUN_RE.fullmatch(command)
        if m:
            return self._run_method(m.group(1))
        if self.abort_command is not None and command == self.abort_command:
            return self._abort()
        raise FakeRejected("ChemStation was sent a command ops.py may not send: %r" % (command,))

    def start_external_run(self, data_file, sample):
        """A run started by a person at the PC (not over DDE)."""
        self.sample = sample
        self._start_run(data_file, external=True)

    def clear_error(self):
        if self._run is not None:
            self._run["ended_at"] = self.clock()
            self._run["injected"] = False
        self._run = None

    def _load(self, method, timeout_s):
        if method not in self.methods:
            raise DdeError("LoadMethod: %s not found" % method)
        if self.acq()[1] == 1:
            raise DdeError("LoadMethod: a run is in progress")
        if self.load_seconds > timeout_s:
            self.clock.advance(timeout_s)
            raise DdeTimeout("LoadMethod did not finish within %s s" % timeout_s)
        self.clock.advance(self.load_seconds)
        self.method = method
        return None

    def _run_method(self, data_file):
        acq, method_on = self.acq()
        if method_on == 1 or acq != "STANDBY":
            raise DdeError("RunMethod refused: ChemStation is %s" % acq)
        fault, self.fault = self.fault, None
        if fault == "no-start":
            self.runs.append({"data_file": data_file, "sample": self.sample, "vial": self.vial,
                              "method": self.method, "external": False, "started": False,
                              "aborted": False, "injected": False})
            return None
        self._start_run(data_file, external=False, fault=fault)
        return None

    def _start_run(self, data_file, external, fault=None):
        r = {"t0": self.clock(), "timing": self.timing, "fault": fault, "data_file": data_file,
             "sample": self.sample, "vial": self.vial, "method": self.method,
             "external": external, "started": True, "aborted": False, "injected": None}
        self.runs.append(r)
        self._run = r
        self._cool_until = None

    def _abort(self):
        r = self._run
        if r is not None:
            r["aborted"] = True
            r["ended_at"] = self.clock()
            r["injected"] = False
        self._run = None
        self._cool_until = None
        return None

    # ── state ─────────────────────────────────────────────────────────────
    def values(self):
        acq, method_on = self.acq()
        v = {"ACQSTATUS$": acq, "_MethodOn": str(method_on),
             "_SequenceOn": str(self.sequence_on), "_MethPath$": self.meth_path,
             "_MethFile$": self.method, "_DataPath$": self.data_path,
             "_DataFile$": self.data_file, "_SAMPLE$": self.sample,
             "_InstName$": self.inst_name}
        if self.vial_variable:
            v[self.vial_variable] = "" if self.vial is None else "%d" % self.vial
        return v

    def acq(self):
        """(ACQSTATUS$, _MethodOn) now."""
        self._tick()
        if self.force is not None:
            return self.force
        now = self.clock()
        r = self._run
        if r is not None:
            T = r["timing"]
            t = now - r["t0"]
            if r["fault"] == "stuck-prerun" or t < T.prerun:
                return "PRERUN", 1
            if t < T.prerun + T.injecting:
                return "INJECTING", 1
            if r["fault"] == "error":
                return "ERROR", 0
            if t < T.prerun + T.injecting + T.run:
                return "RUN", 1
            return "POSTRUN", 1
        if self._cool_until is not None and now < self._cool_until:
            return "NOTREADY", 0
        return "STANDBY", 0

    def _tick(self):
        r = self._run
        if r is None:
            return
        T = r["timing"]
        t = self.clock() - r["t0"]
        if r["fault"] in ("stuck-prerun", "error"):
            return
        if r["fault"] == "no-injection":
            if t >= T.prerun:
                self._finish(r, r["t0"] + T.prerun, injected=False)
            return
        if t >= T.prerun + T.injecting:
            self.data_file = r["data_file"]
        if t >= T.total:
            self._finish(r, r["t0"] + T.total, injected=True)

    def _finish(self, r, at, injected):
        r["ended_at"] = at
        r["injected"] = injected
        if injected:
            self.data_file = r["data_file"]
        self._run = None
        self._cool_until = at + (self.timing.cooldown if injected else 0.0)

    def _cp_busy(self):
        return self._busy_until is not None and self.clock() < self._busy_until

    def _gate(self):
        if not self.running:
            raise DdeNoServer("ChemStation is not running")
        if self.dde_fault == "timeout":
            raise DdeTimeout("scripted DDE timeout")
        if self.dde_fault == "error":
            raise DdeError("scripted DDE error")
