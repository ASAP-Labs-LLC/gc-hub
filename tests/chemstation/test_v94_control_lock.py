"""v9.4 (spec §27): remote control on a GC unlocks only when (a) its agent
found ChemStation's command line (the block's ``cmdline`` is "ok", fresh)
and (b) the setup page's part 3 recorded the four phase-0 steps, each with a
named person at the GC. DDE stays locked for good (``cs_rules.BRIDGE_LOCKED``
and its own refusals are untouched): ``bridge_locked`` keeps the DDE text,
``control_locked`` is the new part-3 lock."""
from __future__ import annotations

import pytest

from lane_h_helpers import OK_BLOCK, cshub, utcnow  # noqa: F401

import cs_rules
import cs_settings
import cs_status
import run_setup
import run_setup_rules as rsr
import sequences
from cs_status import BadRequest, Refused

TEXT = cs_rules.BRIDGE_LOCKED_TEXT
LOG_BLOCK = dict(OK_BLOCK, service="log", cp_status=None, inst_name="D7096", detail=None,
                 abort_supported=True, vial_supported=False, control_enabled=True,
                 cmdline="ok", cmdline_detail=None)
NO_BOX = dict(LOG_BLOCK, cmdline="not-found", abort_supported=False,
              cmdline_detail="ChemStation's online window isn't open")
STEP = {"done_by": "Ryan", "done_at": "2026-12-05T10:00:00Z", "note": "Ana Ruiz"}


def facts(**over):
    f = {"bridge_locked": TEXT, "log_bridge": True, "block": LOG_BLOCK, "block_age_s": 20,
         "inst_name": "D7096", "cs_inst_name": "D7096"}
    f.update(over)
    return f


def items(**over):
    return {i["item"]: i for i in rsr.items(facts(**over))}


ALL_STEPS = {91: STEP, 92: STEP, 93: STEP, 94: STEP}


# ── the rules (pure) ────────────────────────────────────────────────────────
def test_no_box_locks_control_and_says_why():
    f = facts(block=NO_BOX)
    assert rsr.control_locked(f).startswith("Remote control needs ChemStation's command line")
    assert "online window isn't open" in rsr.control_locked(f)
    nine = items(block=NO_BOX)[9]
    assert nine["done"] is False and nine["action"] is None
    assert nine["detail"] == rsr.control_locked(f)


@pytest.mark.parametrize("over", [{"block": None}, {"block_age_s": 900},
                                  {"block": dict(LOG_BLOCK, cmdline=None)},
                                  {"block": dict(LOG_BLOCK, bridge="no-chemstation")}])
def test_a_box_not_seen_fresh_is_not_found(over):
    assert rsr.control_locked(facts(**over)) is not None
    assert rsr.cmdline_found(facts(**over)) is False


def test_with_the_box_part_3_opens_and_item_9_is_the_four_steps():
    f = facts()
    assert rsr.control_locked(f) is None and rsr.cmdline_found(f) is True
    nine = items()[9]
    assert nine["done"] is False and nine["action"] == "steps"
    for n, (title, flag) in enumerate(rsr.CMDLINE_STEPS, 1):
        assert title in nine["detail"]
    assert "not yet" in nine["detail"]


def test_all_four_steps_recorded_with_a_person():
    nine = items(ticks=ALL_STEPS)[9]
    assert nine["done"] is True
    assert "Ana Ruiz" in nine["detail"] and "Ryan" in nine["detail"]
    assert rsr.steps_done(facts(ticks=ALL_STEPS)) is True
    assert rsr.steps_done(facts(ticks={91: STEP, 92: STEP, 93: STEP})) is False


def test_a_step_without_a_person_does_not_count():
    assert rsr.steps_done(facts(ticks={**ALL_STEPS, 94: dict(STEP, note=None)})) is False


def test_the_view_carries_the_box_and_the_steps():
    v = rsr.view(facts(ticks={91: STEP}))
    assert v["cmdline"] == "ok"
    assert [s["done"] for s in v["steps"]] == [True, False, False, False]
    assert v["steps"][0]["person"] == "Ana Ruiz" and v["steps"][0]["flag"] == "--read-table"


def test_dde_unlocked_keeps_the_old_rules():
    f = facts(bridge_locked=None, bridge_enabled=True, block=dict(OK_BLOCK))
    assert rsr.control_locked(f) is None
    assert items(bridge_locked=None, bridge_enabled=True, block=dict(OK_BLOCK))[9]["action"] != \
        "steps"


# ── the hub ─────────────────────────────────────────────────────────────────
@pytest.fixture()
def locked_hub(cshub, monkeypatch):           # noqa: F811
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    run_setup.BRIEFS.clear()
    return cshub


def _log_ready(h):
    """CsHub.ready() for a GC reading its log (the DDE bridge stays off)."""
    import cs_store
    import store
    from lane_h_helpers import METHOD, timeline_event
    h.save_settings("gc2", bridge_enabled=False, log_bridge=True, cs_inst_name="D7096")
    h.heartbeat("gc2", block=LOG_BLOCK)
    cs_store.inventory.replace("gc2", [METHOD], seen_at=store.now_iso(), db=h.db)
    cs_store.timeline.add_many("gc2", [
        timeline_event(1, "state", frm="PRERUN", to="RUN"),
        timeline_event(2, "state", frm="RUN", to="POSTRUN"),
        timeline_event(3, "post-run", frm="RUN", to="POSTRUN"),
        timeline_event(4, "state", frm="POSTRUN", to="PRERUN")],
        received_at=store.now_iso(), db=h.db)
    h.seed_limits()
    h.seed_pairing("gc2")
    cs_store.cs_instrument.set_control("gc2", True, db=h.db)


