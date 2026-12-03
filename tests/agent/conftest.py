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
def cs(clock):
    """A fake ChemStation on the test's clock (vial variable and abort command
    are test stand-ins; ops refuses them until phase0_done)."""
    from fakes.fake_chemstation import FakeChemStation
    return FakeChemStation(clock)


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
