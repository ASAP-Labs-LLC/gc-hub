"""Spec §12 delivery: ntfy POST format (Title, Priority, Click, Tags, body
text), retries 30 s / 2 min / 10 min / 30 min then failed and ONE
notification, no topic in any error text, send_test against a local stub."""
from __future__ import annotations

import base64
import json
import threading
import time
import urllib.error
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lane_h_helpers import cshub, utcnow  # noqa: F401

import alerts
import cs_status
import store

TOPIC = "labtopic123"


class Ntfy:
    def __init__(self):
        self.seen = []
        self.code = 200
        ntfy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                ntfy.seen.append((self.command, self.path, self.headers, self.rfile.read(n)))
                data = json.dumps({"id": "x"}).encode()
                self.send_response(ntfy.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def ntfy():
    n = Ntfy()
    yield n
    n.close()


def _configure(db, server, *, token=None):
    """A topic, plus where to post: an https server is saved; a local stub
    (http://127.0.0.1) goes in NTFY_URL, which wins (save_settings and _load
    only keep https servers)."""
    if server.startswith("https://"):
        alerts._save(dict(alerts._load(db), server=server, topic=TOPIC, token=token), db)
    else:
        _ENV.setenv("NTFY_URL", server)
        alerts._save(dict(alerts._load(db), topic=TOPIC, token=token), db)


_ENV = None


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    global _ENV
    _ENV = monkeypatch
    yield
    _ENV = None


def _row(db, aid):
    with store.connection(db) as conn:
        return dict(conn.execute("SELECT * FROM alert_outbox WHERE id=?", (aid,)).fetchone())


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)


def test_the_post_format(ntfy):
    alerts.post_ntfy(ntfy.url, TOPIC, "tok_1", {
        "title": "GC-2: QC failed, sequence held", "priority": "urgent",
        "body": "AF26 90% read 329.1 (limits 331.5–338.3).",
        "click": "https://gc.asaplabs.net/instruments/gc2/run"})
    method, path, headers, body = ntfy.seen[0]
    assert (method, path) == ("POST", f"/{TOPIC}")
    assert headers["Title"] == "GC-2: QC failed, sequence held"
    assert headers["Priority"] == "urgent" and headers["Tags"] == "rotating_light"
    assert headers["Click"] == "https://gc.asaplabs.net/instruments/gc2/run"
    assert headers["Authorization"] == "Bearer tok_1"
    assert headers["User-Agent"].startswith("gc-hub/")
    assert body.decode("utf-8") == "AF26 90% read 329.1 (limits 331.5–338.3)."


def test_a_non_ascii_title_is_rfc2047(ntfy):
    alerts.post_ntfy(ntfy.url, TOPIC, None, {"title": "GC-2 – late", "priority": "default",
                                             "body": "x", "click": None})
    headers = ntfy.seen[0][2]
    assert "Authorization" not in headers and "Click" not in headers
    enc = headers["Title"]
    assert enc.startswith("=?UTF-8?B?") and enc.endswith("?=")
    assert base64.b64decode(enc[10:-2]).decode("utf-8") == "GC-2 – late"


def test_the_sender_posts_due_alerts(cshub, ntfy):
    _configure(cshub.db, ntfy.url)
    a = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    b = alerts.enqueue("gc2", "sequence-finished", {"instrument": "GC-2", "runs": 4}, db=cshub.db)
    assert alerts.Sender(cshub.db).run_once() == 2
    assert {_row(cshub.db, a)["state"], _row(cshub.db, b)["state"]} == {"sent"}
    assert len(ntfy.seen) == 2


def test_with_no_topic_rows_fail_quietly(cshub):
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    notes = []
    assert alerts.Sender(cshub.db, notifier=lambda l, m: notes.append(m)).run_once() == 0
    assert _row(cshub.db, aid)["state"] == "failed" and notes == []
    assert _row(cshub.db, aid)["error"] == alerts.NOT_SET_UP


def test_retries_then_failed_and_one_notification(cshub):
    _configure(cshub.db, "https://ntfy.example")
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    calls, notes = [], []

    def post(*a, **k):
        calls.append(1)
        raise TimeoutError("slow")

    s = alerts.Sender(cshub.db, post=post, notifier=lambda l, m: notes.append((l, m)))
    t = utcnow() + timedelta(seconds=1)
    for n, gap in enumerate((timedelta(seconds=30), timedelta(minutes=2),
                             timedelta(minutes=10), timedelta(minutes=30)), start=1):
        assert s.run_once(now=t) == 0
        row = _row(cshub.db, aid)
        assert row["state"] == "pending" and row["tries"] == n
        assert cs_status.parse_iso(row["next_try_at"]) == t + gap
        s.run_once(now=t + gap - timedelta(seconds=1))      # not due yet: no call
        assert len(calls) == n
        t = t + gap
    s.run_once(now=t)
    assert _row(cshub.db, aid)["state"] == "failed" and len(calls) == 5
    assert len(notes) == 1 and notes[0][0] == "error"
    s.run_once(now=t + timedelta(hours=2))
    assert len(calls) == 5 and len(notes) == 1


