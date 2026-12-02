"""v6.0.0: a failed QBench upload says why, and can be sent again.

Ryan: "I can't retry an upload if it fails, I have to clear the queue and
resubmit" and "Upload is failing for some reason". End to end on a booted
hub (``tests/qbench_stub_boot.py``: the real uploader with Chrome stubbed
out, its outcome per lab ID from a plan file):

* the saved sign-in file can't be read / is empty → the hub says exactly
  that before anything is queued, and asks for the password;
* no QBench API key → said before anything is queued;
* an item that fails carries the uploader's real reason (one line), never
  "Upload returned false", and app.log has it with the traceback;
* after a finished or stopped upload, a new POST with just the failed item
  starts cleanly, and only an uploaded item is recorded as sent;
* a stream opened after the run ended still learns how it ended (snapshot),
  so the sheet never waits forever.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
for _p in (ROOT, TESTS, TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")
pytest.importorskip("selenium")

import bootapp  # noqa: E402
from bootapp import get, post, wait_for  # noqa: E402


@pytest.fixture(scope="module")
def hub():
    import hub_boot
    tmp = Path(tempfile.mkdtemp(prefix="gc-v6-qb-"))
    try:
        built = hub_boot.build_hub(tmp)
        home = tmp / "home"
        home.mkdir(exist_ok=True)
        plan = tmp / "plan.json"
        plan.write_text("{}", encoding="utf-8")
        login_file = home / "qbenchlogin.txt"            # absent at first
        env = {"GC_TEST_QBENCH_PLAN": str(plan),
               "QBENCH_LOGIN_FILE": str(login_file),
               "QBENCH_TOKEN_URL": "http://127.0.0.1:9/oauth2/v1/token"}
        cmd = [sys.executable, str(TESTS / "qbench_stub_boot.py"), "--no-tray"]
        with bootapp.booted(tmp, cmd=cmd, extra_env=env) as (port, _proc, data, home_dir):
            bootapp.sign_in(port, data)
            yield {"port": port, "data": data, "home": home_dir, "plan": plan,
                   "login_file": login_file, "ids": built.ids, "tmp": tmp}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _plan(h, **actions):
    h["plan"].write_text(json.dumps(actions), encoding="utf-8")


def _api_key(h, present: bool):
    store = h["home"] / "qbench.json"
    if present:
        store.write_text(json.dumps({"client_id": "test-client-id",
                                     "client_secret": "test-client-secret"}), encoding="utf-8")
    elif store.exists():
        store.unlink()


def _item(h, key="final"):
    return {"sample_id": h["ids"][key], "standard_name": "Diesel", "lab_id": "ignored",
            "doc_name": "GC Analysis", "conclusion": "", "overlay_standards": [], "ranges": []}


def _finished(h, timeout=60.0):
    out = {}

    def done():
        code, body = get(h["port"], "/api/qbench-upload-status")
        out.update(body or {})
        return code == 200 and not body["active"]
    assert wait_for(done, timeout=timeout, interval=0.3), out
    return out


def _uploaded_at(h, key="final"):
    import store
    return store.samples.get(h["ids"][key], db=h["data"] / store.DB_FILENAME)["qbench_uploaded_at"]


def _app_log(h) -> str:
    return (h["data"] / "app.log").read_text(encoding="utf-8", errors="replace")


def test_an_unreadable_sign_in_file_is_named_and_the_password_asked_for(hub):
    _api_key(hub, True)
    code, body = get(hub["port"], "/api/qbench-credentials")
    assert code == 200
    assert body["has_password"] is False
    assert body["problem"].startswith("Can't read the saved QBench sign-in file")
    assert "qbenchlogin.txt" in body["problem"]

    code, body = post(hub["port"], "/api/qbench-upload", {"queue": [_item(hub)]})
    assert code == 400, body
    assert body["need_password"] is True
    assert body["error"].startswith("Can't read the saved QBench sign-in file")
    code, st = get(hub["port"], "/api/qbench-upload-status")
    assert st["active"] is False and st["items"] == []        # nothing was queued

    hub["login_file"].write_text("\n\n", encoding="utf-8")
    code, body = get(hub["port"], "/api/qbench-credentials")
    assert "is empty" in body["problem"]
    code, body = post(hub["port"], "/api/qbench-upload", {"queue": [_item(hub)]})
    assert code == 400 and body["need_password"] is True
    assert "is empty" in body["error"]
    hub["login_file"].unlink()


def test_a_missing_api_key_is_named_before_anything_is_queued(hub):
    _api_key(hub, False)
    try:
        code, body = post(hub["port"], "/api/qbench-upload",
                          {"queue": [_item(hub)], "username": "lab@example.com", "password": "pw"})
        assert code == 400, body
        assert body.get("need_password") is not True
        assert "QBench API" in body["error"] and "Settings" in body["error"]
    finally:
        _api_key(hub, True)


def test_a_failed_item_says_why_and_a_retry_starts_cleanly(hub):
    _api_key(hub, True)
    _plan(hub)                                   # 'real': the API lookup fails (closed port)
    code, body = post(hub["port"], "/api/qbench-upload",
                      {"queue": [_item(hub)], "username": "lab@example.com", "password": "pw"})
    assert code == 200 and body["status"] == "started", body
    st = _finished(hub)
    row = st["items"][0]
    assert row["status"] == "failed", row
    assert row["sample_id"] == hub["ids"]["final"]
    assert row["msg"].startswith("QBench API:"), row
    assert "Upload returned false" not in row["msg"]
    assert "\n" not in row["msg"]
    assert st["overall"]["status"] == "allfailed"
    assert _uploaded_at(hub) is None                 # failed: never recorded as sent
    log = _app_log(hub)
    assert "40304" in log and "QBench API" in log

    # the retry: the same item, after the thread finished → a fresh run
    _plan(hub, **{"40304": "ok"})
    code, body = post(hub["port"], "/api/qbench-upload",
                      {"queue": [_item(hub)], "username": "lab@example.com", "password": "pw"})
    assert code == 200 and body["status"] == "started", body
    st = _finished(hub)
    assert [r["status"] for r in st["items"]] == ["ok"], st
    assert st["overall"]["status"] == "done"
    assert _uploaded_at(hub) is not None

    # the typed sign-in was saved (QBENCH_LOGIN_FILE), so the next one needs none
    assert hub["login_file"].read_text(encoding="utf-8").split() == ["lab@example.com", "pw"]
    code, body = get(hub["port"], "/api/qbench-credentials")
    assert body["problem"] is None and body["has_password"] is True


def test_an_uploader_exception_is_one_line_in_the_sheet_and_a_traceback_in_the_log(hub):
    _plan(hub, **{"40304": "boom"})
    code, body = post(hub["port"], "/api/qbench-upload", {"queue": [_item(hub, "rerun")]})
    assert code == 200, body
    st = _finished(hub)
    row = st["items"][0]
    assert row["status"] == "failed"
    assert row["msg"] == "RuntimeError: kaboom in the uploader", row
    log = _app_log(hub)
    assert "kaboom in the uploader" in log and "Traceback" in log

    _plan(hub, **{"40304": "false:QBench has no sample with lab ID '40304'."})
    post(hub["port"], "/api/qbench-upload", {"queue": [_item(hub, "rerun")]})
    st = _finished(hub)
    assert st["items"][0]["msg"] == "QBench has no sample with lab ID '40304'."


def test_a_stream_opened_after_the_run_ended_learns_how_it_ended(hub):
    _plan(hub, **{"40304": "ok"})
    post(hub["port"], "/api/qbench-upload", {"queue": [_item(hub)]})
    _finished(hub)
    req = urllib.request.Request(f"http://127.0.0.1:{hub['port']}/api/qbench-upload/stream",
                                 headers=bootapp.cookie_header(hub["port"]))
    with urllib.request.urlopen(req, timeout=10) as r:
        first = None
        deadline = time.time() + 10
        while time.time() < deadline:
            line = r.readline().decode()
            if line.startswith("data: "):
                first = json.loads(line[6:])
                break
    assert first is not None
    assert first["t"] == "snapshot"
    assert first["active"] is False
    assert first["overall"]["status"] == "done"
    assert first["items"][0]["sample_id"] == hub["ids"]["final"]


def test_a_new_upload_right_after_stop_starts_cleanly(hub):
    """Stop, then Retry at once: the stopping thread must not swallow it
    (it used to be 'appended' to a thread on its way out, and never sent)."""
    _plan(hub, **{"40304": "slow"})
    code, body = post(hub["port"], "/api/qbench-upload", {"queue": [_item(hub)]})
    assert code == 200 and body["status"] == "started"
    assert wait_for(lambda: get(hub["port"], "/api/qbench-upload-status")[1]["items"][0]["status"]
                    == "uploading", timeout=30)
    code, _ = post(hub["port"], "/api/qbench-cancel", {})
    assert code == 200
    _plan(hub, **{"40304": "ok"})
    code, body = post(hub["port"], "/api/qbench-upload", {"queue": [_item(hub)]}, timeout=30)
    assert code == 200, body
    assert body["status"] == "started", body
    st = _finished(hub)
    assert [r["status"] for r in st["items"]] == ["ok"], st
    assert st["overall"]["status"] == "done"


def test_item_events_carry_the_sample_id():
    """The sheet matches a row to its queued report by sample_id (re-injections
    share a lab ID), so every item event names it."""
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    start = src.index("def _emit_item(")
    body = src[start:src.index("def _emit_overall(", start)]
    assert '"sample_id": ' in body


def test_the_status_says_when_the_upload_waits_for_the_password(hub):
    """v8.4.0: the sign-in box shows only when the sign-in fails, so a page
    opened while the upload waits for the password must learn that it does
    (the status and the stream's opening snapshot carry creds_needed)."""
    _api_key(hub, True)
    code, st = get(hub["port"], "/api/qbench-upload-status")
    assert code == 200 and st["creds_needed"] is False
    _plan(hub, **{"40304": "login"})
    code, body = post(hub["port"], "/api/qbench-upload",
                      {"queue": [_item(hub)], "username": "lab@example.com", "password": "pw"})
    assert code == 200 and body["status"] == "started", body
    assert wait_for(lambda: get(hub["port"], "/api/qbench-upload-status")[1]["creds_needed"] is True,
                    timeout=60, interval=0.3)
    code, st = get(hub["port"], "/api/qbench-upload-status")
    assert st["active"] is True
    code, _ = post(hub["port"], "/api/qbench-cancel", {})
    assert code == 200
    st = _finished(hub)
    assert st["creds_needed"] is False


def test_a_refused_sign_in_on_a_later_report_asks_at_once(hub):
    """v8.4.0 (Ryan: three reports locked the QBench account): the first
    refused sign-in, on any report, waits for the password; the same one is
    never tried again on the next report."""
    _api_key(hub, True)
    _plan(hub, **{"40298": "ok", "40304": "login"})
    queue = [_item(hub, "released"), _item(hub, "final"), _item(hub, "rerun")]
    code, body = post(hub["port"], "/api/qbench-upload",
                      {"queue": queue, "username": "lab@example.com", "password": "pw"})
    assert code == 200 and body["status"] == "started", body
    assert wait_for(lambda: get(hub["port"], "/api/qbench-upload-status")[1]["creds_needed"] is True,
                    timeout=60, interval=0.3)
    code, st = get(hub["port"], "/api/qbench-upload-status")
    assert [r["status"] for r in st["items"]] == ["ok", "login_failed", "waiting"], st["items"]
    post(hub["port"], "/api/qbench-cancel", {})
    _finished(hub)


def test_the_saved_sign_in_is_not_rewritten_when_nothing_was_typed(hub):
    """Each upload used to write qbenchlogin.txt (on the ASAPServer share) back
    after its first success, even unchanged: now only a typed sign-in is saved."""
    _api_key(hub, True)
    _plan(hub, **{"40304": "ok"})
    hub["login_file"].write_text("lab@example.com\npw\n", encoding="utf-8")
    os.utime(hub["login_file"], (1_000_000_000, 1_000_000_000))
    code, body = post(hub["port"], "/api/qbench-upload", {"queue": [_item(hub)]})
    assert code == 200 and body["status"] == "started", body
    st = _finished(hub)
    assert [r["status"] for r in st["items"]] == ["ok"], st
    assert hub["login_file"].stat().st_mtime == 1_000_000_000


def test_a_retyped_password_refused_again_asks_again_on_the_same_report(hub):
    """One sign-in attempt per password typed: a refused retry asks again for
    the same report instead of moving on and trying it on the next one."""
    _api_key(hub, True)
    _plan(hub, **{"40304": "login", "40298": "ok"})
    queue = [_item(hub, "final"), _item(hub, "released")]
    code, body = post(hub["port"], "/api/qbench-upload",
                      {"queue": queue, "username": "lab@example.com", "password": "pw"})
    assert code == 200 and body["status"] == "started", body
    needed = lambda: get(hub["port"], "/api/qbench-upload-status")[1]["creds_needed"]  # noqa: E731
    assert wait_for(needed, timeout=60, interval=0.2)
    code, _ = post(hub["port"], "/api/qbench-update-credentials",
                   {"username": "lab@example.com", "password": "still-wrong"})
    assert code == 200
    assert wait_for(lambda: "sign-in refused (#2) for 40304" in _app_log(hub), timeout=60, interval=0.2)
    assert wait_for(needed, timeout=30, interval=0.2)                # asked again
    code, st = get(hub["port"], "/api/qbench-upload-status")
    assert [r["status"] for r in st["items"]] == ["login_failed", "waiting"], st["items"]
    assert "for 40298" not in _app_log(hub).split("sign-in refused (#2) for 40304")[-1]
    post(hub["port"], "/api/qbench-cancel", {})
    _finished(hub)
