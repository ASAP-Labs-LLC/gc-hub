"""v9.3 (spec §26 "Devices"): the devices with alerts on. Each push
subscription is stored with the signed-in name, a short label (browser and
OS from the user agent, editable), when it was added, its last delivery and
its last error. A person sees and changes their own devices; an admin sees
and removes any. The endpoint and keys never leave the store."""
from __future__ import annotations

import json

import pytest

pytest.importorskip("http_ece")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

import push  # noqa: E402
import push_devices as pd  # noqa: E402
import store  # noqa: E402
from cs_status import BadRequest, NotFound, Refused  # noqa: E402

NOW = "2026-12-04T10:00:00.000000+00:00"
LATER = "2026-12-04T10:05:00.000000+00:00"
CHROME_WIN = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")


def _keys():
    k = ec.generate_private_key(ec.SECP256R1())
    pub = k.public_key().public_bytes(serialization.Encoding.X962,
                                      serialization.PublicFormat.UncompressedPoint)
    return {"p256dh": push.b64url(pub), "auth": push.b64url(b"0123456789abcdef")}


def _sub(n=1, host="fcm.googleapis.com"):
    return {"endpoint": f"https://{host}/fcm/send/device-{n}", "keys": _keys()}


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "gc.db"
    store.migrate(path)
    return path


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Send test's limits run on a clock the test moves."""
    c = Clock()
    monkeypatch.setattr(pd, "LIMITER", pd.TestLimiter(clock=c))
    return c


def _add(db, n=1, user="Ryan C", ua=CHROME_WIN, **extra):
    return pd.subscribe(dict(_sub(n), **extra), user=user, user_agent=ua, db=db, now=NOW)


# ── labels ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ua,label", [
    (CHROME_WIN, "Chrome on Windows"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.2903.70", "Edge on Windows"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/131.0.0.0 Safari/537.36", "Chrome on Mac"),
    ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/131.0.0.0 Mobile Safari/537.36", "Chrome on Android"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like "
     "Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "Safari on iPhone"),
    ("Mozilla/5.0 (iPad; CPU OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
     "Version/18.1 Mobile/15E148 Safari/604.1", "Safari on iPad"),
    ("Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0", "Firefox on Linux"),
    ("", "This device"), (None, "This device"), ("curl/8.0", "This device")])
def test_a_label_from_the_user_agent(ua, label):
    assert pd.label_from_ua(ua) == label


# ── subscribe ───────────────────────────────────────────────────────────────

def test_subscribe_stores_the_device_and_shows_no_secrets(db):
    d = _add(db)
    assert d["label"] == "Chrome on Windows" and d["user_name"] == "Ryan C"
    assert d["created_at"] and d["last_ok_at"] is None and d["last_error"] is None
    assert d["service"] == "Google (Chrome)" and len(d["endpoint_key"]) == 16
    text = json.dumps(d)
    assert "device-1" not in text and "fcm/send" not in text
    with store.connection(db) as conn:
        row = conn.execute("SELECT * FROM push_subscriptions").fetchone()
    assert row["endpoint"] == "https://fcm.googleapis.com/fcm/send/device-1"
    assert row["user_agent"] == CHROME_WIN
    assert d["endpoint_key"] == pd.endpoint_key(row["endpoint"])


def test_subscribing_again_updates_the_same_device(db):
    first = _add(db, label="Lab laptop")
    second = pd.subscribe(_sub(1), user="Ryan C", user_agent=CHROME_WIN, db=db, now=LATER)
    assert second["id"] == first["id"] and second["label"] == "Lab laptop"
    assert len(pd.list_for("Ryan C", db=db)) == 1


def test_another_person_takes_a_device_over_only_when_asked(db):
    """Review (v9.3, a shared PC): the page confirms, naming the owner, and
    sends ``take_over``; without it the hub refuses, naming the owner."""
    first = _add(db)
    with pytest.raises(Refused) as exc:
        _add(db, user="Sam P")
    assert exc.value.reason == "owned" and "Ryan C" in exc.value.message
    assert pd.list_for("Ryan C", db=db)[0]["id"] == first["id"]
    again = _add(db, user="Sam P", take_over=True)
    assert again["id"] == first["id"] and again["user_name"] == "Sam P"
    assert pd.list_for("Ryan C", db=db) == [] and len(pd.list_for("Sam P", db=db)) == 1
    assert _add(db, user="Sam P")["id"] == first["id"]          # your own again: no question
    with pytest.raises(BadRequest):
        _add(db, user="Ryan C", take_over="yes")


