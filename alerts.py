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

import json
import logging
import re
import secrets
import urllib.parse
from typing import Any, Optional

import admin_auth
import alerts_text
import cs_store
import lem_machines
import store
from cs_status import BadRequest, iso, utc_now

log = logging.getLogger("alerts")

KEY = "alerts_ntfy"
DEFAULT_SERVER = "https://ntfy.sh"
TOPIC_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
TOKEN_RE = re.compile(r"[\x21-\x7e]{1,200}")
EVENT_NAMES = tuple(e for e in alerts_text.EVENTS if e != "test")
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
    return {"server": server if lem_machines.valid_url(server) else DEFAULT_SERVER,
            "topic": topic if isinstance(topic, str) and TOPIC_RE.fullmatch(topic) else None,
            "token": token if isinstance(token, str) and TOKEN_RE.fullmatch(token) else None,
            "events": {e: bool(events.get(e, True)) for e in EVENT_NAMES},
            "test_sent_at": val.get("test_sent_at") if isinstance(val.get("test_sent_at"), str)
            else None}


def _save(conf: dict, db) -> None:
    store.settings_kv.set(KEY, json.dumps(conf, sort_keys=True), db=db)


def settings(*, db=None) -> dict:
    """``GET /api/alerts/settings``: the topic is shown, the token never."""
    c = _load(_db(db))
    return {"server": c["server"], "topic": c["topic"], "has_token": bool(c["token"]),
            "events": dict(c["events"]), "test_sent_at": c["test_sent_at"],
            "subscribe_url": f"{c['server']}/{c['topic']}" if c["topic"] else None}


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
    if "server" in body:
        s = body["server"]
        if s in (None, ""):
            conf["server"] = DEFAULT_SERVER
        elif isinstance(s, str) and lem_machines.valid_setting_url(s.rstrip("/")):
            conf["server"] = s.rstrip("/")
        else:
            raise BadRequest("server must be https://host or https://host:port (no path), "
                             "and not this machine")
    if "topic" in body:
        t = body["topic"]
        if t in (None, ""):
            conf["topic"], conf["test_sent_at"] = None, None
        elif t == "generate":
            conf["topic"], conf["test_sent_at"] = secrets.token_urlsafe(18), None
        elif isinstance(t, str) and TOPIC_RE.fullmatch(t):
            if t != conf["topic"]:
                conf["topic"], conf["test_sent_at"] = t, None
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
    _save(conf, db)
    log.warning("alert settings changed by %s (topic %s, token %s)", by,
                "set" if conf["topic"] else "none", "set" if conf["token"] else "none")
    return settings(db=db)


def _click(iid: Optional[str], db) -> str:
    base = admin_auth.effective_hub_url(db=db).rstrip("/")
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
                              priority=priority, click=_click(iid, db), dedupe_key=dedupe_key,
                              db=db)
    if aid is None:
        return None
    if event != "test" and not _load(db)["events"].get(event, True):
        cs_store.outbox.failed(aid, error=TURNED_OFF, db=db)
    _notify(LEVELS.get(priority, "info"), f"{title}. {body}")
    return aid
