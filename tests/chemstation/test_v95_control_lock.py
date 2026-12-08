"""v9.5 (spec §28; v9.4's §27 lock, moved onto the macro): remote control on
a GC unlocks only when (a) the GC Hub macro runs in ChemStation on its PC
(the block's ``macro`` is "ok", fresh) and (b) the setup page's part 3
recorded the four phase-0 steps, each with a named person at the GC. A v9.4
agent's command line (``cmdline`` "ok") unlocks nothing any more. The lock
says its real reason in plain words, with the Help page's entry for it. DDE
stays locked for good (``cs_rules.BRIDGE_LOCKED`` and its own refusals are
untouched): ``bridge_locked`` keeps the DDE text, ``control_locked`` is
part 3's lock."""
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
                 macro="ok", macro_detail=None, macro_version="9.5.0")
NO_BOX = dict(LOG_BLOCK, macro="installed-not-running", abort_supported=False,
              macro_detail="restart ChemStation once to start it")
V94_BLOCK = {k: v for k, v in dict(LOG_BLOCK, cmdline="ok", cmdline_detail=None).items()
             if not k.startswith("macro")}
STEP = {"done_by": "Ryan", "done_at": "2026-12-05T10:00:00Z", "note": "Ana Ruiz"}


def facts(**over):
    f = {"bridge_locked": TEXT, "log_bridge": True, "block": LOG_BLOCK, "block_age_s": 20,
         "inst_name": "D7096", "cs_inst_name": "D7096"}
    f.update(over)
    return f


def items(**over):
    return {i["item"]: i for i in rsr.items(facts(**over))}


ALL_STEPS = {95: STEP, 96: STEP, 97: STEP, 98: STEP}       # v9.5: over the macro
V94_STEPS = {91: STEP, 92: STEP, 93: STEP, 94: STEP}       # v9.4: over the command line


# ── the rules (pure) ────────────────────────────────────────────────────────
def test_a_macro_not_running_locks_control_and_says_why():
    f = facts(block=NO_BOX)
    assert rsr.control_locked(f).startswith("Remote control is locked: ")
    assert "restart ChemStation once" in rsr.control_locked(f)
    nine = items(block=NO_BOX)[9]
    assert nine["done"] is False and nine["action"] is None
    assert nine["detail"] == rsr.control_locked(f)


# every reason: its key, the Help page's entry, and words that name the real cause
REASONS = [
    ({"block": None}, "not-reporting", "hasn't reported yet"),
    ({"block_age_s": 900}, "not-reporting", "hasn't reported for a while"),
    ({"block": V94_BLOCK}, "agent-old", "older than v9.5"),
    ({"block": {k: v for k, v in OK_BLOCK.items()}}, "log-off", "isn't reading ChemStation's log"),
    ({"block": dict(LOG_BLOCK, macro="not-installed", macro_detail=None)}, "not-installed",
     "isn't installed"),
    ({"block": dict(LOG_BLOCK, macro="installed-not-running", macro_detail=None)},
     "not-restarted", "restart ChemStation once"),
    # v9.5.1: the minute after ChemStation's start, before the macro's first heartbeat
    ({"block": dict(LOG_BLOCK, macro="starting", macro_detail=None)}, "starting",
     "usually starts about 20 s after ChemStation opens"),
    ({"block": dict(LOG_BLOCK, macro="closed", macro_detail=None)}, "closed",
     "ChemStation is closed"),
    ({"block": dict(LOG_BLOCK, macro="offline", macro_detail=None)}, "offline", "offline"),
    ({"block": dict(LOG_BLOCK, macro="stopped", macro_detail="someone ran GCHubStop")},
     "stopped", "someone ran GCHubStop"),
    ({"block": dict(LOG_BLOCK, macro="stale", macro_detail=None)}, "stopped", "isn't answering"),
    ({"block": dict(LOG_BLOCK, bridge="no-chemstation")}, "log-off", "ChemStation's log"),
    ({"block": dict(LOG_BLOCK, control_enabled=False)}, "remote-control",
     "Allow remote control is off"),
]


