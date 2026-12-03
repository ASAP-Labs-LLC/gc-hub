"""Lane W (master §9c "Tests"): DEPLOY.md says what vetting is, how to
approve, and warns that v8.4.0 has no vetting gate (approve, or stay on v9,
while anything is held), in the vetting section and where rolling back is
explained; the v9.0.0 release notes say it in plain words."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _section(text: str, heading: str) -> str:
    m = re.search(rf"^#+ {re.escape(heading)}\n(.*?)(?=^#+ )", text, re.S | re.M)
    assert m, heading
    return m.group(1)


def test_deploy_explains_vetting_and_approval():
    sec = _section((ROOT / "DEPLOY.md").read_text(encoding="utf-8"),
                   "LEM down: results wait for approval (vetting)")
    for words in ("/vetting", "30 minutes", "Approve batch", "No\nadmin password",
                  "3 to 500 characters", "although the QC failed / wasn't judged",
                  "Turning it off approves nothing", "v8.4.0 has no vetting gate",
                  "**Approve (or keep the hub on\nv9) while anything is held.**"):
        assert words in sec, words


def test_every_rollback_place_warns_about_held_results():
    text = (ROOT / "DEPLOY.md").read_text(encoding="utf-8")
    assert "v8.4.0 has no\nvetting gate" in _section(text, "Roll back from the browser (v9.0.0)")
    assert "but not while\nresults wait for approval" in _section(text, "ChemStation bridge and sequences (v9.0)")
    notes = (ROOT / "docs" / "release-notes" / "v9.0.0.md").read_text(encoding="utf-8")
    assert "Don't roll back while results wait for approval" in notes
    assert "**Vetting** page" in notes
