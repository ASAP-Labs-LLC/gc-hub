"""The GC Hub macro's state on the GC PC (v9.5 stage 2, spec §28), as the
heartbeat block (``macro``, ``macro_detail``, ``macro_version``), the tray
and the hub's Setup page say it. Stdlib only, Python 3.9; files only (the
mailbox, CORE's user.mac and gchub.mac), nothing sent to ChemStation.

The real cause first: ChemStation closed beats a stale heartbeat; the
macro's own stopped.txt beats "installed"; a ChemStation start after that
stop means the macro didn't start with it."""
from __future__ import annotations

import time

from . import macroinstall

STATES = ("ok", "not-installed", "installed-not-running", "stopped", "offline", "stale",
          "closed", "starting")
# v9.5.1 (GC-2, 2026-12-07): the macro starts about 20-25 s after ChemStation opens, so for
# this long after ChemStation's start no heartbeat yet is "starting", never "didn't start"
START_GRACE_S = 60.0
WORDS = {
    "ok": "running",
    "not-installed": "not installed in ChemStation",
    "installed-not-running": "installed, restart ChemStation once",
    "stopped": "stopped",
    "offline": "in an offline ChemStation session",
    "stale": "not answering",
    "closed": "ChemStation is closed",
    "starting": "starting\u2026 (the GC Hub macro usually starts about 20 s after ChemStation "
                "opens)",
}
# the hub's Help page, "Why is remote control locked?": one entry per reason
HELP_ANCHOR = {
    "ok": "lock-remote-control",
    "not-installed": "lock-not-installed",
    "installed-not-running": "lock-not-restarted",
    "stopped": "lock-stopped",
    "offline": "lock-offline",
    "stale": "lock-stopped",            # stopped or not answering: one Help entry
    "closed": "lock-closed",
    "starting": "lock-starting",
}


class State:
    def __init__(self, state, detail=None, version=None):
        self.state, self.detail, self.version = state, detail, version

    def words(self):
        return WORDS[self.state] + (": " + self.detail if self.detail else "")

    def block(self):
        return {"macro": self.state, "macro_detail": self.detail, "macro_version": self.version}


def _changed_since(found, started):
    """user.mac (where the GC Hub block is) changed after ChemStation started."""
    import os
    path = getattr(found, "user_mac", None) if found is not None else None
    try:
        return bool(path) and os.path.getmtime(path) > started
    except OSError:
        return False


def _epoch(dt):
    return time.mktime(dt.timetuple()) + dt.microsecond / 1e6


def read(link, running=None, found=None, cs_started=None):
    """``State``: ``link`` a MacroLink (its heartbeat and stopped.txt),
    ``running`` ChemMain.exe in the process list (None: unknown), ``found``
    macroinstall.locate()'s answer (None: not looked), ``cs_started``
    ChemStation's last start from its log (a local datetime, or None)."""
    hb, stop = link.heartbeat(), link.stopped()
    state, why = link.status()
    hb_version = hb.version if hb is not None and hb.version else None
    block, ours, file_version = macroinstall.installed(found) if found is not None else (
        False, False, None)
    version = hb_version or file_version
    if state == "ok":
        return State("ok", None, version)
    if running is False:
        return State("closed", "ChemStation isn't running on the GC PC", version)
    stop_newer = stop is not None and (hb is None or stop[1] >= hb.mtime)
    if (hb is not None and hb.offline not in (None, 0) and not stop_newer) or (
            stop_newer and "offline" in stop[0]):
        return State("offline", "it was started in an offline ChemStation session (data "
                                "analysis), which has no instrument", version)
    started = _epoch(cs_started) if cs_started is not None else None
    now = link.clock() if hasattr(link, "clock") else time.time()
    # starting: ChemStation opened under a minute ago, with the GC Hub block already in
    # user.mac (one added since starts only at the next start)
    starting = (started is not None and now - started < START_GRACE_S
                and not _changed_since(found, started))
    if hb is not None and not stop_newer and not (starting and hb.mtime < started):
        if hb.age <= getattr(link, "fresh_s", 15.0):
            # a fresh heartbeat it couldn't take (half written, unreadable, another
            # protocol): the link's own words, never "no heartbeat for 0 s"
            return State("stale", why, version)
        return State("stale", "no heartbeat for %d s and it never said it stopped: it may be "
                              "stuck in a command (a run in progress), or ChemStation closed "
                              "without telling it" % max(0, hb.age), version)
    if stop is not None and (started is None or stop[1] >= started):
        return State("stopped", "it stopped: %s" % stop[0], version)
    if block and ours and starting:
        return State("starting", None, version)       # no heartbeat yet: it takes ~20 s
    if block and ours:
        if stop is not None:
            # GC-2's Part B (B.04.03): start-up ends on ChemStation's own "Welcome to GC
            # ChemStation." on the message line, which covers anything the macro printed
            return State("installed-not-running", "ChemStation started again but the GC Hub "
                                                  "macro didn't start with it (no heartbeat "
                                                  "since). Its start-up line is covered by "
                                                  "ChemStation's \"Welcome to GC ChemStation.\": "
                                                  "type GCHubStart in ChemStation's command line "
                                                  "when no run is going; it starts the macro or "
                                                  "says why not. If ChemStation says it doesn't "
                                                  "know GCHubStart, the macro file didn't load: "
                                                  "restart ChemStation once; if it still doesn't "
                                                  "start, Remove and Install again from the tray",
                         version)
        return State("installed-not-running", "restart ChemStation once, when no run is going, "
                                              "to start it", version)
    detail = found.problem if found is not None and found.problem else None
    return State("not-installed", detail, version)
