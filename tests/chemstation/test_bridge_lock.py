"""v9.0.1: the bridge lock (``cs_rules.BRIDGE_LOCKED``). Reading ChemStation
over DDE crashed it on GC-2 during phase 0 (2026-12-03), so the hub refuses
to turn the bridge on or name a DDE service, never sends an agent
``enabled: True`` or a service (whatever a row saved before the upgrade
says), and run setup item 1 stays open with the reason.

``cshub`` lifts the lock for the lane H tests (they cover the remote-control
path for when it is unlocked); every test here puts it back."""
from __future__ import annotations

import json

import pytest

from lane_h_helpers import OK_BLOCK, cshub, set_admin_password, utcnow  # noqa: F401

import cs_rules
import cs_settings
import cs_status
import run_setup
import run_setup_rules
import store

TEXT = ("Locked: reading ChemStation over DDE crashed it on GC-2 during phase 0 (Dec 3). "
        "The bridge stays off until a safe way to read it is confirmed at the PC.")


@pytest.fixture()
def locked(monkeypatch):
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)


@pytest.fixture()
def locked_hub(cshub, monkeypatch):
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    return cshub


def _raw_row(db, iid: str, **over) -> None:
    """Write the cs_settings column as-is (a row saved before v9.0.1)."""
    row = dict(cs_settings.DEFAULTS, **over)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            conn.execute("UPDATE instruments SET cs_settings=? WHERE id=?", (json.dumps(row), iid))


def test_the_lock_ships_on_with_its_reason():
    assert cs_rules.BRIDGE_LOCKED is True
    assert cs_rules.BRIDGE_LOCKED_TEXT == TEXT


# ── cs_settings: what an admin can save, what a stored row reads as ─────────
def test_turning_the_bridge_on_is_refused(locked):
    with pytest.raises(cs_settings.CsSettingsError) as exc:
        cs_settings.clean({"bridge_enabled": True})
    assert (exc.value.field, exc.value.message) == ("bridge_enabled", TEXT)


@pytest.mark.parametrize("name", ["HPCORE", "hpcore23360", "GC 2 Online"])
def test_naming_a_dde_service_is_refused(locked, name):
    with pytest.raises(cs_settings.CsSettingsError) as exc:
        cs_settings.clean({"dde_service": name})
    assert (exc.value.field, exc.value.message) == ("dde_service", TEXT)


def test_off_and_every_other_setting_still_save(locked):
    out = cs_settings.clean({"bridge_enabled": False, "dde_service": "  ", "tray_size": 60,
                             "cal_vial": 60, "cal_name": "CAL 1"})
    assert out["bridge_enabled"] is False and out["dde_service"] is None
    assert (out["tray_size"], out["cal_vial"], out["cal_name"]) == (60, 60, "CAL 1")
    assert cs_settings.clean({"dde_service": None})["dde_service"] is None


def test_a_row_saved_on_before_the_upgrade_reads_off(locked):
    text = json.dumps({"bridge_enabled": True, "dde_service": "HPCORE", "tray_size": 60,
                       "cal_vial": 60, "cal_name": "CAL 1"})
    out = cs_settings.from_row(text)
    assert out["bridge_enabled"] is False and out["dde_service"] is None
    assert (out["tray_size"], out["cal_vial"], out["cal_name"]) == (60, 60, "CAL 1")


# ── the heartbeat's answer: never enabled, never a service ─────────────────
def test_the_heartbeat_sends_the_bridge_off_whatever_the_row_says(locked_hub):
    _raw_row(locked_hub.db, "gc2", bridge_enabled=True, dde_service="HPCORE", cs_instrument=2,
             stuck_minutes=15)
    assert cs_status.heartbeat_answer("gc2", db=locked_hub.db)["cs_config"] == {
        "enabled": False, "instrument": 2, "dde_service": None, "stuck_minutes": 15,
        "log_enabled": False,                                   # v9.1
        "macro_mode": "cp", "macro_cp_guard": True,
        "macro_cmd_encoding": "utf-16-le", "macro_install_allowed": False,
        "abort_wait_s": 60}             # v9.5: until phase 0 says


def test_the_heartbeat_guard_holds_on_its_own(locked_hub, monkeypatch):
    """Defence in depth: even if the settings read came back on."""
    _raw_row(locked_hub.db, "gc2", bridge_enabled=True)
    monkeypatch.setattr(cs_settings, "from_row", lambda text: dict(
        cs_settings.DEFAULTS, bridge_enabled=True, dde_service="HPCORE"))
    cfg = cs_status.heartbeat_answer("gc2", db=locked_hub.db)["cs_config"]
    assert cfg["enabled"] is False and cfg["dde_service"] is None


