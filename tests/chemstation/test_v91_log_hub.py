"""v9.1 (spec §24 "Settings and rollback", "Heartbeat block"): a GC's
``log_bridge`` setting reaches its agent as ``cs_config.log_enabled``; the
hub keeps the log bridge's block (``service: "log"``, ``detail``). DDE stays
locked: ``bridge_enabled`` and ``dde_service`` are still refused."""
from __future__ import annotations

import json

import pytest

from lane_h_helpers import cshub  # noqa: F401

import cs_rules
import cs_settings
import cs_status
import run_setup
import store


@pytest.fixture()
def hub(cshub, monkeypatch):                         # noqa: F811
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)       # as shipped
    return cshub


LOG_BLOCK = {"bridge": "ok", "service": "log", "cp_status": None, "acq_status": "PRERUN",
             "acq_status_since": "2026-12-03T10:42:22", "method_on": 0, "sequence_on": 0,
             "method": "SIMDISTB.M", "data_file": "S0001.D", "sample": None, "inst_name": "D7096",
             "control_enabled": False, "run": None, "abort_supported": False,
             "vial_supported": False, "polled_at": "2026-12-03T10:43:00", "detail": None}


def test_log_bridge_is_a_setting_off_by_default():
    assert cs_settings.DEFAULTS["log_bridge"] is False
    assert cs_settings.clean({"log_bridge": True})["log_bridge"] is True
    with pytest.raises(cs_settings.CsSettingsError) as exc:
        cs_settings.clean({"log_bridge": "yes"})
    assert exc.value.field == "log_bridge"


def test_a_stored_row_keeps_it(hub):
    out = cs_settings.from_row(json.dumps({"log_bridge": True, "bridge_enabled": True,
                                           "dde_service": "HPCORE"}))
    assert out["log_bridge"] is True
    assert out["bridge_enabled"] is False and out["dde_service"] is None       # still locked


def test_the_heartbeat_sends_log_enabled(hub):
    run_setup.save_settings("gc2", {"settings": {"log_bridge": True}}, by="Ryan", db=hub.db)
    assert cs_status.heartbeat_answer("gc2", db=hub.db)["cs_config"] == {
        "enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10,
        "log_enabled": True, "macro_mode": "cp", "macro_cp_guard": True,
        "macro_cmd_encoding": "utf-16-le", "macro_install_allowed": False,
        "abort_wait_s": 60}     # v9.5
    run_setup.save_settings("gc2", {"settings": {"log_bridge": False}}, by="Ryan", db=hub.db)
    assert cs_status.heartbeat_answer("gc2", db=hub.db)["cs_config"]["log_enabled"] is False


def test_a_gc_never_saved_gets_it_off(hub):
    cfg = cs_status.heartbeat_answer("gc2", db=hub.db)["cs_config"]
    assert cfg["log_enabled"] is False and cfg["enabled"] is False


@pytest.mark.parametrize("settings", [{"bridge_enabled": True}, {"dde_service": "HPCORE"},
                                      {"log_bridge": True, "bridge_enabled": True}])
def test_dde_stays_refused_on_the_same_route(hub, settings):
    with pytest.raises(cs_settings.CsSettingsError):
        run_setup.save_settings("gc2", {"settings": settings}, by="Ryan", db=hub.db)
    assert cs_settings.from_row(store.instruments.get("gc2", db=hub.db).get("cs_settings"))[
        "log_bridge"] is False


def test_the_block_of_the_log_bridge_is_kept(hub):
    cs_status.record_block("gc2", cs_status.clean_block(LOG_BLOCK), db=hub.db)
    st = cs_status.status("gc2", db=hub.db)
    assert st["block"] == LOG_BLOCK and st["state"] == "PRERUN"
    missing = dict(LOG_BLOCK, bridge="no-chemstation", acq_status=None,
                   detail="ChemStation's log isn't there")
    assert cs_status.clean_block(missing)["detail"] == "ChemStation's log isn't there"
    assert len(cs_status.clean_block(dict(LOG_BLOCK, detail="x" * 999))["detail"]) == 200
    assert cs_status.clean_block(dict(LOG_BLOCK, detail=7))["detail"] is None


