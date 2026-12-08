"""labvision_session.py (v9.6): the person's own LabVision sign-in, held for
the hub web session it came with.

Why: LabVision's ``/api/samples`` (the sequence builder's "From LabVision"
list) needs a signed-in LabLink session from the internet, and the hub signs
people in with that same account (``labcore_auth``: ``POST /api/login``
answers ``{token, username, team}``). The hub keeps LabVision's token for
the person's hub session and sends it as ``Authorization: Bearer <token>``
when that person asks for the list (``labvision.samples_for_date``).

Rules:

* **Memory only.** Never written to the store, a file, a log line or a
  diagnostics bundle (``diagnostics.known_secrets`` adds every held token to
  the values it redacts and refuses to ship). A hub restart forgets them all;
  the list then asks for a LabVision sign-in in place (no sign-out of the hub).
* **Never sent to a browser.** Nothing here is serialised; ``Credential``'s
  repr and str name the person only.
* **Only back to where it came from.** ``origin`` is where LabCore minted the
  token (``labcore_auth.base_url()``); ``labvision`` sends it to a URL of that
  origin only.
* **Ended with the hub session.** ``web_auth`` calls ``forget`` at sign-out,
  revoke (one, by name, by method), when a new sign-in revokes the browser's
  old session, and when it finds a session expired; its refresher runs
  ``sweep`` every minute for sessions that ended while nobody was looking.
  ``forget(end=True)`` (the default) also asks LabVision to end the token
  (``sign_out``: ``POST <origin>/api/logout`` through ``lem_machines.fetch_bytes``:
  no proxy and no redirects, so the token never goes anywhere else) on a daemon
  thread, best effort. ``forget(only=cred)`` drops it only if it is still ``cred``.

Keyed by the hub session's row id (``web_sessions.id``). Stdlib (and lem_machines') only.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Callable, Iterable, Optional

log = logging.getLogger("labvision_session")

TOKEN_RE = re.compile(r"[A-Za-z0-9._~+/=-]{16,512}")
ORIGIN_RE = re.compile(r"https?://[^\s/?#@]+")
END_TIMEOUT = 5.0
MAX_HELD = 10_000


class Credential:
    """One person's LabVision session. ``token`` is the secret; ``origin`` is
    the LabCore that minted it; ``name`` the account LabCore named."""

    __slots__ = ("token", "origin", "name", "at")

    def __init__(self, token: str, origin: str, name: str, at: float):
        self.token = token
        self.origin = origin
        self.name = name
        self.at = at

    def __repr__(self) -> str:        # never the token
        return f"<LabVision sign-in of {self.name!r}>"

    __str__ = __repr__


_lock = threading.Lock()
_held: dict = {}           # hub web_sessions.id -> Credential


def _good(session_id, token, origin) -> bool:
    return (isinstance(session_id, int) and not isinstance(session_id, bool)
            and isinstance(token, str) and bool(TOKEN_RE.fullmatch(token))
            and isinstance(origin, str) and bool(ORIGIN_RE.fullmatch(origin)))


def put(session_id: int, token: str, *, origin: str, name: str) -> bool:
    """Hold ``token`` for hub session ``session_id`` (replacing, and ending,
    any it held). A token or origin that isn't one is not held (False)."""
    if not _good(session_id, token, origin):
        return False
    cred = Credential(token, origin, str(name or "")[:128], time.time())
    with _lock:
        old = _held.get(session_id)
        _held[session_id] = cred
        while len(_held) > MAX_HELD:                  # never unbounded
            _held.pop(next(iter(_held)))
    if old is not None and old.token != token:
        sign_out(old)
    return True


def get(session_id) -> Optional[Credential]:
    with _lock:
        return _held.get(session_id)


def forget(session_id, *, end: bool = True, only: Optional[Credential] = None) -> bool:
    """Drop the credential of hub session ``session_id``; True when one was
    held. ``end`` (default True) also signs it out of LabVision. ``only``: drop
    it only if it is still that credential (a request refused with an old token
    must never drop the one the person has signed in with since)."""
    with _lock:
        if only is not None and _held.get(session_id) is not only:
            return False
        cred = _held.pop(session_id, None)
    if cred is None:
        return False
    log.info("LabVision sign-in of %s dropped (hub session %s)", cred.name, session_id)
    if end:
        sign_out(cred)
    return True


def forget_many(ids: Iterable, *, end: bool = True) -> int:
    n = 0
    for sid in list(ids or ()):
        n += forget(sid, end=end)
    return n


def sweep(alive: Callable[[int], Optional[bool]], *, end: bool = True) -> int:
    """Drop every credential whose hub session ``alive(id)`` says has ended
    (False). ``None`` or an error (the store can't be read) keeps it."""
    with _lock:
        ids = list(_held)
    gone = []
    for sid in ids:
        try:
            ok = alive(sid)
        except Exception:  # noqa: BLE001 - try again next round
            ok = None
        if ok is False:
            gone.append(sid)
    return forget_many(gone, end=end)


def held_count() -> int:
    with _lock:
        return len(_held)


def known_secrets() -> list:
    """Every held token (diagnostics redacts them wherever they appear)."""
    with _lock:
        return [c.token for c in _held.values()]


def clear() -> None:
    """Tests only: forget everything, end nothing."""
    with _lock:
        _held.clear()


def sign_out(cred: Credential) -> None:
    """Ask LabVision to end ``cred`` (``POST <origin>/api/logout``), on a
    daemon thread: never waits, never raises, never logs the token."""
    if not isinstance(cred, Credential):
        return

    def run():
        try:
            # lem_machines' one request: no proxy, NO redirects (a redirect must never
            # carry the bearer to another host), a hard deadline
            import lem_machines
            lem_machines.fetch_bytes(cred.origin + "/api/logout", method="POST", data=b"{}",
                                     headers={"Authorization": "Bearer " + cred.token,
                                              "Content-Type": "application/json"},
                                     timeout=END_TIMEOUT, max_bytes=4096)
        except Exception as exc:  # noqa: BLE001 - best effort; LabVision ends it in 90 days
            log.info("LabVision sign-out of %s not confirmed (%s)", cred.name,
                     type(exc).__name__)

    threading.Thread(target=run, name="labvision-sign-out", daemon=True).start()
