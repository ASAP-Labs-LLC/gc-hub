"""Spec §14: the checklist from live facts, control_ok (items 1, 2, 3, 5, 8 and
the switch; never a network fetch), ticks 7 and 9 only, the supervised trial,
and the settings + control switch route's service."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, PHASE0_BLOCK, cshub, utcnow  # noqa: F401

import alerts
import cs_settings
import cs_status
import cs_store
import qc_check
import run_setup
import store


def _events(db, kind):
    return [e for e in store.instrument_events.list("gc2", db=db) if e["kind"] == kind]


def _alerts_ready(db):
    """v9.3: a device has alerts on and a test reached it (run setup item 6)."""
    import push
    import push_devices
    from lane_h_helpers import device
    sid = push_devices.subscribe(device(), user="Ryan C", user_agent="", db=db)["id"]
    push_devices.record(sid, push.Outcome("ok", 201, None), at=store.now_iso(), db=db, test=True)
    assert alerts.ready(db=db) is True


def test_a_new_gc_is_not_ready(cshub):
    cl = run_setup.checklist("gc2", db=cshub.db, now=utcnow())
    assert cl["total"] == 10 and [i["item"] for i in cl["items"]] == list(range(1, 11))
    assert cl["control_enabled"] is False and cl["trial"] is None
    ok, item = run_setup.control_ok("gc2", db=cshub.db, now=utcnow())
    assert ok is False


def test_ready_passes_the_control_items_for_real(cshub):
    cshub.ready()
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (True, None)


def test_control_ok_never_fetches(cshub, monkeypatch):
    """The fetches are counted: an AssertionError raised in the fetch would be
    swallowed by qc_check.limits (LEM down: the last good answer)."""
    cshub.ready()
    qc_check.reset_cache()
    calls = []
    monkeypatch.setattr(qc_check, "_default_fetch", lambda url: calls.append(url) or {})
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (True, None)
    assert calls == []


def test_consent_off_at_the_pc_fails_item_8(cshub):
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, control_enabled=False))
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, 8)


def test_chemstation_gone_fails_item_2(cshub):
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, bridge="no-chemstation"))
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, 2)


def test_chemstations_own_name_counts_for_item_2(cshub):
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, inst_name="Instrument 2"))
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, 2)
    out = run_setup.save_settings("gc2", {"settings": {"cs_inst_name": "Instrument 2"}},
                                  by="Ryan", db=cshub.db)
    assert out["settings"]["cs_inst_name"] == "Instrument 2"
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (True, None)


def test_the_switch_off_holds_without_an_item(cshub):
    cshub.ready()
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, None)


def test_only_items_7_and_9_are_ticked(cshub):
    cl = run_setup.tick_item("gc2", 7, done=True, by="Ryan (10.0.0.5)", db=cshub.db)
    assert next(i for i in cl["items"] if i["item"] == 7)["done"] is True
    assert _events(cshub.db, "cs_setup_ticked")[0]["detail"] == {"item": 7, "done": True}
    run_setup.tick_item("gc2", 7, done=False, by="Ryan", db=cshub.db)
    assert not (cs_store.checklist.get("gc2", db=cshub.db).get(7) or {}).get("done_by")
    for item, done in ((5, True), (True, True), (9, "yes")):
        with pytest.raises(cs_status.BadRequest):
            run_setup.tick_item("gc2", item, done=done, by="t", db=cshub.db)


def test_the_trial(cshub):
    with pytest.raises(cs_status.Refused) as exc:
        run_setup.trial("gc2", confirm="GC-9", end=False, by="t", db=cshub.db)
    assert exc.value.reason == "confirm"
    with pytest.raises(cs_status.Refused) as exc:
        run_setup.trial("gc2", confirm=" gc-2 ", end=False, by="t", db=cshub.db)
    assert exc.value.reason == "trial-not-allowed"
    cshub.ready()
    _alerts_ready(cshub.db)
    run_setup.tick_item("gc2", 7, done=True, by="t", db=cshub.db)
    now = utcnow()
    cl = run_setup.trial("gc2", confirm=" gc-2 ", end=False, by="Ryan", db=cshub.db, now=now)
    assert cl["trial"]["by"] == "Ryan"
    assert cs_status.parse_iso(cl["trial"]["until"]) == now + timedelta(minutes=60)
    cl = run_setup.trial("gc2", confirm="", end=True, by="Ryan", db=cshub.db)
    assert cl["trial"] is None and len(_events(cshub.db, "cs_trial")) == 2


def test_save_settings_merges_and_audits(cshub):
    # the CAL vial (default 100) must fit the smaller tray (cs_settings.clean)
    out = run_setup.save_settings("gc2", {"settings": {"bridge_enabled": True, "tray_size": 50,
                                                       "cal_vial": 50},
                                          "password": "x"}, by="Ryan", db=cshub.db)
    assert out["settings"]["tray_size"] == 50 and out["settings"]["bridge_enabled"] is True
    out = run_setup.save_settings("gc2", {"settings": {"cal_name": "CAL 1"}}, by="Ryan", db=cshub.db)
    assert out["settings"]["tray_size"] == 50 and out["settings"]["cal_name"] == "CAL 1"
    assert len(_events(cshub.db, "cs_settings_saved")) == 2
    with pytest.raises(cs_settings.CsSettingsError):
        run_setup.save_settings("gc2", {"settings": {"tray_size": 0}}, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.BadRequest):
        run_setup.save_settings("gc2", {"colour": 1}, by="Ryan", db=cshub.db)
    with pytest.raises(cs_status.NotFound):
        run_setup.save_settings("nope", {}, by="Ryan", db=cshub.db)


def test_the_switch_needs_items_1_to_9(cshub):
    with pytest.raises(cs_status.Refused) as exc:
        run_setup.save_settings("gc2", {"control_enabled": True}, by="Ryan", db=cshub.db)
    assert exc.value.reason == "checklist"
    cshub.ready()
    cshub.heartbeat(block=dict(OK_BLOCK, vial_supported=True, abort_supported=True))  # phase 0 done
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    _alerts_ready(cshub.db)
    for item in (7, 9):
        run_setup.tick_item("gc2", item, done=True, by="t", db=cshub.db)
    out = run_setup.save_settings("gc2", {"control_enabled": True}, by="Ryan", db=cshub.db)
    assert out["control_enabled"] is True
    out = run_setup.save_settings("gc2", {"control_enabled": False}, by="Ryan", db=cshub.db)
    assert out["control_enabled"] is False
    assert len(_events(cshub.db, "cs_control_changed")) == 2


# v9.2: in the setup page's words (no "phase 0")
PHASE0_TEXT = ("Not yet: starting runs from the hub waits for the supervised test at this GC's computer, "
               "which confirms how to set the vial and stop a run.")


def _phase0(cshub):
    cshub.ready()
    _alerts_ready(cshub.db)
    run_setup.tick_item("gc2", 7, done=True, by="t", db=cshub.db)
    cshub.heartbeat(block=PHASE0_BLOCK)


def _refused(fn, *a, **k):
    with pytest.raises(cs_status.Refused) as exc:
        fn(*a, **k)
    return exc.value.reason, exc.value.message


def test_phase_0_refuses_tick_9_the_trial_and_the_switch(cshub):
    """Integration review: while the GC's PC hasn't confirmed the vial
    variable and the abort command (vial_supported / abort_supported), the
    server refuses item 9's tick, the trial and the control switch."""
    _phase0(cshub)
    assert _refused(run_setup.tick_item, "gc2", 9, done=True, by="t", db=cshub.db) == \
        ("phase-0", PHASE0_TEXT)
    assert _refused(run_setup.trial, "gc2", confirm="GC-2", end=False, by="t", db=cshub.db) == \
        ("phase-0", PHASE0_TEXT)
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    assert _refused(run_setup.save_settings, "gc2", {"control_enabled": True}, by="Ryan",
                    db=cshub.db)[0] in ("phase-0", "checklist")
    run_setup.save_settings("gc2", {"control_enabled": False}, by="Ryan", db=cshub.db)  # off: always


