"""The vial runner (spec §5, D17): asks the hub for the next vial and starts
exactly the run a well-formed go names, one at a time. It keeps no queue:
only the run it is starting or watching (cs_runs, so a restart knows it)
and, for when the hub is unreachable, the newest lease.

Only an HTTP 200 go whose run passes check_run starts a vial (parse_next);
every other answer starts nothing."""
from __future__ import annotations

import calendar
import json
import logging
import os
import re
import time

from .. import util
from ..client import NetworkError, unreachable
from . import ops, rules
from .poller import ERROR_STATES, event, is_idle
from .transport import DdeError

log = logging.getLogger("gc_agent.chemstation.runner")

RUN_KEYS = frozenset(("id", "vial", "name", "kind", "method", "data_file", "instrument_name"))
RUN_KINDS = ("sample", "test", "qc", "blank", "cal")
DECISIONS = ("go", "hold", "stop")
HOLD_ASK_S = 5
BACKOFF_START = 5
BACKOFF_MAX = 60
STUCK_MINUTES = 10
NEXT_TIMEOUT = 10
LEASE_MAX = 50
LEASE_HOURS = 12
LEASE_WAIT_S = 120
LEASE_KEY = "cs_lease"
OWNS = ("sent", "started", "running")
HOLDS = ("go", "loading")
_UTC_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(Z|[+-]00:?00)?")


def check_run(run):
    """None when *run* is a well-formed run (master §5), else why not."""
    if not isinstance(run, dict):
        return "not an object"
    if set(run) != RUN_KEYS:
        return "keys %s" % ",".join(sorted(str(k) for k in run))[:200]
    rid = run["id"]
    if not isinstance(rid, int) or isinstance(rid, bool) or rid <= 0:
        return "bad id"
    if not rules.valid_vial(run["vial"], rules.TRAY_MAX):
        return "bad vial"
    if not rules.valid_sample_name(run["name"]):
        return "bad name"
    if not isinstance(run["kind"], str) or run["kind"] not in RUN_KINDS:
        return "bad kind"
    if not rules.valid_method(run["method"]):
        return "bad method"
    if not rules.valid_data_file(run["data_file"]):
        return "bad data file"
    inst = run["instrument_name"]
    if (not isinstance(inst, str) or not inst.strip() or len(inst) > 200
            or any(ord(c) < 32 for c in inst)):
        return "bad instrument name"
    return None


def parse_next(resp):
    """(decision, run, why). ('go', run, None) only for an HTTP 200 go whose
    run passes check_run; ('hold' | 'stop', None, reason) for a 200 hold or
    stop; ('bad', None, why) for everything else."""
    if resp.status != 200:
        return "bad", None, "HTTP %d" % resp.status
    j = resp.json
    if not isinstance(j, dict):
        return "bad", None, "not a JSON object"
    d = j.get("decision")
    if not isinstance(d, str) or d not in DECISIONS:
        return "bad", None, ("decision %r" % (d,))[:100]
    if d != "go":
        reason = j.get("reason")
        return d, None, reason[:100] if isinstance(reason, str) else d
    why = check_run(j.get("run"))
    if why:
        return "bad", None, "go with a bad run: %s" % why
    return "go", dict(j["run"]), None


def parse_utc(s):
    """Epoch seconds of a UTC ISO time ('Z', '+00:00', '+0000' or no zone), else None."""
    if not isinstance(s, str):
        return None
    m = _UTC_RE.fullmatch(s.strip())
    if not m:
        return None
    try:
        return float(calendar.timegm(tuple(int(m.group(i)) for i in range(1, 7)) + (0, 0, 0)))
    except (ValueError, OverflowError):
        return None


def parse_lease(j, go_run, now):
    """(runs, expires_ts): the runs the agent may start on its own while the
    hub is unreachable (spec D17), well formed, in order, cut after the first
    qc run. ([], None) when the go run is a qc run, or the lease is missing,
    malformed, a duplicate, over 50 runs, or without a future
    lease_expires_at. The expiry is capped at now + 12 h."""
    lease = j.get("lease") if isinstance(j, dict) else None
    if not lease:
        return [], None
    if not isinstance(lease, list) or len(lease) > LEASE_MAX:
        log.warning("ignoring a malformed lease")
        return [], None
    if go_run["kind"] == "qc":
        return [], None
    exp = parse_utc(j.get("lease_expires_at"))
    if exp is None:
        log.warning("ignoring a lease without a valid lease_expires_at")
        return [], None
    exp = min(exp, now + LEASE_HOURS * 3600)
    if exp <= now:
        return [], None
    ids = {go_run["id"]}
    files = {go_run["data_file"].casefold()}
    out = []
    for run in lease:
        why = check_run(run)
        if why is None and (run["id"] in ids or run["data_file"].casefold() in files):
            why = "a repeated run"
        if why:
            log.warning("ignoring the lease: %s", why)
            return [], None
        ids.add(run["id"])
        files.add(run["data_file"].casefold())
        out.append(dict(run))
        if run["kind"] == "qc":
            break
    return out, exp
