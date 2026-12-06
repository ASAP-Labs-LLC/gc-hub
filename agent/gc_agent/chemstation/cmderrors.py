"""What a ChemStation transport raises (v9.5, spec §28): the GC Hub macro's
``macrolink`` and the logic on top of it (``seqtable``, ``phase0``,
``seqrunner``) share these. Stdlib only. v9.4's command-line transport is
gone; its exception names are kept so the logic reads the same.

* ``Unavailable``: nothing ran (the macro isn't running, or a file was taken
  back before it ran);
* ``Refused``: nothing ran (consent off, a line the macro won't carry, or
  the macro refused it);
* ``Busy``: nothing ran (ChemStation's own processor didn't answer a no-op,
  or withdrew a command it never started);
* ``NotTaken``: unknown (the macro took it but didn't answer; ChemStation's
  log decides);
* ``AnswerMissing``: a value that couldn't be read back;
* ``CmdError``: any of them, and ChemStation's own error."""
from __future__ import annotations

CONSENT_OFF = "Allow remote control is off at this PC (tray)"


class CmdError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Unavailable(CmdError):
    """The macro isn't there to take it; nothing was sent."""


class Refused(CmdError):
    """Not an allowlisted command, consent is off, or the macro refused it;
    nothing ran."""


class Busy(CmdError):
    """ChemStation's own processor was busy; nothing ran."""


class NotTaken(CmdError):
    """Taken but not answered in time: it may have run (the log decides)."""


class AnswerMissing(CmdError):
    """A readback did not come back (complete) in time."""
