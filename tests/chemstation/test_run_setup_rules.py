"""run_setup_rules (master plan §3.8, spec §14): every item done and not
done, control_gate and trial_allowed."""
from __future__ import annotations

import copy

import pytest

import run_setup_rules as rsr

T = "ASTM D2887/D86 - Distillation in Petroleum Products, "
TARGETS = [T + "IBP", T + "10% Recovery", T + "50% Recovery", T + "90% Recovery", T + "FBP"]
COLUMNS = ["2887 IBP", "2887 T10", "2887 T50", "2887 T90", "2887 FBP"]
BLOCK = {"bridge": "ok", "service": "HPCore", "cp_status": "READY", "acq_status": "STANDBY",
         "method": "D2887.M", "inst_name": "GC 2", "control_enabled": True,
         "vial_supported": True, "abort_supported": True}
TICK = {"done_by": "Ryan", "done_at": "2026-12-08T10:00:00+00:00"}
READY = {
    "bridge_enabled": True, "block": BLOCK, "block_age_s": 20, "inst_name": "GC 2",
    "cs_inst_name": "GC 2", "timeline_starts": 40, "timeline_ends": 39, "timeline_days": 8,
    "settings_complete": True, "lem_uid": "3afa991a66e9", "qc_name": "AF26",
    "targets": TARGETS,
    "pairing": [{"test": t, "column": c, "lem_value": 1.0, "hub_raw": 1.0, "hub_corrected": 1.0,
                 "state": "matches", "form": "corrected", "matching_column": c}
                for t, c in zip(TARGETS, COLUMNS)],
    "ever_matched": {t: True for t in TARGETS}, "alerts_ready": True,
    "ticks": {7: TICK, 9: TICK}, "consent": True, "trial": None,
    "tries": {"load-method": {"state": "done", "finished_at": "2026-12-09T10:00:00+00:00"},
              "abort": {"state": "done", "finished_at": "2026-12-09T10:20:00+00:00"}},
    "control_enabled": True,
}


def facts(**changes):
    f = copy.deepcopy(READY)
    f.update(changes)
    return f


def by_item(item_list):
    return {i["item"]: i for i in item_list}


def not_done(f):
    return {i["item"] for i in rsr.items(f) if not i["done"]}