def test_the_checklist_says_both_locks(locked_hub):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=NO_BOX)
    cl = run_setup.checklist("gc2", db=h.db, now=utcnow())
    assert cl["bridge_locked"] == TEXT                           # DDE: untouched
    assert cl["control_locked"].startswith("Remote control needs ChemStation's command line")
    h.heartbeat("gc2", block=LOG_BLOCK)
    cl = run_setup.checklist("gc2", db=h.db, now=utcnow())
    assert cl["bridge_locked"] == TEXT and cl["control_locked"] is None
    b = run_setup.brief("gc2", db=h.db, now=utcnow())
    assert b["control_locked"] is None and b["bridge_locked"] == TEXT


def test_recording_the_steps(locked_hub):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=LOG_BLOCK)
    for step in (1, 2, 3, 4):
        cl = run_setup.tick_item("gc2", 9, done=True, by="Ryan", step=step, person="Ana Ruiz",
                                 db=h.db)
    nine = cl["items"][8]
    assert nine["done"] is True and "Ana Ruiz" in nine["detail"]
    cl = run_setup.tick_item("gc2", 9, done=False, by="Ryan", step=3, db=h.db)
    assert cl["items"][8]["done"] is False


@pytest.mark.parametrize("kw", [dict(step=0, person="Ana"), dict(step=5, person="Ana"),
                                dict(step=True, person="Ana"), dict(step=3, person=""),
                                dict(step=3, person="A"), dict(step=1, person="<b>x</b>"),
                                dict(step=4, person="x" * 61), dict(step=3), dict(step=4)])
def test_a_step_needs_a_step_number_and_a_person(locked_hub, kw):
    """Steps 3 and 4 name who was at the GC (1 and 2 may, checked when given)."""
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=LOG_BLOCK)
    with pytest.raises(BadRequest):
        run_setup.tick_item("gc2", 9, done=True, by="Ryan", db=h.db, **kw)


def test_steps_need_the_box_and_item_9_is_not_ticked_by_hand(locked_hub):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=NO_BOX)
    with pytest.raises(Refused) as exc:
        run_setup.tick_item("gc2", 9, done=True, by="Ryan", step=1, person="Ana", db=h.db)
    assert "command line" in exc.value.message
    h.heartbeat("gc2", block=LOG_BLOCK)
    with pytest.raises(Refused) as exc:
        run_setup.tick_item("gc2", 9, done=True, by="Ryan", db=h.db)
    assert "four" in exc.value.message


def test_control_unlocks_only_with_the_box_and_the_four_steps(locked_hub, monkeypatch):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=LOG_BLOCK)
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (False, 9)
    for step in (1, 2, 3, 4):
        run_setup.tick_item("gc2", 9, done=True, by="Ryan", step=step, person="Ana", db=h.db)
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (True, None)
    h.heartbeat("gc2", block=NO_BOX)                      # the box went away: locked again
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (False, 9)


def test_the_switch_waits_for_the_steps(locked_hub, monkeypatch):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=LOG_BLOCK)
    run_setup.save_settings("gc2", {"control_enabled": False}, by="Ryan", db=h.db)
    monkeypatch.setattr(run_setup, "SWITCH_ITEMS", (1, 2, 3, 4, 5, 8))     # 6, 7 aside
    with pytest.raises(Refused) as exc:
        run_setup.save_settings("gc2", {"control_enabled": True}, by="Ryan", db=h.db)
    assert "four" in exc.value.message
    for step in (1, 2, 3, 4):
        run_setup.tick_item("gc2", 9, done=True, by="Ryan", step=step, person="Ana", db=h.db)
    out = run_setup.save_settings("gc2", {"control_enabled": True}, by="Ryan", db=h.db)
    assert out["control_enabled"] is True


def test_a_start_says_what_is_left_not_dde(locked_hub):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=NO_BOX)
    sequences.save_draft("gc2", runs=[{"name": "Blank", "kind": "blank"},
                                      {"name": "AF26", "kind": "qc"},
                                      {"name": "26-1183", "kind": "sample"}], method=None,
                         by="Ryan", db=h.db)
    with pytest.raises(Refused) as exc:
        sequences.start("gc2", by="Ryan", db=h.db)
    assert "command line" in exc.value.message and "DDE" not in exc.value.message


def test_the_dde_lock_is_untouched(locked_hub):
    with pytest.raises(cs_settings.CsSettingsError):
        cs_settings.clean({"bridge_enabled": True})
    with pytest.raises(cs_settings.CsSettingsError):
        cs_settings.clean({"dde_service": "hpcore123"})
    assert cs_rules.BRIDGE_LOCKED is True


def test_the_block_keeps_the_command_line_fields():
    b = cs_status.clean_block(dict(LOG_BLOCK, cmdline="ok", cmdline_detail="x" * 300))
    assert b["cmdline"] == "ok" and len(b["cmdline_detail"]) == 200
    assert cs_status.clean_block(dict(LOG_BLOCK, cmdline="maybe"))["cmdline"] is None
