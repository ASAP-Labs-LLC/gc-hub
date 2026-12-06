"""Installing the GC Hub macro from the tray or the hub (v9.5 stage 2, spec
§28). Stdlib only, Python 3.9. Both paths call ``macroinstall``, which finds
ChemStation by itself; a check (the dry run) comes first and its words are
shown. Ryan: "no one is going to find out where chem32 is and all that.
make it easy".

* ``check_lines`` / ``install_lines`` / ``remove_lines``: what a person reads;
* ``MacroSetup.handle``: the hub's control requests ``macro-check`` and
  ``install-macro`` (fields only, none), run only with the tray's Allow
  remote control on (a person is at the PC), reported in plain words."""
from __future__ import annotations

import logging
import re

from . import macroinstall as mi
from .cmderrors import CONSENT_OFF

log = logging.getLogger("gc_agent.chemstation.macrosetup")

OPS = ("macro-check", "install-macro")
RID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")
RESTART = "Restart ChemStation once: it starts the GC Hub macro from then on."
NEEDS_PERSON = (CONSENT_OFF + ": a person at the GC PC turns it on (tray) to install the GC Hub "
                "macro; nothing was changed")


def check_lines(found, mailbox, version):
    """What was found and what installing would change (the dry run)."""
    return list(found.lines()) + [""] + mi.dry_run(found, mailbox, version=version)


def install_lines(found, mailbox, version, local_mailbox=None):
    """Install; the result in plain words. InstallError when refused.
    ``mailbox`` as ChemStation names it; ``local_mailbox`` as this process
    does (the same folder on the GC PC)."""
    r = mi.install(found, mailbox, version=version, local_mailbox=local_mailbox or mailbox)
    lines = list(r.lines)
    if r.changed:
        lines.append(RESTART)
    return lines


def remove_lines(found):
    r = mi.uninstall(found)
    lines = list(r.lines)
    if r.changed:
        lines.append("Restart ChemStation once: it then starts without the GC Hub macro.")
    return lines


class MacroSetup:
    """The hub's macro requests, on the log bridge's thread."""

    def __init__(self, outbox, client_fn, consent_fn, block_fn, locate_fn, mailbox, version_fn,
                 after=None, local_mailbox=None):
        self.outbox, self.client_fn = outbox, client_fn
        self.consent_fn, self.block_fn = consent_fn, block_fn
        self.locate_fn, self.mailbox, self.version_fn = locate_fn, mailbox, version_fn
        self.local_mailbox = local_mailbox or mailbox
        self.after = after                # called after an install (the state is read again)

    def handle(self, req):
        if not isinstance(req, dict) or not isinstance(req.get("id"), str) \
                or not RID_RE.fullmatch(req["id"]):
            return "ignored"
        rid, op, args = req["id"], req.get("op"), req.get("args")
        if op not in OPS or args not in (None, {}):
            return self._final(rid, "refused", error="bad arguments")
        if not self.consent_fn():
            return self._final(rid, "refused", error=NEEDS_PERSON)
        if not self._accept(rid):
            return "not-accepted"
        found = self.locate_fn()
        version = self.version_fn()
        log.warning("GC Hub macro: %s from the hub (%s)", op, rid)
        if op == "macro-check":
            lines = check_lines(found, self.mailbox, version)
            return self._final(rid, "done", detail="\n".join(lines),
                               result={"lines": lines, "installable": found.problem is None})
        try:
            lines = install_lines(found, self.mailbox, version, self.local_mailbox)
        except mi.InstallError as exc:
            return self._final(rid, "failed", error="the GC Hub macro wasn't installed: %s"
                                                   % exc.reason)
        except OSError as exc:
            return self._final(rid, "failed", error="installing stopped part-way (%s): check "
                                                   "user.mac and gchub.mac at the PC" % exc)
        if self.after is not None:
            self.after()
        return self._final(rid, "done", detail="\n".join(lines),
                           result={"lines": lines, "installed": True})

    def _accept(self, rid):
        client = self.client_fn()
        if client is None:
            return False
        try:
            r = client.cs_control_report(rid, {"state": "accepted", "detail": None, "error": None,
                                               "status_after": None})
        except Exception as exc:          # never act on a request the hub didn't confirm
            log.warning("request %s: the hub did not confirm it (%s); not running it", rid, exc)
            return False
        return r.status == 200

    def _final(self, rid, state, detail=None, error=None, result=None):
        body = {"state": state, "detail": detail, "error": error, "status_after": self.block_fn()}
        if result is not None:
            body["result"] = result
        self.outbox.add_control_report(rid, body)
        return state
