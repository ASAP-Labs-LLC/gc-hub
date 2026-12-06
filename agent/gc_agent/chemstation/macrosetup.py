"""Installing the GC Hub macro from the tray or the hub (v9.5 stage 2, spec
§28). Stdlib only, Python 3.9. Both paths call ``macroinstall``, which finds
ChemStation by itself; a check (the dry run) comes first and its words are
shown. Ryan: "no one is going to find out where chem32 is and all that.
make it easy".

* ``check_lines`` / ``install_lines`` / ``remove_lines``: what a person reads;
* ``MacroSetup.handle``: the hub's control requests ``macro-check`` and
  ``install-macro`` (fields only, none), reported in plain words.

Stage-2 review: the tray's Allow remote control stays on in production (and
carries over from v9.4), so it is no proof that a person is at the PC. A
hub-sent install also needs this GC's switch in the hub ("Allow installing
the GC Hub macro on GC-x", ``macro_install_allowed`` in cs_config) and a
person who says Yes on the PC's screen to the dry run's words: no answer in
5 minutes, or nobody signed in, changes nothing. The box is answered on its
own thread; the bridge's passes go on meanwhile (``step``)."""
from __future__ import annotations

import logging
import os
import re
import threading

from . import macroinstall as mi
from .cmderrors import CONSENT_OFF

log = logging.getLogger("gc_agent.chemstation.macrosetup")

OPS = ("macro-check", "install-macro")
RID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")
RESTART = ("Restart ChemStation once, when no run is going: it starts the GC Hub macro from "
           "then on.")
CONFIRM_S = 300.0                 # the person at the PC has 5 minutes to answer
CONFIRM_TITLE = "GC Hub wants to change ChemStation"
INSTALL_OFF = ("installing the GC Hub macro from the hub isn't allowed for this GC: an admin "
               "turns on \"Allow installing the GC Hub macro\" on its Setup page; nothing was "
               "changed")
ANSWERS = {
    "no": "the person at the GC PC said No: nothing was changed",
    "timeout": "nobody at the GC PC answered within 5 minutes: nothing was changed",
    "no-session": ("nobody is signed in at the GC PC to say Yes (no desktop session, or the PC "
                   "is locked): nothing was changed"),
}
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


def confirm_text(lines):
    """What the Yes/No box at the PC says for a hub-sent install."""
    body = "\n".join(x for x in lines)
    return ("GC Hub wants to change ChemStation on this PC:\n\n" + body + "\n\n"
            "Install the GC Hub macro? Yes installs it. No, or no answer in 5 minutes, "
            "changes nothing.")


def no_session(_text, _timeout_s, done):
    """No desktop to ask on (not Windows): nobody can say Yes."""
    done("no-session")


def windows_confirm(text, timeout_s, done):  # pragma: no cover - a Windows dialog
    """The Yes/No box on the PC's screen, on its own thread: ``done`` gets
    "yes", "no", "timeout" (MessageBoxTimeoutW gave up) or "no-session" (no
    interactive desktop, or the PC is locked)."""
    def ask():
        try:
            import ctypes
            user32 = ctypes.windll.user32
            desk = user32.OpenInputDesktop(0, False, 0x0100)   # DESKTOP_SWITCHDESKTOP
            if not desk:
                return done("no-session")
            user32.CloseDesktop(desk)
            # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SYSTEMMODAL | MB_SETFOREGROUND |
            # MB_TOPMOST; MessageBoxTimeoutW (user32, undocumented but there since XP) gives
            # 32000 when the time is up
            flags = 0x4 | 0x30 | 0x100 | 0x1000 | 0x10000 | 0x40000
            r = user32.MessageBoxTimeoutW(None, text, CONFIRM_TITLE, flags, 0,
                                          int(timeout_s * 1000))
            done({6: "yes", 7: "no", 32000: "timeout"}.get(r, "no-session"))
        except Exception:                 # no box could be shown: nobody could say Yes
            log.exception("the Yes/No box for the GC Hub macro's install couldn't be shown")
            done("no-session")
    threading.Thread(target=ask, name="gchub-confirm", daemon=True).start()


