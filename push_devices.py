"""push_devices.py: the devices with alerts on (v9.3, spec §26 "Devices").

One ``push_subscriptions`` row (schema v6) per browser that turned alerts on
in Settings → Alerts: its push ``endpoint`` (unique; a secret URL) and keys
(``p256dh``, ``auth``), the signed-in ``user_name``, a ``label`` (browser and
OS from the user agent, editable), when it was added, its last delivery
(``last_ok_at``), its last error (``last_error``/``last_error_at``, kept after
a later success so the page can say when it last failed), ``fails`` in a row,
and ``test_ok_at`` (the push service took a test for it: run setup item 6).

Every view (``view``) leaves out the endpoint and keys: a device is named by
``id``, ``endpoint_key`` (the first 16 hex of the endpoint's sha256, so the
page can tell "this device" without the hub sending endpoints back) and
``service`` (whose push service). A person changes their own devices by id;
whoever holds an endpoint can unsubscribe it (that browser); an admin lists
and removes any (``list_all``/``remove``, behind the admin password in
``push_api``). A push service's 404/410 removes the device (``record``)."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
import urllib.parse
from datetime import datetime
from typing import Any, Callable, Optional

import admin_auth
import alerts_text
import push
import store
from cs_status import BadRequest, NotFound, Refused

log = logging.getLogger("push_devices")

MAX_LABEL = 40
MAX_PER_PERSON = 10
MAX_DEVICES = 200
TEST_TTL = 600                      # a test that waits longer than 10 minutes is no test
SUBSCRIBE_KEYS = frozenset({"endpoint", "keys", "label", "expirationTime", "take_over"})
_KEY_RE = re.compile(r"[0-9a-f]{16}")
GONE_TEXT = ("This device's alert subscription had ended, so the hub removed it. "
             "Turn alerts on again here: that makes a fresh one.")
_SERVICES = (("fcm.googleapis.com", "Google (Chrome)"), ("android.googleapis.com", "Google (Chrome)"),
             (".notify.windows.com", "Microsoft (Edge)"), ("push.apple.com", "Apple (Safari)"),
             (".push.services.mozilla.com", "Mozilla (Firefox)"))
_COLUMNS = ("id, user_name, label, created_at, updated_at, last_try_at, last_ok_at, last_error, "
            "last_error_at, fails, test_ok_at, endpoint")


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def endpoint_key(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:16]


def _service(endpoint: str) -> str:
    host = (urllib.parse.urlsplit(endpoint).hostname or "").lower()
    for suffix, name in _SERVICES:
        if host == suffix.lstrip(".") or host.endswith(suffix if suffix.startswith(".")
                                                       else "." + suffix):
            return name
    return host or "unknown"


def view(row: dict) -> dict:
    """A device as pages see it: never its endpoint or keys."""
    return {"id": row["id"], "user_name": row["user_name"], "label": row["label"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "last_try_at": row["last_try_at"], "last_ok_at": row["last_ok_at"],
            "last_error": row["last_error"], "last_error_at": row["last_error_at"],
            "fails": row["fails"], "test_ok_at": row["test_ok_at"],
            "endpoint_key": endpoint_key(row["endpoint"]), "service": _service(row["endpoint"])}


def label_from_ua(ua: Any) -> str:
    """"Chrome on Windows", "Safari on iPhone"…; "This device" when unknown."""
    ua = ua if isinstance(ua, str) else ""
    if "iPhone" in ua:
        os_name = "iPhone"
    elif "iPad" in ua:
        os_name = "iPad"
    elif "Android" in ua:
        os_name = "Android"
    elif "Windows" in ua:
        os_name = "Windows"
    elif "Macintosh" in ua or "Mac OS X" in ua:
        os_name = "Mac"
    elif "CrOS" in ua:
        os_name = "ChromeOS"
    elif "Linux" in ua:
        os_name = "Linux"
    else:
        return "This device"
    if "Edg/" in ua or "EdgA/" in ua or "EdgiOS/" in ua:
        browser = "Edge"
    elif "Firefox/" in ua or "FxiOS/" in ua:
        browser = "Firefox"
    elif "CriOS/" in ua or "Chrome/" in ua:
        browser = "Chrome"
    elif "Safari/" in ua:
        browser = "Safari"
    else:
        return "This device"
    return f"{browser} on {os_name}"


def _label(value: Any) -> str:
    if not isinstance(value, str):
        raise BadRequest("label must be text")
    text = value.strip()
    if not text or len(text) > MAX_LABEL or any(unicodedata.category(c).startswith("C")
                                                for c in text):
        raise BadRequest(f"label must be 1-{MAX_LABEL} characters, no tabs or line breaks")
    return text


def _id(body: Any) -> int:
    v = body.get("id") if isinstance(body, dict) else None
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        raise BadRequest("id must be a device id")
    return v


def _row(conn, where: str, args: tuple) -> Optional[dict]:
    r = conn.execute(f"SELECT {_COLUMNS} FROM push_subscriptions WHERE {where}", args).fetchone()
    return None if r is None else dict(r)


def _own(conn, sub_id: int, user: str) -> dict:
    row = _row(conn, "id=? AND user_name=?", (sub_id, user))
    if row is None:
        raise NotFound("no such device of yours")
    return row


def subscribe(body: Any, *, user: str, user_agent: Optional[str], db=None, now=None) -> dict:
    """``POST /api/push/subscribe``: store (or refresh) this browser's
    subscription (``PushSubscription.toJSON()``, plus an optional ``label``)
    for ``user``. The same endpoint again is the same device (its keys
    refreshed, its label kept unless one is given). Another person's device
    (a shared PC) changes hands only with ``take_over: true``, which the page
    sends after a confirm naming the owner; else ``Refused("owned")``."""
    if not isinstance(body, dict):
        raise BadRequest("expected a push subscription object")
    unknown = set(body) - SUBSCRIBE_KEYS
    if unknown:
        raise BadRequest(f"unknown fields: {', '.join(sorted(unknown))}")
    endpoint = body.get("endpoint")
    problem = push.endpoint_problem(endpoint)
    if problem:
        raise BadRequest(problem[0].upper() + problem[1:] + ".")
    keys = body.get("keys")
    if not isinstance(keys, dict):
        raise BadRequest("keys must hold p256dh and auth")
    try:
        push.browser_key(keys.get("p256dh"))
        push.auth_secret(keys.get("auth"))
    except ValueError:
        raise BadRequest("the browser's keys (p256dh, auth) are not valid") from None
    label = _label(body["label"]) if "label" in body else None
    take_over = body.get("take_over", False)
    if not isinstance(take_over, bool):
        raise BadRequest("take_over must be true or false")
    ua = (user_agent or "")[:store.USER_AGENT_MAX]
    at = store._ts(now) if now is not None else store.now_iso()
    with store._writing(_db(db)) as conn:
        old = _row(conn, "endpoint=?", (endpoint,))
        if old is None:
            mine = conn.execute("SELECT COUNT(*) FROM push_subscriptions WHERE user_name=?",
                                (user,)).fetchone()[0]
            if mine >= MAX_PER_PERSON:
                raise Refused("too-many-devices", f"You have alerts on for {MAX_PER_PERSON} "
                              "devices already: remove one first.")
            if conn.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0] >= MAX_DEVICES:
                raise Refused("too-many-devices", f"The hub already sends to {MAX_DEVICES} "
                              "devices: an admin can remove old ones.")
            sid = conn.execute(
                "INSERT INTO push_subscriptions(endpoint, p256dh, auth, user_name, label, "
                "user_agent, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (endpoint, keys["p256dh"], keys["auth"], user, label or label_from_ua(ua), ua,
                 at, at)).lastrowid
        else:
            if old["user_name"] != user and not take_over:
                raise Refused("owned", f"Alerts on this device were turned on by {old['user_name']}. "
                              "Make them yours only if this is now your computer or phone.")
            sid = old["id"]
            conn.execute("UPDATE push_subscriptions SET p256dh=?, auth=?, user_name=?, "
                         "label=COALESCE(?, label), user_agent=?, updated_at=? WHERE id=?",
                         (keys["p256dh"], keys["auth"], user, label, ua, at, sid))
        out = view(_row(conn, "id=?", (sid,)))
    log.info("alerts: device %s (%s) on for %s", sid, out["label"], user)
    return out


def unsubscribe(body: Any, *, user: str, db=None) -> dict:
    """``POST /api/push/unsubscribe``: ``{endpoint}`` (this browser's, whoever
    owned it) or ``{id}`` (one of ``user``'s devices)."""
    with store._writing(_db(db)) as conn:
        if isinstance(body, dict) and isinstance(body.get("endpoint"), str) and "id" not in body:
            row = _row(conn, "endpoint=?", (body["endpoint"],))
        else:
            row = _own(conn, _id(body), user)
        if row is None:
            return {"removed": False}
        conn.execute("DELETE FROM push_subscriptions WHERE id=?", (row["id"],))
    log.info("alerts: device %s (%s) off, by %s", row["id"], row["label"], user)
    return {"removed": True}


def rename(body: Any, *, user: str, db=None) -> dict:
    """``POST /api/push/label``: ``{id, label}`` of one of ``user``'s devices."""
    sid = _id(body)
    label = _label(body.get("label"))
    with store._writing(_db(db)) as conn:
        _own(conn, sid, user)
        conn.execute("UPDATE push_subscriptions SET label=? WHERE id=?", (label, sid))
        return view(_row(conn, "id=?", (sid,)))


def here(key: Any, *, user: str, db=None) -> Optional[dict]:
    """``GET /api/push/devices?here=<endpoint_key>``: is this browser's
    subscription on at the hub, and who turned it on. ``id`` only when it is
    ``user``'s own (what they may change); never the endpoint or keys."""
    if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
        raise BadRequest("here must be the 16 hex characters of this browser's endpoint key")
    with store.connection(_db(db)) as conn:
        rows = [dict(r) for r in conn.execute(f"SELECT {_COLUMNS} FROM push_subscriptions")]
    for row in rows:
        if endpoint_key(row["endpoint"]) == key:
            v = view(row)
            mine = row["user_name"] == user
            return {"on": True, "mine": mine, "id": v["id"] if mine else None,
                    "user_name": v["user_name"], "label": v["label"],
                    "last_ok_at": v["last_ok_at"], "last_error": v["last_error"],
                    "last_error_at": v["last_error_at"], "test_ok_at": v["test_ok_at"]}
    return None


def list_for(user: str, *, db=None) -> list:
    with store.connection(_db(db)) as conn:
        return [view(dict(r)) for r in conn.execute(
            f"SELECT {_COLUMNS} FROM push_subscriptions WHERE user_name=? "
            "ORDER BY created_at DESC, id DESC", (user,))]


def list_all(*, db=None) -> list:
    with store.connection(_db(db)) as conn:
        return [view(dict(r)) for r in conn.execute(
            f"SELECT {_COLUMNS} FROM push_subscriptions ORDER BY created_at DESC, id DESC")]


def remove(sub_id: int, *, by: str, db=None) -> dict:
    """Admin: remove any device."""
    with store._writing(_db(db)) as conn:
        row = _row(conn, "id=?", (sub_id,))
        if row is None:
            return {"removed": False}
        conn.execute("DELETE FROM push_subscriptions WHERE id=?", (sub_id,))
    log.warning("alerts: device %s (%s, %s) removed by %s", sub_id, row["label"],
                row["user_name"], by)
    return {"removed": True}


def for_sending(*, db=None) -> list:
    """Every device with its endpoint and keys (the Sender only)."""
    with store.connection(_db(db)) as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, endpoint, p256dh, auth, label, user_name FROM push_subscriptions "
            "ORDER BY id")]


