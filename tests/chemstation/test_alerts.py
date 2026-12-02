"""Spec §12: ntfy settings (the token never shown), enqueue (outbox + the
notification panel, dedupe, events turned off), no Lab IDs in the text."""
from __future__ import annotations

import json

import pytest

from lane_h_helpers import cshub  # noqa: F401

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


def test_defaults(cshub, monkeypatch):
    monkeypatch.delenv("NTFY_URL", raising=False)
    assert alerts.settings(db=cshub.db) == {
        "server": "https://ntfy.sh", "server_source": "saved", "saved_server": "https://ntfy.sh",
        "topic": None, "has_token": False,
        "events": {e: True for e in alerts.EVENT_NAMES}, "test_sent_at": None,
        "subscribe_url": None}


def test_save_generates_a_topic_and_never_shows_the_token(cshub, monkeypatch):
    monkeypatch.delenv("NTFY_URL", raising=False)
    s = alerts.save_settings({"topic": "generate", "token": "tk_secret_123", "password": "x",
                              "events": {"sequence-started": False}}, by="t", db=cshub.db)
    assert len(s["topic"]) == 24 and s["has_token"] is True
    assert "tk_secret_123" not in json.dumps(s) and "token" not in s
    assert s["subscribe_url"] == f"https://ntfy.sh/{s['topic']}"
    assert s["events"]["sequence-started"] is False and s["events"]["qc-failed"] is True
    assert alerts.save_settings({"token": None}, by="t", db=cshub.db)["has_token"] is True
    assert alerts.save_settings({"token": ""}, by="t", db=cshub.db)["has_token"] is False
    assert alerts.save_settings({"topic": ""}, by="t", db=cshub.db)["topic"] is None


@pytest.mark.parametrize("body", [
    {"server": "http://127.0.0.1:8080"}, {"server": "ntfy.sh"}, {"server": "https://ntfy.sh/x"},
    {"topic": "has space"}, {"token": "a b"}, {"events": {"nope": True}},
    {"events": {"qc-late": "yes"}}, {"colour": 1}, "x"])
def test_bad_settings_are_400(cshub, body):
    with pytest.raises(cs_status.BadRequest):
        alerts.save_settings(body, by="t", db=cshub.db)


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


def test_ready_needs_a_topic_and_a_test(cshub):
    assert alerts.ready(db=cshub.db) is False
    alerts.save_settings({"topic": "labtopic123"}, by="t", db=cshub.db)
    assert alerts.ready(db=cshub.db) is False
    alerts._save(dict(alerts._load(cshub.db), test_sent_at=store.now_iso()), cshub.db)
    assert alerts.ready(db=cshub.db) is True
    alerts.save_settings({"topic": "othertopic"}, by="t", db=cshub.db)   # a new topic needs a new test
    assert alerts.ready(db=cshub.db) is False


def test_the_server_must_be_https(cshub):
    """Lane H review: the topic is a secret, so it never travels in clear."""
    with pytest.raises(cs_status.BadRequest) as exc:
        alerts.save_settings({"server": "http://ntfy.example"}, by="t", db=cshub.db)
    assert "https" in str(exc.value)
    assert alerts.save_settings({"server": "https://ntfy.example:8443"}, by="t",
                                db=cshub.db)["saved_server"] == "https://ntfy.example:8443"
    alerts._save(dict(alerts._load(cshub.db), server="http://ntfy.example"), cshub.db)
    assert alerts.settings(db=cshub.db)["saved_server"] == alerts.DEFAULT_SERVER   # a stored http one


@pytest.mark.parametrize("change", [{"server": "https://ntfy.example"}, {"token": "tk_2"},
                                    {"token": ""}, {"topic": "othertopic"}])
def test_changing_where_alerts_go_needs_a_new_test(cshub, change):
    alerts.save_settings({"topic": "labtopic123", "token": "tk_1"}, by="t", db=cshub.db)
    alerts._save(dict(alerts._load(cshub.db), test_sent_at=store.now_iso()), cshub.db)
    assert alerts.ready(db=cshub.db) is True
    out = alerts.save_settings(change, by="t", db=cshub.db)
    assert out["test_sent_at"] is None and alerts.ready(db=cshub.db) is False


def test_an_unchanged_save_keeps_the_test(cshub):
    alerts.save_settings({"topic": "labtopic123", "token": "tk_1"}, by="t", db=cshub.db)
    alerts._save(dict(alerts._load(cshub.db), test_sent_at=store.now_iso()), cshub.db)
    alerts.save_settings({"topic": "labtopic123", "token": None, "server": "https://ntfy.sh",
                          "events": {"qc-late": True}}, by="t", db=cshub.db)
    assert alerts.ready(db=cshub.db) is True


def test_ntfy_url_overrides_the_server(cshub, monkeypatch):
    """NTFY_URL (like LEM_URL) wins, so tests never reach ntfy.sh."""
    import os
    assert os.environ.get("NTFY_URL", "").startswith("http://127.0.0.1")   # conftest points it away
    assert alerts.target_server(alerts._load(cshub.db)) == os.environ["NTFY_URL"]
    monkeypatch.setenv("NTFY_URL", "http://127.0.0.1:9")
    assert alerts.target_server(alerts._load(cshub.db)) == "http://127.0.0.1:9"
    monkeypatch.setenv("NTFY_URL", "not a url")
    assert alerts.target_server(alerts._load(cshub.db)) == alerts.DEFAULT_SERVER


@pytest.mark.parametrize("value,used", [
    ("http://127.0.0.1:9", True), ("http://localhost:8080", True), ("http://127.1.2.3", True),
    ("https://ntfy.example", True), ("http://ntfy.example", False), ("http://10.0.0.5:80", False),
    ("http://169.254.1.1", False), ("ftp://127.0.0.1", False)])
def test_ntfy_url_must_be_https_unless_this_machine(cshub, monkeypatch, value, used):
    """Lane H re-review: NTFY_URL over plain http only to this machine (a test
    stub); anything else in clear text is ignored (the saved server is used)."""
    monkeypatch.setenv("NTFY_URL", value)
    conf = alerts._load(cshub.db)
    assert alerts.target_server(conf) == (value if used else conf["server"])


def test_the_settings_say_which_server_is_used(cshub, monkeypatch):
    alerts.save_settings({"topic": "labtopic123", "server": "https://ntfy.example"}, by="t",
                         db=cshub.db)
    monkeypatch.setenv("NTFY_URL", "http://127.0.0.1:9")
    s = alerts.settings(db=cshub.db)
    assert (s["server"], s["server_source"], s["saved_server"]) == \
        ("http://127.0.0.1:9", "NTFY_URL", "https://ntfy.example")
    assert s["subscribe_url"] == "http://127.0.0.1:9/labtopic123"
    monkeypatch.delenv("NTFY_URL")
    s = alerts.settings(db=cshub.db)
    assert (s["server"], s["server_source"]) == ("https://ntfy.example", "saved")


def test_deploy_documents_ntfy_url():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent.parent / "DEPLOY.md").read_text(encoding="utf-8")
    at = text.index("`LEM_URL`")
    assert "`NTFY_URL`" in text[at - 2000:at + 2000]
