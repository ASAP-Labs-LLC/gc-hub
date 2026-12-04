"""Spec §12 / §26 delivery (v9.3: Web Push). The Sender sends each due
``alert_outbox`` row to every device with alerts on, as ``{title, body,
tag, url, urgent}`` built from the row's ``alerts_text`` words. A row is done
once every device subscribed at its first try was tried; each device's result
is recorded on it (404/410 removes it), and the devices still failing are
retried at 30 s, 2 min, 10 min and 30 min, then the row is finished with one
notification naming them. With no device the row fails quietly."""
from __future__ import annotations

import json
import threading
import time
from datetime import timedelta

import pytest

from lane_h_helpers import cshub, device, utcnow  # noqa: F401

pytest.importorskip("http_ece")

import alerts  # noqa: E402
import cs_status  # noqa: E402
import push  # noqa: E402
import push_devices  # noqa: E402
import store  # noqa: E402

OK = push.Outcome("ok", 201, None)
GONE = push.Outcome("gone", 410, "the push service no longer knows this device")
DOWN = push.Outcome("failed", None, "the push service did not answer within 8 s")


def _row(db, aid):
    with store.connection(db) as conn:
        return dict(conn.execute("SELECT * FROM alert_outbox WHERE id=?", (aid,)).fetchone())


def _devices(db, aid):
    return json.loads(_row(db, aid)["devices"] or "null")


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: None)


def _add(db, n=1, user="Ryan C", label=None):
    body = device(n)
    if label:
        body["label"] = label
    return push_devices.subscribe(body, user=user, user_agent="", db=db)["id"]


class Deliveries:
    """A fake ``push.deliver``: what each device answers, and every call."""

    def __init__(self, default=OK):
        self.calls = []
        self.answers = {}
        self.default = default

    def __call__(self, sub, message, **kw):
        self.calls.append((sub["id"], message, kw))
        a = self.answers.get(sub["id"], self.default)
        return a(sub) if callable(a) else a


def test_every_device_gets_the_payload(cshub):
    one, two = _add(cshub.db, 1), _add(cshub.db, 2, user="Sam P")
    aid = alerts.enqueue("gc2", "qc-failed", {"instrument": "GC-2", "cut": "90%", "value": 329.1,
                                              "low": 331.5, "high": 338.3, "vial": 13},
                         dedupe_key="qc-failed:41", db=cshub.db)
    d = Deliveries()
    assert alerts.Sender(cshub.db, deliver=d).run_once() == 1
    assert sorted(c[0] for c in d.calls) == [one, two]
    (_sid, msg, kw) = d.calls[0]
    row = _row(cshub.db, aid)
    assert msg == {"title": row["title"], "body": row["body"], "tag": "gc:qc-failed:41",
                   "url": "/instruments/gc2/run", "urgent": True}
    assert kw["urgency"] == "high" and kw["ttl"] == alerts.TTL_SECONDS
    assert kw["sub_claim"] == "https://gc.asaplabs.net" and kw["private_key"]
    assert row["state"] == "sent" and row["sent_at"]
    assert _devices(cshub.db, aid) == {str(one): "sent", str(two): "sent"}
    for v in push_devices.list_all(db=cshub.db):
        assert v["last_ok_at"] and v["test_ok_at"] is None


def test_the_payload_of_a_plain_alert(cshub):
    _add(cshub.db)
    aid = alerts.enqueue("gc2", "sequence-finished", {"instrument": "GC-2", "runs": 4},
                         db=cshub.db)
    d = Deliveries()
    alerts.Sender(cshub.db, deliver=d).run_once()
    msg, kw = d.calls[0][1], d.calls[0][2]
    assert msg["tag"] == f"gc:alert-{aid}" and msg["urgent"] is False
    assert kw["urgency"] == "normal"


def test_a_vetting_alert_opens_the_vetting_page(cshub):
    _add(cshub.db)
    alerts.enqueue("gc2", "vetting-on", {"instrument": "GC-2", "reason_code": "lem-stopped"},
                   db=cshub.db)
    d = Deliveries()
    alerts.Sender(cshub.db, deliver=d).run_once()
    assert d.calls[0][1]["url"] == "/vetting"


def test_no_lab_id_reaches_a_payload(cshub):
    _add(cshub.db)
    alerts.enqueue("gc2", "qc-failed", {"instrument": "GC-2", "lab_id": "26-1183",
                                        "customer": "Acme Fuels", "name": "26-1183"},
                   dedupe_key="qc-failed:7", db=cshub.db)
    d = Deliveries()
    alerts.Sender(cshub.db, deliver=d).run_once()
    text = json.dumps(d.calls[0][1])
    assert "26-1183" not in text and "Acme" not in text


