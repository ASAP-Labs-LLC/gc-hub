"""The allowlist (spec §4): the ONLY module that builds ChemStation command
strings and the only one that sends them (``_send``, which logs every one).

Each command comes from a ``_cmd_*`` builder that takes one argument and
validates it with rules.py before anything is formatted; the AST test
(tests/agent/test_cs_ops_ast.py) proves no other code reaches
``Transport.execute``. Ops: load-method, run-vial, abort.

Phase 0 (master §9): VIAL_VARIABLE and ABORT_COMMAND stay None until the
probe and a supervised try on GC-2 confirm them; until then run-vial and
abort refuse with PHASE0 and the heartbeat says vial_supported /
abort_supported false.

v9.4 (spec §27): this DDE path stays disabled for good. It is never built
(DDE is locked, rules.BRIDGE_LOCKED), and the hub's runs go through
ChemStation's own sequence instead (cmdbuild, seqtable, seqrunner; v9.5:
over the GC Hub macro, macrolink; v9.4's command line is gone); the run-vial/vial-variable path that phase
0 never confirmed is kept only so a rollback reads the same code.

Consent (chemstation.enabled and control_enabled, the tray's Allow remote
control) is a callable checked again right before every command, so turning
it off during a 60 s LoadMethod stops the vial before anything else is sent."""
from __future__ import annotations

import logging
import os
import re

from . import rules
from .poller import is_idle, is_running, not_ready, read_status
from .transport import TOPIC_CPNOWAIT, TOPIC_CPWAIT, DdeError, DdeTimeout

log = logging.getLogger("gc_agent.chemstation.ops")

VIAL_VARIABLE = None
ABORT_COMMAND = None
PHASE0 = "not confirmed on this ChemStation yet (phase 0)"
CONSENT_OFF = "remote control is off at this PC (tray: Allow remote control)"
CONSENT_LOST = "remote control was turned off at the PC"
_VARIABLE_RE = re.compile(r"_?[A-Za-z][A-Za-z0-9_]{0,31}")
_ABORT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")

LOAD_TIMEOUT_S = 60
SET_TIMEOUT_S = 30            # _SAMPLE$ and the vial: CPWAIT up to 30 s each, then read back
NOWAIT_TIMEOUT_S = 10
RUN_START_CHECK_S = 60
ABORT_CHECK_S = 120
CP_BUSY_REFUSE_S = 60

READY = "ready"
WAIT = "wait"
REFUSE = "refuse"


class OpError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class BadArgument(OpError):
    """An argument failed rules.py; nothing was sent."""


class Refused(OpError):
    """A real fault, consent off or phase 0; nothing was sent."""


class NotReady(OpError):
    """ChemStation is idle but not ready; nothing was sent: wait."""


class Failed(OpError):
    """A command could not be sent, or its post-check failed."""


def supported(op):
    if op == "run-vial":
        return VIAL_VARIABLE is not None
    if op == "abort":
        return ABORT_COMMAND is not None
    return op == "load-method"


# ── the command builders: one validated argument each ─────────────────────
def _cmd_load_method(method):
    if not rules.valid_method(method):
        raise BadArgument("bad method name %r" % (method,))
    return 'LoadMethod _MethPath$, "%s"' % method


def _cmd_set_sample(name):
    if not rules.valid_sample_name(name):
        raise BadArgument("bad sample name %r" % (name,))
    return '_SAMPLE$ = "%s"' % name


def _cmd_set_vial(vial):
    if not rules.valid_vial(vial, rules.TRAY_MAX):
        raise BadArgument("bad vial %r" % (vial,))
    if not isinstance(VIAL_VARIABLE, str) or not _VARIABLE_RE.fullmatch(VIAL_VARIABLE):
        raise Refused(PHASE0)
    return "%s = %d" % (VIAL_VARIABLE, vial)


def _cmd_run_method(data_file):
    if not rules.valid_data_file(data_file):
        raise BadArgument("bad data file name %r" % (data_file,))
    return 'RunMethod _DataPath$,, "%s"' % data_file


def _cmd_abort():
    if not isinstance(ABORT_COMMAND, str) or not _ABORT_RE.fullmatch(ABORT_COMMAND):
        raise Refused(PHASE0)
    return ABORT_COMMAND


