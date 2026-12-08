"""v9.2 (spec §25): one Setup per GC. The run setup answer carries ``view``,
the plain facts the unified page words its items from (display and part
placement only). Item 2's name match only matters for starting vials, so the
page's "ChemStation's log found" is done once the log is read (``found``) and
the name match is its own line in part 3; the control gate keeps every
requirement it had: control never unlocks on a mismatched name."""
from __future__ import annotations

import copy
import re

import pytest

from lane_h_helpers import OK_BLOCK, cshub, utcnow  # noqa: F401
from test_run_setup_rules import READY, TARGETS

import cs_rules
import store
import run_setup
import run_setup_rules as rsr

LOCKED = cs_rules.BRIDGE_LOCKED_TEXT
LOG_BLOCK = dict(OK_BLOCK, service="log", cp_status=None, acq_status="PRERUN", sequence_on=0,
                 inst_name="GC-2", detail=None, abort_supported=False, vial_supported=False,
                 control_enabled=False)


def facts(**over):
    f = copy.deepcopy(READY)
    f.update({"bridge_locked": LOCKED, "log_bridge": True, "block": LOG_BLOCK,
              "inst_name": "GC-2", "cs_inst_name": "GC-2"})
    f.update(over)
    return f


def view(**over):
    return rsr.view(facts(**over))


def by_item(f):
    return {i["item"]: i for i in rsr.items(f)}


def test_view_when_everything_reads():
    v = view()
    assert v["log"] == "reading" and v["found"] is True and v["names_match"] is True
    assert v["reads"] is True and v["acq_status"] == "PRERUN" and v["sequence_on"] is False
    assert (v["starts"], v["ends"], v["days"]) == (40, 39, 8)
    assert (v["cs_name"], v["hub_name"]) == ("GC-2", "GC-2")
    assert (v["lem_set"], v["qc_named"], v["targets"], v["matched"], v["differs"]) == (
        True, True, len(TARGETS), len(TARGETS), [])
    assert v["alerts_ready"] is True and v["settings_complete"] is True and v["consent"] is True


@pytest.mark.parametrize("over,state", [
    ({"log_bridge": False}, "off"),
    ({"block": None}, "waiting"),
    ({"block_age_s": 900}, "stale"),
    ({"block": dict(LOG_BLOCK, service="GC2")}, "old-agent"),
    ({"block": dict(LOG_BLOCK, bridge="no-chemstation", detail="ChemStation's log isn't there")},
     "not-found"),
])
def test_view_log_state_follows_item_1(over, state):
    v = view(**over)
    assert v["log"] == state and v["found"] is False and v["reads"] is False
    assert by_item(facts(**over))[1]["done"] is False


def test_view_log_why_and_minutes():
    v = view(block=dict(LOG_BLOCK, bridge="no-chemstation", detail="ChemStation's log isn't there"))
    assert v["log_why"] == "ChemStation's log isn't there"
    assert view(block_age_s=900)["log_minutes"] == 15


def test_found_does_not_need_the_names_to_match():
    f = facts(cs_inst_name="Instrument 1", block=dict(LOG_BLOCK, inst_name="Instrument 1"))
    v = rsr.view(f)
    assert v["found"] is True and v["names_match"] is False and v["reads"] is True
    assert (v["cs_name"], v["hub_name"]) == ("Instrument 1", "GC-2")
    # the rules are unchanged: item 2 (a control item) still needs the names to match
    assert by_item(f)[2]["done"] is False


def test_control_never_unlocks_on_a_mismatched_name():
    """Spec §25: the name match moves to part 3 on the page, never out of the gate."""
    assert 2 in rsr.CONTROL_ITEMS and 2 in rsr.TRIAL_ITEMS
    f = copy.deepcopy(READY)
    f["cs_inst_name"] = "Instrument 1"
    out = rsr.items(f)
    assert rsr.view(f)["found"] is True
    assert rsr.control_gate(out, True) == (False, 2)
    assert rsr.trial_allowed(out) is False
    # and with the name matching, the same facts unlock it
    assert rsr.control_gate(rsr.items(READY), True) == (True, None)


def test_view_unknown_names_are_not_a_match():
    v = view(cs_inst_name=None)
    assert v["names_match"] is False and v["cs_name"] is None and v["found"] is True


def test_view_status_needs_a_run_start_and_end():
    assert view(timeline_ends=0)["reads"] is False
    assert view(block=dict(LOG_BLOCK, acq_status=None))["reads"] is False
    assert view(block=dict(LOG_BLOCK, sequence_on=1))["sequence_on"] is True


def test_view_qc_pairing():
    assert view(lem_uid=None)["lem_set"] is False
    assert view(qc_name=None)["qc_named"] is False
    some = {t: True for t in TARGETS[:2]}
    assert view(ever_matched=some)["matched"] == 2
    differs = [dict(p, state="differs") if p["test"] == TARGETS[0] else p for p in READY["pairing"]]
    assert view(pairing=differs)["differs"] == ["IBP"]