def test_here_says_whether_this_browser_is_on_and_whose_it_is(db):
    d = _add(db)
    key = d["endpoint_key"]
    mine = pd.here(key, user="Ryan C", db=db)
    assert mine["on"] is True and mine["mine"] is True and mine["id"] == d["id"]
    assert mine["user_name"] == "Ryan C" and mine["label"] == "Chrome on Windows"
    other = pd.here(key, user="Sam P", db=db)
    assert other["on"] is True and other["mine"] is False and other["id"] is None
    assert other["user_name"] == "Ryan C"
    assert "endpoint" not in json.dumps(other) and "p256dh" not in json.dumps(other)
    assert pd.here("0" * 16, user="Ryan C", db=db) is None
    for bad in ("", "xyz", "0" * 15, "0" * 17, "G" * 16, None, 5):
        with pytest.raises(BadRequest):
            pd.here(bad, user="Ryan C", db=db)


@pytest.mark.parametrize("body", [
    None, [], {}, {"endpoint": "https://fcm.googleapis.com/x"},
    {"endpoint": "http://fcm.googleapis.com/x", "keys": _keys()},
    {"endpoint": "https://10.0.0.5/x", "keys": _keys()},
    {"endpoint": "https://fcm.googleapis.com/x", "keys": {"p256dh": "AAAA", "auth": "x"}},
    {"endpoint": "https://fcm.googleapis.com/x", "keys": dict(_keys(), auth="AAAA")},
    {"endpoint": "https://fcm.googleapis.com/x", "keys": _keys(), "label": 5},
    {"endpoint": "https://fcm.googleapis.com/x", "keys": _keys(), "nonsense": 1}])
def test_a_bad_subscription_is_refused(db, body):
    with pytest.raises(BadRequest):
        pd.subscribe(body, user="Ryan C", user_agent=CHROME_WIN, db=db, now=NOW)
    assert pd.list_all(db=db) == []


def test_expiration_time_from_the_browser_is_accepted(db):
    d = pd.subscribe(dict(_sub(1), expirationTime=None), user="Ryan C", user_agent="",
                     db=db, now=NOW)
    assert d["label"] == "This device"


def test_at_most_ten_devices_a_person(db):
    for n in range(pd.MAX_PER_PERSON):
        _add(db, n)
    with pytest.raises(Refused) as exc:
        _add(db, 99)
    assert exc.value.reason == "too-many-devices"
    _add(db, 3)                                   # the same device again is fine
    _add(db, 99, user="Sam P")                    # someone else's is fine


# ── labels, removal, lists ──────────────────────────────────────────────────

def test_rename_own_device_only(db):
    d = _add(db)
    assert pd.rename({"id": d["id"], "label": "  Front desk PC  "}, user="Ryan C",
                     db=db)["label"] == "Front desk PC"
    with pytest.raises(NotFound):
        pd.rename({"id": d["id"], "label": "Mine now"}, user="Sam P", db=db)
    for bad in ("", "   ", "x" * 41, "tab\there", 7, None):
        with pytest.raises(BadRequest):
            pd.rename({"id": d["id"], "label": bad}, user="Ryan C", db=db)


def test_unsubscribe_by_endpoint_or_own_id(db):
    a, b = _add(db, 1), _add(db, 2)
    assert pd.unsubscribe({"endpoint": _sub(1)["endpoint"]}, user="Sam P", db=db) == {"removed": True}
    with pytest.raises(NotFound):
        pd.unsubscribe({"id": b["id"]}, user="Sam P", db=db)        # not theirs
    assert pd.unsubscribe({"id": b["id"]}, user="Ryan C", db=db) == {"removed": True}
    assert pd.unsubscribe({"endpoint": _sub(1)["endpoint"]}, user="Ryan C",
                          db=db) == {"removed": False}
    assert a["id"] != b["id"] and pd.list_all(db=db) == []


def test_lists_newest_first_and_admin_remove(db):
    a = _add(db, 1)
    b = pd.subscribe(_sub(2), user="Sam P", user_agent=CHROME_WIN, db=db, now=LATER)
    assert [d["id"] for d in pd.list_all(db=db)] == [b["id"], a["id"]]
    assert [d["id"] for d in pd.list_for("Ryan C", db=db)] == [a["id"]]
    assert pd.remove(b["id"], by="Admin (10.0.0.5)", db=db) == {"removed": True}
    assert pd.remove(b["id"], by="Admin (10.0.0.5)", db=db) == {"removed": False}