def record(sub_id: int, outcome: "push.Outcome", *, at, db=None, test: bool = False) -> None:
    """One delivery's result on the device: ``ok`` (and ``test``: a test
    reached the push service), ``failed`` (the error, one more fail) or
    ``gone`` (the device is removed)."""
    at = store._ts(at)
    with store._writing(_db(db)) as conn:
        if outcome.kind == "gone":
            conn.execute("DELETE FROM push_subscriptions WHERE id=?", (sub_id,))
        elif outcome.kind == "ok":
            conn.execute("UPDATE push_subscriptions SET last_try_at=?, last_ok_at=?, fails=0, "
                         "test_ok_at=CASE WHEN ? THEN ? ELSE test_ok_at END WHERE id=?",
                         (at, at, 1 if test else 0, at, sub_id))
        else:
            conn.execute("UPDATE push_subscriptions SET last_try_at=?, last_error=?, "
                         "last_error_at=?, fails=fails+1 WHERE id=?",
                         (at, outcome.error or "failed", at, sub_id))
    if outcome.kind == "gone":
        log.info("alerts: device %s removed: its push service answered %s", sub_id,
                 outcome.status)


def ready(*, db=None) -> bool:
    """Run setup item 6: a device has alerts on and a test reached it."""
    with store.connection(_db(db)) as conn:
        return conn.execute("SELECT 1 FROM push_subscriptions WHERE test_ok_at IS NOT NULL "
                            "LIMIT 1").fetchone() is not None


