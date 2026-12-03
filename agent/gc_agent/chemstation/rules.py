"""Name, file and vial rules (spec §4 "Argument rules"): the agent's copy of
the hub's ``cs_rules.py`` (master §3.1). Both are pinned by
``tests/fixtures/chemstation/name_rules.json``. Stdlib only."""
from __future__ import annotations

import re

METHOD_RE = re.compile(r"[A-Za-z0-9_-]{1,32}\.M")
SAMPLE_NAME_RE = re.compile(r"[A-Za-z0-9_.\-](?:[A-Za-z0-9 _.\-]{0,38}[A-Za-z0-9_.\-])?")
DATA_FILE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
DDE_SERVICE_RE = re.compile(r"[A-Za-z0-9 _.-]{1,64}")
INSTRUMENT_NUMBER = range(1, 9)
TRAY_MAX = 150

# v9.0.1: reading ChemStation over DDE crashed it on GC-2 during phase 0
# (2026-12-03, DEPLOY.md). While locked, core never creates the Bridge or the
# ControlPoller (whatever agent.json or the hub says), consent is always off
# and DdeTransport refuses before it loads user32. The hub has its own lock
# (cs_rules.BRIDGE_LOCKED). Read it as rules.BRIDGE_LOCKED at call time. No
# setting or flag lifts it: only a release, after a supervised phase 0.
BRIDGE_LOCKED = True
BRIDGE_LOCKED_TEXT = ("Locked: reading ChemStation over DDE crashed it on GC-2 during phase 0 "
                      "(Dec 3). The bridge stays off until a safe way to read it is confirmed "
                      "at the PC.")


def _full(rx, v):
    return isinstance(v, str) and rx.fullmatch(v) is not None


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def valid_method(v):
    return _full(METHOD_RE, v)


def valid_sample_name(v):
    return _full(SAMPLE_NAME_RE, v)


def valid_data_file(v):
    return _full(DATA_FILE_RE, v)


def valid_vial(v, tray_size):
    """An int (not a bool) from 1 to *tray_size*."""
    return _int(v) and _int(tray_size) and 1 <= v <= tray_size


def valid_dde_service(v):
    """None is valid: it means "read win.ini"."""
    return v is None or _full(DDE_SERVICE_RE, v)


def valid_instrument_number(v):
    return _int(v) and v in INSTRUMENT_NUMBER
