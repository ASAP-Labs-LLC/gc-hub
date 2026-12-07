"""A GC PC for tests (v9.5 stage 2): the fake ChemStation
(``fake_cmdline.FakeCmdChemStation``) running the REAL ``gchub.mac``
(``macro_interp``), its mailbox in a temp folder, and ``link()`` for a
``MacroLink`` to it whose waits move the test's clock (and ChemStation's
runs) on. The logic tests that drove v9.4's command line run on this.

Stand-ins for what used to be the window's: ``dialog(True)`` blocks
ChemStation's own processor (CP: a modal dialog), ``freeze()`` blocks the
macro's (a command that never returns), ``stop()`` ends the loop (the stop
file), ``closed()`` takes the macro away (ChemStation closed)."""
from __future__ import annotations

from gc_agent.chemstation import macroinstall as mi, macrolink as ml

from .cs_windows import FakeWindows
from .fake_cmdline import FakeCmdChemStation
from .macro_interp import MacroChemStation

AGENT = "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent"
BOX = AGENT + "\\cs-mailbox"


class MacroPC:
    def __init__(self, tmp_path, clock, cs=None, start=True, version="9.5.0", **cs_kw):
        self.clock = clock
        self.agent = tmp_path / "gc-agent"
        self.box = self.agent / "cs-mailbox"
        self.box.mkdir(parents=True, exist_ok=True)
        self.cs = cs or FakeCmdChemStation(clock, **cs_kw)
        self.mac = MacroChemStation(self.cs, clock, {AGENT: str(self.agent)})
        # ChemStation's top-level windows (GC-2's shape): open(title) is a person at the PC
        self.windows = FakeWindows()
        (self.agent / mi.PROBE_NAME).write_bytes(
            mi.render_macro(BOX, kind="installed", version=version))
        if start:
            self.start()

    def start(self):
        self.mac.paste('Macro "%s\\%s", go' % (AGENT, mi.PROBE_NAME))
        self.mac.advance(0.5)

    def advance(self, dt, step=0.1):
        self.mac.advance(dt, step=step)

    def link(self, consent_fn=lambda: True, mode="cp", **kw):
        kw.setdefault("windows_fn", self.windows)
        return ml.MacroLink(str(self.box), consent_fn=consent_fn, clock=self.clock,
                            sleep=self.advance, mode=mode, **kw)

    # ── stand-ins ──
    def dialog(self, on=True):
        self.mac.cps["cp"].blocked = on

    def freeze(self, on=True):
        self.mac.cps["gchub"].blocked = on

    def stop(self):
        (self.box / "stop.txt").write_text("stop")
        self.advance(3)

    def closed(self):
        """ChemStation gone: its processors with it (the heartbeat goes stale)."""
        for name in list(self.mac.cps):
            self.mac.cps[name].blocked = True
