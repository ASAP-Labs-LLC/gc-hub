"""alerts.py: phone alerts by ntfy, and the hub's notification panel (v9, spec §12).

Settings live in ``settings_kv["alerts_ntfy"]`` as JSON ``{server, topic,
token, events, test_sent_at}``; ``settings()`` never returns the token, and
the diagnostics bundle redacts the topic and the token. ``enqueue`` composes
the text with ``alerts_text.compose`` (no Lab IDs or customer names), adds one
``alert_outbox`` row (``dedupe_key``: at most once) and the same words to the
notification panel. The ``Sender`` thread (H8) posts due rows. An event turned
off still gets its row, marked failed at once, so its dedupe key holds; with
no topic the Sender marks rows failed quietly (Contract note 8)."""
from __future__ import annotations

import base64
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import admin_auth
import alerts_text
import cs_store
import lem_machines
import store
from cs_status import BadRequest, Refused, iso, utc_now

log = logging.getLogger("alerts")

KEY = "alerts_ntfy"
DEFAULT_SERVER = "https://ntfy.sh"
ENV_VAR = "NTFY_URL"          # wins over the saved server (tests point it at a stub or a closed port)
HTTPS_TEXT = ("The ntfy server must be an https:// address (https://host or https://host:port, "
              "no path), and not this machine: the topic is a secret.")
TOPIC_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
TOKEN_RE = re.compile(r"[\x21-\x7e]{1,200}")
EVENT_NAMES = tuple(e for e in alerts_text.EVENTS if e != "test")
VETTING_EVENTS = ("vetting-on", "vetting-off")
LEVELS = {"urgent": "warning", "high": "warning"}          # anything else: "info"
TURNED_OFF = "this alert is turned off in Settings → Alerts"
ALLOWED = frozenset({"server", "topic", "token", "events", "password"})


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _load(db) -> dict:
    raw = store.settings_kv.get(KEY, db=db)
    try:
        val = json.loads(raw) if raw else {}
    except ValueError:
        val = {}
    if not isinstance(val, dict):
        val = {}
    events = val.get("events") if isinstance(val.get("events"), dict) else {}
    topic = val.get("topic")
    token = val.get("token")
    server = val.get("server")
    return {"server": server if _https(server) else DEFAULT_SERVER,
            "topic": topic if isinstance(topic, str) and TOPIC_RE.fullmatch(topic) else None,
            "token": token if isinstance(token, str) and TOKEN_RE.fullmatch(token) else None,
            "events": {e: bool(events.get(e, True)) for e in EVENT_NAMES},
            "test_sent_at": val.get("test_sent_at") if isinstance(val.get("test_sent_at"), str)
            else None}


def _https(value: Any) -> bool:
    return (isinstance(value, str) and value.startswith("https://")
            and lem_machines.valid_setting_url(value))


