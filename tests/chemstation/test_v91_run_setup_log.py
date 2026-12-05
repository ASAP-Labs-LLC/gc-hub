"""v9.1 (spec §24): while the DDE bridge is locked (as shipped), run setup
item 1 is the "Read ChemStation's log" switch, done when the setting is on and
a fresh heartbeat says the agent reads the log (``bridge: "ok"``,
``service: "log"``). Remote control (item 9 and on) stays locked with
v9.0.1's words."""
from __future__ import annotations

import pytest

from lane_h_helpers import OK_BLOCK, cshub, utcnow  # noqa: F401

import cs_rules
import run_setup
import run_setup_rules as rsr

TEXT = cs_rules.BRIDGE_LOCKED_TEXT
LOG_BLOCK = dict(OK_BLOCK, service="log", cp_status=None, inst_name="D7096", detail=None,
                 abort_supported=False, vial_supported=False, control_enabled=False)


def facts(**over):
    f = {"bridge_locked": TEXT, "log_bridge": True, "block": LOG_BLOCK, "block_age_s": 20,
         "inst_name": "GC-2", "cs_inst_name": "D7096"}
    f.update(over)
    return f


def item(n, **over):
    return {i["item"]: i for i in rsr.items(facts(**over))}[n]


def test_item_1_is_the_log_switch_while_locked():
    one = item(1, log_bridge=False)
    assert (one["title"], one["done"], one["action"]) == ("Read ChemStation's log", False,
                                                          "log-bridge")
    assert "nothing is ever sent to ChemStation" in one["detail"]
    assert item(2, log_bridge=False)["detail"] == "Waits for item 1."


def test_item_1_done_when_the_agent_reads_the_log():
    one = item(1)
    assert one["done"] is True and one["detail"] == "The GC PC reads ChemStation's log."


@pytest.mark.parametrize("over,words", [
    ({"block": None}, "Waiting for the GC PC's agent to report ChemStation's log."),
    ({"block_age_s": 900}, "The GC PC's last ChemStation report is 15 min old."),
    ({"block": OK_BLOCK}, "The GC PC isn't reading the log yet"),
    ({"block": dict(LOG_BLOCK, bridge="no-chemstation", detail="ChemStation's log isn't there")},
     "The GC PC can't read ChemStation's log: ChemStation's log isn't there."),
    ({"block": dict(LOG_BLOCK, bridge="no-chemstation", detail="ChemStation is not running")},
     "The GC PC can't read ChemStation's log: ChemStation is not running."),
])
def test_item_1_not_done_says_why(over, words):
    one = item(1, **over)
    assert one["done"] is False and one["detail"].startswith(words)


def test_item_2_found_through_the_log():
    two = item(2)
    assert two["done"] is False and two["action"] == "use-cs-name"
    assert two["detail"].startswith("Reading ChemStation's log. Its instrument name is D7096")
    assert item(2, inst_name="D7096")["done"] is True


def test_item_9_carries_the_lock():
    nine = item(9)
    # v9.4: the lock that is left is ChemStation's command line (test_v94_control_lock.py)
    assert nine["done"] is False and nine["action"] is None
    assert nine["detail"].startswith("Remote control needs ChemStation's command line")


def test_unlocked_item_1_is_still_the_bridge():
    f = facts(bridge_locked=None, bridge_enabled=True, block=OK_BLOCK, log_bridge=False)
    one = {i["item"]: i for i in rsr.items(f)}[1]
    assert (one["title"], one["done"], one["action"]) == ("Bridge on", True, "bridge")


@pytest.fixture()
def locked_hub(cshub, monkeypatch):           # noqa: F811
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)
    return cshub


def test_the_checklist_end_to_end(locked_hub):
    db = locked_hub.db
    run_setup.save_settings("gc2", {"settings": {"log_bridge": True, "cs_inst_name": "D7096"}},
                            by="Ryan", db=db)
    locked_hub.heartbeat("gc2", block=LOG_BLOCK)
    cl = run_setup.checklist("gc2", db=db, now=utcnow())
    one, two = cl["items"][0], cl["items"][1]
    assert one["done"] is True and one["title"] == "Read ChemStation's log"
    assert two["done"] is True
    assert cl["settings"]["log_bridge"] is True and cl["bridge_locked"] == TEXT


def test_control_stays_off_while_locked_whatever_is_done(locked_hub, monkeypatch):
    run_setup.save_settings("gc2", {"settings": {"log_bridge": True}}, by="Ryan",
                            db=locked_hub.db)
    locked_hub.heartbeat("gc2", block=dict(LOG_BLOCK, abort_supported=True, vial_supported=True,
                                           control_enabled=True))
    monkeypatch.setattr(rsr, "control_gate", lambda items, on: (True, None))
    assert run_setup.control_ok("gc2", db=locked_hub.db, now=utcnow()) == (False, 9)
