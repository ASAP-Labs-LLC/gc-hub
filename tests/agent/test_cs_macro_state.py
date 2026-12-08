"""v9.5 stage 2 (spec §28): the GC Hub macro's state on the GC PC, as the
heartbeat block, the tray and the hub's Setup page say it (``macrostate``):
ok, not-installed, installed-not-running, stopped, offline, stale or
closed, with plain words and the macro's version. The real cause first:
ChemStation closed beats a stale heartbeat; a stop the macro wrote beats
"installed"; a ChemStation start after that stop means the macro didn't
start with it."""
from __future__ import annotations

import os
from datetime import datetime

import pytest

from gc_agent.chemstation import macroinstall as mi, macrostate as ms
from test_cs_macroinstall import GC2, MAILBOX
from test_cs_macrolink import Kit


@pytest.fixture
def kit(tmp_path, clock):
    k = Kit(tmp_path, clock)
    k.start()
    return k


def _installed(tmp_path, at=None):
    """Installed; ``at``: user.mac's time (the install), else now (the real clock)."""
    (tmp_path / "pc").mkdir()
    g = GC2(tmp_path / "pc")
    mi.install(g.locate(), MAILBOX, version="9.5.0")
    found = g.locate()
    if at is not None:
        os.utime(found.user_mac, (at, at))
    return found


def test_running(kit):
    s = ms.read(kit.link, running=True)
    assert s.state == "ok" and s.version == "9.5.0" and s.detail is None
    assert s.words() == "running"


def test_closed_beats_a_stale_heartbeat(kit):
    kit.mac.cps["gchub"].blocked = True
    kit.mac.advance(20)
    s = ms.read(kit.link, running=False)
    assert s.state == "closed" and "isn't running" in s.detail


def test_stale_says_it_may_be_stuck(kit):
    kit.mac.cps["gchub"].blocked = True
    kit.mac.advance(20)
    s = ms.read(kit.link, running=True)
    assert s.state == "stale" and "stuck" in s.detail and "never said it stopped" in s.detail


def test_stopped_names_why(kit):
    (kit.box / "stop.txt").write_text("x")
    kit.mac.advance(3)
    s = ms.read(kit.link, running=True)
    assert s.state == "stopped" and "the stop file" in s.detail


def test_offline(kit):
    kit.mac.paste("GCHubStop")
    kit.mac.advance(3)
    p = kit.box / "stopped.txt"
    p.write_text("GCHUB-STOPPED\t1\tthis is an offline ChemStation session\t1\r\nEND\r\n")
    os.utime(str(p), (kit.clock(), kit.clock()))           # the macro's write, on its clock
    s = ms.read(kit.link, running=True)
    assert s.state == "offline" and "offline" in s.detail


def test_installed_not_running_says_restart_once(tmp_path, clock):
    k = Kit(tmp_path, clock)                         # never started
    found = _installed(tmp_path)
    s = ms.read(k.link, running=True, found=found)
    assert s.state == "installed-not-running" and "restart ChemStation once" in s.detail
    assert s.version == "9.5.0"


def test_a_start_after_the_stop_means_the_macro_didnt_start(kit, tmp_path):
    (kit.box / "stop.txt").write_text("x")
    kit.mac.advance(3)
    found = _installed(tmp_path)
    started = datetime.fromtimestamp(kit.clock() + 5)        # ChemStation started after it ...
    kit.mac.advance(95)                                        # ... 90 s ago: past the minute
    s = ms.read(kit.link, running=True, found=found, cs_started=started)
    assert s.state == "installed-not-running" and "didn't start" in s.detail
    # GC-2's Part B (B.04.03): the message line ends ChemStation's start-up on its own
    # "Welcome to GC ChemStation.", which covers the macro's line, so the words never
    # send anyone there; typing GCHubStart starts it or says why not, after start-up
    assert "message line during start-up" not in s.detail
    assert "Welcome to GC ChemStation" in s.detail and "GCHubStart" in s.detail


