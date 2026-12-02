"""Contract §5 events and inventory: stored, acked, re-sent batches harmless."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub  # noqa: F401

import cs_status
import cs_store


def _ev(seq, kind="state", at="2026-12-01T09:00:00", **kw):
    return dict({"seq": seq, "at": at, "kind": kind, "from": "STANDBY", "to": "PRERUN",
                 "method": "SIMDISTB.M", "data_file": None, "detail": None}, **kw)


def test_events_are_stored_and_acked(cshub):
    acked = cs_status.add_events("gc2", [_ev(1), _ev(2, "pre-run"), _ev(5, "post-run")],
                                 db=cshub.db)
    assert acked == 5
    rows = cs_store.timeline.list_for("gc2", db=cshub.db)
    assert sorted(r["agent_seq"] for r in rows) == [1, 2, 5]
    assert {r["kind"] for r in rows} == {"state", "pre-run", "post-run"}
    assert all(r["at"] == "2026-12-01 09:00:00" for r in rows)


def test_a_resent_batch_is_acked_and_not_stored_twice(cshub):
    cs_status.add_events("gc2", [_ev(1), _ev(2)], db=cshub.db)
    assert cs_status.add_events("gc2", [_ev(1), _ev(2)], db=cshub.db) == 2
    assert len(cs_store.timeline.list_for("gc2", db=cshub.db)) == 2


def test_unknown_kinds_and_bad_times_are_acked_not_stored(cshub):
    acked = cs_status.add_events("gc2", [_ev(1, "teleport"), _ev(2, at="2026-12-01T09:00:00Z"),
                                         _ev(3)], db=cshub.db)
    assert acked == 3
    assert [r["agent_seq"] for r in cs_store.timeline.list_for("gc2", db=cshub.db)] == [3]


def test_an_empty_batch_acks_what_is_stored(cshub):
    cs_status.add_events("gc2", [_ev(4)], db=cshub.db)
    assert cs_status.add_events("gc2", [], db=cshub.db) == 4


@pytest.mark.parametrize("events", [
    "nope", [_ev(2), _ev(2)], [_ev(3), _ev(1)], [{"seq": True, "kind": "state"}],
    [{"seq": -1, "kind": "state"}], [_ev(i) for i in range(501)], ["x"]])
def test_bad_batches_are_400(cshub, events):
    with pytest.raises(cs_status.BadRequest):
        cs_status.add_events("gc2", events, db=cshub.db)


def test_long_strings_are_capped(cshub):
    cs_status.add_events("gc2", [_ev(1, detail="d" * 500)], db=cshub.db)
    assert len(cs_store.timeline.list_for("gc2", db=cshub.db)[0]["detail"]) == 200


def test_inventory_keeps_valid_method_names(cshub):
    n = cs_status.set_inventory("gc2", ["SIMDISTB.M", "bad name.M", "SIMDISTB.M", 7, "AF26.M"],
                                db=cshub.db)
    assert n == 2
    assert cs_store.inventory.names("gc2", db=cshub.db) == {"SIMDISTB.M", "AF26.M"}


@pytest.mark.parametrize("names", ["SIMDISTB.M", [f"M{i}.M" for i in range(501)]])
def test_bad_inventory_is_400(cshub, names):
    with pytest.raises(cs_status.BadRequest):
        cs_status.set_inventory("gc2", names, db=cshub.db)
