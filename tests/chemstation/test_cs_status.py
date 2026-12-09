"""Contract §5 heartbeat: the chemstation block is cleaned and stored, and the
answer carries cs_config and cs_sequence. Plus the live summary, status, the
time helpers and cs_status.alert (never raises)."""
from __future__ import annotations

import hashlib
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, utcnow  # noqa: F401

flask = pytest.importorskip("flask")

import cs_status  # noqa: E402
import cs_store  # noqa: E402
import ingest_api  # noqa: E402


def test_clean_block_keeps_known_fields_only():
    raw = dict(OK_BLOCK, extra="dropped", sample="x" * 300, method_on=True,
               run={"id": 417, "state": "running", "evil": 1})
    out = cs_status.clean_block(raw)
    assert "extra" not in out
    assert out["sample"] == "x" * 200
    assert out["method_on"] is None                       # a bool is not an int here
    assert out["run"] == {"id": 417, "state": "running"}
    assert out["bridge"] == "ok" and out["control_enabled"] is True


@pytest.mark.parametrize("raw", [{"bridge": "weird"}, "ok", ["ok"], {"service": "x"}])
def test_a_bad_block_is_stored_as_dde_error(raw):
    assert cs_status.clean_block(raw) == {"bridge": "dde-error", "detail": "bad block"}


def test_no_block_is_none():
    assert cs_status.clean_block(None) is None


def test_bad_run_is_dropped():
    assert cs_status.clean_block(dict(OK_BLOCK, run={"id": "417", "state": "running"}))["run"] is None
    assert cs_status.clean_block(dict(OK_BLOCK, run={"id": 1, "state": "ended"}))["run"] is None


def test_time_helpers():
    assert cs_status.local_text("2026-12-01T09:58:27") == "2026-12-01 09:58:27"
    assert cs_status.local_text("2026-12-01T09:58:27Z") is None
    assert cs_status.local_text("nonsense") is None
    aware = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
    assert cs_status.parse_iso(cs_status.iso(aware)) == aware
    assert cs_status.to_local(aware) == aware.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    back = cs_status.agent_local_to_utc(cs_status.to_local(aware))
    assert back == aware


def test_record_block_status_and_live(cshub):
    now = utcnow()
    cs_status.record_block("gc2", cs_status.clean_block(OK_BLOCK), db=cshub.db, now=now)
    block, seen = cs_store.agent_cs.get("gc2", db=cshub.db)
    assert block["bridge"] == "ok" and seen
    st = cs_status.status("gc2", db=cshub.db, now=now + timedelta(seconds=30))
    assert st["live"] is True and st["age_s"] == 30 and st["state"] == "STANDBY"
    assert st["since"] == "2026-12-01 09:00:00"
    assert cs_status.live_summary()["gc2"]["state"] == "STANDBY"
    late = cs_status.status("gc2", db=cshub.db, now=now + timedelta(seconds=200))
    assert late["live"] is False


def test_record_block_none_changes_nothing(cshub):
    cs_status.record_block("gc2", None, db=cshub.db)
    assert cs_store.agent_cs.get("gc2", db=cshub.db) == (None, None)


def test_heartbeat_answer(cshub):
    assert cs_status.heartbeat_answer("gc2", db=cshub.db) == {"cs_config": None, "cs_sequence": None}
    cshub.save_settings("gc2", cs_instrument=2, dde_service="GC 2 Online", stuck_minutes=15)
    seq_id, ids = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank"}])
    rev = hashlib.sha1(str(ids[0]).encode()).hexdigest()[:12]
    assert cs_status.heartbeat_answer("gc2", db=cshub.db) == {
        "cs_config": {"enabled": True, "instrument": 2, "dde_service": "GC 2 Online",
                      "stuck_minutes": 15, "log_enabled": False,
                      "macro_mode": "cp", "macro_cp_guard": True,
        "macro_cmd_encoding": "utf-16-le", "macro_install_allowed": False,
        "abort_wait_s": 60},            # v9.5
        "cs_sequence": {"id": seq_id, "state": "running", "rev": rev}}  # v9.4 state; v10.4 rev


def test_cs_name(cshub):
    assert cs_status.cs_name(cs_store.cs_instrument.get("gc2", db=cshub.db)) == "GC-2"
    cshub.save_settings("gc2", cs_inst_name="Instrument 2")
    assert cs_status.cs_name(cs_store.cs_instrument.get("gc2", db=cshub.db)) == "Instrument 2"


