"""Review (v9.3): the rollback's one privacy cost is said plainly. v9.2.0's
diagnostics bundle knows nothing of ``push_subscriptions``, so a bundle made
after a rollback carries each device's push address and keys in its database
copy (the hub's private key is still dropped: its name is a secret key name to
v9.2's diagnostics too). DEPLOY.md and the release notes say so."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAYS = ("diagnostics bundle", "push_subscriptions", "push address", "keys",
        "private key")


def _rollback_text(path: Path, start: str) -> str:
    text = path.read_text(encoding="utf-8")
    at = text.index(start)
    return text[at:at + 1500]


def test_deploy_says_what_a_v9_2_bundle_would_carry():
    text = _rollback_text(ROOT / "DEPLOY.md", "**Roll back to v9.2:**")
    for words in SAYS:
        assert words in text, words


def test_the_release_notes_say_it_too():
    text = _rollback_text(ROOT / "docs" / "release-notes" / "v9.3.0.md", "Rolling back to v9.2.0")
    for words in ("diagnostics bundle", "push address", "keys"):
        assert words in text, words
