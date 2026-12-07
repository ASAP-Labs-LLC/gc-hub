"""Fixtures for the agent suite. The agent package lives in ``agent/`` and is
imported from there (it never imports hub modules)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
AGENT_DIR = REPO / "agent"
HERE = Path(__file__).resolve().parent
for p in (str(AGENT_DIR), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fakehub import FakeHub  # noqa: E402
import real_pc  # noqa: E402  (decides CHEMSTATION_PC before any test patches the ini paths)


@pytest.fixture(autouse=True)
def _never_the_real_chemstation(monkeypatch, tmp_path_factory):
    """Every agent test (DEPLOY.md "Real-PC check of the agent"): the probe's
    default win.ini and ChemStation.ini are in an empty temp folder, nothing
    under C:\\Chem32 is ever opened or listed (the log; v9.3: the method
    folder through ``poller.list_methods``), and on a PC with ChemStation no
    test reaches user32's DDE unless GC_ALLOW_DDE_TESTS=1 (real_pc)."""
    from gc_agent.chemstation import corelog, poller, probe
    windows = tmp_path_factory.getbasetemp() / "no-real-windows"
    safe = {"WINDIR": str(windows), "LOCALAPPDATA": str(windows / "LocalAppData")}
    real_win, real_cs = probe.win_ini_path, probe.chemstation_ini_path
    monkeypatch.setattr(probe, "win_ini_path", lambda env=None: real_win(safe if env is None else env))
    monkeypatch.setattr(probe, "chemstation_ini_path",
                        lambda env=None: real_cs(safe if env is None else env))
    real_open = corelog.open_shared

    def open_copies_only(path):
        if real_pc.is_chemstation_path(path):
            raise AssertionError("%s: %s" % (path, real_pc.REAL_LOG_TEXT))
        return real_open(path)
    monkeypatch.setattr(corelog, "open_shared", open_copies_only)
    real_list = poller.list_methods

    def list_copies_only(meth_path):
        # v9.3: the log bridge lists ChemStation.ini's method folder (else C:\Chem32\<n>\METHODS)
        if meth_path and real_pc.is_chemstation_path(meth_path):
            raise AssertionError("%s: %s" % (meth_path, real_pc.REAL_LOG_TEXT))
        return real_list(meth_path)
    monkeypatch.setattr(poller, "list_methods", list_copies_only)
    real_wer = corelog.wer_roots
    monkeypatch.setattr(corelog, "wer_roots", lambda env=None: real_wer(
        {"ProgramData": str(windows / "ProgramData")} if env is None else env))
    if real_pc.SKIP_REAL_DDE:
        real_pc.guard_dde(monkeypatch)
    # v9.5: nothing types into ChemStation's windows any more (v9.4's command line is
    # gone); the macro is always fakes/macro_interp's, its mailbox a temp folder
    # v9.5: the macro installer never finds the real ChemStation (no process query, no
    # C:\Chem32\CORE) nor writes under C:\Chem32; the phase-0 kit never sets the real
    # clipboard; MacroLink's default mailbox is a temp folder, never the live agent's
    from gc_agent.chemstation import macroinstall, macrolink, macroprobe
    monkeypatch.setattr(macroinstall, "running_image", lambda: None)
    monkeypatch.setattr(macroinstall, "FALLBACK_CORE", str(windows / "no-Chem32" / "CORE"))
    for name in ("_write", "_can_write"):
        real_fn = getattr(macroinstall, name)

        def copies_only(path, *a, _real=real_fn):
            if real_pc.is_chemstation_path(path):
                raise AssertionError("%s: %s" % (path, real_pc.REAL_LOG_TEXT))
            return _real(path, *a)
        monkeypatch.setattr(macroinstall, name, copies_only)
    # GC-2's B0: install() makes the mailbox as ChemStation names it (C:\Users\lab\...)
    # on Windows when it isn't told where that is on this PC, and a test PC has no such
    # folder (PermissionError on GC-2): a test that names none gets one in its temp folder
    real_install = macroinstall.install

    def install_in_temp(found, mailbox, version="dev", now=None, local_mailbox=None):
        if local_mailbox is None:
            local_mailbox = str(tmp_path_factory.mktemp("cs-mailbox"))
        return real_install(found, mailbox, version=version, now=now, local_mailbox=local_mailbox)
    monkeypatch.setattr(macroinstall, "install", install_in_temp)
    monkeypatch.setattr(macroprobe, "set_clipboard", lambda text: False)
    # GC-2 on 6d0b69f (finding 6): no test reads the real ChemStation's windows (on a GC PC
    # it is there); the default is GC-2's shape with nothing open (fakes/cs_windows.py)
    from gc_agent.chemstation import cswindows
    from fakes.cs_windows import FakeWindows
    monkeypatch.setattr(cswindows, "chemstation_windows", FakeWindows())
    monkeypatch.setattr(macrolink, "default_mailbox", lambda env=None: str(
        windows / "LocalAppData" / "ASAPLabs" / "gc-agent" / "cs-mailbox"))


@pytest.fixture
def hub():
    h = FakeHub().start()
    yield h
    h.stop()


class FakeClock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


@pytest.fixture
def clock():
    return FakeClock()


TESTS = REPO / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))


@pytest.fixture
def cs(clock, tmp_path):
    """A fake ChemStation on the test's clock (vial variable and abort command
    are test stand-ins; ops refuses them until phase0_done)."""
    from fakes.fake_chemstation import FakeChemStation
    return FakeChemStation(clock, root=tmp_path / "chem32")


@pytest.fixture
def phase0_done(monkeypatch):
    """Pretend phase 0 confirmed the vial variable and the abort command."""
    from gc_agent.chemstation import ops
    monkeypatch.setattr(ops, "VIAL_VARIABLE", "TESTVIAL")
    monkeypatch.setattr(ops, "ABORT_COMMAND", "TESTABORT")


@pytest.fixture
def bridge_unlocked(monkeypatch):
    """Lift v9.0.1's bridge lock (chemstation.rules.BRIDGE_LOCKED) for a test of
    the bridge itself: those keep covering it for when a later release unlocks
    it. The lock is tested in test_cs_lock.py."""
    from gc_agent.chemstation import rules
    monkeypatch.setattr(rules, "BRIDGE_LOCKED", False)