def test_constants():
    assert rsr.ITEMS == (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
    assert rsr.CONTROL_ITEMS == (1, 2, 3, 5, 8)


def test_everything_done():
    out = rsr.items(READY)
    assert [i["item"] for i in out] == list(rsr.ITEMS)
    for i in out:
        assert set(i) == {"item", "title", "done", "detail", "who", "blocked_by", "action"}
        assert i["done"] is True and i["blocked_by"] is None
        assert i["title"] == rsr.TITLES[i["item"]] and i["who"] == rsr.WHO[i["item"]]
        assert isinstance(i["detail"], str) and i["detail"]
    assert rsr.control_gate(out, True) == (True, None)
    assert rsr.trial_allowed(out) is True


def test_titles_follow_the_spec():
    assert rsr.TITLES == {
        1: "Bridge on", 2: "ChemStation found", 3: "Status reads right", 4: "Tray and vials",
        5: "QC check matches LEM", 6: "Alerts", 7: "A week of runs watched",
        8: "Allowed at the PC", 9: "Each control tried once, with someone at the PC",
        10: "Remote control on"}


def test_empty_facts_nothing_done():
    out = rsr.items({})
    assert {i["item"] for i in out if not i["done"]} == set(rsr.ITEMS)
    assert rsr.control_gate(out, False) == (False, 1)
    assert rsr.trial_allowed(out) is False


@pytest.mark.parametrize("change,missing,detail", [
    ({"bridge_enabled": False}, {1, 2, 3, 8, 10},
     "Turn the bridge on here; the hub sends it to the GC PC."),
    ({"block": None}, {1, 2, 3, 8, 10},
     "Waiting for the GC PC's agent to report ChemStation's status."),
    ({"block_age_s": 301}, {1, 2, 3, 8, 10}, "The GC PC's last ChemStation report is 5 min old."),
    ({"block_age_s": None}, {1, 2, 3, 8, 10}, "The GC PC's last ChemStation report has no time."),
    ({"block": dict(BLOCK, bridge="disabled")}, {1, 2, 3, 8, 10},
     "The GC PC still reports its bridge off; it turns on when the agent next checks in."),
])
def test_item1_not_done(change, missing, detail):
    f = facts(**change)
    assert not_done(f) == missing
    assert by_item(rsr.items(f))[1]["detail"] == detail
    assert rsr.control_gate(rsr.items(f), True) == (False, 1)


def test_item1_block_300_seconds_old_still_counts():
    assert not_done(facts(block_age_s=300)) == set()


@pytest.mark.parametrize("bridge,words", [
    ("no-chemstation", "ChemStation is not running on the GC PC."),
    ("dde-error", "ChemStation does not answer over DDE."),
    ("cp-busy-stuck", "ChemStation has been busy for too long."),
    ("odd", "ChemStation was not found."),
])
def test_item2_not_done(bridge, words):
    f = facts(block=dict(BLOCK, bridge=bridge))
    assert not_done(f) == {2, 3, 10}
    item = by_item(rsr.items(f))[2]
    assert (item["detail"], item["blocked_by"]) == (words, None)
    assert rsr.control_gate(rsr.items(f), True) == (False, 2)


def test_item2_detail_names_the_service_and_the_match():
    assert by_item(rsr.items(READY))[2]["detail"] == (
        "Found ChemStation (HPCore). Its instrument name, GC 2, matches.")
    other = by_item(rsr.items(facts(cs_inst_name="Instrument 1")))[2]
    assert other["done"] is False          # coordinator: item 2 needs the names to match
    assert other["detail"] == ("Found ChemStation (HPCore). Its instrument name is Instrument 1, "
                               "but the hub sends GC 2: the GC PC will refuse vials until they "
                               "match.")
    silent = by_item(rsr.items(facts(cs_inst_name=None)))[2]
    assert silent["done"] is False
    assert silent["detail"] == "Found ChemStation (HPCore). It did not report an instrument name."
    # case and edge spaces don't matter (the agent's interlock compares the same way)
    assert by_item(rsr.items(facts(cs_inst_name=" gc 2 ")))[2]["done"] is True


def test_item2_offers_chemstations_name_when_the_names_differ():
    other = by_item(rsr.items(facts(cs_inst_name="Instrument 1")))[2]
    assert (other["done"], other["action"]) == (False, "use-cs-name")
    f = facts(cs_inst_name="Instrument 1")
    assert rsr.control_gate(rsr.items(f), True) == (False, 2)
    assert not_done(f) == {2, 3, 10}


@pytest.mark.parametrize("change", [
    {},                                                 # names match
    {"cs_inst_name": " gc 2 "},                         # match ignoring case and edge spaces
    {"cs_inst_name": None},                             # ChemStation reported no name
    {"block": dict(BLOCK, bridge="dde-error"), "cs_inst_name": "Instrument 1"},
    {"bridge_enabled": False, "cs_inst_name": "Instrument 1"},
])
def test_item2_offers_no_name_otherwise(change):
    assert by_item(rsr.items(facts(**change)))[2]["action"] is None


def test_item2_blocked_by_item1():
    item = by_item(rsr.items(facts(bridge_enabled=False)))[2]
    assert (item["detail"], item["blocked_by"]) == ("Waits for Read ChemStation's log (part 2).", 1)


@pytest.mark.parametrize("change", [{"block": dict(BLOCK, acq_status="")},
                                    {"block": dict(BLOCK, method=None)}])
def test_item3_status_does_not_read(change):
    f = facts(**change)
    assert not_done(f) == {3, 10}
    assert by_item(rsr.items(f))[3]["detail"] == "ChemStation's ACQSTATUS$ or method did not read."
    assert rsr.control_gate(rsr.items(f), True) == (False, 3)


@pytest.mark.parametrize("change", [{"timeline_starts": 0}, {"timeline_ends": 0},
                                    {"timeline_ends": None}])
def test_item3_needs_a_run_start_and_end(change):
    f = facts(**change)
    assert 3 in not_done(f)
    assert by_item(rsr.items(f))[3]["detail"].endswith(
        "Waiting for a run to start and end on the GC.")


def test_item3_detail():
    assert by_item(rsr.items(READY))[3]["detail"] == (
        "ACQSTATUS$ reads STANDBY, method D2887.M. The timeline holds 40 run starts and 39 run "
        "ends.")


def test_item4():
    f = facts(settings_complete=False)
    assert not_done(f) == {4, 10}
    item = by_item(rsr.items(f))[4]
    assert item["action"] == "settings" and item["detail"].startswith("Save the tray size")
    assert rsr.control_gate(rsr.items(f), True) == (True, None)


def test_item5_needs_the_lem_machine():
    item = by_item(rsr.items(facts(lem_uid=None)))[5]
    assert (item["done"], item["action"]) == (False, "lem-machine")
    assert item["detail"] == "Choose this GC's LEM machine on the instrument page."


@pytest.mark.parametrize("change", [{"qc_name": None}, {"targets": []}])
def test_item5_needs_a_qc_sample_with_tests(change):
    item = by_item(rsr.items(facts(**change)))[5]
    assert item["done"] is False
    assert item["detail"] == "LEM names no QC sample with tests for this machine."


def test_item5_differs_fails_and_names_the_columns():
    pairing = copy.deepcopy(READY["pairing"])
    pairing[3].update(state="differs", lem_value=335.62, hub_raw=333.0, form=None,
                      matching_column="D86 T90")
    f = facts(pairing=pairing)
    item = by_item(rsr.items(f))[5]
    assert item["done"] is False and item["action"] == "qc-columns"
    assert item["detail"] == ("90% Recovery: LEM's last QC was 335.62, the hub's 2887 T90 reads "
                              "333.00; D86 T90 matches.")
    assert rsr.control_gate(rsr.items(f), True) == (False, 5)


def test_item5_not_every_test_matched_yet():
    ever = {t: True for t in TARGETS[:4]}
    item = by_item(rsr.items(facts(ever_matched=ever)))[5]
    assert item["done"] is False
    assert item["detail"] == ("4 of 5 QC tests have matched LEM so far; waiting for a QC that "
                              "LEM and the hub both have.")


def test_item5_unknown_does_not_revoke_once_every_test_matched():
    pairing = [dict(p, state="unknown", hub_raw=None, form=None) for p in READY["pairing"]]
    assert by_item(rsr.items(facts(pairing=pairing)))[5]["done"] is True
    assert by_item(rsr.items(facts(pairing=[])))[5]["done"] is True


def test_item5_done_detail():
    assert by_item(rsr.items(READY))[5]["detail"] == "All 5 QC tests match LEM."


def test_item6():
    f = facts(alerts_ready=False)
    assert not_done(f) == {6}                     # v9.5.1: Alerts never hold remote control
    six = by_item(rsr.items(f))[6]
    assert six["action"] == "alerts"
    # v9.3 (spec §26): Web Push; anyone signed in turns it on for their own device
    assert six["detail"] == ("Turn alerts on for this computer or phone in Settings → Alerts, "
                             "then Send test.")
    assert six["who"] == "Anyone signed in (Settings → Alerts)"
    assert by_item(rsr.items(READY))[6]["detail"] == ("A computer or phone has alerts on and a test "
                                                      "reached it.")
    assert rsr.control_gate(rsr.items(f), True) == (True, None)


@pytest.mark.parametrize("ticks", [{9: TICK}, {7: {"done_by": "Ryan", "done_at": None}, 9: TICK},
                                   {}, None])
def test_item7_needs_a_tick(ticks):
    f = facts(ticks=ticks)
    item = by_item(rsr.items(f))[7]
    assert item["done"] is False and item["action"] == "tick"
    assert item["detail"] == ("The timeline holds 8 days and 40 runs; compare it with "
                              "ChemStation's logbook, then tick.")
    assert rsr.control_gate(rsr.items(f), True) == (True, None)
    assert rsr.trial_allowed(rsr.items(f)) is False


def test_item7_ticked_says_who_and_accepts_string_keys():
    item = by_item(rsr.items(facts(ticks={"7": TICK, "9": TICK})))[7]
    assert item["done"] is True
    assert item["detail"].endswith("Ticked by Ryan on 2026-12-08T10:00:00+00:00.")


def test_item7_blocked_by_item3():
    item = by_item(rsr.items(facts(timeline_ends=0, ticks={})))[7]
    assert item["blocked_by"] == 3


@pytest.mark.parametrize("consent,words", [
    (False, "Turn on Allow remote control in the agent's tray on the GC PC."),
    (None, "The GC PC has not said whether remote control is allowed."),
])
def test_item8_not_done(consent, words):
    f = facts(consent=consent)
    assert not_done(f) == {8, 10}
    assert by_item(rsr.items(f))[8]["detail"] == words
    assert rsr.control_gate(rsr.items(f), True) == (False, 8)


def test_item8_needs_a_fresh_block():
    item = by_item(rsr.items(facts(block_age_s=1000)))[8]
    assert (item["done"], item["blocked_by"]) == (False, 1)


def test_item9_not_ticked_offers_the_trial():
    f = facts(ticks={7: TICK})
    assert not_done(f) == {9, 10}
    item = by_item(rsr.items(f))[9]
    assert (item["action"], item["blocked_by"]) == ("trial", None)
    assert item["detail"] == ("load-method: done 2026-12-09T10:00:00+00:00; run-vial: not tried "
                              "yet; pause: not tried yet; abort: done 2026-12-09T10:20:00+00:00.")
    assert rsr.control_gate(rsr.items(f), True) == (True, None)


def test_item9_shows_an_open_trial():
    f = facts(ticks={7: TICK}, trial={"until": "2026-12-09T11:00:00+00:00", "by": "Ryan"},
              tries={})
    assert by_item(rsr.items(f))[9]["detail"] == (
        "Trial open until 2026-12-09T11:00:00+00:00 (Ryan). load-method: not tried yet; "
        "run-vial: not tried yet; pause: not tried yet; abort: not tried yet.")


def test_item9_blocked_by_phase_0():
    f = facts(ticks={7: TICK}, block=dict(BLOCK, vial_supported=False, abort_supported=False))
    item = by_item(rsr.items(f))[9]
    assert item["action"] is None
    assert item["detail"].startswith("Blocked by phase 0: the vial variable and the abort command "
                                     "are not confirmed on this ChemStation yet.")
    f = facts(ticks={7: TICK}, block=dict(BLOCK, abort_supported=False))
    assert by_item(rsr.items(f))[9]["detail"].startswith(
        "Blocked by phase 0: the abort command is not confirmed on this ChemStation yet.")


def test_item9_blocked_by_the_first_open_item():
    item = by_item(rsr.items(facts(consent=False, ticks={7: TICK})))[9]
    assert (item["done"], item["blocked_by"], item["action"]) == (False, 8, None)


def test_item9_never_waits_on_alerts():
    """v9.5.1 (Ryan: "alerts should not stop GC setup"): the trial needs no alerts."""
    item = by_item(rsr.items(facts(alerts_ready=False, ticks={7: TICK})))[9]
    assert (item["done"], item["blocked_by"], item["action"]) == (False, None, "trial")
    assert rsr.trial_allowed(rsr.items(facts(alerts_ready=False, ticks={7: TICK})))


def test_item9_ticked():
    item = by_item(rsr.items(READY))[9]
    assert item["action"] == "tick"
    assert item["detail"].endswith("Ticked by Ryan on 2026-12-08T10:00:00+00:00.")


def test_item10_switch_off():
    f = facts(control_enabled=False)
    assert not_done(f) == {10}
    item = by_item(rsr.items(f))[10]
    assert (item["action"], item["detail"]) == (
        "control", "Everything it needs is done; an admin can turn remote control on.")
    assert rsr.control_gate(rsr.items(f), False) == (False, None)


def test_item10_locked_names_the_next_line_and_its_part():
    item = by_item(rsr.items(facts(control_enabled=False, consent=False)))[10]
    assert (item["done"], item["blocked_by"], item["action"]) == (False, 8, None)
    assert item["detail"] == "Unlocks when the rest is done. Next: Allowed at the PC (part 3)."


def test_item10_alerts_open_never_locks_it_and_reminds():
    """v9.5.1: Alerts no longer gate remote control; a reminder, never a lock."""
    item = by_item(rsr.items(facts(control_enabled=False, alerts_ready=False)))[10]
    assert (item["done"], item["blocked_by"], item["action"]) == (False, None, "control")
    assert item["detail"] == ("Everything it needs is done; an admin can turn remote control on. "
                              + rsr.ALERTS_REMINDER)
    item = by_item(rsr.items(facts(alerts_ready=False)))[10]
    assert item["done"] is True and item["detail"] == "Remote control is on. " + rsr.ALERTS_REMINDER
    assert 6 not in rsr.SWITCH_ITEMS and 6 not in rsr.TRIAL_ITEMS


def test_item10_switch_on_with_an_item_open():
    item = by_item(rsr.items(facts(ticks={9: TICK})))[10]
    assert (item["done"], item["action"]) == (False, "control")
    assert item["detail"] == "The switch is on, but A week of runs watched (part 3) is not done."
    item = by_item(rsr.items(facts(consent=False)))[10]
    assert item["detail"] == ("The switch is on, but Allowed at the PC (part 3) is not done. "
                              "The GC holds until it is.")


def test_control_gate_first_failing_control_item():
    out = rsr.items(facts(block=dict(BLOCK, bridge="dde-error"), lem_uid=None))
    assert rsr.control_gate(out, True) == (False, 2)
    assert rsr.control_gate(out, False) == (False, 2)
    rows = [{"item": n, "done": n not in (5, 8)} for n in rsr.ITEMS]
    assert rsr.control_gate(rows, True) == (False, 5)


def test_trial_allowed_needs_items_1_to_8_only():
    rows = [{"item": n, "done": n <= 8} for n in rsr.ITEMS]
    assert rsr.trial_allowed(rows) is True
    rows[3]["done"] = False
    assert rsr.trial_allowed(rows) is False


@pytest.mark.parametrize("age", [float("nan"), float("inf"), float("-inf"), -1, -0.5, True, "20",
                                 10 ** 400])
def test_item1_a_block_age_that_is_not_a_sane_time_is_no_fresh_block(age):
    f = facts(block_age_s=age)
    assert not_done(f) == {1, 2, 3, 8, 10}
    assert by_item(rsr.items(f))[1]["done"] is False
    assert rsr.control_gate(rsr.items(f), True)[0] is False
