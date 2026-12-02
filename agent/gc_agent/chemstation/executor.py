"""Control requests (spec §15, master §5): wake, load-method, abort.

A request is checked (shape, op, phase 0, arguments, local consent,
ChemStation connected) and refused through the outbox when that fails.
Otherwise the executor POSTs ``accepted`` and runs the op only on HTTP 200;
409 (cancelled or expired), any other status or a network error means it
does not run. The final done/refused/failed report goes through the
outbox. abort first cancels a held go, before anything (phase 0, consent,
no ChemStation, the hub not confirming) can refuse the abort itself; its
post-check (idle within
ops.ABORT_CHECK_S) is evaluated by step() on later reads. wake needs no
consent: it only makes the runner ask the hub."""
from __future__ import annotations

import logging
import re
import time

from ..client import NetworkError
from . import ops, rules
from .poller import is_running, read_status
from .transport import DdeError

log = logging.getLogger("gc_agent.chemstation.executor")

OPS = ("wake", "load-method", "abort")
RID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")


class Executor:
    def __init__(self, outbox, runner, client_fn, transport_fn, consent_fn, block_fn,
                 clock=time.time, request_heartbeat=None):
        self.outbox = outbox
        self.runner = runner
        self.client_fn = client_fn
        self.transport_fn = transport_fn
        self.consent_fn = consent_fn
        self.block_fn = block_fn
        self.clock = clock
        self.request_heartbeat = request_heartbeat
        self.pending_abort = None            # (request id, deadline)

    def handle(self, req):
        """One control request. Returns what happened: ignored, not-accepted,
        refused, done, failed, or sent (an abort awaiting its post-check)."""
        if not isinstance(req, dict):
            log.warning("ignoring a control request that is not an object")
            return "ignored"
        rid = req.get("id")
        if not isinstance(rid, str) or not RID_RE.fullmatch(rid):
            log.warning("ignoring a control request with a bad id")
            return "ignored"
        op = req.get("op")
        args = req.get("args")
        if args is None:
            args = {}
        by = req.get("issued_by")
        by = by[:100] if isinstance(by, str) and by.strip() else "the hub"
        if not isinstance(op, str) or op not in OPS:
            return self._final(rid, "refused", error="unknown op")
        if not isinstance(args, dict):
            return self._final(rid, "refused", error="bad arguments")
        log.info("control request %s: %s from %s", rid, op, by)
        if op == "wake":
            if args:
                return self._final(rid, "refused", error="bad arguments")
            if not self._accept(rid):
                return "not-accepted"
            self.runner.wake()
            if self.request_heartbeat is not None:
                self.request_heartbeat()
            return self._final(rid, "done", detail="asking the hub for the next vial")
        if op == "load-method":
            if set(args) != {"method"} or not rules.valid_method(args["method"]):
                return self._final(rid, "refused", error="bad arguments")
        elif args:
            return self._final(rid, "refused", error="bad arguments")
        cancelled = op == "abort" and self.runner.cancel_pending(by)
        note = "cancelled the vial waiting to start" if cancelled else None
        if not ops.supported(op):
            return self._final(rid, "refused", detail=note, error=ops.PHASE0)
        consent = bool(self.consent_fn())
        if not consent:
            return self._final(rid, "refused", detail=note, error=ops.CONSENT_OFF)
        t = self.transport_fn()
        if t is None:
            return self._final(rid, "refused", detail=note, error="ChemStation is not connected")
        if op == "load-method" and self.runner.busy():
            return self._final(rid, "refused", error="a run is starting or in flight")
        if not self._accept(rid):
            return "not-accepted"
        if op == "load-method":
            return self._load(rid, t, args["method"], self.consent_fn)
        return self._abort(rid, t, by, self.consent_fn, cancelled)

    def step(self, st):
        """abort's post-check on the latest read."""
        if self.pending_abort is None:
            return
        rid, deadline = self.pending_abort
        if ops.abort_done(st):
            self.pending_abort = None
            self._final(rid, "done", detail="ChemStation stopped the run")
        elif self.clock() >= deadline:
            self.pending_abort = None
            acq = st.get("acq_status") if st else None
            self._final(rid, "failed", error="ChemStation was still %s %d s after the abort"
                        % (acq or "not answering", ops.ABORT_CHECK_S))

    # ── helpers ───────────────────────────────────────────────────────────
    def _accept(self, rid):
        client = self.client_fn()
        if client is None:
            return False
        body = {"state": "accepted", "detail": None, "error": None, "status_after": None}
        try:
            r = client.cs_control_report(rid, body)
        except NetworkError as exc:
            log.warning("request %s: the hub did not confirm it (%s); not running it", rid, exc)
            return False
        if r.status == 200:
            return True
        if r.status == 409:
            log.warning("request %s was cancelled or has expired at the hub; not running it", rid)
        else:
            log.warning("request %s: the hub answered HTTP %d to accepted; not running it", rid,
                        r.status)
        return False

    def _final(self, rid, state, detail=None, error=None):
        self.outbox.add_control_report(rid, {"state": state, "detail": detail, "error": error,
                                             "status_after": self.block_fn()})
        log.info("request %s: %s%s", rid, state, (" (%s)" % (error or detail)) if (error or detail)
                 else "")
        return state

    def _load(self, rid, t, method, consent):
        try:
            ops.load_method(t, method, consent)
        except ops.Refused as exc:
            return self._final(rid, "refused", error=exc.reason)
        except (ops.Failed, ops.BadArgument) as exc:
            return self._final(rid, "failed", error=exc.reason)
        except DdeError as exc:
            return self._final(rid, "failed", error="ChemStation did not answer: %s" % exc)
        return self._final(rid, "done", detail="loaded %s" % method)

    def _abort(self, rid, t, by, consent, cancelled):
        try:
            st = read_status(t)
        except DdeError as exc:
            return self._final(rid, "failed", error="ChemStation did not answer: %s" % exc)
        if not is_running(st) and not self.runner.has_own_run():
            return self._final(rid, "done", detail="cancelled the vial waiting to start"
                               if cancelled else "nothing was running")
        self.runner.note_abort(by)
        try:
            ops.abort(t, consent)
        except ops.Refused as exc:
            return self._final(rid, "refused", error=exc.reason)
        except ops.Failed as exc:
            return self._final(rid, "failed", error=exc.reason)
        except DdeError as exc:
            return self._final(rid, "failed", error="ChemStation did not answer: %s" % exc)
        self.pending_abort = (rid, self.clock() + ops.ABORT_CHECK_S)
        return "sent"