def test_error_text_never_names_the_topic(cshub):
    _configure(cshub.db, "https://ntfy.example")
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)

    def post(server, topic, token, alert):
        raise urllib.error.HTTPError(f"{server}/{topic}", 500, f"boom {topic}", {}, None)

    alerts.Sender(cshub.db, post=post).run_once(now=utcnow() + timedelta(seconds=1))
    row = _row(cshub.db, aid)
    assert row["error"] == "ntfy answered HTTP 500" and TOPIC not in row["error"]


def test_send_test(cshub, ntfy):
    _configure(cshub.db, ntfy.url)
    out = alerts.send_test(by="Ryan (10.0.0.5)", db=cshub.db)
    assert out["ok"] is True and out["sent_at"]
    assert ntfy.seen[0][2]["Priority"] == "default"
    assert alerts.ready(db=cshub.db) is True


def test_a_failed_test_says_why(cshub, ntfy):
    _configure(cshub.db, ntfy.url)
    ntfy.code = 500
    assert alerts.send_test(by="t", db=cshub.db) == {"ok": False, "error": "ntfy answered HTTP 500"}
    assert alerts.ready(db=cshub.db) is False


def test_a_test_needs_a_topic(cshub):
    with pytest.raises(cs_status.Refused) as exc:
        alerts.send_test(by="t", db=cshub.db)
    assert exc.value.reason == "no-topic"


def test_the_thread_starts_and_stops(cshub):
    s = alerts.Sender(cshub.db)
    s.start(interval=0.05)
    assert s.is_alive()
    s.stop(timeout=2)
    time.sleep(0.1)
    assert not s.is_alive()


def test_a_pass_ends_at_the_first_network_failure(cshub):
    """Lane H review: when ntfy is down, one try per pass; the other alerts
    wait for the next pass untouched."""
    _configure(cshub.db, "https://ntfy.example")
    a = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    b = alerts.enqueue("gc2", "sequence-finished", {"instrument": "GC-2"}, db=cshub.db)
    calls = []

    def down(*args, **k):
        calls.append(args[3]["id"])
        raise TimeoutError("ntfy down")
    alerts.Sender(cshub.db, post=down).run_once(now=utcnow() + timedelta(seconds=1))
    assert calls == [a]
    row_b = _row(cshub.db, b)
    assert row_b["state"] == "pending" and row_b["tries"] == 0 and row_b["error"] is None


def test_a_stop_ends_the_pass_between_rows(cshub):
    _configure(cshub.db, "https://ntfy.example")
    for _ in range(3):
        alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    calls = []
    s = alerts.Sender(cshub.db, post=lambda *a, **k: calls.append(1) or s._stop.set())
    s.run_once(now=utcnow() + timedelta(seconds=1))
    assert len(calls) == 1


def test_two_senders_never_post_an_alert_twice(cshub):
    _configure(cshub.db, "https://ntfy.example")
    ids = [alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db) for _ in range(3)]
    posted = []

    def slow(server, topic, token, alert):
        time.sleep(0.05)
        posted.append(alert["id"])
    one, two = alerts.Sender(cshub.db, post=slow), alerts.Sender(cshub.db, post=slow)
    later = utcnow() + timedelta(seconds=1)
    threads = [threading.Thread(target=s.run_once, args=(later,)) for s in (one, two)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(posted) == sorted(ids)
    one.start(interval=0.05)
    two.start(interval=0.05)
    try:
        assert one.is_alive() and not two.is_alive()          # one per data folder
    finally:
        one.stop(timeout=2)
        two.stop(timeout=2)


def test_the_loop_survives_a_failed_pass(cshub):
    """Lane H review: an exception in a pass is logged; the next pass runs."""
    s = alerts.Sender(cshub.db)
    calls = []

    def flaky(now=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the store is gone for a moment")
        return 0
    s.run_once = flaky
    s.start(interval=0.02)
    try:
        deadline = time.monotonic() + 5
        while len(calls) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(calls) >= 3 and s.is_alive()
    finally:
        s.stop(timeout=2)
