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
          "closed")
WORDS = {
    "ok": "running",
    "not-installed": "not installed in ChemStation",
    "installed-not-running": "installed, restart ChemStation once",
    "stopped": "stopped",
    "offline": "in an offline ChemStation session",
    "stale": "not answering",
    "closed": "ChemStation is closed",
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
}


class State:
    def __init__(self, state, detail=None, version=None):
        self.state, self.detail, self.version = state, detail, version

    def words(self):
        return WORDS[self.state] + (": " + self.detail if self.detail else "")

    def block(self):
        return {"macro": self.state, "macro_detail": self.detail, "macro_version": self.version}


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
    if hb is not None and not stop_newer:
        if hb.age <= getattr(link, "fresh_s", 15.0):
            # a fresh heartbeat it couldn't take (half written, unreadable, another
            # protocol): the link's own words, never "no heartbeat for 0 s"
            return State("stale", why, version)
        return State("stale", "no heartbeat for %d s and it never said it stopped: it may be "
                              "stuck in a command (a run in progress), or ChemStation closed "
                              "without telling it" % max(0, hb.age), version)
    started = _epoch(cs_started) if cs_started is not None else None
    if stop is not None and (started is None or stop[1] >= started):
        return State("stopped", "it stopped: %s" % stop[0], version)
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