def _loopback(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _env_server(env=None) -> Optional[str]:
    """``NTFY_URL`` (a test or operator override, environment only) when it is
    a bare https://host[:port], or http:// to this machine (a test stub);
    anything else is ignored: the topic never travels in clear text."""
    value = (os.environ if env is None else env).get(ENV_VAR)
    if not value or not lem_machines.valid_url(value):
        return None
    if value.startswith("https://") or _loopback(value):
        return value
    log.warning("alerts: ignoring %s: only https, or http to this machine", ENV_VAR)
    return None


def target_server(conf: dict, env=None) -> str:
    """Where alerts are posted: ``NTFY_URL`` when usable (``_env_server``),
    else the saved server."""
    return _env_server(env) or conf["server"]


def _save(conf: dict, db) -> None:
    store.settings_kv.set(KEY, json.dumps(conf, sort_keys=True), db=db)


def settings(*, db=None) -> dict:
    """``GET /api/alerts/settings``: the topic is shown, the token never;
    ``server`` is the one alerts actually go to (``server_source`` says
    whether it is ``NTFY_URL``'s or the ``saved_server``)."""
    c = _load(_db(db))
    used = target_server(c)
    return {"server": used, "server_source": "NTFY_URL" if _env_server() else "saved",
            "saved_server": c["server"], "topic": c["topic"], "has_token": bool(c["token"]),
            "events": dict(c["events"]), "test_sent_at": c["test_sent_at"],
            "subscribe_url": f"{used}/{c['topic']}" if c["topic"] else None}


def ready(*, db=None) -> bool:
    """Run setup item 6: a topic is set and a test was sent to it."""
    c = _load(_db(db))
    return bool(c["topic"] and c["test_sent_at"])


def save_settings(body: Any, *, by: str, db=None) -> dict:
    """Admin: change ``server`` (bare http(s)://host[:port], not this machine),
    ``topic`` (``"generate"`` = 24 random URL-safe characters, ``""`` clears),
    ``token`` (``None`` keeps, ``""`` clears) and ``events`` ({event: bool})."""
    if not isinstance(body, dict):
        raise BadRequest("expected a JSON object")
    unknown = set(body) - ALLOWED
    if unknown:
        raise BadRequest(f"unknown alert settings: {', '.join(sorted(unknown))}")
    db = _db(db)
    conf = _load(db)
    before = (conf["server"], conf["topic"], conf["token"])
    if "server" in body:
        s = body["server"]
        if s in (None, ""):
            conf["server"] = DEFAULT_SERVER
        elif isinstance(s, str) and _https(s.rstrip("/")):
            conf["server"] = s.rstrip("/")
        else:
            raise BadRequest(HTTPS_TEXT)
    if "topic" in body:
        t = body["topic"]
        if t in (None, ""):
            conf["topic"], conf["test_sent_at"] = None, None
        elif t == "generate":
            conf["topic"], conf["test_sent_at"] = secrets.token_urlsafe(18), None
        elif isinstance(t, str) and TOPIC_RE.fullmatch(t):
            conf["topic"] = t
        else:
            raise BadRequest('topic must be 1-64 letters, digits, _ or -, or "generate"')
    if "token" in body:
        tok = body["token"]
        if tok == "":
            conf["token"] = None
        elif isinstance(tok, str) and TOKEN_RE.fullmatch(tok):
            conf["token"] = tok
        elif tok is not None:
            raise BadRequest("token must be printable text without spaces, at most 200 characters")
    if "events" in body:
        ev = body["events"]
        if not isinstance(ev, dict) or any(k not in EVENT_NAMES or not isinstance(v, bool)
                                           for k, v in ev.items()):
            raise BadRequest("events must map known alert events to true or false")
        conf["events"].update(ev)
    if (conf["server"], conf["topic"], conf["token"]) != before:
        conf["test_sent_at"] = None          # alerts go somewhere new: run setup item 6 again
    _save(conf, db)
    log.warning("alert settings changed by %s (topic %s, token %s)", by,
                "set" if conf["topic"] else "none", "set" if conf["token"] else "none")
    return settings(db=db)


def _click(iid: Optional[str], db, event: Optional[str] = None) -> str:
    base = admin_auth.effective_hub_url(db=db).rstrip("/")
    if event in VETTING_EVENTS:          # lane W: the alert opens the Vetting page
        return f"{base}/vetting"
    return f"{base}/instruments/{urllib.parse.quote(iid, safe='')}/run" if iid else base


def _notify(level: str, message: str) -> None:
    """The hub's notification panel (never raises)."""
    try:
        import notifications
        notifications.get_store().add(level, message)
    except Exception:  # noqa: BLE001
        log.exception("alerts: the notification panel is unavailable")


def enqueue(iid: Optional[str], event: str, facts: dict, *, dedupe_key: Optional[str] = None,
            db=None, now=None) -> Optional[int]:
    """Queue one alert: an outbox row plus the notification panel. ``None``
    when ``dedupe_key`` was used before (nothing is added). Call only after
    the change it reports has committed (``cs_status.alert`` does)."""
    db = _db(db)
    now = utc_now(now)
    title, body, priority = alerts_text.compose(event, facts or {})
    aid = cs_store.outbox.add(at=iso(now), iid=iid, event=event, title=title, body=body,
                              priority=priority, click=_click(iid, db, event),
                              dedupe_key=dedupe_key,
                              db=db)
    if aid is None:
        return None
    if event != "test" and not _load(db)["events"].get(event, True):
        cs_store.outbox.failed(aid, error=TURNED_OFF, db=db)
    _notify(LEVELS.get(priority, "info"), f"{title}. {body}")
    return aid

# ── delivery ────────────────────────────────────────────────────────────────

RETRY = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=10), timedelta(minutes=30))
TIMEOUT_SECONDS = 8
NOT_SET_UP = "ntfy is not set up (no topic)"
TAGS = {"urgent": "rotating_light", "high": "warning", "default": "information_source"}


def _header_text(text: str) -> str:
    """A header value: ASCII as is, else RFC 2047 (ntfy decodes it)."""
    try:
        text.encode("ascii")
        return text
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(text.encode("utf-8")).decode("ascii") + "?="


def post_ntfy(server: str, topic: str, token: Optional[str], alert: dict, *,
              timeout: float = TIMEOUT_SECONDS) -> None:
    """One ntfy publish: POST <server>/<topic>, body = the text, headers Title,
    Priority, Tags, Click (and the access token). Raises on any failure."""
    headers = {"Title": _header_text(alert["title"]), "Priority": alert["priority"],
               "Tags": TAGS.get(alert["priority"], TAGS["default"]),
               "Content-Type": "text/plain; charset=utf-8"}
    if alert.get("click"):
        headers["Click"] = alert["click"]
    if token:
        headers["Authorization"] = f"Bearer {token}"
    lem_machines.fetch_bytes(f"{server.rstrip('/')}/{topic}", method="POST",
                             data=alert["body"].encode("utf-8"), headers=headers,
                             timeout=timeout, max_bytes=64 * 1024)