def test_with_no_device_rows_fail_quietly(cshub):
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    notes = []
    s = alerts.Sender(cshub.db, deliver=Deliveries(), notifier=lambda l, m: notes.append(m))
    assert s.run_once() == 0
    row = _row(cshub.db, aid)
    assert row["state"] == "failed" and row["error"] == alerts.NO_DEVICES and notes == []


def test_a_turned_off_event_is_never_sent(cshub):
    _add(cshub.db)
    alerts.save_settings({"events": {"sequence-started": False}}, by="t", db=cshub.db)
    alerts.enqueue("gc2", "sequence-started", {"instrument": "GC-2"}, db=cshub.db)
    d = Deliveries()
    assert alerts.Sender(cshub.db, deliver=d).run_once() == 0 and d.calls == []


def test_a_device_the_push_service_forgot_is_removed(cshub):
    one, two = _add(cshub.db, 1), _add(cshub.db, 2)
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    d = Deliveries()
    d.answers[one] = GONE
    assert alerts.Sender(cshub.db, deliver=d).run_once() == 1
    assert _devices(cshub.db, aid) == {str(one): "gone", str(two): "sent"}
    assert [v["id"] for v in push_devices.list_all(db=cshub.db)] == [two]


def test_when_every_device_is_gone_the_row_fails_quietly(cshub):
    one = _add(cshub.db)
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    notes = []
    d = Deliveries(default=GONE)
    alerts.Sender(cshub.db, deliver=d, notifier=lambda l, m: notes.append(m)).run_once()
    row = _row(cshub.db, aid)
    assert row["state"] == "failed" and row["error"] == alerts.NO_DEVICES and notes == []
    assert _devices(cshub.db, aid) == {str(one): "gone"}


def test_a_failing_device_is_retried_alone_then_named_once(cshub):
    one, two = _add(cshub.db, 1, label="Front desk"), _add(cshub.db, 2)
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    d = Deliveries()
    d.answers[one] = DOWN
    notes = []
    s = alerts.Sender(cshub.db, deliver=d, notifier=lambda l, m: notes.append((l, m)))
    t = utcnow() + timedelta(seconds=1)
    for n, gap in enumerate((timedelta(seconds=30), timedelta(minutes=2),
                             timedelta(minutes=10), timedelta(minutes=30)), start=1):
        s.run_once(now=t)
        row = _row(cshub.db, aid)
        assert row["state"] == "pending" and row["tries"] == n
        assert row["error"] == DOWN.error
        assert cs_status.parse_iso(row["next_try_at"]) == t + gap
        assert _devices(cshub.db, aid) == {str(one): "retry", str(two): "sent"}
        s.run_once(now=t + gap - timedelta(seconds=1))         # not due yet
        t = t + gap
    s.run_once(now=t)
    assert [c[0] for c in d.calls].count(two) == 1             # never sent twice
    assert [c[0] for c in d.calls].count(one) == 5
    row = _row(cshub.db, aid)
    assert row["state"] == "sent"                              # one device got it
    assert _devices(cshub.db, aid) == {str(one): "failed", str(two): "sent"}
    assert len(notes) == 1 and notes[0][0] == "error" and "Front desk" in notes[0][1]
    v = {x["id"]: x for x in push_devices.list_all(db=cshub.db)}
    assert v[one]["last_error"] == DOWN.error and v[one]["fails"] == 5
    s.run_once(now=t + timedelta(hours=2))
    assert len(notes) == 1


def test_when_no_device_gets_it_the_row_fails_with_one_notification(cshub):
    _add(cshub.db)
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    notes = []
    s = alerts.Sender(cshub.db, deliver=Deliveries(default=DOWN),
                      notifier=lambda l, m: notes.append((l, m)))
    t = utcnow() + timedelta(seconds=1)
    for gap in (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=10),
                timedelta(minutes=30), timedelta(0)):
        s.run_once(now=t)
        t = t + gap
    row = _row(cshub.db, aid)
    assert row["state"] == "failed" and row["error"] == DOWN.error and row["tries"] == 5
    assert len(notes) == 1 and "could not be sent" in notes[0][1]


def test_a_device_added_after_the_first_try_waits_for_the_next_alert(cshub):
    one = _add(cshub.db, 1)
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    d = Deliveries(default=DOWN)
    s = alerts.Sender(cshub.db, deliver=d)
    t = utcnow() + timedelta(seconds=1)
    s.run_once(now=t)
    two = _add(cshub.db, 2)
    d.default = OK
    s.run_once(now=t + timedelta(seconds=30))
    assert _devices(cshub.db, aid) == {str(one): "sent"}
    assert two not in [c[0] for c in d.calls]


