"""v10.1 (review): the hub is for people. A hub session a LabCore device key made
before v10.1 (its name "Device: …") is ended once at start-up, and logged; a
person's session is kept. Booted for real (tests/bootapp.py)."""
from __future__ import annotations

import hashlib
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

import store  # noqa: E402
from bootapp import booted, get  # noqa: E402


def _session(db, name):
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(timespec="microseconds")
    store.web_sessions.add(hashlib.sha256(token.encode()).hexdigest(), name=name, method="card",
                           ip="10.0.0.9", user_agent="tests", expires_at=expires, db=db)
    return token


def test_device_sessions_end_once_at_start(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    db = data / store.DB_FILENAME
    store.migrate(db)
    wall = _session(db, "Device: Wall board")
    shout = _session(db, "DEVICE: lobby")
    person = _session(db, "Ryan C")
    with booted(tmp_path, sign_in_as=None) as (port, _proc, _data, _home):
        rows = {r["name"]: r for r in store.web_sessions.list_active(db=db)}
        assert set(rows) == {"Ryan C"}
        assert get(port, "/api/session", headers={"Cookie": f"gc_session={wall}"})[0] == 401
        assert get(port, "/api/session", headers={"Cookie": f"gc_session={shout}"})[0] == 401
        assert get(port, "/api/session", headers={"Cookie": f"gc_session={person}"})[0] == 200
        log = (data / "app.log").read_text(encoding="utf-8")
        assert "ended 2 hub session(s) a LabCore device key had made" in log
        assert wall not in log and person not in log
