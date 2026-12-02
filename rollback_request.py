"""The hub's half of "Roll back from the browser" (spec D18, plan §9b).

The updater on ASAPSV1 (coa-reviewer ``deploy/updater/updater.py``) writes
``<data>/releases.json`` every supervision tick (~20 s): the running release,
``previous`` (the most recent release that ran before it and is older than
it, from the updater's ``release-history.json``, if still installed and not
held; with no usable history the newest installed release older than it
that is not held; or null; never a newer one), the installed and held tags, ``written_at`` and, after one, the last
rollback it carried out. Admin · Server > Roll back writes
``rollback-requested`` (``{"from", "to", "by", "at"}``); the updater claims it
by renaming it to ``rollback-accepted`` or ``rollback-refused`` (with
``why``), exactly like Restart & install's ``switch-requested``, and on
accept holds the running release and switches to ``to``. A request nobody
claims within ``PICKUP_SECONDS`` is withdrawn; the updater refuses anything
older than its own 45 s anyway.

Not in ``restart_update.py`` on purpose: that file is byte-identical to
coa-reviewer's latest release (CI checks it), and COA Reviewer has no
rollback button. Stdlib only, no Flask: tested on temp folders.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from pathlib import Path
from typing import Callable, Optional, Tuple

import restart_update

logger = logging.getLogger("gc.rollback")

RELEASES_FILE = "releases.json"
ROLLBACK_FILE, ROLLBACK_ACCEPTED_FILE, ROLLBACK_REFUSED_FILE = (
    "rollback-requested", "rollback-accepted", "rollback-refused")
ROLLBACK_FILES = (ROLLBACK_FILE, ROLLBACK_ACCEPTED_FILE, ROLLBACK_REFUSED_FILE)
RELEASES_MAX_AGE_SECONDS = 120     # older: the updater isn't running (or is an old copy)
PICKUP_SECONDS = restart_update.PICKUP_SECONDS   # 60 s, above the updater's 45 s
POLL_SECONDS = 1.0
LATE_ANSWER_POLLS = 5              # the request went as we withdrew it: wait for its answer
WITHDRAW_ATTEMPTS = 5
MAX_FILE_BYTES = 64 * 1024
MAX_BY = 200

NO_UPDATER = ("The server's updater can't roll back from here yet "
              "(it needs the v9 copy, see DEPLOY.md).")
STALE = ("The server's updater hasn't checked in for over 2 minutes (it may be "
         "installing an update, or not running). Try again in a few minutes.")
NO_PREVIOUS = "No earlier version is installed on the server."
STRAY_REQUEST = ("Something named rollback-requested that isn't a request is in the data "
                 "folder; ask whoever looks after the server to remove it.")

_TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$", re.IGNORECASE)


def _semver(tag) -> Optional[Tuple[int, int, int]]:
    """``(major, minor, patch)`` of a plain ``vX.Y.Z`` tag, else None ("dev")."""
    m = _TAG.match(tag.strip()) if isinstance(tag, str) else None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _read_json(path: Path):
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def releases(data_dir, *, now: float) -> Optional[dict]:
    """``releases.json`` as the updater wrote it, plus ``age_seconds``; None
    when it is absent or not the updater's shape (``current`` a string,
    ``previous`` a ``vX.Y.Z`` tag or null, ``written_at`` a number)."""
    if data_dir is None:
        return None
    doc = _read_json(Path(data_dir) / RELEASES_FILE)
    if not isinstance(doc, dict):
        return None
    current, previous, written = doc.get("current"), doc.get("previous"), doc.get("written_at")
    if not isinstance(current, str) or not _num(written):
        return None
    if previous is not None and not (isinstance(previous, str) and _TAG.match(previous.strip())):
        return None
    return dict(doc, age_seconds=now - float(written))


def same_release(a, b) -> bool:
    """The updater's ``differs_from``, negated: trimmed, case-insensitive."""
    return str(a or "").strip().casefold() == str(b or "").strip().casefold()