def test_view_unlocked_bridge_has_no_log_state():
    v = rsr.view(dict(READY, bridge_locked=None))
    assert v["log"] is None and v["found"] is True and v["reads"] is True


def test_view_on_empty_facts():
    v = rsr.view({})
    assert v["found"] is False and v["reads"] is False and v["names_match"] is False
    assert v["lem_set"] is False and v["targets"] == 0 and v["starts"] == 0


def test_the_checklist_carries_the_view(cshub, monkeypatch):     # noqa: F811
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    run_setup.save_settings("gc2", {"settings": {"log_bridge": True}}, by="Ryan", db=cshub.db)
    cshub.heartbeat("gc2", block=dict(LOG_BLOCK, inst_name="Instrument 2"))
    cl = run_setup.checklist("gc2", db=cshub.db, now=utcnow())
    assert cl["view"]["found"] is True and cl["view"]["names_match"] is False
    assert cl["view"]["cs_name"] == "Instrument 2"
    assert cl["items"][1]["done"] is False                # item 2: the names differ
    assert run_setup.control_ok("gc2", db=cshub.db, now=utcnow())[0] is False


# ── the brief every /api/instruments row carries (the sidebar, the cards) ──

def test_brief_is_items_done_and_the_view(cshub, monkeypatch):     # noqa: F811
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    run_setup.BRIEFS.clear()
    b = run_setup.brief("gc2", db=cshub.db, now=utcnow())
    assert [i["item"] for i in b["items"]] == list(rsr.ITEMS)
    assert all(set(i) == {"item", "done"} for i in b["items"])
    assert b["bridge_locked"] == LOCKED and b["view"]["log"] == "off"
    # the same facts (the checklist may ask LEM first: on a test hub it can't be reached)
    cl = run_setup.checklist("gc2", db=cshub.db, now=utcnow())
    run_setup.BRIEFS.clear()
    assert run_setup.brief("gc2", db=cshub.db, now=utcnow())["view"] == cl["view"]


def test_brief_never_fetches_lem(cshub, monkeypatch):     # noqa: F811
    import qc_check
    cshub.ready()
    qc_check.reset_cache()
    run_setup.BRIEFS.clear()
    calls = []
    monkeypatch.setattr(qc_check, "_default_fetch", lambda url: calls.append(url) or {})
    assert run_setup.brief("gc2", db=cshub.db, now=utcnow())["view"]["lem_set"] is True
    assert calls == []


def test_brief_is_reused_until_an_event_or_a_heartbeat(cshub, monkeypatch):     # noqa: F811
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    clock = [100.0]
    cache = run_setup.BriefCache(ttl=5.0, clock=lambda: clock[0])
    calls = []
    real = run_setup._brief

    def counted(iid, *, db, now):
        calls.append(iid)
        return real(iid, db=db, now=now)
    monkeypatch.setattr(run_setup, "_brief", counted)
    first = cache.get("gc2", db=cshub.db, now=utcnow())
    assert cache.get("gc2", db=cshub.db, now=utcnow()) == first and len(calls) == 1
    # an admin change (an instrument event) shows at once
    run_setup.save_settings("gc2", {"settings": {"log_bridge": True}}, by="Ryan", db=cshub.db)
    assert cache.get("gc2", db=cshub.db, now=utcnow())["view"]["log"] == "waiting"
    assert len(calls) == 2
    # so does a heartbeat with a ChemStation block
    cshub.heartbeat("gc2", block=LOG_BLOCK)
    assert cache.get("gc2", db=cshub.db, now=utcnow())["view"]["log"] == "reading"
    # anything else within ttl seconds
    clock[0] += 6
    cache.get("gc2", db=cshub.db, now=utcnow())
    assert len(calls) == 4


# ── v9.2 review (Ryan: "the steps are not very clear"): the facts each line's
#    concrete action is worded from ──

def test_view_names_the_lem_machine_never_the_qc_sample():
    """The QC sample rotates (Ryan): the page says "the QC sample", so the view
    carries no QC name."""
    v = view(lem_title="Agilent GC 2")
    assert v["lem_title"] == "Agilent GC 2" and "qc_name" not in v
    assert view()["lem_title"] is None


def test_view_pairs_each_lem_test_with_its_result_column():
    """Item 5's "pair each of LEM's QC tests with its result": from the pairing
    data, a differing test's matching column first, else its paired column,
    else the default for its name; never a fixed list."""
    pairing = [dict(p) for p in READY["pairing"]]
    pairing[0].update(state="differs", column="2887 T5", matching_column="D86 IBP")
    pairing[1].update(state="differs", column=None, matching_column=None)
    v = view(pairing=pairing)
    assert v["pairs"] == [
        {"test": "IBP", "column": "D86 IBP"}, {"test": "10% Recovery", "column": "2887 T10"},
        {"test": "50% Recovery", "column": "2887 T50"}, {"test": "90% Recovery", "column": "2887 T90"},
        {"test": "FBP", "column": "2887 FBP"}]
    assert view(pairing=[])["pairs"] == []


