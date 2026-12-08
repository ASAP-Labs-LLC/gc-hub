"""v9.5.2: the hub keeps what ChemStation is doing now (the agent's stage, RT, the
run's likely length, the vial, the sequence line), cleaned, for the status line and
v9.6's tray, timeline and cards."""
from __future__ import annotations

import cs_status

BLOCK = {"bridge": "ok", "service": "log", "acq_status": "RUN", "sequence_on": 1,
         "stage": "Data capture", "run_time_min": 6.3, "run_time_at": "2026-12-07T17:44:47",
         "expected_run_min": 11.6, "vial": 1, "seq_line": 1}


def test_the_block_keeps_the_run_status_cleaned():
    b = cs_status.clean_block(BLOCK)
    assert {k: b[k] for k in cs_status.RUN_STATUS_KEYS} == {
        "stage": "Data capture", "run_time_min": 6.3, "run_time_at": "2026-12-07 17:44:47",
        "expected_run_min": 11.6, "vial": 1, "seq_line": 1}
    bad = cs_status.clean_block(dict(BLOCK, run_time_min="6", expected_run_min=-1, vial=True,
                                     stage=None, run_time_at="soon"))
    assert [bad[k] for k in ("run_time_min", "expected_run_min", "vial", "stage", "run_time_at")] \
        == [None, None, None, None, None]


def test_an_older_agents_block_has_none_of_it():
    b = cs_status.clean_block({"bridge": "ok", "service": "log", "acq_status": "RUN"})
    assert not any(k in b for k in cs_status.RUN_STATUS_KEYS)


def test_the_live_summary_carries_it_for_the_cards(cshub):     # noqa: F811
    cshub.ready()
    cshub.heartbeat("gc2", block=dict(BLOCK, polled_at="2026-12-07T17:44:48"))
    cs_status.refresh_live(db=cshub.db)
    rs = cs_status.live_summary()["gc2"]["run_status"]
    # v10.1.1: with its age (cs_status.run_status_age_s, on the GC's own clock plus the hub's
    # since: this block came with no agent_time, so the hub's since alone)
    age = rs.pop("age_s")
    assert isinstance(age, float) and 0 <= age < 5
    assert rs == {"stage": "Data capture", "run_time_min": 6.3, "run_time_at": "2026-12-07 17:44:47",
                  "expected_run_min": 11.6, "vial": 1, "seq_line": 1, "polled_at": "2026-12-07 17:44:48"}


from lane_h_helpers import cshub  # noqa: E402,F401