def _consent_now(consent):
    """*consent* is a callable (asked now) or a plain value."""
    return bool(consent() if callable(consent) else consent)


def _send(t, topic, command, wait, timeout_s, consent):
    """The one place a command reaches ChemStation. Consent is asked right
    before it is sent (Refused, nothing sent, when it is off); every command
    is logged."""
    if not _consent_now(consent):
        log.warning("not sending %s: %s", command, CONSENT_LOST)
        raise Refused(CONSENT_LOST)
    log.info("DDE execute %s: %s", topic, command)
    try:
        t.execute(topic, command, wait, timeout_s)
    except DdeError as exc:
        log.warning("DDE execute %s failed: %s (%s)", topic, command, exc)
        raise


def _same_name(a, b):
    """ChemStation's instrument name vs the hub's: trimmed and casefolded."""
    return isinstance(a, str) and isinstance(b, str) and a.strip().casefold() == b.strip().casefold()


def interlock(st, consent, expected_inst=None, busy_for_s=0.0):
    """Spec §4's interlocks on a fresh read -> (READY | WAIT | REFUSE, reason).

    Refuse (a real fault): consent off; SYSTEM BUSY for over 60 s;
    _SequenceOn 1 or _MethodOn 1 (or unreadable); _InstName$ not the hub's
    instrument_name; ERROR/BREAK or any other non-idle state. Wait (keep the
    go): NOTREADY, or PRERUN with _MethodOn 0 (the oven cooling), or SYSTEM
    BUSY for up to 60 s."""
    if not consent:
        return REFUSE, CONSENT_OFF
    if st.get("cp_status") == "BUSY" and busy_for_s > CP_BUSY_REFUSE_S:
        return REFUSE, ("ChemStation's command processor has been busy for over %d s"
                        % CP_BUSY_REFUSE_S)
    if st.get("sequence_on") == 1:
        return REFUSE, "a ChemStation sequence is running"
    if st.get("method_on") == 1:
        return REFUSE, "a method is running in ChemStation"
    if st.get("sequence_on") is None or st.get("method_on") is None:
        return REFUSE, "ChemStation's _MethodOn or _SequenceOn could not be read"
    if expected_inst is not None and not _same_name(st.get("inst_name"), expected_inst):
        return REFUSE, ("ChemStation's instrument is %r, the hub sent %r"
                        % (st.get("inst_name"), expected_inst))
    acq = st.get("acq_status")
    if acq in ("ERROR", "BREAK"):
        return REFUSE, "ChemStation is in %s" % acq
    if not_ready(st):
        return WAIT, "ChemStation is not ready (%s)" % acq
    if st.get("cp_status") == "BUSY":
        return WAIT, "ChemStation's command processor is busy"
    if acq == "STANDBY":
        return READY, "ready"
    return REFUSE, "ChemStation is in %s" % (acq or "an unknown state")


# ── post-checks (evaluated by the runner and executor on later reads) ─────
def run_started(st):
    """run-vial's post-check: ACQSTATUS$ left STANDBY (within RUN_START_CHECK_S)."""
    return st is not None and st.get("acq_status") not in (None, "STANDBY")


def abort_done(st):
    """abort's post-check: idle (within ABORT_CHECK_S)."""
    return st is not None and is_idle(st)


def _folder_lacks(path, name):
    """True only when *path* is a readable folder without *name* in it."""
    return bool(path) and os.path.isdir(path) and not os.path.exists(os.path.join(path, name))


def _folder_has(path, name):
    return bool(path) and os.path.isdir(path) and os.path.exists(os.path.join(path, name))


