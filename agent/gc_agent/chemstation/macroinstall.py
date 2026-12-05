"""The GC Hub macro's installer (v9.5, spec §28). Stdlib only, Python 3.9.

Ryan: "make an installer that does the detecting and installing itself, no
one is going to find out where chem32 is and all that. make it easy".

``render_macro`` makes the copy of ``macro/gchub.mac`` that goes into
ChemStation: the template with its settings block filled in (the mailbox
folder, the probe's time limit, the kind, the agent's version) and a
versioned header line; nothing else in the macro changes."""
from __future__ import annotations

import os
import re

PROTOCOL = 1
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "macro", "gchub.mac")
SETTINGS_BEGIN = "  ! --- settings: written by the GC Hub installer, never edited by hand ---"
SETTINGS_END = "  ! --- end settings ---"
PROTOCOL_LINE = "! gchub.mac protocol %d" % PROTOCOL
# a folder a ChemStation string holds as it is: a drive, then letters, digits,
# space and _ . - \ ( ) only (no quote, no ; : !, nothing outside plain ASCII)
MAILBOX_RE = re.compile(r"[A-Za-z]:\\[A-Za-z0-9 _.\-\\()]{1,160}")
VERSION_RE = re.compile(r"[A-Za-z0-9._+\-]{1,32}")
KINDS = ("installed", "probe")
MAX_MINUTES = 1440


class InstallError(Exception):
    """Refused, with the reason in plain words; nothing was changed."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def template_bytes():
    with open(TEMPLATE, "rb") as fh:
        return fh.read()


def mailbox_ok(path):
    """The mailbox folder as the macro will name it (no trailing backslash),
    or InstallError when a macro string can't hold it."""
    p = (path or "").rstrip("\\")
    if not isinstance(path, str) or MAILBOX_RE.fullmatch(p) is None or "\\\\" in p:
        raise InstallError("the mailbox folder %r can't be named in a ChemStation macro (it needs a "
                           "drive letter and only letters, digits, spaces and _ . - ( ) in it)"
                           % (path,))
    return p


def render_macro(mailbox, kind="installed", max_minutes=0, version="dev"):
    """The macro's bytes (ASCII, CRLF) with the settings block filled in."""
    box = mailbox_ok(mailbox)
    if kind not in KINDS:
        raise InstallError("kind must be one of %s" % ", ".join(KINDS))
    if not (isinstance(max_minutes, int) and not isinstance(max_minutes, bool)
            and 0 <= max_minutes <= MAX_MINUTES):
        raise InstallError("the time limit must be 0 to %d minutes" % MAX_MINUTES)
    if not isinstance(version, str) or VERSION_RE.fullmatch(version) is None:
        raise InstallError("bad version %r" % (version,))
    lines = template_bytes().decode("ascii").split("\r\n")
    begin, end = lines.index(SETTINGS_BEGIN), lines.index(SETTINGS_END)
    settings = ['  GCHubDir$ = "%s"' % box, "  GCHubMaxS = %d" % (max_minutes * 60),
                '  GCHubKind$ = "%s"' % kind, '  GCHubVer$ = "%s"' % version]
    lines[begin + 1:end] = settings
    at = lines.index(PROTOCOL_LINE)
    lines.insert(at + 1, "! gchub.mac for GC Hub agent %s (%s)" % (version, kind))
    return "\r\n".join(lines).encode("ascii")