@pytest.mark.parametrize("over,reason,words", REASONS)
def test_each_lock_names_its_real_reason_and_its_help_entry(over, reason, words):
    lock = rsr.control_lock(facts(**over))
    assert lock["reason"] == reason and words in lock["text"]
    assert lock["help"] == "/help#" + rsr.LOCK_HELP[reason]
    assert rsr.control_locked(facts(**over)) == lock["text"]
    assert rsr.macro_running(facts(**over)) is (reason == "remote-control")
    assert "remote control is off" not in lock["text"].lower() or reason == "remote-control"


def test_the_rules_know_every_macro_state_the_hub_keeps():
    assert set(rsr.MACRO_STATES) == set(cs_status.MACRO_STATES)


def test_every_reason_has_a_help_entry():
    assert set(rsr.LOCK_HELP) == {"not-reporting", "agent-old", "log-off", "not-installed",
                                  "not-restarted", "closed", "offline", "stopped",
                                  "remote-control", "starting"}
    assert all(a.startswith("lock-") for a in rsr.LOCK_HELP.values())


def test_a_v94_agents_command_line_unlocks_nothing():
    assert rsr.macro_running(facts(block=V94_BLOCK)) is False
    assert "older than v9.5" in rsr.control_locked(facts(block=V94_BLOCK))


def test_with_the_macro_part_3_opens_and_item_9_is_the_four_steps():
    f = facts()
    assert rsr.control_locked(f) is None and rsr.macro_running(f) is True
    nine = items()[9]
    assert nine["done"] is False and nine["action"] == "steps"
    for n, (title, flag) in enumerate(rsr.PHASE0_STEPS, 1):
        assert title in nine["detail"]
    assert "not yet" in nine["detail"]


def test_all_four_steps_recorded_with_a_person():
    nine = items(ticks=ALL_STEPS)[9]
    assert nine["done"] is True
    assert "Ana Ruiz" in nine["detail"] and "Ryan" in nine["detail"]
    assert rsr.steps_done(facts(ticks=ALL_STEPS)) is True
    assert rsr.steps_done(facts(ticks={95: STEP, 96: STEP, 97: STEP})) is False


def test_v94s_steps_proved_the_command_line_not_the_macro():
    """The four steps prove the route on that GC: v9.4's records (items 91-94,
    over the command line) don't count for the macro, which records its own
    (95-98); a rollback to v9.4 still reads 91-94."""
    assert rsr.STEP_ITEMS == {1: 95, 2: 96, 3: 97, 4: 98}
    assert rsr.steps_done(facts(ticks=V94_STEPS)) is False
    assert items(ticks=V94_STEPS)[9]["done"] is False


def test_a_step_without_a_person_does_not_count():
    assert rsr.steps_done(facts(ticks={**ALL_STEPS, 98: dict(STEP, note=None)})) is False


def test_the_view_carries_the_macro_and_the_steps():
    v = rsr.view(facts(block=NO_BOX))
    assert v["macro"] == "installed-not-running"
    assert v["lock"]["reason"] == "not-restarted" and v["lock"]["help"] == "/help#lock-not-restarted"
    assert rsr.view(facts(block=V94_BLOCK))["macro"] is None
    v = rsr.view(facts(ticks={95: STEP}))
    assert v["macro"] == "ok" and v["macro_version"] == "9.5.0" and v["lock"] is None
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


def _do_steps(h, steps=(1, 2, 3, 4)):
    """The four steps as the hub records them: sent from Setup part 3, done by the
    agent's own report (review fix 9: never ticked through the API)."""
    import cs_control
    for step in steps:
        kw = {"person": "Ana", "confirm": True} if step >= 3 else {}
        req = run_setup.run_step("gc2", step, by="Ryan", db=h.db, **kw)["request"]
        cs_control.report("gc2", req["id"], {"state": "accepted"}, db=h.db)
        cs_control.report("gc2", req["id"], {"state": "done", "detail": "ok"}, db=h.db)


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
    assert cl["control_locked"].startswith("Remote control is locked: ")
    assert cl["control_lock"]["reason"] == "not-restarted"
    h.heartbeat("gc2", block=LOG_BLOCK)
    cl = run_setup.checklist("gc2", db=h.db, now=utcnow())
    assert cl["bridge_locked"] == TEXT and cl["control_locked"] is None
    assert cl["control_lock"] is None
    b = run_setup.brief("gc2", db=h.db, now=utcnow())
    assert b["control_locked"] is None and b["bridge_locked"] == TEXT


