"""v9.0.1's docs say what the bridge lock is and what phase 0 found on GC-2
(dep-free: text only)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "docs" / "superpowers" / "specs" / "2026-12-01-chemstation-bridge-sequences-qc-design.md"
PLAN = ROOT / "docs" / "superpowers" / "plans" / "2026-12-01-v9-chemstation-bridge.md"


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _read(path: Path) -> str:
    return _flat(path.read_text(encoding="utf-8"))


def test_deploy_states_the_lock_the_findings_and_the_old_probe_warning():
    deploy = _read(ROOT / "DEPLOY.md")
    sec = deploy[deploy.index("## ChemStation bridge and sequences (v9.0)"):]
    assert "v9.0.1: the bridge is locked off." in sec
    assert "Never run an older agent's probe" in sec
    assert "it only reads two files" in sec and "ChemStation.ini" in sec
    assert "**D7096**" in sec and "PRERUN" in sec
    assert "Locked off in v9.0.1" in sec
    # what a rollback does now (review fix 2)
    for part in ("**Rolling back to v9.0.0**", "Roll back anyway", "stored off",
                 "`chemstation.enabled` false", "v9.0.0 has no lock", "v8.x has no bridge"):
        assert part in sec, part


def test_spec_and_master_plan_record_the_phase_0_findings():
    for path, heading in ((SPEC, "### Phase 0 findings (2026-12-03, GC-2)"),
                          (PLAN, "### 9.1 Phase 0 findings (2026-12-03, GC-2)")):
        text = _read(path)
        block = text[text.index(heading):]
        for part in ("`_DDEOnLine`", "changes at every ChemStation start", "`D7096`",
                     "`DdeInitializeW`", "**PRERUN means ready when idle**",
                     "**Must fix before the bridge is unlocked", "`not_ready()`",
                     "B.04.03-SP1", "`049F4901.D\\049F4901.CDF`", "C:\\Chem32\\1\\DATA\\"):
            assert part in block, (path.name, part)


def test_release_notes_and_claude_md():
    notes = _read(ROOT / "docs" / "release-notes" / "v9.0.1.md")
    assert notes.startswith("**v9.0.1: A safety fix. The ChemStation bridge can't be turned on.**")
    for part in ("ChemStation crashed", "## What doesn't change", "Vetting", "Building sequences",
                 "the QC check of every QC result", "**Rolling back to v9.0.0**",
                 "Roll back anyway", "starts with the bridge off", "v9.0.0 has no lock"):
        assert part in notes, part
    assert "**v9.0.1 bridge lock**" in _read(ROOT / "CLAUDE.md")