ELLIPSIS = "…"


def payload_bytes(msg: dict) -> int:
    """The message's size as ``push.deliver`` sends it (compact UTF-8 JSON)."""
    return len(json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def hub_path(url: Any) -> str:
    """A path on the hub ("/x"), never another site ("//host", "/\\host")."""
    if isinstance(url, str) and url.startswith("/") and not url.startswith(("//", "/\\")):
        return url
    return "/"


def message(title: str, body: str, *, tag: str, url: str, urgent: bool) -> dict:
    """The payload the service worker shows (spec §26): ``{title, body, tag,
    url, urgent}``. The title is at most 200 characters, the tag 120, the body
    1,500, and the body is then cut by bytes (with "…") until the whole
    message fits one push message (``push.MAX_PLAINTEXT``)."""
    text = body if len(body) <= 1500 else body[:1500] + ELLIPSIS
    msg = {"title": title[:200], "body": text, "tag": tag[:120], "url": hub_path(url),
           "urgent": bool(urgent)}
    over = payload_bytes(msg) - push.MAX_PLAINTEXT
    while over > 0 and msg["body"]:
        raw = msg["body"].rstrip(ELLIPSIS).encode("utf-8")
        keep = max(0, len(raw) - over - len(ELLIPSIS.encode("utf-8")))
        msg["body"] = raw[:keep].decode("utf-8", "ignore") + ELLIPSIS
        over = payload_bytes(msg) - push.MAX_PLAINTEXT
        if keep == 0:
            break
    return msg


def signer(db) -> dict:
    """``deliver``'s signing arguments: the hub's key and the JWT's ``sub``."""
    return {"private_key": push._private_key(db),
            "sub_claim": push.vapid_subject(admin_auth.effective_hub_url(db=db))}


class TooSoon(Exception):
    """Send test asked again too soon: 429 with ``Retry-After``."""

    def __init__(self, retry_after: int, message: str):
        super().__init__(message)
        self.retry_after = retry_after


class TestLimiter:
    """Send test: one per device per ``DEVICE_S`` seconds and ``PER_HOUR``
    per person per hour; every try counts, sent or not (in memory: a restart
    forgets it). ``GC_PUSH_TEST_INTERVAL_S`` (read at each try; for tests)
    may shorten the device interval, never lengthen it."""
    DEVICE_S = 15
    PER_HOUR = 10
    INTERVAL_ENV = "GC_PUSH_TEST_INTERVAL_S"
    __test__ = False                 # not a pytest class

    @classmethod
    def device_interval(cls) -> int:
        raw = os.environ.get(cls.INTERVAL_ENV, "").strip()
        if raw.isdigit() and int(raw) <= cls.DEVICE_S:
            return int(raw)
        return cls.DEVICE_S

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._device: dict = {}      # device endpoint_key -> when its last test was tried
        self._person: dict = {}      # name -> times of the tries in the last hour

    def take(self, device: str, user: str) -> None:
        """Count one try now for ``device`` (its ``endpoint_key``: row ids are
        reused after Off then On), or raise ``TooSoon``."""
        with self._lock:
            now = self._clock()
            gap = self.device_interval()
            last = self._device.get(device)
            if last is not None and now - last < gap:
                wait = math.ceil(gap - (now - last))
                raise TooSoon(wait, f"Wait {wait} s before sending this device another test.")
            tries = [x for x in self._person.get(user, []) if now - x < 3600]
            if len(tries) >= self.PER_HOUR:
                wait = math.ceil(3600 - (now - tries[0]))
                raise TooSoon(wait, f"You sent {self.PER_HOUR} tests in the last hour: wait "
                                    f"{math.ceil(wait / 60)} min before the next one.")
            self._device[device] = now
            self._person[user] = tries + [now]


LIMITER = TestLimiter()


def _epoch(at: str) -> float:
    return datetime.fromisoformat(at).timestamp()


def send_test(body: Any, *, user: str, db=None, now=None,
              deliver: Optional[Callable] = None) -> dict:
    """``POST /api/push/test``: one real push to one of ``user``'s devices now
    (8 s at most). Recorded for run setup item 6 when the push service took it.
    At most one per device per 15 s and 10 per person per hour (``LIMITER``)."""
    db = _db(db)
    sid = _id(body)
    with store.connection(db) as conn:
        _own(conn, sid, user)
        sub = dict(conn.execute("SELECT id, endpoint, p256dh, auth FROM push_subscriptions "
                                "WHERE id=?", (sid,)).fetchone())
    LIMITER.take(endpoint_key(sub["endpoint"]), user)      # TooSoon: 429
    at = store._ts(now) if now is not None else store.now_iso()
    title, text, _priority = alerts_text.compose("test", {"person": user})
    msg = message(title, text, tag="gc:test", url="/settings#alerts", urgent=False)
    out = (deliver or push.deliver)(sub, msg, ttl=TEST_TTL, urgency="normal", now=_epoch(at),
                                    **signer(db))
    record(sid, out, at=at, db=db, test=True)
    if out.kind == "ok":
        log.info("alerts: test reached device %s's push service, by %s", sid, user)
        return {"ok": True, "sent_at": at, "device": next(
            d for d in list_for(user, db=db) if d["id"] == sid)}
    log.warning("alerts: test to device %s by %s failed: %s", sid, user, out.error)
    if out.kind == "gone":
        return {"ok": False, "gone": True, "error": GONE_TEXT}
    return {"ok": False, "error": out.error, "device": next(
        (d for d in list_for(user, db=db) if d["id"] == sid), None)}
