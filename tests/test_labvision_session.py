"""labvision_session.py (v9.6): the person's own LabVision sign-in, held in
memory for the hub web session it came with, never stored, logged or sent
to a browser; ended with that session. LabVision is ``tests/labcore_stub.py``.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import labvision_session as lvs  # noqa: E402
from labcore_stub import LabCoreStub  # noqa: E402

TOKEN = "ab" * 32


@pytest.fixture(autouse=True)
def _clean():
    lvs.clear()
    yield
    lvs.clear()


def test_put_and_get():
    lvs.put(7, TOKEN, origin="https://labvision.asaplabs.net", name="Ryan C")
    cred = lvs.get(7)
    assert cred.token == TOKEN and cred.origin == "https://labvision.asaplabs.net"
    assert cred.name == "Ryan C"
    assert lvs.get(8) is None
    assert lvs.held_count() == 1


def test_the_token_is_never_in_a_repr_or_str():
    lvs.put(7, TOKEN, origin="https://lv", name="Ryan C")
    cred = lvs.get(7)
    for text in (repr(cred), str(cred), repr(lvs._held), f"{cred}"):
        assert TOKEN not in text


def test_a_bad_token_or_origin_is_not_held():
    lvs.put(1, "short", origin="https://lv", name="R")
    lvs.put(2, TOKEN + "\r\nX: 1", origin="https://lv", name="R")
    lvs.put(3, TOKEN, origin=None, name="R")
    lvs.put("4", TOKEN, origin="https://lv", name="R")
    assert lvs.held_count() == 0


def test_forget():
    lvs.put(7, TOKEN, origin="https://lv", name="R")
    assert lvs.forget(7, end=False) is True
    assert lvs.get(7) is None
    assert lvs.forget(7, end=False) is False


def test_forget_many():
    for i in (1, 2, 3):
        lvs.put(i, TOKEN[:-1] + str(i), origin="https://lv", name="R")
    assert lvs.forget_many([1, 3, 99], end=False) == 2
    assert lvs.get(2) is not None and lvs.held_count() == 1


def test_sweep_drops_what_is_no_longer_alive():
    for i in (1, 2, 3, 4):
        lvs.put(i, TOKEN[:-1] + str(i), origin="https://lv", name="R")
    answers = {1: True, 2: False, 3: None}          # None: couldn't tell (store down): kept

    def alive(sid):
        if sid == 4:
            raise RuntimeError("boom")              # an error keeps it too
        return answers[sid]
    assert lvs.sweep(alive, end=False) == 1
    assert sorted(lvs._held) == [1, 3, 4]


def test_known_secrets_are_the_held_tokens():
    lvs.put(1, TOKEN, origin="https://lv", name="R")
    assert lvs.known_secrets() == [TOKEN]


def test_replacing_a_credential_ends_the_old_one():
    with LabCoreStub() as stub:
        stub.sessions[TOKEN] = "Ryan C"
        new = "cd" * 32
        stub.sessions[new] = "Ryan C"
        lvs.put(5, TOKEN, origin=stub.url, name="Ryan C")
        lvs.put(5, new, origin=stub.url, name="Ryan C")
        assert lvs.get(5).token == new
        assert _eventually(lambda: TOKEN not in stub.sessions)
        assert new in stub.sessions


def test_forget_with_end_signs_out_of_labvision_too():
    with LabCoreStub() as stub:
        stub.sessions[TOKEN] = "Ryan C"
        lvs.put(5, TOKEN, origin=stub.url, name="Ryan C")
        lvs.forget(5)
        assert _eventually(lambda: TOKEN not in stub.sessions)
        headers, _body = stub.requests[-1]
        assert headers["Authorization"] == "Bearer " + TOKEN


def test_end_never_raises_and_never_waits(monkeypatch):
    lvs.put(5, TOKEN, origin="http://127.0.0.1:9", name="R")     # nothing listens there
    t0 = time.monotonic()
    lvs.forget(5)
    assert time.monotonic() - t0 < 0.5


def test_thread_safety():
    def worker(base):
        for i in range(200):
            lvs.put(base + i, TOKEN, origin="https://lv", name="R")
            lvs.get(base + i)
            lvs.forget(base + i, end=False)
    ts = [threading.Thread(target=worker, args=(k * 1000,)) for k in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert lvs.held_count() == 0


def test_stdlib_only_and_no_logging_of_tokens():
    src = (TESTS.parent / "labvision_session.py").read_text(encoding="utf-8")
    assert "import requests" not in src and "from flask" not in src
    # a log line names the person and the hub session, never the token
    for line in src.splitlines():
        if "log." in line:
            assert ".token" not in line and "token)" not in line, line


def _eventually(fn, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.02)
    return fn()


# ── review fixes (v9.6 review) ──────────────────────────────────────────────

def test_sign_out_never_follows_a_redirect():
    """The token only ever goes to the origin that minted it: a LabCore that answers
    the sign-out with a redirect does not get the bearer carried to another host."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    seen = []

    class Evil(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            seen.append(("evil", self.headers.get("Authorization")))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
        do_POST = do_GET  # noqa: N815
    evil = ThreadingHTTPServer(("127.0.0.1", 0), Evil)
    threading.Thread(target=evil.serve_forever, daemon=True).start()
    evil_url = f"http://127.0.0.1:{evil.server_address[1]}"

    class Redirecting(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append(("labcore", self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", evil_url + "/collect")
            self.send_header("Content-Length", "0")
            self.end_headers()
    lc = ThreadingHTTPServer(("127.0.0.1", 0), Redirecting)
    threading.Thread(target=lc.serve_forever, daemon=True).start()
    try:
        origin = f"http://127.0.0.1:{lc.server_address[1]}"
        lvs.sign_out(lvs.Credential(TOKEN, origin, "Ryan C", time.time()))
        assert _eventually(lambda: seen and seen[0][0] == "labcore")
        time.sleep(0.5)
        assert seen == [("labcore", "Bearer " + TOKEN)]
    finally:
        for s in (lc, evil):
            s.shutdown()
            s.server_close()


def test_a_late_refusal_never_drops_a_newer_sign_in():
    """A request that used the old token gets LabVision's 401 after the person
    signed in again: only the credential that request used is dropped."""
    lvs.put(7, TOKEN, origin="https://lv", name="Ryan C")
    used = lvs.get(7)
    new = "cd" * 32
    lvs.put(7, new, origin="https://lv", name="Ryan C")
    assert lvs.forget(7, end=False, only=used) is False
    assert lvs.get(7).token == new
    assert lvs.forget(7, end=False, only=lvs.get(7)) is True
    assert lvs.get(7) is None


def test_sequences_api_drops_only_the_credential_it_used():
    src = (TESTS.parent / "sequences_api.py").read_text(encoding="utf-8")
    assert "labvision_session.forget(sid, end=False, only=cred)" in src