# ── results on the device ───────────────────────────────────────────────────

def test_results_are_recorded_on_the_device(db):
    d = _add(db)
    pd.record(d["id"], push.Outcome("failed", 500, "the push service answered HTTP 500"),
              at=NOW, db=db)
    v = pd.list_for("Ryan C", db=db)[0]
    assert (v["last_error"], v["last_error_at"], v["fails"]) == (
        "the push service answered HTTP 500", NOW, 1)
    pd.record(d["id"], push.Outcome("ok", 201, None), at=LATER, db=db)
    v = pd.list_for("Ryan C", db=db)[0]
    assert v["last_ok_at"] == LATER and v["fails"] == 0
    assert v["last_error"] == "the push service answered HTTP 500"    # kept, with its time
    assert v["test_ok_at"] is None
    pd.record(d["id"], push.Outcome("ok", 201, None), at=LATER, db=db, test=True)
    assert pd.list_for("Ryan C", db=db)[0]["test_ok_at"] == LATER
    pd.record(d["id"], push.Outcome("gone", 410, "the push service no longer knows this device"),
              at=LATER, db=db)
    assert pd.list_all(db=db) == []


def test_ready_needs_a_device_a_test_reached(db):
    assert pd.ready(db=db) is False
    d = _add(db)
    assert pd.ready(db=db) is False
    pd.record(d["id"], push.Outcome("ok", 201, None), at=NOW, db=db)
    assert pd.ready(db=db) is False                  # an alert, not a test
    pd.record(d["id"], push.Outcome("ok", 201, None), at=NOW, db=db, test=True)
    assert pd.ready(db=db) is True
    pd.unsubscribe({"id": d["id"]}, user="Ryan C", db=db)
    assert pd.ready(db=db) is False


# ── the test push ───────────────────────────────────────────────────────────

def test_send_test_to_own_device(db):
    d = _add(db)
    sent = []

    def deliver(sub, message, **kw):
        sent.append((sub["endpoint"], message, kw["urgency"], kw["ttl"]))
        return push.Outcome("ok", 201, None)
    out = pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW, deliver=deliver)
    assert out == {"ok": True, "sent_at": NOW, "device": pd.list_for("Ryan C", db=db)[0]}
    ((endpoint, message, urgency, ttl),) = sent
    assert endpoint == _sub(1)["endpoint"] and urgency == "normal" and ttl == pd.TEST_TTL
    assert set(message) == {"title", "body", "tag", "url", "urgent"}
    assert message["url"] == "/settings#alerts" and message["urgent"] is False
    assert pd.ready(db=db) is True


def test_send_test_says_why_it_failed(db, clock):
    d = _add(db)
    out = pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW,
                       deliver=lambda *a, **k: push.Outcome("failed", None, "the push service "
                                                            "could not be reached"))
    assert out["ok"] is False and out["error"] == "the push service could not be reached"
    assert pd.ready(db=db) is False
    clock.t += 15
    out = pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW,
                       deliver=lambda *a, **k: push.Outcome("gone", 410, "gone"))
    assert out == {"ok": False, "gone": True, "error": pd.GONE_TEXT}
    assert pd.list_all(db=db) == []
    # the advice works: the page shows Off, and turning on makes a fresh subscription
    assert pd.GONE_TEXT == ("This device's alert subscription had ended, so the hub removed it. "
                            "Turn alerts on again here: that makes a fresh one.")


def test_send_test_only_to_own_device(db):
    d = _add(db)
    with pytest.raises(NotFound):
        pd.send_test({"id": d["id"]}, user="Sam P", db=db, now=NOW,
                     deliver=lambda *a, **k: pytest.fail("sent"))


def test_send_test_once_per_device_per_15_s_and_10_a_person_per_hour(db, clock):
    """Review (v9.3): Send test is rate-limited; every try counts, sent or not."""
    d = _add(db)
    ok = lambda *a, **k: push.Outcome("ok", 201, None)  # noqa: E731
    assert pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)["ok"] is True
    clock.t += 5
    with pytest.raises(pd.TooSoon) as exc:
        pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW,
                     deliver=lambda *a, **k: pytest.fail("sent"))
    assert exc.value.retry_after == 10
    assert str(exc.value) == "Wait 10 s before sending this device another test."
    clock.t += 10
    for _ in range(9):                                       # 10 in all within the hour
        assert pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)["ok"]
        clock.t += 15
    with pytest.raises(pd.TooSoon) as exc:
        pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW,
                     deliver=lambda *a, **k: pytest.fail("sent"))
    assert exc.value.retry_after == 3600 - 150
    assert str(exc.value) == ("You sent 10 tests in the last hour: wait 58 min before the "
                              "next one.")
    other = _add(db, 2, user="Sam P")                        # someone else is not held back
    assert pd.send_test({"id": other["id"]}, user="Sam P", db=db, now=NOW, deliver=ok)["ok"]
    clock.t += 3600 - 150
    assert pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)["ok"]