def test_steps_are_recorded_only_from_the_agents_report(locked_hub):
    """Review fix 9: no step is ticked through the API."""
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=LOG_BLOCK)
    for kw in (dict(step=1, person="Ana"), dict(step=3, person="Ana"), {}):
        with pytest.raises(Refused) as exc:
            run_setup.tick_item("gc2", 9, done=True, by="Ryan", db=h.db, **kw)
        assert "report" in exc.value.message
    _do_steps(h)
    nine = run_setup.checklist("gc2", db=h.db, now=utcnow())["items"][8]
    assert nine["done"] is True and "Ana" in nine["detail"]


def test_steps_need_the_macro(locked_hub):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=NO_BOX)
    with pytest.raises(Refused) as exc:
        run_setup.run_step("gc2", 1, by="Ryan", db=h.db)
    assert "restart ChemStation once" in exc.value.message
    h.heartbeat("gc2", block=V94_BLOCK)                       # a v9.4 agent: not any more
    with pytest.raises(Refused) as exc:
        run_setup.run_step("gc2", 1, by="Ryan", db=h.db)
    assert "older than v9.5" in exc.value.message


def test_control_unlocks_only_with_the_box_and_the_four_steps(locked_hub, monkeypatch):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=LOG_BLOCK)
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (False, 9)
    _do_steps(h)
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (True, None)
    h.heartbeat("gc2", block=NO_BOX)                      # the macro went away: locked again
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (False, 9)
    h.heartbeat("gc2", block=V94_BLOCK)                   # an older agent's command line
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
    _do_steps(h)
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
    assert "restart ChemStation once" in exc.value.message and "DDE" not in exc.value.message


def test_the_dde_lock_is_untouched(locked_hub):
    with pytest.raises(cs_settings.CsSettingsError):
        cs_settings.clean({"bridge_enabled": True})
    with pytest.raises(cs_settings.CsSettingsError):
        cs_settings.clean({"dde_service": "hpcore123"})
    assert cs_rules.BRIDGE_LOCKED is True


def test_the_block_still_takes_a_v94_agents_command_line_fields():
    b = cs_status.clean_block(dict(V94_BLOCK, cmdline="ok", cmdline_detail="x" * 300))
    assert b["cmdline"] == "ok" and len(b["cmdline_detail"]) == 200
    assert cs_status.clean_block(dict(V94_BLOCK, cmdline="maybe"))["cmdline"] is None
    assert "macro" not in b


def test_the_block_keeps_the_macro_fields_only_when_sent():
    b = cs_status.clean_block(dict(LOG_BLOCK, macro_detail="x" * 300))
    assert b["macro"] == "ok" and len(b["macro_detail"]) == 200 and b["macro_version"] == "9.5.0"
    for state in ("ok", "not-installed", "installed-not-running", "stopped", "offline", "stale",
                  "closed"):
        assert cs_status.clean_block(dict(LOG_BLOCK, macro=state))["macro"] == state
    bad = cs_status.clean_block(dict(LOG_BLOCK, macro="maybe", macro_version="<b>9</b>" * 20))
    assert bad["macro"] is None and bad["macro_version"] is None
    plain = cs_status.clean_block(dict(OK_BLOCK))
    assert not any(k.startswith("macro") for k in plain) and "cmdline" not in plain


# ── settings phase 0 decides (safe defaults) ────────────────────────────────
def test_the_command_file_encoding_is_a_setting_phase_0_decides():
    """GC-2 (phase 0): ChemStation writes UTF-16 LE; whether its Input # reads
    ANSI isn't known. UTF-16 LE until phase 0 says otherwise."""
    assert cs_settings.clean({})["macro_cmd_encoding"] == "utf-16-le"
    assert cs_settings.clean({"macro_cmd_encoding": "ansi"})["macro_cmd_encoding"] == "ansi"
    with pytest.raises(cs_settings.CsSettingsError):
        cs_settings.clean({"macro_cmd_encoding": "utf-8"})