# ── run setup: the save route, item 1, the gate ────────────────────────────
@pytest.fixture()
def admin(locked_hub, monkeypatch):
    flask = pytest.importorskip("flask")
    import sequences_api
    pw = set_admin_password(locked_hub.db, monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    client = app.test_client()

    def post(**settings):
        r = client.post("/api/admin/instruments/gc2/chemstation/settings",
                        json={"settings": settings, "password": pw})
        return r.status_code, r.get_json()
    return post


def test_the_route_refuses_the_bridge_and_a_service_in_plain_words(admin, locked_hub):
    assert admin(bridge_enabled=True) == (400, {"error": TEXT, "field": "bridge_enabled"})
    assert admin(dde_service="HPCORE") == (400, {"error": TEXT, "field": "dde_service"})
    code, body = admin(bridge_enabled=False, tray_size=50, cal_vial=50)
    assert code == 200 and body["settings"]["bridge_enabled"] is False
    assert body["settings"]["tray_size"] == 50


def test_saving_other_settings_over_an_old_on_row_stores_it_off(locked_hub):
    _raw_row(locked_hub.db, "gc2", bridge_enabled=True, dde_service="HPCORE")
    out = run_setup.save_settings("gc2", {"settings": {"cal_name": "CAL 1"}}, by="Ryan",
                                  db=locked_hub.db)
    assert out["settings"]["bridge_enabled"] is False and out["settings"]["cal_name"] == "CAL 1"
    raw = store.instruments.get("gc2", db=locked_hub.db)["cs_settings"]
    assert json.loads(raw)["bridge_enabled"] is False and json.loads(raw)["dde_service"] is None


def test_a_gc_ready_before_the_upgrade_is_held_by_the_lock(cshub, monkeypatch):
    cshub.ready()                                  # saved on, fresh block, items 2-8 pass
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (True, None)
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, 1)
    cl = run_setup.checklist("gc2", db=cshub.db, now=utcnow())
    one = cl["items"][0]
    # v9.1: item 1 is "Read ChemStation's log" while locked; the reason is on item 9
    assert (one["item"], one["done"], one["detail"]) == (1, False, run_setup_rules.LOG_OFF_TEXT)
    # v9.4/v9.5: item 9 says what remote control needs (the GC Hub macro's lock), not DDE
    assert cl["items"][8]["detail"].startswith("Remote control is locked: ")
    assert "DDE" not in cl["items"][8]["detail"]
    assert cl["items"][8]["done"] is False
    assert cl["bridge_locked"] == TEXT
    assert cl["settings"]["bridge_enabled"] is False and cl["settings"]["dde_service"] is None


def test_item_1_can_not_be_ticked(locked_hub):
    with pytest.raises(cs_status.BadRequest):
        run_setup.tick_item("gc2", 1, done=True, by="Ryan", db=locked_hub.db)


def test_unlocked_the_checklist_names_no_lock(cshub):
    assert run_setup.checklist("gc2", db=cshub.db, now=utcnow())["bridge_locked"] is None


def test_the_rules_keep_item_1_open_while_locked():
    facts = {"bridge_enabled": True, "block": OK_BLOCK, "block_age_s": 5}
    assert run_setup_rules.items(facts)[0]["done"] is True
    one = run_setup_rules.items(dict(facts, bridge_locked=TEXT))[0]
    # v9.1: the DDE bridge on and reporting never does item 1 while locked; item 1 is
    # the log switch there, and the lock's reason is on item 9
    assert (one["done"], one["detail"], one["action"]) == (False, run_setup_rules.LOG_OFF_TEXT,
                                                           "log-bridge")
    assert run_setup_rules.items(dict(facts, bridge_locked=TEXT))[1]["detail"] == "Waits for Read ChemStation's log (part 2)."
    assert run_setup_rules.items(dict(facts, bridge_locked=TEXT))[8]["detail"].startswith(
        "Remote control is locked: ")                            # v9.4/v9.5: not DDE


# ── the lock persists: stored rows are rewritten off, so a rolled-back v9.0.0
#    hub (whose from_row is the unlocked one) reads every GC off ──────────────
def _stored(db, iid):
    text = store.instruments.get(iid, db=db)["cs_settings"]
    return None if text is None else json.loads(text)


def _as_v900_reads(db, iid, monkeypatch):
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", False)
    try:
        return cs_settings.from_row(store.instruments.get(iid, db=db)["cs_settings"])
    finally:
        monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)