def test_a_v9_0_block_without_detail_still_reads(hub):
    old = {k: v for k, v in LOG_BLOCK.items() if k != "detail"}
    assert cs_status.clean_block(old)["detail"] is None



def test_the_agent_s_log_block_passes_the_hub_unchanged():
    """The contract: every key the agent's log bridge sends is one the hub keeps."""
    import sys
    from datetime import datetime
    from pathlib import Path
    agent = str(Path(__file__).resolve().parents[2] / "agent")
    if agent not in sys.path:
        sys.path.insert(0, agent)
    from gc_agent.chemstation import corelog, logrules
    r = logrules.Rules()
    [ln] = corelog.parse_physical("Instr 1[2026-12-03 10:42:22.249]: ACQ: AcqSetNewAcqCpStatus: "
                                  "PRERUN")
    r.feed([ln])
    for block in (r.block(log_found=True, inst_name="D7096", control_enabled=False,
                          polled_at=datetime(2026, 12, 3, 10, 43)),
                  r.block(log_found=False, inst_name=None, control_enabled=False, polled_at=None)):
        assert cs_status.clean_block(block) == block


def test_the_hub_reads_the_agent_s_abort_words():
    import sys
    from pathlib import Path
    agent = str(Path(__file__).resolve().parents[2] / "agent")
    if agent not in sys.path:
        sys.path.insert(0, agent)
    from gc_agent.chemstation import logrules
    assert cs_status.ABORT_INSTRUMENT == logrules.ABORT_INSTRUMENT
    assert cs_status.ABORT_PERSON == logrules.ABORT_PERSON
    # the closed words the hub tells apart (cs_status._log_alerts)
    assert "crashed" in logrules.CRASHED and "unexpectedly" in logrules.CLOSED_UNEXPECTED
    assert "crashed" not in logrules.CLOSED_UNEXPECTED + logrules.CLOSED_NORMAL
    assert "unexpectedly" not in logrules.CLOSED_NORMAL


def test_the_live_summary_carries_the_log_s_sequence(hub):
    """Review item 7: the instrument card words the log's state as the run page does."""
    cs_status.reset_live()
    cs_status.record_block("gc2", cs_status.clean_block(dict(LOG_BLOCK, sequence_on=1)), db=hub.db)
    s = cs_status.live_summary()["gc2"]
    assert (s["state"], s["service"], s["sequence_on"]) == ("PRERUN", "log", 1)


def test_the_table_note_passes_the_hub_unchanged_only_when_sent():
    """v9.4 round 3: a v9.4 log bridge adds ``table_note`` (why the lab's table
    wasn't put back); the hub keeps it exactly as sent (a string under the cap,
    or None) and adds no key to a block without it."""
    import sys
    from datetime import datetime
    from pathlib import Path
    agent = str(Path(__file__).resolve().parents[2] / "agent")
    if agent not in sys.path:
        sys.path.insert(0, agent)
    from gc_agent.chemstation import logrules
    r = logrules.Rules()
    base = r.block(log_found=True, inst_name="D7096", control_enabled=False,
                   polled_at=datetime(2026, 12, 3, 10, 43))
    base.update(macro="ok", macro_version="9.5.0")             # v9.5 (v9.4: cmdline)
    assert "table_note" not in cs_status.clean_block(base)
    for note in (None, "the lab's table wasn't put back: ChemStation's table has changed since "
                       "the test table was written"):
        block = dict(base, table_note=note)
        assert cs_status.clean_block(block) == block
    long = cs_status.clean_block(dict(base, table_note="x" * 999))["table_note"]
    assert long == "x" * cs_status.TEXT_MAX
    assert cs_status.clean_block(dict(base, table_note=7))["table_note"] is None
