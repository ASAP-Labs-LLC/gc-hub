"""v9.5 review B1: the user.mac block can never break ChemStation's start-up.

CORE_top.mac runs ``macro "user.mac"`` with no error trap, and the views and
menus load after it. So the GC Hub block only loads gchub.mac when the file
is there (``FileStat(MODE, _AUTOPATH$ + "gchub.mac") = 1``), under an
``On Error`` that only prints, and says in one printed line what it did.

Run here as ChemStation does it: GC-2's own user.mac with the block added,
loaded without ``go`` (its lines are direct execution), with gchub.mac
present, absent and broken. Phase 0 proves the same block on GC-2 (the kit's
``gchub-start.mac`` is it, pointed at the probe copy)."""
from __future__ import annotations

import os

import pytest

from fakes import fake_cmdline as fk
from fakes.macro_interp import MacroChemStation, on_disk
from gc_agent.chemstation import macroinstall as mi
from test_cs_macroinstall import GC2_USER_MAC

CORE = "C:\\Chem32\\CORE"
AGENT = "C:\\Users\\lab\\AppData\\Local\\ASAPLabs\\gc-agent"
BOX = AGENT + "\\cs-mailbox"
ASAPAIA = b'Name AsapAIA\r\n  Print "AIA export"\r\nEndMacro\r\n'


class PC:
    def __init__(self, tmp_path, clock, gchub=True, broken=False):
        self.core = tmp_path / "CORE"
        self.core.mkdir()
        self.agent = tmp_path / "gc-agent"
        (self.agent / "cs-mailbox").mkdir(parents=True)
        self.box = self.agent / "cs-mailbox"
        (self.core / "AsapAIA.mac").write_bytes(ASAPAIA)
        user = GC2_USER_MAC + mi.user_mac_block(b"\r\n")
        (self.core / "user.mac").write_bytes(user)
        if gchub:
            mac = mi.render_macro(BOX, version="9.5.0")
            if broken:
                mac = mac.replace(b"EndMacro\r\n\r\nName GCHubStart", b"\r\nName GCHubStart")
                mac = mac.replace(b"  EndIf\r\n  hb$ = GCHubBox$", b"  hb$ = GCHubBox$", 1)
            (self.core / "gchub.mac").write_bytes(mac)
        self.cs = fk.FakeCmdChemStation(clock)
        self.mac = MacroChemStation(self.cs, clock, {CORE: str(self.core), AGENT: str(self.agent)})
        self.mac.autopath = CORE + "\\"

    def start_chemstation(self):
        """CORE_top.mac: macro "user.mac" (no go), with no error trap."""
        self.mac.paste('Macro "user.mac"')
        self.mac.advance(1)

    def said(self):
        return [t for _cp, t in self.mac.messages]

    def uncaught(self):
        return [e for cp in self.mac.cps.values() for e in cp.errors]


def test_gc2s_lines_still_run_first_and_the_macro_starts(tmp_path, clock):
    pc = PC(tmp_path, clock)
    pc.start_chemstation()
    said = pc.said()
    assert said[0] == "AsapAIA loaded - set method Post-Run Command/Macro to: AsapAIA"
    assert said[1].startswith("GC Hub macro started (installed) - mailbox ")
    assert len(said) == 2 and pc.uncaught() == []
    assert "asapaia" in pc.mac.macros                  # AsapAIA.mac still loaded
    assert pc.mac.busy("GCHUB") and os.path.exists(on_disk(str(pc.box / "heartbeat.txt")))


def test_no_gchub_mac_says_one_line_and_nothing_else(tmp_path, clock):
    pc = PC(tmp_path, clock, gchub=False)
    pc.start_chemstation()
    assert pc.said() == ["AsapAIA loaded - set method Post-Run Command/Macro to: AsapAIA",
                         "GC Hub macro not started - its macro file isn't there"]
    assert pc.uncaught() == [] and "gchub" not in pc.mac.cps


def test_a_broken_gchub_mac_only_prints(tmp_path, clock):
    pc = PC(tmp_path, clock, broken=True)
    pc.start_chemstation()
    said = pc.said()
    assert said[0].startswith("AsapAIA loaded")
    assert len(said) == 2 and said[1].startswith("GC Hub macro not started - ")
    assert pc.uncaught() == [] and "gchub" not in pc.mac.cps
    assert "asapaia" in pc.mac.macros


def test_the_block_resets_its_trap_after_itself(tmp_path, clock):
    lines = mi.user_mac_block(b"\r\n").decode("ascii").split("\r\n")
    code = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("!")]
    assert code[0].startswith("On Error Print ") and code[-1] == "On Error"
    assert code[1] == 'If FileStat(MODE, _AUTOPATH$ + "gchub.mac") = 1 Then'
    assert code[2] == 'Macro "gchub.mac", go'


@pytest.mark.parametrize("present", [True, False])
def test_the_kits_start_file_is_the_same_block_pointed_at_the_probe(tmp_path, clock, present):
    """What phase 0 pastes: Macro "<agent>\\gchub-start.mac" (no go), the
    installed block with the probe copy's path in place of CORE's."""
    agent = tmp_path / "gc-agent"
    (agent / "cs-mailbox").mkdir(parents=True)
    start = mi.start_file(AGENT + "\\" + mi.PROBE_NAME)
    (agent / "gchub-start.mac").write_bytes(start)
    if present:
        (agent / mi.PROBE_NAME).write_bytes(
            mi.render_macro(BOX, kind="probe", max_minutes=60, version="9.5.0"))
    cs = fk.FakeCmdChemStation(clock)
    mac = MacroChemStation(cs, clock, {AGENT: str(agent)})
    mac.paste('Macro "%s\\gchub-start.mac"' % AGENT)
    mac.advance(1)
    said = [t for _cp, t in mac.messages]
    if present:
        assert len(said) == 1 and said[0].startswith("GC Hub macro started (probe)")
        assert mac.busy("GCHUB")
    else:
        assert said == ["GC Hub macro not started - its macro file isn't there"]
    assert [e for cp in mac.cps.values() for e in cp.errors] == []
    inst = [ln for ln in mi.user_mac_block(b"\r\n").decode().split("\r\n") if not ln.startswith("! ---")]
    kit = [ln for ln in start.decode().split("\r\n") if not ln.startswith("! ---")]
    assert len(inst) == len(kit)                         # line for line the same block
    for a, b in zip(inst, kit):
        assert a == b or ("gchub.mac" in a and mi.PROBE_NAME in b), (a, b)
