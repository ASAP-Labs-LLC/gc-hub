"""Guards that let the agent suite run on a real GC PC (DEPLOY.md "Real-PC
check of the agent") without ever touching the real ChemStation.

* ``chemstation_installed()``: C:\\Chem32 exists, or the real
  ChemStation.ini has a ``[PCS,n]`` section (read once, at collection).
* On such a PC a test that would open a real DDE conversation is skipped
  (``DDE_SKIP_REASON``) unless ``GC_ALLOW_DDE_TESTS=1``, and
  ``guard_dde`` makes ``dde._load_api`` fail first, so a test that slips past
  fails instead of broadcasting a DDE initiate.
* The conftest also points the probe's default win.ini/ChemStation.ini at an
  empty temp folder and refuses to open (or, v9.3, list the methods of)
  anything under C:\\Chem32: tests read
  fixtures and temp copies only."""
from __future__ import annotations

import os
import sys

DDE_VAR = "GC_ALLOW_DDE_TESTS"
DDE_SKIP_REASON = (
    "ChemStation is installed on this PC: a real DdeConnect broadcasts a DDE initiate to every "
    "window, ChemStation's included, and reading ChemStation over DDE crashed it on GC-2 "
    "(phase 0). Set %s=1 only on a PC where ChemStation is not running." % DDE_VAR)
REAL_LOG_TEXT = "tests read fixtures and temp copies only, never ChemStation's own folder"


def chemstation_installed(chem32="C:\\Chem32", ini=None):
    if chem32 and os.path.isdir(chem32):
        return True
    from gc_agent.chemstation import probe
    path = ini or probe.chemstation_ini_path()
    return bool(probe.pcs_sections(path))


def dde_allowed(env=None):
    env = os.environ if env is None else env
    return env.get(DDE_VAR) == "1"


def refuse_dde(*_a, **_k):
    raise AssertionError("a test tried to open DDE on a PC with ChemStation: " + DDE_SKIP_REASON)


def guard_dde(monkeypatch):
    from gc_agent.chemstation import dde
    monkeypatch.setattr(dde, "_load_api", refuse_dde)


def is_chemstation_path(path):
    p = os.path.abspath(str(path)).replace("/", "\\").lower()
    raw = str(path).replace("/", "\\").lower()
    return raw.startswith("c:\\chem32") or p.startswith("c:\\chem32")


# decided once, before any test patches the ini paths
CHEMSTATION_PC = sys.platform == "win32" and chemstation_installed()
SKIP_REAL_DDE = CHEMSTATION_PC and not dde_allowed()
