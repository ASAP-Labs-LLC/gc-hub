"""v9.6: a held LabVision sign-in (labvision_session) is a secret the
diagnostics bundle knows: redacted wherever it appears (a stray log line, a
settings value, the database copy) and never shipped."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")

import diagnostics  # noqa: E402
import labvision_session as lvs  # noqa: E402
import store  # noqa: E402
from test_diagnostics import ALL_ON, _hits, _members, seeded  # noqa: E402,F401

TOKEN = "9f3c" * 16          # LabCore's tokens are secrets.token_hex(32)


@pytest.fixture(autouse=True)
def _held():
    lvs.clear()
    lvs.put(42, TOKEN, origin="https://labvision.asaplabs.net", name="Ryan C")
    yield
    lvs.clear()


def test_a_held_token_is_a_known_secret(seeded):
    secrets = diagnostics.known_secrets(seeded.data, seeded.db)
    assert TOKEN in secrets.values
    assert TOKEN not in secrets.redact(f"oops, a log line with {TOKEN} in it")


def test_it_is_in_no_member_of_the_bundle(seeded):
    with open(seeded.data / "app.log", "a", encoding="utf-8") as f:
        f.write(f"2026-12-07 10:00:00 [INFO] x: a stray line {TOKEN} and {TOKEN.upper()}\n")
    store.settings_kv.set("some_note", f"see {TOKEN}", db=seeded.db)
    out, manifest = seeded.build(ALL_ON)
    members = _members(out)
    assert "logs/app.log" in members
    assert _hits(members, TOKEN) == []
    assert "[REDACTED]" in members["logs/app.log"].decode()
