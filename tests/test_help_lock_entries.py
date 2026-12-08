"""v9.5 stage 2 (spec §28): the Help page has one entry per reason remote
control can be locked, and every link to it lands on one: the hub's lock
(run_setup_rules.LOCK_HELP, the Setup page's "Why, and what to do") and the
agent's tray ("Why is remote control locked?", macrostate.HELP_ANCHOR).
Source only: no app import."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELP = (ROOT / "templates" / "help.html").read_text(encoding="utf-8")
IDS = set(re.findall(r'\bid="([a-z0-9-]+)"', HELP))


def test_every_hub_lock_reason_has_its_help_entry():
    import run_setup_rules as rsr
    assert set(rsr.LOCK_HELP.values()) <= IDS


def test_every_tray_link_lands_on_an_entry():
    agent = str(ROOT / "agent")
    if agent not in sys.path:
        sys.path.insert(0, agent)
    from gc_agent.chemstation import macrostate
    assert set(macrostate.HELP_ANCHOR.values()) <= IDS


def test_the_section_and_dde_are_there():
    assert {"remote-control", "lock-dde"} <= IDS
    assert "Why is remote control locked?" in HELP
    # one entry per reason the brief named, in plain words
    for words in ("isn't installed", "hasn't been restarted", "ChemStation is closed",
                  "offline (data analysis)", "stopped, or isn't answering", "hasn't reported",
                  "Allow remote control is off", "older than v9.5", "Why not DDE?",
                  "The GC Hub macro is starting"):
        assert words in HELP, words


def test_why_is_remote_control_locked_never_names_alerts():
    """v9.5.1 (Ryan: "alerts should not stop GC setup"): Alerts never lock remote control."""
    import re
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "templates" / "help.html").read_text(encoding="utf-8")
    start = html.index('id="remote-control"')
    end = html.index("<h2", start + 10) if "<h2" in html[start + 10:] else len(html)
    assert not re.search(r"(?i)alert", html[start:end])