def test_a_disabled_instrument_is_named_no_sequence(cshub):
    make_sequence(cshub.db, [{"name": "Blank", "kind": "blank"}], iid="gc3")
    assert cs_status.heartbeat_answer("gc3", db=cshub.db)["cs_sequence"] is None


def test_alert_never_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("outbox down")
    monkeypatch.setitem(sys.modules, "alerts", types.SimpleNamespace(enqueue=boom))
    assert cs_status.alert("gc2", "qc-late", {"instrument": "GC-2"}) is None
    seen = []
    monkeypatch.setitem(sys.modules, "alerts", types.SimpleNamespace(
        enqueue=lambda *a, **k: seen.append((a, k)) or 7))
    assert cs_status.alert("gc2", "qc-late", {"instrument": "GC-2"}, dedupe_key="k") == 7
    assert seen[0][0] == ("gc2", "qc-late", {"instrument": "GC-2"})
    assert seen[0][1]["dedupe_key"] == "k"


def test_refused_carries_reason():
    exc = cs_status.Refused("busy", "Another sequence is running.")
    assert exc.reason == "busy" and exc.message == "Another sequence is running."
    assert issubclass(cs_status.NotFound, LookupError)
    assert issubclass(cs_status.BadRequest, ValueError)


# ── the heartbeat route (bare Flask, ingest_api's Blueprint) ────────────────

@pytest.fixture()
def client(cshub, monkeypatch):
    monkeypatch.setattr(ingest_api, "agent_package", lambda version=None: (b"", "0" * 64))
    app = flask.Flask(__name__)
    app.register_blueprint(ingest_api.bp)
    return app.test_client()


def _hb(client, token, **extra):
    body = {"version": "v9.0.0", "state": "idle"}
    body.update(extra)
    return client.post("/api/agent/heartbeat", json=body,
                       headers={"Authorization": f"Bearer {token}"})


def test_heartbeat_without_a_block(client, cshub):
    r = _hb(client, cshub.tokens["gc2"])
    assert r.status_code == 200
    body = r.get_json()
    assert body["cs_config"] is None and body["cs_sequence"] is None
    assert "command" in body and "server_time" in body
    assert cs_store.agent_cs.get("gc2", db=cshub.db) == (None, None)


def test_heartbeat_stores_the_block_and_answers(client, cshub):
    cshub.save_settings("gc2")
    seq_id, ids = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank"}])
    rev = hashlib.sha1(str(ids[0]).encode()).hexdigest()[:12]
    r = _hb(client, cshub.tokens["gc2"], chemstation=OK_BLOCK)
    assert r.status_code == 200
    assert r.get_json()["cs_config"] == {"enabled": True, "instrument": 1, "dde_service": None,
                                         "stuck_minutes": 10, "log_enabled": False,
                                         "macro_mode": "cp", "macro_cp_guard": True,
        "macro_cmd_encoding": "utf-16-le", "macro_install_allowed": False,
        "abort_wait_s": 60}   # v9.5
    assert r.get_json()["cs_sequence"] == {"id": seq_id, "state": "running", "rev": rev}  # v10.4
    assert cs_store.agent_cs.get("gc2", db=cshub.db)[0]["acq_status"] == "STANDBY"


def test_heartbeat_with_a_bad_block_still_answers(client, cshub):
    r = _hb(client, cshub.tokens["gc2"], chemstation={"bridge": "on fire"})
    assert r.status_code == 200
    assert cs_store.agent_cs.get("gc2", db=cshub.db)[0] == {"bridge": "dde-error",
                                                            "detail": "bad block"}


def test_a_disabled_bridge_block_is_stored(client, cshub):
    r = _hb(client, cshub.tokens["gc2"], chemstation={"bridge": "disabled"})
    assert r.status_code == 200
    block = cs_store.agent_cs.get("gc2", db=cshub.db)[0]
    assert block["bridge"] == "disabled" and block["acq_status"] is None
    assert cs_status.status("gc2", db=cshub.db)["state"] == "disabled"


def test_heartbeat_survives_a_broken_status_module(client, cshub, monkeypatch):
    monkeypatch.setattr(cs_status, "heartbeat_answer", lambda *a, **k: 1 / 0)
    r = _hb(client, cshub.tokens["gc2"], chemstation=OK_BLOCK)
    assert r.status_code == 200
    assert r.get_json()["cs_sequence"] is None
