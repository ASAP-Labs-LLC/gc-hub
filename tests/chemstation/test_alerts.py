"""Spec §12 / §26 (v9.3): which alerts are on (``alerts_events``, copied once
from v9.0–v9.2's ``alerts_ntfy``, which is left untouched for a rollback),
enqueue (outbox + the notification panel, dedupe, events turned off), no Lab
IDs in the text, and ``ready`` (run setup item 6) from the devices."""
from __future__ import annotations

import json

import pytest

from lane_h_helpers import cshub, device  # noqa: F401

import alerts
import cs_status
import store


def _row(db, aid):
    with store.connection(db) as conn:
        return dict(conn.execute("SELECT * FROM alert_outbox WHERE id=?", (aid,)).fetchone())


@pytest.fixture()
def notes(monkeypatch):
    seen = []
    monkeypatch.setattr(alerts, "_notify", lambda level, msg: seen.append((level, msg)))
    return seen


def test_defaults(cshub):
    assert alerts.settings(db=cshub.db) == {
        "events": {e: True for e in alerts.EVENT_NAMES}, "devices": 0, "ready": False}


def test_save_changes_only_the_switches(cshub):
    s = alerts.save_settings({"events": {"sequence-started": False}, "password": "x"}, by="t",
                             db=cshub.db)
    assert s["events"]["sequence-started"] is False and s["events"]["qc-failed"] is True
    assert json.loads(store.settings_kv.get(alerts.EVENTS_KEY, db=cshub.db))[
        "sequence-started"] is False


@pytest.mark.parametrize("body", [
    {"server": "https://ntfy.sh"}, {"topic": "generate"}, {"token": "x"},
    {"events": {"nope": True}}, {"events": {"qc-late": "yes"}}, {"events": []}, {"colour": 1}, "x"])
def test_bad_settings_are_400(cshub, body):
    with pytest.raises(cs_status.BadRequest):
        alerts.save_settings(body, by="t", db=cshub.db)


# an old row in a form no rewrite would produce (compact, keys unsorted): any rewrite shows
OLD_ROW = ('{"topic":"t0pic","server":"https://ntfy.sh","token":"tk_1",'
           '"events":{"sequence-started":false,"qc-late":false},"test_sent_at":null}')


def _raw(db, key):
    with store.connection(db) as conn:
        r = conn.execute("SELECT value, typeof(value) FROM settings_kv WHERE key=?", (key,)).fetchone()
    return None if r is None else tuple(r)


def test_the_first_copy_leaves_the_ntfy_row_byte_identical(cshub):
    """Review (v9.3): the copy reads ``alerts_ntfy`` and never writes it, not
    even to the same JSON: a rollback to v9.2 finds it exactly as it was."""
    store.settings_kv.set(alerts.LEGACY_KEY, OLD_ROW, db=cshub.db)
    before = _raw(cshub.db, alerts.LEGACY_KEY)
    assert before == (OLD_ROW, "text")
    ev = alerts.settings(db=cshub.db)["events"]                      # the first copy
    assert ev["sequence-started"] is False and ev["qc-late"] is False and ev["qc-failed"] is True
    assert json.loads(store.settings_kv.get(alerts.EVENTS_KEY, db=cshub.db)) == ev
    assert _raw(cshub.db, alerts.LEGACY_KEY) == before
    alerts.save_settings({"events": {"qc-late": True}}, by="t", db=cshub.db)
    alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    assert _raw(cshub.db, alerts.LEGACY_KEY) == before


def test_the_switches_are_copied_only_once(cshub):
    store.settings_kv.set(alerts.LEGACY_KEY, OLD_ROW, db=cshub.db)
    assert alerts.settings(db=cshub.db)["events"]["qc-late"] is False
    # a later change to the old row (a rollback's) is not followed
    store.settings_kv.set(alerts.LEGACY_KEY, json.dumps({"events": {}}), db=cshub.db)
    assert alerts.settings(db=cshub.db)["events"]["qc-late"] is False


def test_an_unreadable_old_row_gives_every_switch_on(cshub):
    store.settings_kv.set(alerts.LEGACY_KEY, "not json", db=cshub.db)
    assert alerts.settings(db=cshub.db)["events"] == {e: True for e in alerts.EVENT_NAMES}


def test_enqueue_fills_the_outbox_and_the_panel(cshub, notes):
    aid = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2", "minutes": 20}, db=cshub.db)
    row = _row(cshub.db, aid)
    assert row["state"] == "pending" and row["priority"] == "urgent" and row["event"] == "qc-late"
    assert row["click"] == "https://gc.asaplabs.net/instruments/gc2/run"
    assert notes and notes[0][0] == "warning" and row["title"] in notes[0][1]


def test_dedupe_sends_once(cshub, notes):
    first = alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, dedupe_key="qc-late:9",
                           db=cshub.db)
    assert first is not None
    assert alerts.enqueue("gc2", "qc-late", {"instrument": "GC-2"}, dedupe_key="qc-late:9",
                          db=cshub.db) is None
    with store.connection(cshub.db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0] == 1
    assert len(notes) == 1


def test_an_event_turned_off_is_recorded_not_sent(cshub, notes):
    alerts.save_settings({"events": {"sequence-started": False}}, by="t", db=cshub.db)
    aid = alerts.enqueue("gc2", "sequence-started", {"instrument": "GC-2", "runs": 4}, db=cshub.db)
    row = _row(cshub.db, aid)
    assert row["state"] == "failed" and "turned off" in row["error"]
    assert notes and notes[0][0] == "info"


def test_no_lab_id_or_customer_reaches_the_outbox(cshub, notes):
    aid = alerts.enqueue("gc2", "qc-failed", {
        "instrument": "GC-2", "cut": "90%", "value": 329.1, "low": 331.5, "high": 338.3,
        "vial": 13, "lab_id": "26-1183", "customer": "Acme Fuels", "name": "26-1183"},
        db=cshub.db)
    row = _row(cshub.db, aid)
    text = row["title"] + row["body"] + "".join(m for _l, m in notes)
    assert "26-1183" not in text and "Acme" not in text


def test_cs_status_alert_reaches_the_outbox(cshub, notes):
    aid = cs_status.alert("gc2", "qc-late", {"instrument": "GC-2"}, db=cshub.db)
    assert aid is not None and _row(cshub.db, aid)["event"] == "qc-late"


def test_ready_needs_a_device_a_test_reached(cshub):
    pytest.importorskip("http_ece")
    import push
    import push_devices
    assert alerts.ready(db=cshub.db) is False
    d = push_devices.subscribe(device(1), user="Ryan C", user_agent="", db=cshub.db)
    assert alerts.settings(db=cshub.db)["devices"] == 1 and alerts.ready(db=cshub.db) is False
    push_devices.record(d["id"], push.Outcome("ok", 201, None), at=store.now_iso(), db=cshub.db,
                        test=True)
    assert alerts.ready(db=cshub.db) is True and alerts.settings(db=cshub.db)["ready"] is True


def test_ntfy_is_gone():
    """v9.3 (spec §26): no ntfy server, topic, token, sender or NTFY_URL."""
    for name in ("post_ntfy", "target_server", "send_test", "DEFAULT_SERVER", "ENV_VAR",
                 "TOPIC_RE", "NOT_SET_UP"):
        assert not hasattr(alerts, name), name
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent.parent
    for rel in ("alerts.py", "sequences_api.py", "static/js/alerts_settings.js",
                "templates/settings.html", "tests/conftest.py", "tests/bootapp.py"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "NTFY_URL" not in text, rel
        if rel.startswith(("static", "templates")):
            assert "ntfy" not in text.lower(), rel