def test_enforce_rewrites_every_on_row_once(locked_hub, monkeypatch, caplog):
    db = locked_hub.db
    _raw_row(db, "gc1", bridge_enabled=True, tray_size=60, cal_vial=60)
    _raw_row(db, "gc2", dde_service="hpcore23360")
    _raw_row(db, "gc3")                                     # saved off: left alone
    with caplog.at_level("WARNING", logger="cs_status"):
        assert cs_status.enforce_bridge_lock(db=db) == ["gc1", "gc2"]
    assert len([r for r in caplog.records if "bridge lock" in r.getMessage()]) == 1
    for iid in ("gc1", "gc2"):
        raw = _stored(db, iid)
        assert raw["bridge_enabled"] is False and raw["dde_service"] is None
        v900 = _as_v900_reads(db, iid, monkeypatch)
        assert v900["bridge_enabled"] is False and v900["dde_service"] is None
        events = [e for e in store.instrument_events.list(iid, db=db)
                  if e["kind"] == "cs_settings_saved"]
        assert len(events) == 1 and events[0]["by"] == cs_status.BRIDGE_LOCK_BY
    assert _stored(db, "gc1")["tray_size"] == 60                         # nothing else changes
    assert cs_status.enforce_bridge_lock(db=db) == []                    # once
    assert not [e for e in store.instrument_events.list("gc3", db=db)
                if e["kind"] == "cs_settings_saved"]


def test_a_gc_never_saved_stays_unsaved(locked_hub):
    assert cs_status.enforce_bridge_lock(db=locked_hub.db) == []
    assert _stored(locked_hub.db, "gc2") is None


def test_unlocked_nothing_is_rewritten(cshub):
    _raw_row(cshub.db, "gc2", bridge_enabled=True)
    assert cs_status.enforce_bridge_lock(db=cshub.db) == []
    assert _stored(cshub.db, "gc2")["bridge_enabled"] is True


def test_the_heartbeat_rewrites_an_on_row_it_reads(locked_hub):
    _raw_row(locked_hub.db, "gc2", bridge_enabled=True, dde_service="HPCORE")
    cs_status.heartbeat_answer("gc2", db=locked_hub.db)
    raw = _stored(locked_hub.db, "gc2")
    assert raw["bridge_enabled"] is False and raw["dde_service"] is None


# ── every GC is told "off", including one never saved (a v9.0.0 agent turns off) ──
OFF = {"enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10,
       "log_enabled": False,                                    # v9.1
       "macro_mode": "cp", "macro_cp_guard": True,
        "macro_cmd_encoding": "utf-16-le", "macro_install_allowed": False,
        "abort_wait_s": 60}              # v9.5: the safe defaults


@pytest.mark.parametrize("iid", ["gc1", "gc2", "gc3"])          # gc3 is disabled
def test_a_gc_never_saved_is_told_off_not_nothing(locked_hub, iid):
    assert store.instruments.get(iid, db=locked_hub.db)["cs_settings"] is None
    assert cs_status.heartbeat_answer(iid, db=locked_hub.db)["cs_config"] == OFF


def test_unlocked_a_gc_never_saved_still_gets_none(cshub):
    assert cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_config"] is None


# ── the GC's ChemStation answer carries the lock's reason (the run page's line) ──
def test_the_chemstation_status_names_the_lock(locked_hub):
    assert cs_status.status("gc2", db=locked_hub.db)["bridge_locked"] == TEXT


def test_unlocked_the_chemstation_status_names_no_lock(cshub):
    assert cs_status.status("gc2", db=cshub.db)["bridge_locked"] is None


# ── starting a sequence: refused with the lock's reason; building is unaffected ──
def test_starting_a_sequence_gives_the_lock_s_reason(cshub, monkeypatch):
    import sequences
    from lane_h_helpers import METHOD
    cshub.ready()                                 # a GC ready before the upgrade, agent live
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    rows = [{"name": "Blank", "kind": "blank"}, {"name": "AF26", "kind": "qc"},
            {"name": "26-1183", "kind": "sample"}]
    sequences.save_draft("gc2", runs=rows, method=METHOD, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.Refused) as exc:
        sequences.start("gc2", by="Ryan", db=cshub.db, now=utcnow())
    # v9.4/v9.5: what is left is the GC Hub macro's lock (its real reason), never DDE
    assert exc.value.reason == "control-locked"
    assert "Remote control is locked: " in exc.value.message and "DDE" not in exc.value.message