def rollback_available(rel: Optional[dict], current_version: str, *,
                       now: float) -> Tuple[Optional[str], Optional[str]]:
    """``(target tag, None)`` when Roll back can be offered, else ``(None,
    reason in plain words)``: no file (an old updater, or none), a file older
    than ``RELEASES_MAX_AGE_SECONDS``, an updater that sees another release
    running than this hub, nothing older installed, or a target that is not
    older than this hub (a second guard: the updater never offers one; a
    checkout's "dev" can't be compared and is not refused for it)."""
    if rel is None:
        return None, NO_UPDATER
    age = now - float(rel["written_at"])
    if not -5.0 <= age <= RELEASES_MAX_AGE_SECONDS:
        return None, STALE
    if not same_release(rel.get("current"), current_version):
        return None, (f"The server's updater says {rel.get('current')} is running, but this "
                      f"hub is {current_version}. Wait a minute and reload this page.")
    previous = rel.get("previous")
    if not previous:
        return None, NO_PREVIOUS
    have, there = _semver(current_version), _semver(previous)
    if have is not None and there is not None and there >= have:
        return None, (f"The server's updater would go to {previous.strip()}, which is not older "
                      f"than this hub's {str(current_version).strip()}, so Roll back is not "
                      "offered.")
    return previous.strip(), None


def confirm_matches(confirm, target) -> bool:
    """The typed confirmation names ``target``: case-insensitive, with or
    without the ``v`` ("v8.4.0", "8.4.0", "V8.4.0")."""
    if not isinstance(confirm, str) or not isinstance(target, str):
        return False

    def core(s: str) -> str:
        s = s.strip().casefold()
        return s[1:] if s.startswith("v") else s
    t = core(target)
    return bool(t) and core(confirm) == t


def rollback_pending(data_dir) -> bool:
    """A request is waiting: ``rollback-requested`` is a regular file. Anything
    else at that name is not a request (:func:`stray_request`)."""
    return (Path(data_dir) / ROLLBACK_FILE).is_file()


def stray_request(data_dir) -> bool:
    """Something that is not a request (a folder, a broken link) sits at
    ``rollback-requested``: no request can be written until a person removes
    it (the updater leaves it where it is too), so Roll back is unavailable
    and the page says so (``STRAY_REQUEST``) instead of waiting forever."""
    path = Path(data_dir) / ROLLBACK_FILE
    return (path.exists() or path.is_symlink()) and not path.is_file()


def write_rollback_request(data_dir, *, from_tag: str, to_tag: str, by: str,
                           now: float) -> bool:
    """Ask the updater to roll back. False (and nothing written) if a
    request is already waiting: written with ``O_CREAT | O_EXCL`` straight
    at its final name, like ``restart_update.write_switch_request``. The
    outcome files of an earlier request are removed first, so they can never
    be read as this one's answer (``read_rollback_outcome`` also matches
    ``at``)."""
    data_dir = Path(data_dir)
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("could not create %s: %s", data_dir, exc)
        return False
    if rollback_pending(data_dir):
        return False
    for name in (ROLLBACK_ACCEPTED_FILE, ROLLBACK_REFUSED_FILE):
        try:
            (data_dir / name).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("could not remove an old %s: %s", name, exc)
    payload = json.dumps({"from": from_tag, "to": to_tag, "by": str(by)[:MAX_BY],
                          "at": now}).encode("utf-8")
    path = data_dir / ROLLBACK_FILE
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    except OSError as exc:
        logger.warning("could not open %s: %s", path, exc)
        return False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
    except OSError as exc:
        logger.warning("could not write %s: %s", path, exc)
        try:
            path.unlink()
        except OSError:
            pass
        return False
    logger.warning("Rollback from %s to %s requested by %s", from_tag, to_tag, by)
    return True


