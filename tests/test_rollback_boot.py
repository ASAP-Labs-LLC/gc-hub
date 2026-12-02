"""Roll back, booted (spec D18): app.py's wiring of ``rollback_api``.

The real app.py in a subprocess (never ``import app``), started through
runpy with ``version.APP_VERSION`` set (a checkout reports "dev") and
``rollback_api.ACCEPTED_WAIT_SECONDS`` short; the test plays the updater on
the data folder.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

from bootapp import booted, get, post, setup_admin, sign_in, wait_for  # noqa: E402

PATH = "/api/admin/hub/rollback"


def _boot_as(tag: str):
    code = ("import sys, runpy, version, rollback_api; "
            f"version.APP_VERSION = {tag!r}; rollback_api.ACCEPTED_WAIT_SECONDS = 4.0; "
            "sys.argv = ['app.py', '--no-tray']; runpy.run_path('app.py', run_name='__main__')")
    return [sys.executable, "-c", code]


def _releases(data: Path, current="v9.0.0", previous="v8.4.0"):
    (data / "releases.json").write_text(json.dumps({
        "current": current, "previous": previous, "installed": [current, previous],
        "held": [], "written_at": time.time(), "updater": 2}), encoding="utf-8")


def _claim(data: Path, dest: str, extra: dict) -> None:
    """What updater._claim_marker does (the outcome always has its time)."""
    marker = data / "rollback-requested"
    doc = json.loads(marker.read_text(encoding="utf-8"))
    os.replace(marker, data / dest)
    stamp = "refused_at" if dest == "rollback-refused" else "accepted_at"
    (data / dest).write_text(json.dumps({**doc, stamp: time.time(), **extra}), encoding="utf-8")


def test_leftover_rollback_files_are_cleared_at_boot():
    with tempfile.TemporaryDirectory() as t:
        data = Path(t, "data")
        data.mkdir()
        for n in ("rollback-requested", "rollback-accepted", "rollback-refused"):
            (data / n).write_text(json.dumps({"from": "v9.0.0", "to": "v8.4.0", "at": 1.0}))
        with booted(Path(t)) as (port, _proc, data, _home):
            assert wait_for(lambda: not any((data / n).exists() for n in (
                "rollback-requested", "rollback-accepted", "rollback-refused")), timeout=10)


def test_routes_need_a_session_and_the_get_says_why_not():
    with tempfile.TemporaryDirectory() as t:
        with booted(Path(t)) as (port, _proc, data, _home):
            assert get(port, PATH, auth=False)[0] == 401
            assert post(port, PATH, {"confirm": "v8.4.0"}, auth=False)[0] == 401
            code, body = get(port, PATH)
            assert code == 200 and body["current"] == "dev" and body["target"] is None
            assert "needs the v9 copy" in body["reason"]


def test_refused_then_accepted_end_to_end():
    with tempfile.TemporaryDirectory() as t:
        with booted(Path(t), cmd=_boot_as("v9.0.0")) as (port, proc, data, _home):
            sign_in(port, data)
            pw = setup_admin(port, data)
            _releases(data)
            code, body = get(port, PATH)
            assert (code, body["target"], body["pending"]) == (200, "v8.4.0", False)

            # refused: the outcome is shown, the restart claim is given back
            code, body = post(port, PATH, {"password": pw, "confirm": "8.4.0"})
            assert (code, body) == (202, {"state": "requested", "target": "v8.4.0"})
            req = json.loads((data / "rollback-requested").read_text(encoding="utf-8"))
            assert (req["from"], req["to"]) == ("v9.0.0", "v8.4.0")
            assert req["by"].startswith("Test Operator (")
            assert get(port, PATH)[1]["pending"] is True
            _claim(data, "rollback-refused", {"why": "app is paused"})
            assert wait_for(lambda: (get(port, PATH)[1]["outcome"] or {}).get("state")
                            == "refused", timeout=10)
            assert get(port, PATH)[1]["outcome"]["why"] == "app is paused"

            # accepted: the hub stops and, not killed by the (fake) updater, exits
            _releases(data)
            code, body = post(port, PATH, {"password": pw, "confirm": "V8.4.0"})
            assert code == 202
            _claim(data, "rollback-accepted", {"accepted_at": time.time()})
            assert wait_for(lambda: (get(port, PATH, timeout=1)[1]["outcome"] or {})
                            .get("state") == "accepted", timeout=10)
            proc.wait(timeout=30)
            assert proc.returncode == 0


def test_restart_answers_409_while_a_rollback_waits():
    """A rollback request holds the process's one restart: Restart must say
    so (409), not answer as if it were restarting."""
    with tempfile.TemporaryDirectory() as t:
        with booted(Path(t), cmd=_boot_as("v9.0.0")) as (port, proc, data, _home):
            sign_in(port, data)
            pw = setup_admin(port, data)
            _releases(data)
            assert post(port, PATH, {"password": pw, "confirm": "v8.4.0"})[0] == 202
            code, body = post(port, "/api/restart", {})
            assert code == 409 and body.get("reason") == "rollback", (code, body)
            assert body["error"].startswith("A rollback is waiting for the updater")
            assert post(port, "/api/restart", {"force": True})[0] == 409
            time.sleep(1.5)
            assert proc.poll() is None                         # nothing restarted
            # refused: the claim is given back and Restart answers normally again
            _claim(data, "rollback-refused", {"why": "app is paused"})
            assert wait_for(lambda: (get(port, PATH)[1]["outcome"] or {}).get("state")
                            == "refused", timeout=10)
            code, body = post(port, "/api/restart", {"dry_run": True})
            assert code == 200 and body["mode"] == "restart"