# ── review: the message fits one push message, by bytes ─────────────────────

def _size(msg):
    return len(json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def test_a_long_body_is_cut_by_bytes_to_fit_one_push_message():
    short = pd.message("GC-2: QC failed", "Held before vial 13.", tag="gc:qc-failed:1",
                       url="/instruments/gc2/run", urgent=True)
    assert short["body"] == "Held before vial 13."
    capped = pd.message("GC-2: QC failed", "é" * 3000 + "end", tag="gc:x", url="/", urgent=False)
    assert capped["body"] == "é" * 1500 + "…"                  # at most 1,500 characters
    long = pd.message("GC-2: QC failed", "𝄞" * 1400 + "end", tag="gc:x", url="/", urgent=False)
    assert _size(long) <= push.MAX_PLAINTEXT and long["body"].endswith("…")   # 4 bytes each
    assert long["body"].startswith("𝄞" * 100) and "end" not in long["body"]
    assert _size(long) > push.MAX_PLAINTEXT - 8                 # cut no more than it must
    assert len(pd.message("T" * 500, "", tag="t", url="/", urgent=False)["title"]) == 200
    assert len(pd.message("t", "", tag="g" * 500, url="/", urgent=False)["tag"]) == 120


@pytest.mark.parametrize("url,path", [
    ("/instruments/gc2/run", "/instruments/gc2/run"), ("/vetting", "/vetting"),
    ("/settings#alerts", "/settings#alerts"), ("/", "/"),
    ("//evil.example/x", "/"), ("/\\evil.example", "/"), ("https://evil.example/", "/"),
    ("javascript:alert(1)", "/"), ("", "/"), ("instruments/gc2/run", "/"), (None, "/")])
def test_a_message_opens_only_a_hub_path(url, path):
    """Review (v9.3): ``//host`` (and ``/\\host``) would open another site."""
    assert pd.message("t", "b", tag="g", url=url, urgent=False)["url"] == path


def test_the_test_limit_follows_the_device_not_its_row_id(db, clock):
    """Re-review: SQLite reuses a removed row's id, so after Off then On a
    different device could inherit the wait; the limit is keyed on the
    device's endpoint key."""
    ok = lambda *a, **k: push.Outcome("ok", 201, None)  # noqa: E731
    first = _add(db, 1)
    assert pd.send_test({"id": first["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)["ok"]
    pd.unsubscribe({"id": first["id"]}, user="Ryan C", db=db)
    second = _add(db, 2)                                      # another browser
    assert second["id"] == first["id"]                        # the same row id, reused
    assert pd.send_test({"id": second["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)["ok"]
    pd.unsubscribe({"id": second["id"]}, user="Ryan C", db=db)
    again = _add(db, 2)                                       # the same browser, on again
    with pytest.raises(pd.TooSoon):
        pd.send_test({"id": again["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)


@pytest.mark.parametrize("value,wait", [(None, 15), ("2", 2), ("0", 0), ("60", 15), ("-5", 15),
                                        ("junk", 15), ("2.5", 15), ("", 15)])
def test_tests_may_shorten_the_device_interval_never_lengthen_it(db, clock, monkeypatch, value, wait):
    """GC_PUSH_TEST_INTERVAL_S (read at each try): a whole number of seconds
    up to the default 15; anything else is the default."""
    if value is None:
        monkeypatch.delenv("GC_PUSH_TEST_INTERVAL_S", raising=False)
    else:
        monkeypatch.setenv("GC_PUSH_TEST_INTERVAL_S", value)
    assert pd.TestLimiter.device_interval() == wait
    ok = lambda *a, **k: push.Outcome("ok", 201, None)  # noqa: E731
    d = _add(db)
    pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)
    if wait:
        clock.t += wait - 1
        with pytest.raises(pd.TooSoon):
            pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)
        clock.t += 1
    assert pd.send_test({"id": d["id"]}, user="Ryan C", db=db, now=NOW, deliver=ok)["ok"]
