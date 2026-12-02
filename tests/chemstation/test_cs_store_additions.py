"""Contract note 2: the three reads lane H adds to cs_store."""
from __future__ import annotations

from lane_h_helpers import cshub, make_sequence, timeline_event  # noqa: F401

import cs_store
import store


def test_timeline_max_seq(cshub):
    assert cs_store.timeline.max_seq("gc2", db=cshub.db) == -1
    cs_store.timeline.add_many("gc2", [timeline_event(3, "state"), timeline_event(7, "pre-run")],
                               received_at=store.now_iso(), db=cshub.db)
    assert cs_store.timeline.max_seq("gc2", db=cshub.db) == 7
    assert cs_store.timeline.max_seq("gc1", db=cshub.db) == -1


def test_runs_by_sample(cshub):
    sid = cshub.final_sample("gc2", "26-1183", "2026-12-01 10:00:00")
    _seq, (_blank, run) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank"},
                                                   {"name": "26-1183", "kind": "sample"}])
    assert cs_store.runs.by_sample(sid, db=cshub.db) is None
    cs_store.runs.update(run, sample_id=sid, db=cshub.db)
    assert cs_store.runs.by_sample(sid, db=cshub.db)["id"] == run


def test_verdicts_list_for_newest_first(cshub):
    a = cshub.final_sample("gc2", "AF26", "2026-12-01 08:00:00")
    b = cshub.final_sample("gc2", "AF26", "2026-12-01 09:00:00")
    for sid, dt in ((a, "2026-12-01 08:00:00"), (b, "2026-12-01 09:00:00")):
        cs_store.verdicts.add(sample_id=sid, revision=1, instrument_id="gc2", run_id=None,
                              qc_name="AF26", injection_dt=dt, at=store.now_iso(), outcome="pass",
                              reason="ok", cuts=[{"test": "IBP", "ok": True}],
                              limits={"source": "lem"}, first=True, db=cshub.db)
    rows = cs_store.verdicts.list_for("gc2", db=cshub.db)
    assert [r["sample_id"] for r in rows] == [b, a]
    assert rows[0]["cuts"] == [{"test": "IBP", "ok": True}]
    assert rows[0]["limits"] == {"source": "lem"}
    assert cs_store.verdicts.list_for("gc1", db=cshub.db) == []
