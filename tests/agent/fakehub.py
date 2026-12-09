"""A fake gc-hub implementing the §1 agent contract and the v9 chemstation
routes (master §5), for the agent's tests.

Runs a ThreadingHTTPServer on 127.0.0.1 in a daemon thread. Every request is
recorded (method, path, headers, body). Behaviour is scripted through plain
attributes so a test can make any route answer any status. ``legacy_v8``
answers like v8.3.0 (no cs fields in the heartbeat answer; 401 on the new
routes, as its sign-in gate does). ``go_down("refused" | "502")`` and
``come_back()`` take the hub away (spec D17 tests).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

CSV_HEADER = [
    "Lab ID",
    "InjectionDateTime",
    "2887 IBP", "2887 T5", "2887 T10", "2887 T20", "2887 T30", "2887 T40",
    "2887 T50", "2887 T60", "2887 T70", "2887 T80", "2887 T90", "2887 T95", "2887 FBP",
    "D86 IBP", "D86 T5", "D86 T10", "D86 T20", "D86 T30", "D86 T40",
    "D86 T50", "D86 T60", "D86 T70", "D86 T80", "D86 T90", "D86 T95", "D86 FBP",
    "Best Fit", "Fit Score",
    "Source File",
]
CS = "/api/agent/chemstation/"
HOLD = {"decision": "hold", "reason": "nothing-to-run", "run": None, "item": None,
        "lease": [], "lease_expires_at": None}
RUN_STATE = {"started": "starting", "running": "running", "ended": "ended", "failed": "failed",
             "refused": "refused", "unknown": "unknown"}


class Recorded:
    def __init__(self, method, path, headers, body):
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body

    def header(self, name):
        for k, v in self.headers.items():
            if k.lower() == name.lower():
                return v
        return None

    def json(self):
        return json.loads(self.body.decode("utf-8"))


class FakeHub:
    def __init__(self, token="tok-123"):
        self.token = token
        self.requests = []
        self.lock = threading.Lock()
        # ingest: list of (status, body-dict|bytes|None) consumed first; None
        # body means "use the default body for that status".
        self.ingest_script = []
        self.received = {}          # sha -> bytes
        self.next_sample_id = 1
        # heartbeat
        self.commands = []          # consumed one per heartbeat
        self.heartbeat_status = 200
        self.agent_package_sha256 = ""
        self.heartbeats = []
        # results
        self.results_header = list(CSV_HEADER)
        self.rows = []              # [{"seq": int, "line": str}]
        self.results_status = 200
        # package
        self.package_version = ""
        self.package_zip = b""
        self.package_sha_override = None
        # raw answers for ANY route, consumed first and before the token
        # check (what Cloudflare's edge does): (status, {header: value}, bytes)
        self.raw_script = []
        # v9 chemstation (master §5)
        self.legacy_v8 = False
        self.down_502 = False
        self.cs_config = None
        self.cs_sequence = None
        self.cs_events = []             # every event received, in order
        self.cs_events_script = []      # (status, body) consumed first
        self.cs_inventories = []
        self.cs_control_queue = []      # requests handed out by GET control, one per call
        self.cs_control_reports = []    # (request_id, body)
        self.cs_control_script = {}     # request_id -> [(status, body)] consumed first
        self.cs_next_calls = []         # (seq_id, body)
        self.cs_next_script = []        # (status, body dict|bytes, delay_s) consumed first
        self.cs_next_default = (200, dict(HOLD))
        # v10.5: "Send table only": POST sequences/<id>/table (read-only on the hub)
        self.cs_table_calls = []        # (seq_id, body)
        self.cs_table_script = []       # (status, body dict|bytes) consumed first
        self.cs_table_default = (409, {"error": "no table to send", "reason": "not-sent"})
        self.cs_run_reports = []        # (run_id, body)
        self.cs_run_progress = []       # (run_id, body): v9.5.1, a block's progress (no state)
        self.cs_run_script = []         # (status, body) consumed first
        self.cs_control_idle_s = 0.05   # GET control waits this long before a 204
        self._server = None
        self._thread = None
        self._port = 0
        self._handler = None

    # ── lifecycle ────────────────────────────────────────────────────────
    def _make_handler(self):
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _send(self, status, obj, ctype="application/json", headers=None):
                data = obj if isinstance(obj, bytes) else json.dumps(obj).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", ctype)
                    for k, v in (headers or {}).items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass                     # the client gave up (a timeout test)

            def _send_empty(self, status):
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _handle(self, method):
                body = self._body() if method == "POST" else b""
                u = urlparse(self.path)
                rec = Recorded(method, self.path, dict(self.headers.items()), body)
                with hub.lock:
                    hub.requests.append(rec)
                    raw = hub.raw_script.pop(0) if hub.raw_script else None
                if hub.down_502:
                    return self._send(502, b"<html><body>502 Bad Gateway</body></html>",
                                      "text/html", {"cf-ray": "8f00000000000000-LHR"})
                if raw is not None:
                    status, headers, data = raw
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                if hub.legacy_v8 and u.path.startswith(CS):
                    return self._send(401, {"error": "sign in required", "login_required": True})
                if self.headers.get("Authorization") != "Bearer " + hub.token:
                    return self._send(401, {"error": "bad token"})
                route = (method, u.path)
                if u.path.startswith(CS):
                    return hub._chemstation(self, method, u, rec)
                if route == ("POST", "/api/ingest"):
                    return hub._ingest(self, body)
                if route == ("POST", "/api/agent/heartbeat"):
                    return hub._heartbeat(self, rec)
                if route == ("GET", "/api/agent/results"):
                    return hub._results(self, parse_qs(u.query))
                if route == ("GET", "/api/agent/package"):
                    sha = hub.package_sha_override or hashlib.sha256(hub.package_zip).hexdigest()
                    return self._send(200, {"version": hub.package_version, "sha256": sha})
                if route == ("GET", "/api/agent/package.zip"):
                    return self._send(200, hub.package_zip, "application/zip")
                return self._send(404, {"error": "no route"})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        return Handler

    def start(self, port=0):
        if self._handler is None:
            self._handler = self._make_handler()
        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._handler)
        self._server.daemon_threads = True
        self._port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def go_down(self, mode="refused"):
        """'refused': close the listening socket (connection refused);
        '502': answer everything 502 with an HTML page (Cloudflare, hub gone)."""
        if mode == "502":
            self.down_502 = True
            return
        self.stop()

    def come_back(self):
        self.down_502 = False
        if self._server is None:
            self.start(port=self._port)

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self._port

    def by_path(self, path):
        with self.lock:
            return [r for r in self.requests if urlparse(r.path).path == path]

    # ── routes ───────────────────────────────────────────────────────────
    def _ingest(self, h, body):
        sha = hashlib.sha256(body).hexdigest()
        with self.lock:
            scripted = self.ingest_script.pop(0) if self.ingest_script else None
        if scripted is not None:
            status, obj = scripted
            if obj is None:
                obj = self._default_body(status, sha)
            if isinstance(obj, bytes):
                return h._send(status, obj, "text/html")
            if status in (200, 201, 202):
                with self.lock:
                    self.received.setdefault(sha, body)
            return h._send(status, obj)
        if h.headers.get("X-GC-SHA256") != sha:
            return h._send(400, {"error": "sha256 mismatch"})
        with self.lock:
            if sha in self.received:
                return h._send(200, {"sample_id": 1, "sha256": sha, "duplicate": True})
            self.received[sha] = body
            sid = self.next_sample_id
            self.next_sample_id += 1
        return h._send(201, {"sample_id": sid, "sha256": sha, "status": "queued"})

    def _default_body(self, status, sha):
        if status == 201:
            return {"sample_id": 7, "sha256": sha, "status": "queued"}
        if status == 200:
            return {"sample_id": 7, "sha256": sha, "duplicate": True}
        if status == 202:
            return {"sha256": sha, "conflict_id": 3}
        return {"error": "scripted %d" % status}

    def _heartbeat(self, h, rec):
        with self.lock:
            self.heartbeats.append(rec.json())
            cmd = self.commands.pop(0) if self.commands else None
        if self.heartbeat_status != 200:
            return h._send(self.heartbeat_status, {"error": "scripted"})
        answer = {"command": cmd, "agent_package_sha256": self.agent_package_sha256,
                  "server_time": "2026-09-28T12:00:00"}
        if not self.legacy_v8:
            answer["cs_config"] = self.cs_config
            answer["cs_sequence"] = self.cs_sequence
        return h._send(200, answer)

    def _results(self, h, q):
        if self.results_status != 200:
            return h._send(self.results_status, {"error": "scripted"})
        after = int(q.get("after", ["0"])[0])
        limit = int(q.get("limit", ["500"])[0])
        with self.lock:
            rows = [r for r in self.rows if r["seq"] > after]
        page = rows[:limit]
        return h._send(200, {"header": self.results_header, "rows": page,
                             "more": len(rows) > limit})

    def _chemstation(self, h, method, u, rec):
        p = u.path[len(CS):]
        try:
            body = rec.json() if method == "POST" and rec.body else None
        except ValueError:
            return h._send(400, {"error": "bad JSON"})
        if (method, p) == ("POST", "events"):
            with self.lock:
                scripted = self.cs_events_script.pop(0) if self.cs_events_script else None
                if scripted is None:
                    self.cs_events.extend(body.get("events") or [])
            if scripted is not None:
                return h._send(*scripted)
            seqs = [e.get("seq", 0) for e in body.get("events") or []]
            return h._send(200, {"acked_seq": max(seqs or [0])})
        if (method, p) == ("POST", "inventory"):
            with self.lock:
                self.cs_inventories.append(body.get("methods"))
            return h._send(200, {"count": len(body.get("methods") or [])})
        if (method, p) == ("GET", "control"):
            with self.lock:
                req = self.cs_control_queue.pop(0) if self.cs_control_queue else None
            if req is None:
                time.sleep(self.cs_control_idle_s)
                return h._send_empty(204)
            return h._send(200, {"request": req})
        m = re.fullmatch(r"control/([A-Za-z0-9_]+)", p)
        if method == "POST" and m:
            rid = m.group(1)
            with self.lock:
                self.cs_control_reports.append((rid, body))
                script = self.cs_control_script.get(rid) or []
                scripted = script.pop(0) if script else None
            if scripted is not None:
                return h._send(*scripted)
            return h._send(200, {"ok": True})
        m = re.fullmatch(r"sequences/(\d+)/next", p)
        if method == "POST" and m:
            with self.lock:
                self.cs_next_calls.append((int(m.group(1)), body))
                scripted = self.cs_next_script.pop(0) if self.cs_next_script else None
            if scripted is None:
                scripted = self.cs_next_default
            status, obj = scripted[0], scripted[1]
            if len(scripted) > 2 and scripted[2]:
                time.sleep(scripted[2])
            if isinstance(obj, bytes):
                return h._send(status, obj, "text/html")
            return h._send(status, obj)
        m = re.fullmatch(r"sequences/(\d+)/table", p)
        if method == "POST" and m:
            with self.lock:
                self.cs_table_calls.append((int(m.group(1)), body))
                scripted = self.cs_table_script.pop(0) if self.cs_table_script else None
            status, obj = scripted if scripted is not None else self.cs_table_default
            if isinstance(obj, bytes):
                return h._send(status, obj, "text/html")
            return h._send(status, obj)
        m = re.fullmatch(r"runs/(\d+)", p)
        if method == "POST" and m and (body or {}).get("state") == "progress":
            with self.lock:
                self.cs_run_progress.append((int(m.group(1)), body))
            return h._send(200, {"ok": True})
        if method == "POST" and m:
            with self.lock:
                self.cs_run_reports.append((int(m.group(1)), body))
                scripted = self.cs_run_script.pop(0) if self.cs_run_script else None
            if scripted is not None:
                return h._send(*scripted)
            return h._send(200, {"ok": True, "run_state": RUN_STATE.get((body or {}).get("state"),
                                                                         "starting")})
        return h._send(404, {"error": "no route"})
