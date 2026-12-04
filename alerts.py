"""alerts.py: alerts to every device with alerts on (Web Push, v9.3, spec
§26), and the hub's notification panel (v9, spec §12).

Which alerts are on lives in ``settings_kv["alerts_events"]`` (``{event:
bool}``, admin-only to change). It is copied once from v9.0–v9.2's ntfy
settings row ``alerts_ntfy`` (its ``events``) the first time it is read; that
row is never written again, so a rollback to v9.2 finds its ntfy settings as
they were. ``enqueue`` composes the text with ``alerts_text.compose`` (no Lab
IDs or customer names), adds one ``alert_outbox`` row (``dedupe_key``: at most
once) and the same words to the notification panel. An event turned off still
gets its row, marked failed at once, so its dedupe key holds.

The ``Sender`` thread sends each due row to every device in
``push_subscriptions`` (``push_devices``) as ``{title, body, tag, url,
urgent}`` (``payload``), through ``push.deliver``. See ``Sender``."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import admin_auth
import alerts_text
import cs_store
import push
import push_devices
import store
from cs_status import BadRequest, iso, utc_now

log = logging.getLogger("alerts")

EVENTS_KEY = "alerts_events"
LEGACY_KEY = "alerts_ntfy"    # v9.0-v9.2: read once for the switches, never written (rollback)
EVENT_NAMES = tuple(e for e in alerts_text.EVENTS if e != "test")
VETTING_EVENTS = ("vetting-on", "vetting-off")
LEVELS = {"urgent": "warning", "high": "warning"}          # anything else: "info"
TURNED_OFF = "this alert is turned off in Settings → Alerts"
ALLOWED = frozenset({"events", "password"})


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _switches(raw: Optional[str]) -> dict:
    try:
        val = json.loads(raw) if raw else {}
    except ValueError:
        val = {}
    if not isinstance(val, dict):
        val = {}
    return {e: val.get(e) is not False for e in EVENT_NAMES}


def _events(db) -> dict:
    """``{event: on}``; the first read copies v9.2's switches (once, whoever
    comes first) into ``alerts_events``."""
    raw = store.settings_kv.get(EVENTS_KEY, db=db)
    if raw is None:
        try:
            old = json.loads(store.settings_kv.get(LEGACY_KEY, db=db) or "{}")
        except ValueError:
            old = {}
        events = old.get("events") if isinstance(old, dict) else None
        seed = json.dumps(_switches(json.dumps(events) if isinstance(events, dict) else None),
                          sort_keys=True)
        with store._writing(db) as conn:
            conn.execute("INSERT INTO settings_kv(key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO NOTHING", (EVENTS_KEY, seed))
            raw = conn.execute("SELECT value FROM settings_kv WHERE key=?",
                               (EVENTS_KEY,)).fetchone()[0]
    return _switches(raw)


def settings(*, db=None) -> dict:
    """``GET /api/alerts/settings``: the switches, how many devices have
    alerts on, and whether run setup item 6 is done."""
    db = _db(db)
    return {"events": _events(db), "devices": len(push_devices.for_sending(db=db)),
            "ready": push_devices.ready(db=db)}


def ready(*, db=None) -> bool:
    """Run setup item 6: a device has alerts on and a test reached it."""
    return push_devices.ready(db=_db(db))


def save_settings(body: Any, *, by: str, db=None) -> dict:
    """Admin: ``{events: {event: bool}}`` (the password travels in the body too)."""
    if not isinstance(body, dict):
        raise BadRequest("expected a JSON object")
    unknown = set(body) - ALLOWED
    if unknown:
        raise BadRequest(f"unknown alert settings: {', '.join(sorted(unknown))}")
    db = _db(db)
    events = _events(db)
    if "events" in body:
        ev = body["events"]
        if not isinstance(ev, dict) or any(k not in EVENT_NAMES or not isinstance(v, bool)
                                           for k, v in ev.items()):
            raise BadRequest("events must map known alert events to true or false")
        events.update(ev)
        store.settings_kv.set(EVENTS_KEY, json.dumps(events, sort_keys=True), db=db)
        log.warning("alert switches changed by %s: %s", by,
                    ", ".join(f"{k} {'on' if v else 'off'}" for k, v in sorted(ev.items())))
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
    if event != "test" and not _events(db).get(event, True):
        cs_store.outbox.failed(aid, error=TURNED_OFF, db=db)
    _notify(LEVELS.get(priority, "info"), f"{title}. {body}")
    return aid

# ── delivery ────────────────────────────────────────────────────────────────

RETRY = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=10), timedelta(minutes=30))
TTL_SECONDS = 24 * 3600          # a device offline longer than a day misses it
NO_DEVICES = "no device has alerts on (Settings → Alerts)"
URGENCY = {"urgent": "high", "high": "high"}          # RFC 8030 Urgency; else "normal"


def payload(row: dict) -> dict:
    """What the service worker shows for an outbox row (spec §26): the row's
    own words, ``tag`` its dedupe key (a repeat replaces the earlier one on
    the screen), ``url`` the hub path it opens, ``urgent`` stays on screen."""
    path = urllib.parse.urlsplit(row.get("click") or "").path or "/"
    tag = f"gc:{row['dedupe_key']}" if row.get("dedupe_key") else f"gc:alert-{row['id']}"
    return push_devices.message(row["title"], row["body"], tag=tag, url=path,
                                urgent=row["priority"] == "urgent")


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
    """The hub thread that sends due ``alert_outbox`` rows to every device.

    A row's devices are the ones subscribed at its first try (kept in the
    row's ``devices``: ``sent``, ``retry``, ``gone``, ``failed``). Each try
    sends to the devices still at ``retry``; each result is recorded on the
    device (``push_devices.record``: 404/410 removes it). While a device
    still fails the row is retried at 30 s, 2 min, 10 min and 30 min, for
    that device only; then it is ``failed`` there and one notification names
    it. The row is ``sent`` once no device is left to try and one got it,
    else ``failed``; with no device at all it fails quietly (``NO_DEVICES``).
    A device that failed in a pass is not tried again in that pass, so a pass
    takes at most one deadline per device. Each device's outcome is saved
    right after its delivery, so a row resumed after the hub stopped mid-row
    never goes twice to a device that got it. Never blocks the Worker, a request
    or the gate."""

    def __init__(self, db, *, deliver: Optional[Callable] = None,
                 clock: Callable[[], float] = time.time, notifier: Optional[Callable] = None):
        self.db = db
        self.deliver = deliver or push.deliver
        self.clock = clock
        self.notifier = notifier
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def run_once(self, now: Optional[datetime] = None) -> int:
        """One pass over the due alerts; how many were finished as sent. One
        pass at a time per data folder (two Senders never send an alert
        twice); it ends between rows once ``stop`` was asked."""
        now = now or datetime.fromtimestamp(self.clock(), timezone.utc)
        with _pass_lock(self.db):
            due = cs_store.outbox.due(now=iso(now), limit=20, db=self.db)
            if not due:
                return 0
            subs = {s["id"]: s for s in push_devices.for_sending(db=self.db)}
            down: dict = {}            # device id -> its error, this pass
            signer: Optional[dict] = None
            sent = 0
            for a in due:
                if self._stop.is_set():
                    break
                state = cs_store.outbox.devices(a)
                if state is None:
                    if not subs:
                        cs_store.outbox.failed(a["id"], error=NO_DEVICES, db=self.db)
                        continue
                    state = {str(i): "retry" for i in subs}
                message = payload(a)
                errors: dict = {}
                for key in [k for k, v in state.items() if v == "retry"]:
                    sub = subs.get(int(key))
                    if sub is None:
                        state[key] = "gone"
                        continue
                    if sub["id"] in down:
                        errors[key] = down[sub["id"]]
                        continue
                    if signer is None:
                        signer = push_devices.signer(self.db)
                    out = self.deliver(sub, message, ttl=TTL_SECONDS,
                                       urgency=URGENCY.get(a["priority"], "normal"),
                                       now=now.timestamp(), **signer)
                    push_devices.record(sub["id"], out, at=iso(now), db=self.db)
                    if out.kind == "ok":
                        state[key] = "sent"
                    elif out.kind == "gone":
                        state[key] = "gone"
                        subs.pop(sub["id"], None)
                    else:
                        errors[key] = down[sub["id"]] = out.error or "failed"
                    # saved at once: a row resumed after a stop here never re-sends to it
                    cs_store.outbox.set_devices(a["id"], state, db=self.db)
                if self._finish(a, state, errors, now, subs):
                    sent += 1
            return sent

    def _finish(self, a: dict, state: dict, errors: dict, now: datetime, subs: dict) -> bool:
        """Record the row after a try; True when it was finished as sent."""
        waiting = [k for k, v in state.items() if v == "retry"]
        got = any(v == "sent" for v in state.values())
        if not waiting:
            if got:
                cs_store.outbox.sent(a["id"], at=iso(now), devices=state, db=self.db)
                return True
            cs_store.outbox.failed(a["id"], error=NO_DEVICES, devices=state, db=self.db)
            return False
        error = next(iter(errors.values()), "failed")
        tries = int(a.get("tries") or 0)
        if tries < len(RETRY):
            cs_store.outbox.retry(a["id"], next_try_at=iso(now + RETRY[tries]), error=error,
                                  devices=state, db=self.db)
            log.warning("alerts: alert %s not sent to %d device(s) (%s); retry %d of %d",
                        a["id"], len(waiting), error, tries + 1, len(RETRY))
            return False
        for k in waiting:
            state[k] = "failed"
        names = [subs[int(k)]["label"] for k in waiting if int(k) in subs]
        who = (f" to {names[0]}" if len(names) == 1 else
               f" to {len(names)} devices ({', '.join(names)})" if names else "")
        msg = (f"An alert could not be sent{who} after {tries + 1} tries ({error}): "
               f"{a['title']}. Check Settings → Alerts.")
        if got:
            cs_store.outbox.sent(a["id"], at=iso(now), devices=state, db=self.db)
        else:
            cs_store.outbox.failed(a["id"], error=error, devices=state, db=self.db)
        log.error("alerts: %s", msg)
        if self.notifier is not None:
            try:
                self.notifier("error", msg)
            except Exception:  # noqa: BLE001
                log.exception("alerts: notifier failed")
        return got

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
