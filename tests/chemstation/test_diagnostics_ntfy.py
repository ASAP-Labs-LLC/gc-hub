"""Spec §6: the diagnostics bundle redacts the ntfy topic and token
(is_secret_key and the known-value pass)."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub  # noqa: F401

pytest.importorskip("flask")

import alerts  # noqa: E402
import diagnostics  # noqa: E402

TOPIC = "Xq7_topic_9a8b7c6d5e4f3a2b"
TOKEN = "tk_live_abcdef123456"


def test_the_settings_row_is_a_secret_key():
    assert diagnostics.is_secret_key("alerts_ntfy") is True


def test_the_topic_and_token_are_redacted_everywhere(cshub):
    alerts._save(dict(alerts._load(cshub.db), topic=TOPIC, token=TOKEN), cshub.db)
    secrets = diagnostics.known_secrets(cshub.data, cshub.db)
    text = f"POST https://ntfy.sh/{TOPIC} Authorization: Bearer {TOKEN} done"
    red = diagnostics.redact_text(text, secrets)
    assert TOPIC not in red and TOKEN not in red and "done" in red