def test_the_macro_settings_default_to_the_safe_choice():
    d = cs_settings.clean({})
    assert d["macro_mode"] == "cp" and d["macro_cp_guard"] is True
    s = cs_settings.clean({"macro_mode": "direct", "macro_cp_guard": False})
    assert s["macro_mode"] == "direct" and s["macro_cp_guard"] is False
    for bad in ({"macro_mode": "CPMAIN"}, {"macro_mode": None}, {"macro_cp_guard": "yes"}):
        with pytest.raises(cs_settings.CsSettingsError):
            cs_settings.clean(bad)
    assert cs_settings.from_row('{"macro_mode": "sideways"}')["macro_mode"] == "cp"


def test_the_heartbeat_answer_sends_the_macro_settings(locked_hub):
    h = locked_hub
    cfg = cs_status.heartbeat_answer("gc2", db=h.db)["cs_config"]
    assert cfg["macro_mode"] == "cp" and cfg["macro_cp_guard"] is True        # never saved
    assert cfg["macro_cmd_encoding"] == "utf-16-le"
    h.save_settings("gc2", bridge_enabled=False, log_bridge=True, macro_mode="direct",
                    macro_cp_guard=False)
    cfg = cs_status.heartbeat_answer("gc2", db=h.db)["cs_config"]
    assert cfg["macro_mode"] == "direct" and cfg["macro_cp_guard"] is False
    assert cfg["enabled"] is False and cfg["dde_service"] is None             # DDE: still locked


# ── stage-2 review item 6: the steps hold with the settings they ran with ──
SAFE = {"macro_mode": "cp", "macro_cp_guard": True, "macro_cmd_encoding": "utf-16-le"}


def _runs(**settings):
    return {str(n): {"state": "done", "done_settings": dict(SAFE, **settings)} for n in (1, 2, 3, 4)}


def test_the_rules_know_phase_0s_settings_and_their_safe_values():
    assert rsr.PHASE0_DEFAULTS == SAFE
    assert set(rsr.PHASE0_DEFAULTS) == set(cs_settings.PHASE0_SETTINGS)
    assert all(cs_settings.DEFAULTS[k] == v for k, v in SAFE.items())


def test_steps_count_only_with_the_settings_they_ran_with():
    assert rsr.steps_done(facts(ticks=ALL_STEPS, phase0_settings=SAFE, step_runs=_runs()))
    # a record from before (no settings kept) ran with the safe ones
    assert rsr.steps_done(facts(ticks=ALL_STEPS, phase0_settings=SAFE, step_runs={}))
    changed = dict(SAFE, macro_mode="direct")
    f = facts(ticks=ALL_STEPS, phase0_settings=changed, step_runs=_runs())
    assert rsr.steps_done(f) is False
    nine = {i["item"]: i for i in rsr.items(f)}[9]
    assert nine["done"] is False and "other phase 0 settings" in nine["detail"]
    v = rsr.view(f)["steps"][0]
    assert v["done"] is False and v["stale"] is True
    assert rsr.steps_done(facts(ticks=ALL_STEPS, phase0_settings=changed,
                                step_runs=_runs(macro_mode="direct")))


def test_changing_a_phase_0_setting_asks_for_the_steps_again(locked_hub):
    h = locked_hub
    _log_ready(h)
    h.heartbeat("gc2", block=LOG_BLOCK)
    _do_steps(h)
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (True, None)
    runs = run_setup._step_runs("gc2", h.db)
    assert runs["1"]["done_settings"] == SAFE and runs["4"]["settings"] == SAFE
    run_setup.save_settings("gc2", {"settings": {"macro_cmd_encoding": "ansi"}}, by="Ryan",
                            db=h.db)
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (False, 9)
    _do_steps(h)                                            # done again with ansi
    assert run_setup.control_ok("gc2", db=h.db, now=utcnow()) == (True, None)