def test_the_checklist_names_the_lem_machine_from_the_cache_only(cshub, monkeypatch):  # noqa: F811
    import lem_machines
    import setup_state
    seen = []
    monkeypatch.setattr(setup_state, "_lem_title",
                        lambda conf, uid: seen.append(uid) or "Agilent GC 2")
    cl = run_setup.checklist("gc2", db=cshub.db, now=utcnow())
    assert cl["view"]["lem_title"] == "Agilent GC 2" and seen
    assert lem_machines is not None


# ── v9.2 review: words by the setup page's line titles, never the old item numbers ──

def test_the_refusals_name_the_setup_lines(cshub):     # noqa: F811
    import pytest
    from cs_status import BadRequest, Refused
    with pytest.raises(Refused) as exc:
        run_setup.save_settings("gc2", {"control_enabled": True}, by="Ryan", db=cshub.db)
    assert exc.value.reason == "checklist"
    assert exc.value.message.startswith("Finish these setup lines first: Read ChemStation's log, ")
    assert "Each control tried once." in exc.value.message
    with pytest.raises(Refused) as exc:
        run_setup.trial("gc2", confirm="GC-2", end=False, by="Ryan", db=cshub.db)
    assert exc.value.reason == "trial-not-allowed"
    assert exc.value.message.startswith("The trial needs these setup lines done first: ")
    assert "A week of runs watched" in exc.value.message
    with pytest.raises(BadRequest) as exc:
        run_setup.tick_item("gc2", 5, done=True, by="Ryan", db=cshub.db)
    assert "A week of runs watched" in str(exc.value) and "Each control tried once" in str(exc.value)
    assert "phase 0" not in run_setup.PHASE0_TEXT


def test_a_held_gate_names_the_line(cshub):     # noqa: F811
    from types import SimpleNamespace
    import sequences
    assert sequences._hold_message(SimpleNamespace(reason="control-off", item=5), "GC-2") == \
        "Remote control is off for GC-2: QC check paired with LEM isn't done."
    assert sequences._hold_message(SimpleNamespace(reason="control-off", item=None), "GC-2") == \
        "Remote control is off for GC-2."
    assert rsr.lines_text([2]) == "ChemStation's log found (and its name matching the hub's)"
    assert rsr.lines_text([5, 6]) == "QC check paired with LEM and Alerts set up"


def test_no_user_facing_text_uses_old_item_numbers():
    """Every refusal or gate line the hub shows about setup names a line, never
    "item <n>", "items 1-9", "the run setup page" or phase 0. (The rules' own
    ``detail``/``who`` stay in the API for tools and tests; no page shows them:
    the setup page words each line with GCRunSetupLogic.plainItem.)"""
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent.parent
    bad = re.compile(r"\bitems? (\d|\{)|run setup (item|page)|phase 0\)")
    found = []
    for name in ("run_setup.py", "sequences.py", "qc_check.py", "run_setup_rules.py",
                 "gate.py", "cs_control.py", "agent/gc_agent/tray.py"):   # v9.5.1: and the rules
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                      and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docstrings and bad.search(node.value)):
                found.append((name, node.lineno, node.value[:60]))
    assert found == []


# ── v9.2 review: no dead ends on "QC check paired with LEM" ──

def test_view_says_when_lem_does_not_read_the_gc_or_cannot_be_reached():
    assert view()["hub_only"] is False and view()["lem_unreachable"] is False
    assert view(hub_only=True)["hub_only"] is True
    assert view(lem_unreachable=True)["lem_unreachable"] is True


def test_the_checklist_knows_a_hub_only_gc(cshub):     # noqa: F811
    cshub.seed_limits()
    assert run_setup.checklist("gc2", db=cshub.db, now=utcnow())["view"]["hub_only"] is False
    store.instrument_events.add(cshub.db, "gc2", "export_hub_only", by="Ryan")
    assert run_setup.checklist("gc2", db=cshub.db, now=utcnow())["view"]["hub_only"] is True
    # a results file LEM reads wins over an older hub-only choice
    store.instruments.upsert({"id": "gc2", "export_path": "/share/gc2_results.csv"}, db=cshub.db)
    assert run_setup.checklist("gc2", db=cshub.db, now=utcnow())["view"]["hub_only"] is False


def test_the_checklist_knows_lem_cannot_be_reached(cshub, monkeypatch):     # noqa: F811
    import qc_check

    def down(url):
        raise TimeoutError("LEM down")
    monkeypatch.setattr(qc_check, "_default_fetch", down)
    qc_check.reset_cache()
    v = run_setup.checklist("gc2", db=cshub.db, now=utcnow())["view"]
    assert v["lem_set"] is True and v["lem_unreachable"] is True
    # LEM answered once (its last good answer is kept): not "can't be reached"
    cshub.seed_limits()
    qc_check.reset_cache()
    assert run_setup.checklist("gc2", db=cshub.db, now=utcnow())["view"]["lem_unreachable"] is False