def _reason(exc: BaseException) -> str:
    """Why a publish failed, in words that never carry the URL (the topic is a secret)."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"ntfy answered HTTP {exc.code}"
    if isinstance(exc, TimeoutError):
        return f"ntfy did not answer within {TIMEOUT_SECONDS} s"
    if isinstance(exc, lem_machines.Unreadable):
        return "ntfy's answer could not be read"
    return "ntfy could not be reached"


_registry_lock = threading.Lock()
_running: dict = {}          # data folder key -> the Sender whose thread runs
_pass_locks: dict = {}       # data folder key -> the lock one pass holds


def _db_key(db) -> str:
    if isinstance(db, (str, os.PathLike)):
        return os.path.realpath(os.fspath(db))
    return f"conn:{id(db)}"


def _pass_lock(db) -> threading.Lock:
    key = _db_key(db)
    with _registry_lock:
        lock = _pass_locks.get(key)
        if lock is None:
            lock = _pass_locks[key] = threading.Lock()
        return lock


class Sender:
    """The hub thread that posts due ``alert_outbox`` rows (spec §12): retries
    at 30 s, 2 min, 10 min and 30 min, then ``failed`` and one notification.
    Never blocks the Worker, a request or the gate."""

    def __init__(self, db, *, post: Optional[Callable] = None,
                 clock: Callable[[], float] = time.time, notifier: Optional[Callable] = None):
        self.db = db
        self.post = post or post_ntfy
        self.clock = clock
        self.notifier = notifier
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def run_once(self, now: Optional[datetime] = None) -> int:
        """One pass over the due alerts; how many were sent. One pass at a time
        per data folder (two Senders never post an alert twice); it ends at the
        first failed post (ntfy is down: the others wait for the next pass,
        untouched) and between rows once ``stop`` was asked."""
        now = now or datetime.fromtimestamp(self.clock(), timezone.utc)
        with _pass_lock(self.db):
            conf = _load(self.db)
            sent = 0
            for a in cs_store.outbox.due(now=iso(now), limit=20, db=self.db):
                if self._stop.is_set():
                    break
                if not conf["topic"]:
                    cs_store.outbox.failed(a["id"], error=NOT_SET_UP, db=self.db)
                    continue
                try:
                    self.post(target_server(conf), conf["topic"], conf["token"], a)
                except Exception as exc:  # noqa: BLE001 - every failure is retried
                    self._failed_try(a, exc, now)
                    break
                cs_store.outbox.sent(a["id"], at=iso(now), db=self.db)
                sent += 1
            return sent

    def _failed_try(self, a: dict, exc: BaseException, now: datetime) -> None:
        error = _reason(exc)
        tries = int(a.get("tries") or 0)
        if tries < len(RETRY):
            cs_store.outbox.retry(a["id"], next_try_at=iso(now + RETRY[tries]), error=error,
                                  db=self.db)
            log.warning("alerts: alert %s not sent (%s); retry %d of %d", a["id"], error,
                        tries + 1, len(RETRY))
            return
        cs_store.outbox.failed(a["id"], error=error, db=self.db)
        msg = (f"A phone alert could not be sent after {tries + 1} tries ({error}): "
               f"{a['title']}. Check Settings → Alerts.")
        log.error("alerts: %s", msg)
        if self.notifier is not None:
            try:
                self.notifier("error", msg)
            except Exception:  # noqa: BLE001
                log.exception("alerts: notifier failed")

    def start(self, interval: float = 5.0) -> None:
        """Start the thread, unless another Sender of this data folder runs in
        this process (one per data folder)."""
        if self._thread is not None and self._thread.is_alive():
            return
        key = _db_key(self.db)
        with _registry_lock:
            other = _running.get(key)
            if other is not None and other is not self and other.is_alive():
                log.warning("alerts: a Sender already runs for %s; this one stays idle", key)
                return
            _running[key] = self
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception:  # noqa: BLE001 - the loop must survive
                    log.exception("alerts: send pass failed")
                self._stop.wait(interval)

        self._thread = threading.Thread(target=loop, name="gc-alert-sender", daemon=True)
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        with _registry_lock:
            if _running.get(_db_key(self.db)) is self:
                del _running[_db_key(self.db)]


def send_test(*, by: str, db=None) -> dict:
    """Settings → Alerts → Send test: one publish now (8 s at most), recorded
    for run setup item 6 when it worked."""
    db = _db(db)
    conf = _load(db)
    if not conf["topic"]:
        raise Refused("no-topic", "Set a topic first (Generate makes one).")
    title, body, priority = alerts_text.compose("test", {})
    try:
        post_ntfy(target_server(conf), conf["topic"], conf["token"],
                  {"title": title, "body": body, "priority": priority, "click": _click(None, db)})
    except Exception as exc:  # noqa: BLE001
        log.warning("alerts: test by %s failed: %s", by, _reason(exc))
        return {"ok": False, "error": _reason(exc)}
    conf["test_sent_at"] = store.now_iso()
    _save(conf, db)
    log.info("alerts: test sent by %s", by)
    return {"ok": True, "sent_at": conf["test_sent_at"]}