def test_not_installed(tmp_path, clock):
    k = Kit(tmp_path, clock)
    s = ms.read(k.link, running=True, found=None)
    assert s.state == "not-installed" and s.version is None
    (tmp_path / "pc").mkdir()
    g = GC2(tmp_path / "pc", ini=False)
    s = ms.read(k.link, running=True, found=g.locate())
    assert s.state == "not-installed" and "wasn't found" in s.detail


def test_every_state_has_words_and_a_help_anchor():
    for state in ms.STATES:
        assert ms.WORDS[state] and ms.HELP_ANCHOR[state].startswith("lock-")
    # the hub's Help page has one entry per reason; a stuck macro shares "stopped"'s
    assert ms.HELP_ANCHOR["stale"] == ms.HELP_ANCHOR["stopped"] == "lock-stopped"
    assert ms.HELP_ANCHOR["installed-not-running"] == "lock-not-restarted"


def test_installed_reads_the_block_the_file_and_the_version(tmp_path):
    found = _installed(tmp_path)
    assert mi.installed(found) == (True, True, "9.5.0")
    (tmp_path / "pc2").mkdir()
    assert mi.installed(GC2(tmp_path / "pc2").locate()) == (False, False, None)


# ── v9.5.1: the first minute after ChemStation starts (GC-2, 2026-12-07) ─────
STARTING = "starting\u2026 (the GC Hub macro usually starts about 20 s after ChemStation opens)"


def test_the_minute_after_chemstation_starts_says_starting_not_didnt_start(kit, tmp_path):
    """GC-2 after the hub-sent install: agent.log said "didn't start with it" at 16:01:15
    and "running" at 16:01:39; the macro takes about 20-25 s after ChemStation's start."""
    (kit.box / "stop.txt").write_text("x")
    kit.mac.advance(3)
    found = _installed(tmp_path, at=kit.clock())              # installed, then ChemStation ...
    started = datetime.fromtimestamp(kit.clock() + 5)          # ... restarted
    kit.mac.advance(30)                                        # 25 s after ChemStation's start
    s = ms.read(kit.link, running=True, found=found, cs_started=started)
    assert s.state == "starting" and s.words() == STARTING
    kit.mac.advance(36)                                        # 61 s: no heartbeat yet
    s = ms.read(kit.link, running=True, found=found, cs_started=started)
    assert s.state == "installed-not-running" and "didn't start" in s.detail


def test_a_first_start_after_installing_says_starting(tmp_path, clock):
    k = Kit(tmp_path, clock)                                   # never started
    found = _installed(tmp_path, at=clock() - 30)
    started = datetime.fromtimestamp(clock() - 10)
    s = ms.read(k.link, running=True, found=found, cs_started=started)
    assert s.state == "starting" and s.words() == STARTING
    clock.advance(60)
    s = ms.read(k.link, running=True, found=found, cs_started=started)
    assert s.state == "installed-not-running" and "restart ChemStation once" in s.detail


def test_a_heartbeat_from_before_the_restart_is_starting_for_a_minute(kit, tmp_path):
    """ChemStation ended without the macro saying so (killed): its last heartbeat stays."""
    for cp in kit.mac.cps.values():                            # ChemStation gone with it
        cp.blocked = True
    kit.mac.advance(30)
    found = _installed(tmp_path, at=kit.clock() - 60)
    started = datetime.fromtimestamp(kit.clock() - 5)
    s = ms.read(kit.link, running=True, found=found, cs_started=started)
    assert s.state == "starting"
    kit.mac.advance(60)
    s = ms.read(kit.link, running=True, found=found, cs_started=started)
    assert s.state == "stale"


def test_starting_has_words_and_a_help_anchor():
    assert "starting" in ms.STATES and ms.WORDS["starting"] == STARTING
    assert ms.HELP_ANCHOR["starting"] == "lock-starting"


def test_installed_after_chemstation_opened_is_restart_once_never_starting(tmp_path, clock):
    """The block went into user.mac after ChemStation's start: it starts only at the next
    start, so even in that first minute it is "restart ChemStation once"."""
    k = Kit(tmp_path, clock)
    started = datetime.fromtimestamp(clock() - 20)
    found = _installed(tmp_path, at=clock() - 5)
    s = ms.read(k.link, running=True, found=found, cs_started=started)
    assert s.state == "installed-not-running" and "restart ChemStation once" in s.detail