def default_confirm():
    return windows_confirm if os.name == "nt" else no_session


def remove_lines(found):
    r = mi.uninstall(found)
    lines = list(r.lines)
    if r.changed:
        lines.append("Restart ChemStation once, when no run is going: it then starts without "
                     "the GC Hub macro.")
    return lines


class MacroSetup:
    """The hub's macro requests, on the log bridge's thread."""

    def __init__(self, outbox, client_fn, consent_fn, block_fn, locate_fn, mailbox, version_fn,
                 after=None, local_mailbox=None, confirm_fn=None, allowed_fn=None,
                 clock=None):
        self.outbox, self.client_fn = outbox, client_fn
        self.consent_fn, self.block_fn = consent_fn, block_fn
        self.locate_fn, self.mailbox, self.version_fn = locate_fn, mailbox, version_fn
        self.local_mailbox = local_mailbox or mailbox
        self.after = after                # called after an install (the state is read again)
        self.confirm_fn = confirm_fn or default_confirm()
        self.allowed_fn = allowed_fn or (lambda: False)     # the hub's per-GC switch
        import time
        self.clock = clock or time.time
        self.pending = None               # an install waiting for the person's answer
        self._answers = {}                # rid -> the answer, set on the box's thread

    def handle(self, req):
        if not isinstance(req, dict) or not isinstance(req.get("id"), str) \
                or not RID_RE.fullmatch(req["id"]):
            return "ignored"
        rid, op, args = req["id"], req.get("op"), req.get("args")
        if op not in OPS or args not in (None, {}):
            return self._final(rid, "refused", error="bad arguments")
        if op == "install-macro" and not self.allowed_fn():
            return self._final(rid, "refused", error=INSTALL_OFF)
        if not self.consent_fn():
            return self._final(rid, "refused", error=NEEDS_PERSON)
        if op == "install-macro" and self.pending is not None:
            return self._final(rid, "refused", error="the GC PC is still waiting for the person "
                                                     "there to answer an earlier install")
        if not self._accept(rid):
            return "not-accepted"
        found = self.locate_fn()
        version = self.version_fn()
        log.warning("GC Hub macro: %s from the hub (%s)", op, rid)
        if op == "macro-check":
            lines = check_lines(found, self.mailbox, version)
            return self._final(rid, "done", detail="\n".join(lines),
                               result={"lines": lines, "installable": found.problem is None})
        if found.problem is not None:                # nobody is asked about what can't be done
            return self._final(rid, "failed", error="the GC Hub macro wasn't installed: %s"
                                                   % found.problem)
        lines = check_lines(found, self.mailbox, version)
        self.pending = {"rid": rid, "found": found, "version": version, "since": self.clock()}

        def answered(answer, rid=rid):           # on the box's thread
            self._answers[rid] = answer
        self.confirm_fn(confirm_text(lines), CONFIRM_S, answered)
        return "accepted"

    def step(self):
        """One bridge pass: act on the person's answer to a pending install, or
        end it as unanswered after ``CONFIRM_S`` (and a margin)."""
        p = self.pending
        if p is None:
            return None
        answer = self._answers.pop(p["rid"], None)
        if answer is None and self.clock() - p["since"] > CONFIRM_S + 15:
            answer = "timeout"
        if answer is None:
            return None
        self.pending = None
        if answer != "yes":
            log.warning("GC Hub macro: install %s not done (%s)", p["rid"], answer)
            return self._final(p["rid"], "refused", error=ANSWERS.get(answer, ANSWERS["no"]))
        try:
            lines = install_lines(p["found"], self.mailbox, p["version"], self.local_mailbox)
        except mi.InstallError as exc:
            return self._final(p["rid"], "failed", error="the GC Hub macro wasn't installed: %s"
                                                        % exc.reason)
        except OSError as exc:
            return self._final(p["rid"], "failed", error="installing stopped part-way (%s): "
                                                        "check user.mac and gchub.mac at the PC"
                                                        % exc)
        if self.after is not None:
            self.after()
        return self._final(p["rid"], "done", detail="\n".join(lines),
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
