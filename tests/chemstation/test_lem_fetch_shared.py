"""qc_check, labvision and alerts reuse lem_machines' fetch rules (no proxy, no
redirects, hard deadline, size cap, gc-hub User-Agent) through fetch_bytes /
fetch_json. lem_machines.fetch keeps its behaviour (tests/test_lem_machines.py)."""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import lem_machines  # noqa: E402


class Echo:
    def __init__(self):
        self.seen = []
        self.code = 200
        self.delay = 0.0
        echo = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                echo.seen.append((self.command, self.path, self.headers, body))   # case-insensitive
                if echo.delay:
                    time.sleep(echo.delay)
                data = json.dumps({"ok": True, "path": self.path}).encode()
                self.send_response(echo.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = _answer
            do_POST = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def echo():
    e = Echo()
    yield e
    e.close()


def test_fetch_json_gets_with_the_hub_user_agent(echo):
    body = lem_machines.fetch_json(echo.url + "/api/samples?start=2026-12-01")
    assert body == {"ok": True, "path": "/api/samples?start=2026-12-01"}
    method, path, headers, _ = echo.seen[0]
    assert method == "GET" and headers["User-Agent"].startswith("gc-hub/")


def test_fetch_bytes_posts_with_extra_headers(echo):
    raw = lem_machines.fetch_bytes(echo.url + "/topic", method="POST", data=b"hello",
                                   headers={"Title": "GC-2: test", "Priority": "default"})
    assert json.loads(raw)["ok"] is True
    method, path, headers, body = echo.seen[0]
    assert (method, path, body) == ("POST", "/topic", b"hello")
    assert headers["Title"] == "GC-2: test" and headers["User-Agent"].startswith("gc-hub/")


def test_a_non_200_raises(echo):
    echo.code = 500
    with pytest.raises(Exception):
        lem_machines.fetch_bytes(echo.url + "/x")


def test_the_deadline_holds(echo):
    echo.delay = 3.0
    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        lem_machines.fetch_json(echo.url + "/slow", timeout=0.5)
    assert time.monotonic() - t0 < 2.0


def test_unreadable_is_public(echo):
    assert lem_machines.Unreadable is lem_machines._Unreadable
