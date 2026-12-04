"""Name, file and vial rules for the ChemStation bridge (spec §4 "Argument rules").

Stdlib only, no I/O. The agent's copy is ``agent/gc_agent/chemstation/rules.py``;
both are pinned by ``tests/fixtures/chemstation/name_rules.json`` (hub:
``tests/chemstation/test_cs_rules.py``, agent: ``tests/agent/test_cs_rules.py``).
Every text check is a ``fullmatch`` on a ``str`` and every number check wants an
``int`` that is not a ``bool``, so nothing else ever passes.
"""
from __future__ import annotations

import re

METHOD_RE = re.compile(r"[A-Za-z0-9_-]{1,32}\.M")          # fullmatch
SAMPLE_NAME_RE = re.compile(r"[A-Za-z0-9_.\-](?:[A-Za-z0-9 _.\-]{0,38}[A-Za-z0-9_.\-])?")  # 1–40, no edge spaces, no quotes
DATA_FILE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
DDE_SERVICE_RE = re.compile(r"[A-Za-z0-9 _.-]{1,64}")
INSTRUMENT_NUMBER = range(1, 9)
TRAY_MAX = 150

# v9.0.1: reading ChemStation over DDE crashed it on GC-2 during phase 0
# (2026-12-03, DEPLOY.md). While locked the hub refuses ``bridge_enabled: true``
# and any ``dde_service``, reads every stored row as off, and never sends an
# agent ``enabled: True`` or a service name; the agent has its own lock
# (``agent/gc_agent/chemstation/rules.py``). Read it as ``cs_rules.BRIDGE_LOCKED``
# at call time (never ``from cs_rules import``). No setting or flag lifts it:
# only a release, after a supervised phase 0 proves a safe reader.
BRIDGE_LOCKED = True
BRIDGE_LOCKED_TEXT = ("Locked: reading ChemStation over DDE crashed it on GC-2 during phase 0 "
                      "(Dec 3). The bridge stays off until a safe way to read it is confirmed "
                      "at the PC.")


def _matches(value, pattern: re.Pattern) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def valid_method(v) -> bool:
    """A ChemStation method name such as ``D2887.M`` (no folder, upper-case ``.M``)."""
    return _matches(v, METHOD_RE)


def valid_sample_name(v) -> bool:
    """1–40 of letters, digits, space, ``_ . -``; no space at either end, no quotes."""
    return _matches(v, SAMPLE_NAME_RE)


def valid_data_file(v) -> bool:
    """A data file name such as ``GC2_R000417`` (1–32 of letters, digits, ``_ -``)."""
    return _matches(v, DATA_FILE_RE)


def valid_vial(v, tray_size: int) -> bool:
    """An ``int`` (not ``bool``) from 1 to ``tray_size``."""
    return _is_int(v) and _is_int(tray_size) and 1 <= v <= tray_size


def valid_dde_service(v) -> bool:
    """``None`` (read the name from win.ini) or 1–64 of letters, digits, space, ``_ . -``."""
    return v is None or _matches(v, DDE_SERVICE_RE)


def valid_instrument_number(v) -> bool:
    """ChemStation's instrument number: an ``int`` (not ``bool``) from 1 to 8."""
    return _is_int(v) and v in INSTRUMENT_NUMBER