@pytest.mark.parametrize("flags", [{"vial_supported": False}, {"abort_supported": False}])
def test_one_missing_confirmation_is_enough_to_refuse(cshub, flags):
    cshub.ready()
    _alerts_ready(cshub.db)
    run_setup.tick_item("gc2", 7, done=True, by="t", db=cshub.db)
    cs_store.cs_instrument.set_control("gc2", False, db=cshub.db)
    run_setup.tick_item("gc2", 9, done=True, by="t", db=cshub.db)        # phase 0 was done then
    cshub.heartbeat(block=dict(OK_BLOCK, **flags))                       # ... a new agent says not
    assert _refused(run_setup.save_settings, "gc2", {"control_enabled": True}, by="Ryan",
                    db=cshub.db) == ("phase-0", PHASE0_TEXT)


def test_phase_0_holds_the_gate_on_item_9(cshub):
    cshub.ready()
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (True, None)
    cshub.heartbeat(block=PHASE0_BLOCK)
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow()) == (False, 9)


def _nine(cl):
    return next(i for i in cl["items"] if i["item"] == 9)


def test_a_method_loaded_during_the_trial_counts_as_tried(cshub):
    """Integration review: the agent loads the method itself when it runs a
    vial; a method-loaded event in the trial window shows load-method tried."""
    from datetime import datetime
    cshub.ready()
    _alerts_ready(cshub.db)
    run_setup.tick_item("gc2", 7, done=True, by="t", db=cshub.db)
    before = cs_status.to_local(utcnow() - timedelta(hours=3))          # before any trial
    cs_store.timeline.add_many("gc2", [{"seq": 40, "at": before, "kind": "method-loaded",
                                        "from": None, "to": None, "method": "SIMDISTB.M",
                                        "data_file": None, "detail": None}],
                               received_at=store.now_iso(), db=cshub.db)
    cl = run_setup.trial("gc2", confirm="GC-2", end=False, by="Ryan", db=cshub.db)
    assert "load-method: not tried yet" in _nine(cl)["detail"]
    loaded = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    cs_store.timeline.add_many("gc2", [{"seq": 41, "at": loaded, "kind": "method-loaded",
                                        "from": None, "to": None, "method": "SIMDISTB.M",
                                        "data_file": None, "detail": None}],
                               received_at=store.now_iso(), db=cshub.db)
    detail = _nine(run_setup.checklist("gc2", db=cshub.db))["detail"]
    assert "load-method: done" in detail
