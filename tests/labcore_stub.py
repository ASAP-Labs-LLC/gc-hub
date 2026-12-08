"""A local stand-in for LabCore's LabVision port (never the real one).

``LabCoreStub()`` serves on 127.0.0.1 in a thread; ``.url`` is its base URL.
``accounts`` maps username → (password, canonical name); a registered card
code logs in as ``cards[code]`` when sent as both username and password (as
COA's ``authenticate_card`` does). ``mode`` switches the reply: ``"ok"`` (the
real behaviour), ``"500"``, ``"429"``, ``"cf-1010"`` (Cloudflare's plain-text
403 ``error code: 1010``), ``"cf-challenge"`` (403 with ``cf-mitigated``),
``"html200"`` (a 200 that isn't JSON), ``"no-username"`` (JSON 200 without it),
``"no-token"`` (an older LabCore: ``{username}`` and no session), ``"slow"``
(sleeps ``delay`` seconds). Every POST is recorded in ``requests`` as
``(headers dict, body dict)``, every GET in ``gets`` as ``(path, headers dict)``.

v9.6: LabCore's sessions, as ``apps/LabCore/src/LabCore.py`` and
``remote_access.py`` (LabLink repo) have them. A sign-in answers ``{token,
username, team}`` with ``Set-Cookie: lv_session=<token>; Path=/;
Max-Age=7776000; HttpOnly; SameSite=Lax`` (the token is
``secrets.token_hex(32)``; ``sessions`` maps it to the user). ``GET
/api/samples`` needs a session from the internet: ``Authorization: Bearer
<token>`` or the ``lv_session`` cookie; without one (or with an ended one) it
answers 401 ``{"error": "Sign in to LabVision to continue.", "signin": true}``
and ``X-LabVision-Signin: required``. Its 200 is LabVision's real shape:
``{samples: [one row per sample and test: {sample_id, customer, test, ...}],
options, matrix, meta}`` from ``samples`` (filtered by ``?test=``).
``devices`` maps a device key to its name: a key in either field signs in as
``"Device: <name>"`` with ``device: true``, as LabCore's ``_DEVICES`` does
(``device_prefix = ""`` keeps only the flag).
``open_lan = True`` serves ``/api/samples`` without a session, as LabCore does
for the lab network.

v10.2: ``GET /api/test-names`` as LabCore's ``_serve_test_names`` answers it:
``{"tests": [every distinct test name, ORDER BY test_name]}`` (from
``samples`` plus ``more_tests``), behind the same sign-in as ``/api/samples``. ``POST /api/logout`` ends the request's session;
``GET /api/me`` names its user; ``expire(token=None)`` ends one session (or
every one), as a password reset in LabCore does.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SIGN_IN_ERROR = "Sign in to LabVision to continue."
DEFAULT_SAMPLES = (
    {"sample_id": "26-1183", "customer": "Acme Fuels", "test": "D2887", "status": "Logged"},
    {"sample_id": "26-1183", "customer": "Acme Fuels", "test": "D86", "status": "Logged"},
    {"sample_id": "26-1184", "customer": "Bay Diesel", "test": "D2887", "status": "Logged"},
)


class LabCoreStub:
    def __init__(self, accounts=None, cards=None):
        self.accounts = dict(accounts or {"ryan c": ("labpass-1", "Ryan C"),
                                          "jane doe": ("labpass-2", "Jane Doe")})
        self.cards = dict(cards or {"CARD-0042": "Ryan C"})
        self.devices = {"DEVKEY-wallboard-0001": "Wall board"}
        self.device_prefix = "Device: "    # LabCore's display name; "" tests the device flag alone
        self.mode = "ok"
        self.delay = 0.0
        self.requests: list = []
        self.gets: list = []
        self.sessions: dict = {}           # token -> user name
        self.samples = [dict(r) for r in DEFAULT_SAMPLES]
        self.more_tests: list = []         # v10.2: test names no sample here has
        self.open_lan = False
        self._lock = threading.Lock()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _send(self, code, body, ctype="application/json", headers=None):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def _token(self):
                """remote_access.session_token: a bearer, else the lv_session cookie."""
                auth = self.headers.get("Authorization") or ""
                if auth.startswith("Bearer ") and auth[7:].strip():
                    return auth[7:].strip()
                jar = SimpleCookie()
                try:
                    jar.load(self.headers.get("Cookie") or "")
                except Exception:  # noqa: BLE001
                    return None
                m = jar.get("lv_session")
                return (m.value or None) if m is not None else None

            def _user(self):
                tok = self._token()
                with stub._lock:
                    return stub.sessions.get(tok) if tok else None

            def _signed_in(self, name, device=False):
                tok = secrets.token_hex(32)
                with stub._lock:
                    stub.sessions[tok] = name
                cookie = f"lv_session={tok}; Path=/; Max-Age=7776000; HttpOnly; SameSite=Lax"
                body = {"token": tok, "username": name, "team": ""}
                if device:
                    body["device"] = True
                return self._send(200, body, headers={"Set-Cookie": cookie})

            def do_GET(self):  # noqa: N802
                stub.gets.append((self.path, dict(self.headers.items())))
                url = urlparse(self.path)
                if url.path == "/api/me":
                    return self._send(200, {"username": self._user(), "team": ""})
                if url.path not in ("/api/samples", "/api/test-names"):
                    return self._send(404, {"error": "not found"})
                if stub.mode == "slow":
                    time.sleep(stub.delay)
                if self._user() is None and not stub.open_lan:
                    return self._send(401, {"error": SIGN_IN_ERROR, "signin": True},
                                      headers={"X-LabVision-Signin": "required"})
                if url.path == "/api/test-names":
                    names = {r["test"] for r in stub.samples if r.get("test")} | set(stub.more_tests)
                    return self._send(200, {"tests": sorted(names)})
                tests = parse_qs(url.query).get("test") or []
                rows = [r for r in stub.samples if not tests or r.get("test") in tests]
                return self._send(200, {"samples": rows, "options": {"tests": sorted(
                    {r["test"] for r in rows}), "customers": []}, "matrix": {"rows": []},
                    "meta": {"source": "db", "count": len(rows)}})

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    body = {}
                stub.requests.append((dict(self.headers.items()), body))
                if self.path == "/api/logout":
                    tok = self._token()
                    with stub._lock:
                        stub.sessions.pop(tok, None)
                    return self._send(200, {"ok": True}, headers={
                        "Set-Cookie": "lv_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
                if self.path != "/api/login":
                    return self._send(404, {"error": "not found"})
                mode = stub.mode
                if mode == "slow":
                    time.sleep(stub.delay)
                if mode == "500":
                    return self._send(500, {"error": "boom"})
                if mode == "429":
                    return self._send(429, {"error": "slow down"})
                if mode == "cf-1010":
                    return self._send(403, b"error code: 1010", "text/plain; charset=UTF-8",
                                      {"cf-ray": "8c-DFW"})
                if mode == "cf-challenge":
                    return self._send(403, b"<!DOCTYPE html><title>Just a moment...</title>",
                                      "text/html", {"cf-mitigated": "challenge",
                                                    "cf-ray": "8c-DFW"})
                if mode == "html200":
                    return self._send(200, b"<html>login</html>", "text/html")
                if mode == "no-username":
                    return self._send(200, {"ok": True})
                user = str(body.get("username", ""))
                pw = str(body.get("password", ""))
                name = None
                dev = stub.devices.get(pw.strip()) or stub.devices.get(user)
                if dev and mode != "no-token":
                    return self._signed_in(stub.device_prefix + dev, device=True)
                if user and user == pw and user in stub.cards:
                    name = stub.cards[user]
                acct = stub.accounts.get(user.strip().lower())
                if name is None and acct and acct[0] == pw:
                    name = acct[1]
                if name is not None:
                    if mode == "no-token":
                        return self._send(200, {"username": name})
                    return self._signed_in(name)
                if not user or not pw:
                    return self._send(400, {"error": "username and password required"})
                return self._send(401, {"error": "Invalid credentials"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._t = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._t.start()

    def expire(self, token=None):
        """End one LabVision session (or every one): LabCore's password reset."""
        with self._lock:
            if token is None:
                self.sessions.clear()
            else:
                self.sessions.pop(token, None)

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
