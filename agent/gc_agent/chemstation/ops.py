"""The allowlist (spec §4): the ONLY module that builds ChemStation command
strings and the only one that sends them (``_send``, which logs every one).

Each command comes from a ``_cmd_*`` builder that takes one argument and
validates it with rules.py before anything is formatted; the AST test
(tests/agent/test_cs_ops_ast.py) proves no other code reaches
``Transport.execute``. Ops: load-method, run-vial, abort.

Phase 0 (master §9): VIAL_VARIABLE and ABORT_COMMAND stay None until the
probe and a supervised try on GC-2 confirm them; until then run-vial and
abort refuse with PHASE0 and the heartbeat says vial_supported /
abort_supported false."""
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
_VARIABLE_RE = re.compile(r"_?[A-Za-z][A-Za-z0-9_]{0,31}")
_ABORT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")

LOAD_TIMEOUT_S = 60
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


def _send(t, topic, command, wait, timeout_s):
    """The one place a command reaches ChemStation. Every one is logged."""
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
