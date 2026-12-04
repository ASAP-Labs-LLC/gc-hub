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
