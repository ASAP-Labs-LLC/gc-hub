"""Spec §6 / §26: v9.3 leaves v9.0–v9.2's ntfy settings row (``alerts_ntfy``)
in the store so a rollback finds it; its topic and token stay secrets in the
diagnostics bundle (is_secret_key and the known-value pass)."""
from __future__ import annotations

import json

import pytest

from lane_h_helpers import cshub  # noqa: F401

pytest.importorskip("flask")

import diagnostics  # noqa: E402
import store  # noqa: E402

TOPIC = "Xq7_topic_9a8b7c6d5e4f3a2b"
TOKEN = "tk_live_abcdef123456"


def test_the_settings_row_is_a_secret_key():
    assert diagnostics.is_secret_key("alerts_ntfy") is True


def test_the_topic_and_token_are_redacted_everywhere(cshub):
    store.settings_kv.set("alerts_ntfy", json.dumps({"server": "https://ntfy.sh", "topic": TOPIC,
                                                     "token": TOKEN}), db=cshub.db)
    secrets = diagnostics.known_secrets(cshub.data, cshub.db)
    text = f"POST https://ntfy.sh/{TOPIC} Authorization: Bearer {TOKEN} done"
    red = diagnostics.redact_text(text, secrets)
    assert TOPIC not in red and TOKEN not in red and "done" in red
