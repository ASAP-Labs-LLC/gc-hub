"""The control thread (spec §4 Threads): long-polls
GET /api/agent/chemstation/control?wait=25 (read timeout 35 s) and hands each
request to the bridge (``submit``). HTTP only; it never touches ChemStation.
Errors (an old hub's 401, a network error, a bad body) back off 5 s doubling
to 120 s."""
from __future__ import annotations

import logging
import threading

from ..client import CONTROL_WAIT_S, NetworkError

log = logging.getLogger("gc_agent.chemstation.control")

BACKOFF_START = 5
BACKOFF_MAX = 120


class ControlPoller:
    def __init__(self, client_fn, submit, wait_s=CONTROL_WAIT_S):
        self.client_fn = client_fn
        self.submit = submit
        self.wait_s = wait_s
        self.backoff = 0
        self.last_error = None

    def once(self):
        """One long-poll: 'request', 'empty', 'no-client' or 'retry'."""
        client = self.client_fn()
        if client is None:
            return "no-client"
        try:
            r = client.cs_control_wait(self.wait_s)
        except NetworkError as exc:
            return self._fail("network error: %s" % exc)
        if r.status == 204:
            self._ok()
            return "empty"
        if r.status == 200 and isinstance(r.json, dict) and isinstance(r.json.get("request"), dict):
            self._ok()
            self.submit(r.json["request"])
            return "request"
        return self._fail("HTTP %d: %s" % (r.status, r.error_text()))

    def _ok(self):
        self.backoff = 0
        self.last_error = None

    def _fail(self, why):
        self.backoff = BACKOFF_START if not self.backoff else min(self.backoff * 2, BACKOFF_MAX)
        if why != self.last_error:
            log.warning("control long-poll: %s; retrying in %d s", why, self.backoff)
        self.last_error = why
        return "retry"

    def run(self, stop_event):
        while not stop_event.is_set():
            try:
                out = self.once()
            except Exception:
                log.exception("unexpected error in the control long-poll")
                out = self._fail("unexpected error")
            if out in ("retry", "no-client"):
                stop_event.wait(self.backoff or BACKOFF_START)

    def start(self, stop_event):
        th = threading.Thread(target=self.run, args=(stop_event,), name="gc-agent-control",
                              daemon=True)
        th.start()
        return th
