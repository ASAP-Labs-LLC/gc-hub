"""v9.1's docs (dep-free: text only): the real-PC check of the agent suite,
and the log bridge (spec §24)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(path: Path) -> str:
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = text.find(" ### ", start + len(heading))
    return text[start:nxt if nxt > 0 else None]


def test_deploy_says_how_to_run_the_agent_suite_on_a_gc_pc():
    sec = _section(_read(ROOT / "DEPLOY.md"), "### Real-PC check of the agent")
    for part in ("python -m pytest tests\\agent -q -rs -p no:cacheprovider --timeout=90",
                 "pytest-timeout", "pytest pystray Pillow", "read-only toward ChemStation",
                 "GC_ALLOW_DDE_TESTS", "never set it on a GC PC", "C:\\Chem32",
                 "GC_CORELOG_DIR", "a copy"):
        assert part in sec, part


def test_deploy_says_how_to_turn_on_reading_the_log():
    sec = _section(_read(ROOT / "DEPLOY.md"), "### Reading ChemStation's log (v9.1)")
    for part in ("Read ChemStation's log", "HPCORELOG-ONLINE.TXT", "_INSTPATH$",
                 "is ever sent to ChemStation", "ChemMain.exe", "GC-1",
                 "ChemStation's log isn't there", "python -B -m gc_agent.chemstation.corelog --now",
                 "--replay", "v9.0.x", "Remote control stays off"):
        assert part in sec, part


def test_claude_md_names_the_log_bridge():
    text = _read(ROOT / "CLAUDE.md")
    assert "v9.1 log bridge" in text and "logrules" in text and "corelog" in text


def test_release_notes_in_plain_words():
    text = _read(ROOT / "docs" / "release-notes" / "v9.1.0.md")
    for part in ("**v9.1.0", "stuck", "closed unexpectedly", "Nothing is ever sent to ChemStation",
                 "Remote control stays off", "Run setup"):
        assert part in text, part
    assert "DDE" not in text.split("## ")[0]          # the lead is plain words


def test_master_plan_and_spec_note_the_log_rules():
    plan = _read(ROOT / "docs" / "superpowers" / "plans" / "2026-12-01-v9-chemstation-bridge.md")
    assert "v9.1: fixed by the log rules" in plan
    spec = _read(ROOT / "docs" / "superpowers" / "specs"
                 / "2026-12-01-chemstation-bridge-sequences-qc-design.md")
    block = spec[spec.index("## 24. v9.1"):]
    assert "Replay result (v9.1.0 build)" in block and "2026-11-05" in block