# ── the ops ───────────────────────────────────────────────────────────────
def load_method(t, method, consent, read=read_status):
    """load-method: LoadMethod (CPWAIT, 60 s), then _MethFile$ must show it.
    Returns the status read after. Refused/BadArgument send nothing.
    *consent* may be a callable: it is asked again right before the command."""
    if not _consent_now(consent):
        raise Refused(CONSENT_OFF)
    load_cmd = _cmd_load_method(method)
    st = read(t)
    if st.get("sequence_on") == 1 or st.get("method_on") == 1 or is_running(st):
        raise Refused("ChemStation is running (%s); the method was not changed"
                      % st.get("acq_status"))
    if st.get("acq_status") in ("ERROR", "BREAK"):
        raise Refused("ChemStation is in %s" % st.get("acq_status"))
    if _folder_lacks(st.get("meth_path"), method):
        raise Refused("%s is not in %s" % (method, st.get("meth_path")))
    try:
        _send(t, TOPIC_CPWAIT, load_cmd, True, LOAD_TIMEOUT_S, consent)
    except DdeTimeout:
        raise Failed("loading %s did not finish within %d s" % (method, LOAD_TIMEOUT_S))
    except DdeError as exc:
        raise Failed("loading %s failed: %s" % (method, exc))
    after = read(t)
    if (after.get("method") or "").casefold() != method.casefold():
        raise Failed("ChemStation shows method %s after loading %s" % (after.get("method"), method))
    return after


def _read_back(t, item):
    raw = t.request(TOPIC_CPNOWAIT, item)
    return str(raw).replace("\0", "").strip() if raw is not None else ""


def _same_vial(raw, vial):
    try:
        return float(raw) == vial
    except ValueError:
        return False


def run_vial(t, name, vial, data_file, consent, expected_inst, busy_for_s=0.0, read=read_status,
             before_run=None):
    """run-vial: set the sample name and the vial (CPWAIT, each read back:
    a value ChemStation did not take refuses the run with nothing started),
    then start the run (CPNOWAIT). Every argument is validated before
    anything is sent. *before_run* (the runner writes the phase "sending")
    is called right before the run command.
    Raises NotReady (idle but not ready: keep waiting), Refused (a fault,
    consent off, phase 0), BadArgument, or Failed. Returns the status read
    before. The post-check (run_started within RUN_START_CHECK_S) is the
    caller's. *consent* may be a callable: it is asked again right before
    each command."""
    if VIAL_VARIABLE is None:
        raise Refused(PHASE0)
    consent_now = _consent_now(consent)
    if not consent_now:
        raise Refused(CONSENT_OFF)
    sample_cmd = _cmd_set_sample(name)
    vial_cmd = _cmd_set_vial(vial)
    run_cmd = _cmd_run_method(data_file)
    st = read(t)
    verdict, reason = interlock(st, consent_now, expected_inst=expected_inst,
                                busy_for_s=busy_for_s)
    if verdict == WAIT:
        raise NotReady(reason)
    if verdict == REFUSE:
        raise Refused(reason)
    if _folder_has(st.get("data_path"), data_file + ".D"):
        raise Refused("%s.D already exists in %s" % (data_file, st.get("data_path")))
    try:
        _send(t, TOPIC_CPWAIT, sample_cmd, True, SET_TIMEOUT_S, consent)
        _send(t, TOPIC_CPWAIT, vial_cmd, True, SET_TIMEOUT_S, consent)
        got_name = _read_back(t, "_SAMPLE$")
        got_vial = _read_back(t, VIAL_VARIABLE)
    except DdeError as exc:
        raise Failed("could not set up the run (%s); nothing was started" % exc)
    if got_name != name:
        raise Refused("ChemStation did not take the sample name (it shows %r, not %r);"
                      " nothing was started" % (got_name[:60], name))
    if not _same_vial(got_vial, vial):
        raise Refused("ChemStation did not take the vial (it shows %r, not %d);"
                      " nothing was started" % (got_vial[:20], vial))
    if before_run is not None:
        before_run()
    try:
        _send(t, TOPIC_CPNOWAIT, run_cmd, False, NOWAIT_TIMEOUT_S, consent)
    except DdeError as exc:
        raise Failed("the run command failed (%s); ChemStation may have started it" % exc)
    return st


def abort(t, consent, read=read_status):
    """abort: Run Control's abort (CPNOWAIT). Returns the status read before.
    The post-check (abort_done within ABORT_CHECK_S) is the caller's."""
    if ABORT_COMMAND is None:
        raise Refused(PHASE0)
    if not _consent_now(consent):
        raise Refused(CONSENT_OFF)
    abort_cmd = _cmd_abort()
    st = read(t)
    try:
        _send(t, TOPIC_CPNOWAIT, abort_cmd, False, NOWAIT_TIMEOUT_S, consent)
    except DdeError as exc:
        raise Failed("the abort could not be sent: %s" % exc)
    return st
