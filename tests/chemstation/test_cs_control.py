"""Contract §5 control: issue, the long-poll (a Condition per GC), reports,
2-minute expiry, abort superseding undelivered requests, cancelled → 409."""
from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest

from lane_h_helpers import OK_BLOCK, cshub, utcnow  # noqa: F401

import cs_control
import cs_status
import cs_store
import store

PUBLIC = ("id", "op", "args", "issued_by", "issued_at", "expires_at")


def test_issue_validates(cshub):
    for op, args in (("run-sequence", {}), ("load-method", {"method": "bad name.M"}),
                     ("load-method", {}), ("wake", {"x": 1}), ("abort", "now")):
        with pytest.raises(cs_status.BadRequest):
            cs_control.issue("gc2", op, args, by="t", db=cshub.db)
    with pytest.raises(cs_status.NotFound):
        cs_control.issue("nope", "wake", {}, by="t", db=cshub.db)
    req = cs_control.issue("gc2", "load-method", {"method": "SIMDISTB.M"}, by="Ryan (10.0.0.5)",
                           db=cshub.db)
    assert req["id"].startswith("csr_") and req["state"] == "pending"
    assert req["args"] == {"method": "SIMDISTB.M"} and req["issued_by"] == "Ryan (10.0.0.5)"


def test_wait_returns_a_pending_request_once(cshub):
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    got = cs_control.wait_for("gc2", wait_s=1, db=cshub.db)
    assert got == {k: req[k] for k in PUBLIC}
    assert cs_store.requests.get(req["id"], db=cshub.db)["state"] == "delivered"
    t0 = time.monotonic()
    assert cs_control.wait_for("gc2", wait_s=0.3, db=cshub.db) is None
    assert 0.25 <= time.monotonic() - t0 < 2.0


def test_another_gcs_request_is_never_delivered(cshub):
    cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    assert cs_control.wait_for("gc1", wait_s=0.1, db=cshub.db) is None


def test_a_request_issued_mid_wait_comes_back_at_once(cshub):
    box = {}

    def waiter():
        t0 = time.monotonic()
        box["req"] = cs_control.wait_for("gc2", wait_s=10, db=cshub.db)
        box["took"] = time.monotonic() - t0

    t = threading.Thread(target=waiter)
    t.start()
    time.sleep(0.3)
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    t.join(5)
    assert box["req"]["id"] == req["id"] and box["took"] < 2.0


def test_abort_supersedes_undelivered_requests(cshub):
    a = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    b = cs_control.issue("gc2", "load-method", {"method": "SIMDISTB.M"}, by="t", db=cshub.db)
    c = cs_control.issue("gc2", "abort", {}, by="t", db=cshub.db)
    assert [cs_store.requests.get(x["id"], db=cshub.db)["state"] for x in (a, b, c)] == \
        ["cancelled", "cancelled", "pending"]
    assert cs_control.wait_for("gc2", wait_s=1, db=cshub.db)["id"] == c["id"]
    code, body = cs_control.report("gc2", a["id"], {"state": "accepted"}, db=cshub.db)
    assert code == 409 and body["state"] == "cancelled"


def test_a_request_expires_after_two_minutes(cshub):
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db,
                           now=utcnow() - timedelta(minutes=3))
    assert cs_control.wait_for("gc2", wait_s=0.1, db=cshub.db) is None
    code, body = cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db)
    assert code == 409 and body["state"] == "expired"


def test_expire_due_counts_once(cshub):
    cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db, now=utcnow() - timedelta(minutes=5))
    assert cs_control.expire_due(db=cshub.db) == 1
    assert cs_control.expire_due(db=cshub.db) == 0


def test_report_flow_and_repeats(cshub):
    req = cs_control.issue("gc2", "load-method", {"method": "SIMDISTB.M"}, by="t", db=cshub.db)
    cs_control.wait_for("gc2", wait_s=1, db=cshub.db)
    assert cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db) == (200, {"ok": True})
    assert cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db) == (200, {"ok": True})
    code, _ = cs_control.report("gc2", req["id"], {"state": "done", "detail": "loaded",
                                                   "status_after": OK_BLOCK}, db=cshub.db)
    assert code == 200
    row = cs_store.requests.get(req["id"], db=cshub.db)
    assert row["state"] == "done" and row["accepted_at"] and row["finished_at"]
    assert row["status_after"]["bridge"] == "ok" and row["detail"] == "loaded"
    code, body = cs_control.report("gc2", req["id"], {"state": "accepted"}, db=cshub.db)
    assert code == 409 and body["state"] == "done"


def test_unknown_or_foreign_request_is_404(cshub):
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    assert cs_control.report("gc1", req["id"], {"state": "accepted"}, db=cshub.db)[0] == 404
    assert cs_control.report("gc2", "csr_nope", {"state": "accepted"}, db=cshub.db)[0] == 404


@pytest.mark.parametrize("body", [{"state": "maybe"}, {}, "accepted", {"state": None}])
def test_a_bad_report_is_400(cshub, body):
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    assert cs_control.report("gc2", req["id"], body, db=cshub.db)[0] == 400


def test_an_idle_poll_takes_no_write_lock(cshub, monkeypatch):
    """Lane H review: the long-poll looks for a pending request with a plain
    read and takes the write lock only when there is one."""
    takes = []
    real = cs_store.requests.take_next
    monkeypatch.setattr(cs_store.requests, "take_next",
                        lambda *a, **k: takes.append(1) or real(*a, **k))
    assert cs_control.wait_for("gc2", wait_s=0.3, db=cshub.db) is None
    assert takes == []
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    assert cs_control.wait_for("gc2", wait_s=1, db=cshub.db)["id"] == req["id"] and takes == [1]


def test_a_locked_database_is_another_poll_not_an_error(cshub, monkeypatch):
    import sqlite3

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(cs_store.requests, "has_pending", locked)
    assert cs_control.wait_for("gc2", wait_s=0.3, db=cshub.db) is None
    monkeypatch.undo()
    cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    monkeypatch.setattr(cs_store.requests, "take_next", locked)
    assert cs_control.wait_for("gc2", wait_s=0.3, db=cshub.db) is None


def test_a_request_the_hub_did_not_announce_is_found_by_the_fallback_poll(cshub, monkeypatch):
    monkeypatch.setattr(cs_control, "POLL_SECONDS", 0.2)
    box = {}

    def waiter():
        box["req"] = cs_control.wait_for("gc2", wait_s=5, db=cshub.db)
    t = threading.Thread(target=waiter)
    t.start()
    time.sleep(0.3)
    req = cs_store.requests.add(iid="gc2", op="wake", args={}, by="t", at=store.now_iso(),
                                expires_at=cs_status.iso(utcnow() + timedelta(minutes=2)),
                                db=cshub.db)                  # straight into the store: no wake
    t0 = time.monotonic()
    t.join(5)
    assert box["req"]["id"] == req["id"] and time.monotonic() - t0 < 1.0


def test_issue_wakes_a_waiting_poll_within_half_a_second(cshub):
    """Lane H review: issue() wakes the GC's long-poll (not the 5 s fallback)."""
    box = {}

    def waiter():
        box["req"] = cs_control.wait_for("gc2", wait_s=10, db=cshub.db)
        box["back"] = time.monotonic()
    t = threading.Thread(target=waiter)
    t.start()
    time.sleep(0.3)
    issued = time.monotonic()
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    t.join(10)
    assert box["req"]["id"] == req["id"] and box["back"] - issued < 0.5