def read_rollback_outcome(data_dir, *, at: Optional[float] = None) -> Optional[dict]:
    """``{"state": "accepted"|"refused", "from", "to", "by", "at", "why"?,
    "accepted_at"|"refused_at", ...}`` from the updater's claim, or None.

    The updater claims in two steps (``updater._claim_marker``): it renames
    ``rollback-requested`` to the outcome name, then fills the file in. In
    between the outcome file holds the request itself, so a file counts as
    the answer only once it carries its time: ``refused_at`` (refused) or
    ``accepted_at`` (accepted). None too when nothing is claimed yet, a file
    is empty or cut short, or (with ``at``) it answers another request.
    Refused wins if both exist."""
    data_dir = Path(data_dir)
    for name, state in ((ROLLBACK_REFUSED_FILE, "refused"), (ROLLBACK_ACCEPTED_FILE, "accepted")):
        doc = _read_json(data_dir / name)
        if not isinstance(doc, dict) or not _num(doc.get(f"{state}_at")):
            continue          # absent, or mid-claim (renamed, not filled in yet)
        if at is not None:
            theirs = doc.get("at")
            if not _num(theirs) or abs(float(theirs) - at) > 1e-3:
                continue
        return {**doc, "state": state}
    return None


def withdraw_rollback_request(data_dir) -> bool:
    """Take an unclaimed request back. True if it was still there."""
    try:
        (Path(data_dir) / ROLLBACK_FILE).unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("could not withdraw the rollback request: %s", exc)
        return False
    return True


def clear_rollback_files(data_dir) -> int:
    """Remove the request and both outcomes (at start-up: a new process
    means whatever they describe already happened). Returns how many existed."""
    removed = 0
    for name in ROLLBACK_FILES:
        try:
            (Path(data_dir) / name).unlink()
            removed += 1
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("could not remove %s: %s", name, exc)
    return removed


def _polls(seconds: float, poll: float) -> int:
    return max(1, int(round(seconds / max(poll, 1e-3))))


def _poll(data_dir: Path, at: float, polls: int, poll: float,
          sleep: Callable[[float], None]) -> Tuple[str, Optional[dict]]:
    for _ in range(max(1, polls)):
        sleep(poll)
        outcome = read_rollback_outcome(data_dir, at=at)
        if outcome is not None:
            return outcome["state"], outcome
    return "none", None


def await_rollback(data_dir, at: float, *, pickup: float = PICKUP_SECONDS,
                   poll: float = POLL_SECONDS,
                   sleep: Callable[[float], None] = time.sleep) -> Tuple[str, Optional[dict]]:
    """Watch for the updater's answer to the request written at ``at``:
    ``("accepted"|"refused", outcome)``, or ``("unanswered", None)`` when
    none came within ``pickup`` seconds. A request still waiting then is
    withdrawn. One that went without an outcome file (a claim that could not
    write its answer, a file removed by hand) is unknown, and unknown is
    never taken as accepted: the hub keeps running, and had the updater
    switched it would have stopped this process anyway. Every wait goes
    through ``sleep`` (tests act as the updater there). Never raises for a
    missing file."""
    data_dir = Path(data_dir)
    verdict, outcome = _poll(data_dir, at, _polls(pickup, poll), poll, sleep)
    if outcome is not None:
        return verdict, outcome
    for _ in range(WITHDRAW_ATTEMPTS):
        if withdraw_rollback_request(data_dir):
            logger.warning("The server's updater did not take the rollback request within "
                           "%.0f s; withdrawn (is updater.py the v9 copy, and running?)", pickup)
            return "unanswered", None
        if not rollback_pending(data_dir):          # gone: claimed as we withdrew it, or before
            verdict, outcome = _poll(data_dir, at, LATE_ANSWER_POLLS, poll, sleep)
            if outcome is not None:
                return verdict, outcome
            logger.warning("The rollback request went without an answer from the server's "
                           "updater within %.0f s; this hub changed nothing", pickup)
            return "unanswered", None
        sleep(poll)
    # Stuck in place (could not be removed). It is over a minute old, so the
    # updater refuses it as stale: nobody acts on it.
    logger.error("Could not withdraw the unclaimed rollback request; the updater will "
                 "refuse it as stale")
    return "unanswered", None