def test_a_device_down_in_a_pass_is_not_tried_again_in_that_pass(cshub):
    """One pass is bounded: a device whose push service failed is skipped for
    the rest of the pass (its other alerts wait for their retry)."""
    one = _add(cshub.db)
    a = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    b = alerts.enqueue("gc2", "sequence-finished", {"instrument": "GC-2"}, db=cshub.db)
    d = Deliveries(default=DOWN)
    alerts.Sender(cshub.db, deliver=d).run_once(now=utcnow() + timedelta(seconds=1))
    assert [c[0] for c in d.calls] == [one]
    for aid in (a, b):
        row = _row(cshub.db, aid)
        assert row["state"] == "pending" and row["tries"] == 1
        assert _devices(cshub.db, aid) == {str(one): "retry"}


def test_a_device_removed_while_waiting_is_dropped(cshub):
    one, two = _add(cshub.db, 1), _add(cshub.db, 2)
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    d = Deliveries()
    d.answers[one] = DOWN
    s = alerts.Sender(cshub.db, deliver=d)
    t = utcnow() + timedelta(seconds=1)
    s.run_once(now=t)
    push_devices.remove(one, by="Admin", db=cshub.db)
    s.run_once(now=t + timedelta(seconds=30))
    assert _row(cshub.db, aid)["state"] == "sent"
    assert _devices(cshub.db, aid) == {str(one): "gone", str(two): "sent"}


def test_a_stop_mid_row_never_resends_to_a_device_that_got_it(cshub):
    """Review (v9.3): each device's outcome is saved right after its delivery,
    so a row resumed after the hub stopped mid-row goes only to the devices
    that had not got it."""
    one, two = _add(cshub.db, 1), _add(cshub.db, 2)
    aid = alerts.enqueue("gc2", "qc-failed", {"instrument": "GC-2"}, dedupe_key="qc-failed:1",
                         db=cshub.db)
    d = Deliveries()

    def stopped(sub):
        raise SystemExit("the hub stopped mid-row")
    d.answers[two] = stopped
    with pytest.raises(SystemExit):
        alerts.Sender(cshub.db, deliver=d).run_once()
    assert _devices(cshub.db, aid) == {str(one): "sent", str(two): "retry"}
    assert _row(cshub.db, aid)["state"] == "pending"
    d.answers.pop(two)
    assert alerts.Sender(cshub.db, deliver=d).run_once() == 1
    assert [c[0] for c in d.calls] == [one, two, two]           # one got it once
    assert _devices(cshub.db, aid) == {str(one): "sent", str(two): "sent"}


def test_the_thread_starts_and_stops(cshub):
    s = alerts.Sender(cshub.db, deliver=Deliveries())
    s.start(interval=0.05)
    assert s.is_alive()
    s.stop(timeout=2)
    time.sleep(0.1)
    assert not s.is_alive()


def test_a_stop_ends_the_pass_between_rows(cshub):
    _add(cshub.db)
    for _ in range(3):
        alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    calls = []

    def deliver(sub, message, **kw):
        calls.append(1)
        s._stop.set()
        return OK
    s = alerts.Sender(cshub.db, deliver=deliver)
    s.run_once(now=utcnow() + timedelta(seconds=1))
    assert len(calls) == 1


def test_two_senders_never_send_an_alert_twice(cshub):
    _add(cshub.db)
    ids = [alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db) for _ in range(3)]
    sent = []

    def slow(sub, message, **kw):
        time.sleep(0.05)
        sent.append(message["tag"])
        return OK
    one, two = alerts.Sender(cshub.db, deliver=slow), alerts.Sender(cshub.db, deliver=slow)
    later = utcnow() + timedelta(seconds=1)
    threads = [threading.Thread(target=s.run_once, args=(later,)) for s in (one, two)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(sent) == sorted(f"gc:alert-{i}" for i in ids)
    one.start(interval=0.05)
    two.start(interval=0.05)
    try:
        assert one.is_alive() and not two.is_alive()          # one per data folder
    finally:
        one.stop(timeout=2)
        two.stop(timeout=2)


def test_the_loop_survives_a_failed_pass(cshub):
    s = alerts.Sender(cshub.db, deliver=Deliveries())
    calls = []

    def flaky(now=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the store is gone for a moment")
        return 0
    s.run_once = flaky
    s.start(interval=0.02)
    try:
        deadline = time.monotonic() + 5
        while len(calls) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        s.stop(timeout=2)
    assert len(calls) >= 3


def test_the_default_deliver_is_web_push(cshub):
    assert alerts.Sender(cshub.db).deliver is push.deliver
