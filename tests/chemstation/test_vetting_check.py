"""Lane W (spec D19, §23): the LEM check (``vetting.check_lem``, the ticker
every 60 s) turns vetting on when LEM stops reading a GC or can't be reached
for 30 min, and off only when LEM reads the GC again and nothing of it waits.
LEM is a stub here (``fetch``); the real one is never reached."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from lane_h_helpers import UID2, cshub, utcnow  # noqa: F401

import cs_status
import cs_store
import lem_machines
import store
import vetting

T0 = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)


def _local(dt: datetime) -> str:
    """LEM's own form of a time: naive, the lab's local clock."""
    return dt.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")


def lem(*, live=None, last_poll=None, uid=UID2, extra=()):
    m = {"machine_uid": uid, "title": "Agilent GC 2", "status": "RED", "closed_reason": ""}
    if live is not None:
        m["live"] = live
    if last_poll is not None:
        m["last_poll"] = last_poll if isinstance(last_poll, str) else _local(last_poll)
    payload = {"machines": [m, *extra], "stale": False, "labcore_online": True}
    return lambda base_url: payload


def down(base_url):
    raise OSError("connection refused")


def check(cshub, fetch, now):
    return vetting.check_lem(db=cshub.db, now=now, fetch=fetch)


def st(cshub, iid="gc2"):
    return vetting.status(iid, db=cshub.db)


def _alerts(cshub) -> list:
    with store.connection(cshub.db) as conn:
        return [tuple(r) for r in conn.execute("SELECT event, title, body FROM alert_outbox "
                                               "ORDER BY id")]


# ── the parser ──────────────────────────────────────────────────────────────

def test_reading_parses_live_and_last_poll():
    when = datetime(2026, 12, 3, 7, 0, 0)               # naive: LEM's local clock
    got = lem_machines.reading({"machines": [{"machine_uid": "a", "live": True,
                                              "last_poll": when.isoformat()}]}, "a")
    assert got == {"found": True, "live": True,
                   "last_poll": when.astimezone().astimezone(timezone.utc)}
    aware = lem_machines.reading({"machines": [{"machine_uid": "a", "live": False,
                                                "last_poll": "2026-12-03T15:00:00+00:00"}]}, "a")
    assert aware == {"found": True, "live": False, "last_poll": T0}


@pytest.mark.parametrize("machine,want", [
    ({"machine_uid": "a"}, {"found": True, "live": None, "last_poll": None}),
    ({"machine_uid": "a", "live": "yes", "last_poll": "yesterday"},
     {"found": True, "live": None, "last_poll": None}),
    ({"machine_uid": "a", "live": 1, "last_poll": 1733238000},
     {"found": True, "live": None, "last_poll": None}),
    ({"machine_uid": "a", "last_poll": "2026-12-03T15:00:00" + "0" * 100},
     {"found": True, "live": None, "last_poll": None}),
    ({"machine_uid": "b", "live": True}, {"found": False, "live": None, "last_poll": None}),
])
def test_reading_refuses_junk(machine, want):
    assert lem_machines.reading({"machines": [machine]}, "a") == want


@pytest.mark.parametrize("payload", [None, [], {}, {"machines": "x"}, {"machines": [1, None]}])
def test_reading_of_no_list(payload):
    assert lem_machines.reading(payload, "a") == {"found": False, "live": None, "last_poll": None}


# ── on ──────────────────────────────────────────────────────────────────────

def test_a_stale_last_poll_turns_vetting_on_since_lems_last_poll(cshub):
    last = T0 - timedelta(minutes=31)
    check(cshub, lem(last_poll=last), T0)
    s = st(cshub)
    assert s["on"] and s["by"] == vetting.LEM_CHECK_BY
    assert s["since"] == cs_status.iso(last) and s["reason"] == "LEM stopped reading this GC."
    assert _alerts(cshub) == [("vetting-on", "GC-2: LEM isn't reading it",
                               "New results wait for approval in the hub.")]
    assert st(cshub, "gc1")["on"] is False                 # gc1 has no LEM machine


def test_a_fresh_last_poll_keeps_it_off_whatever_live_says(cshub):
    """Reading = a fresh last_poll, nothing else: LEM's live flag is ignored
    (it is false on every machine while LEM's live road is dark)."""
    for minutes, live in ((0, False), (10, None), (29, False)):
        check(cshub, lem(live=live, last_poll=T0 - timedelta(minutes=minutes)), T0)
    assert st(cshub)["on"] is False and _alerts(cshub) == []


def test_an_alternating_live_flag_never_flaps(cshub):
    """The review's probe: live true/false every minute with a fresh
    last_poll turns nothing on or off and sends no alert."""
    t, seen = T0, []
    for i in range(6):
        check(cshub, lem(live=(i % 2 == 0), last_poll=t - timedelta(seconds=30)), t)
        seen.append(st(cshub)["on"])
        t += timedelta(minutes=1)
    assert seen == [False] * 6 and _alerts(cshub) == []
    assert [e for e in store.instrument_events.list(instrument_id="gc2", db=cshub.db)
            if e["kind"].startswith("vetting")] == []


def test_a_machine_missing_from_lems_list_counts_as_unreachable(cshub):
    check(cshub, lem(last_poll=T0 - timedelta(minutes=5)), T0)          # known first
    gone = lem(uid="someone-else", last_poll=T0)
    check(cshub, gone, T0 + timedelta(minutes=1))
    check(cshub, gone, T0 + timedelta(minutes=30))
    assert st(cshub)["on"] is False                                       # 29 min: grace
    check(cshub, gone, T0 + timedelta(minutes=31))
    s = st(cshub)
    assert s["on"] and s["reason"] == "LEM doesn't list this GC's machine."
    assert s["since"] == cs_status.iso(T0 - timedelta(minutes=5))         # the last known poll
    assert _alerts(cshub)[-1][1] == "GC-2: LEM isn't reading it"


def test_a_machine_back_in_the_list_resets_its_grace(cshub):
    gone = lem(uid="someone-else", last_poll=T0)
    check(cshub, gone, T0)
    check(cshub, lem(last_poll=T0 + timedelta(minutes=20)), T0 + timedelta(minutes=20))
    check(cshub, gone, T0 + timedelta(minutes=21))
    check(cshub, gone, T0 + timedelta(minutes=45))
    assert st(cshub)["on"] is False                                       # 24 min since it was back


def test_every_state_change_sends_its_alert(cshub):
    """Re-review fix 1: an on and an off always alert, so the phone never
    says the opposite of the hub (the reviewer's off-then-on probe)."""
    t = T0
    check(cshub, lem(last_poll=t - timedelta(minutes=40)), t)             # on
    t += timedelta(minutes=1)
    check(cshub, lem(last_poll=t - timedelta(minutes=2)), t)              # fresh: off
    t += timedelta(minutes=29)
    check(cshub, lem(last_poll=t - timedelta(minutes=31)), t)             # stale again: on
    assert st(cshub)["on"] is True
    assert [a[0] for a in _alerts(cshub)] == ["vetting-on", "vetting-off", "vetting-on"]


def test_a_29_minute_old_check_in_does_not_turn_it_off(cshub):
    """Re-review fix 1 (hysteresis), the reviewer's sequence: on at T0; a
    check-in 29 min old is not "reading again" (off needs one at most 5 min
    old); the same poll going stale changes nothing; no contradicting alert."""
    check(cshub, lem(last_poll=T0 - timedelta(minutes=40)), T0)           # on
    t2 = T0 + timedelta(minutes=31)
    lp = t2 - timedelta(minutes=29)
    check(cshub, lem(last_poll=lp), t2)
    assert st(cshub)["on"] is True
    check(cshub, lem(last_poll=lp), t2 + timedelta(minutes=2))
    assert st(cshub)["on"] is True
    assert [a[0] for a in _alerts(cshub)] == ["vetting-on"]
    kinds = [e["kind"] for e in store.instrument_events.list(instrument_id="gc2", db=cshub.db)]
    assert kinds.count("vetting_on") == 1 and kinds.count("vetting_off") == 0


@pytest.mark.parametrize("age_min,off", [(5, True), (6, False), (20, False), (30, False)])
def test_off_needs_a_check_in_at_most_5_minutes_old(cshub, age_min, off):
    check(cshub, lem(last_poll=T0 - timedelta(hours=1)), T0)
    t = T0 + timedelta(minutes=40)
    check(cshub, lem(last_poll=t - timedelta(minutes=age_min)), t)
    assert st(cshub)["on"] is (not off)


@pytest.mark.parametrize("age_min,on", [(30, False), (31, True)])
def test_on_needs_a_check_in_more_than_30_minutes_old(cshub, age_min, on):
    check(cshub, lem(last_poll=T0 - timedelta(minutes=age_min)), T0)
    assert st(cshub)["on"] is on


def test_only_a_repeat_of_the_same_event_within_30_minutes_is_not_alerted(cshub):
    vetting._alert("gc2", "vetting-on", {"instrument": "GC-2"}, cshub.db, T0)
    vetting._alert("gc2", "vetting-on", {"instrument": "GC-2"}, cshub.db, T0 + timedelta(minutes=10))
    assert [a[0] for a in _alerts(cshub)] == ["vetting-on"]                # a repeat: dropped
    vetting._alert("gc2", "vetting-off", {"instrument": "GC-2"}, cshub.db, T0 + timedelta(minutes=11))
    vetting._alert("gc2", "vetting-on", {"instrument": "GC-2"}, cshub.db, T0 + timedelta(minutes=12))
    assert [a[0] for a in _alerts(cshub)] == ["vetting-on", "vetting-off", "vetting-on"]
    vetting._alert("gc1", "vetting-on", {"instrument": "GC-1"}, cshub.db, T0 + timedelta(minutes=12))
    assert len(_alerts(cshub)) == 4                                        # per GC
    vetting._alert("gc2", "vetting-on", {"instrument": "GC-2"}, cshub.db, T0 + timedelta(minutes=43))
    assert len(_alerts(cshub)) == 5                                        # 31 min after the last


def test_lem_unreachable_for_30_minutes_turns_it_on(cshub):
    check(cshub, lem(last_poll=T0 - timedelta(minutes=2)), T0)     # a good answer first
    check(cshub, down, T0 + timedelta(minutes=1))
    check(cshub, down, T0 + timedelta(minutes=30))
    assert st(cshub)["on"] is False                           # 29 min of no answer
    check(cshub, down, T0 + timedelta(minutes=31))
    s = st(cshub)
    assert s["on"] and s["reason"] == "LEM can't be reached."
    assert s["since"] == cs_status.iso(T0 - timedelta(minutes=2))    # the last known poll
    assert _alerts(cshub)[-1][1] == "GC-2: LEM can't be reached"


def test_a_good_answer_resets_the_unreachable_clock(cshub):
    check(cshub, down, T0)
    check(cshub, lem(last_poll=T0 + timedelta(minutes=20)), T0 + timedelta(minutes=20))
    check(cshub, down, T0 + timedelta(minutes=21))
    check(cshub, down, T0 + timedelta(minutes=40))
    assert st(cshub)["on"] is False                           # only 19 min since the good answer
    check(cshub, down, T0 + timedelta(minutes=52))
    assert st(cshub)["on"] is True


@pytest.mark.parametrize("payload", [{"machines": [], "warming": True, "labcore_online": False},
                                     {"error": "nope"}, ["x"]])
def test_an_empty_or_warming_answer_counts_as_unreachable(cshub, payload):
    check(cshub, lambda u: payload, T0)
    assert st(cshub)["on"] is False                           # not at once
    check(cshub, lambda u: payload, T0 + timedelta(minutes=31))
    assert st(cshub)["on"] is True


def test_disabled_gcs_and_gcs_without_a_lem_machine_are_never_touched(cshub):
    store.instruments.upsert({"id": "gc3", "lem_machine_uid": UID2}, db=cshub.db)   # disabled
    check(cshub, lem(last_poll=T0 - timedelta(hours=5)), T0)
    assert st(cshub)["on"] is True
    assert st(cshub, "gc1")["on"] is False and st(cshub, "gc3")["on"] is False


# ── off ─────────────────────────────────────────────────────────────────────

def _held(cshub, iid="gc2", lab="40304", dt="2026-12-03 07:30:00") -> int:
    sid = cshub.final_sample(iid, lab, dt)
    with store.connection(cshub.db) as conn:
        with store.write_txn(conn):
            cs_store.vetting.hold(sid, db=conn)
    return sid


def test_reading_again_with_nothing_waiting_turns_it_off(cshub):
    check(cshub, lem(last_poll=T0 - timedelta(hours=1)), T0)
    assert st(cshub)["on"]
    later = T0 + timedelta(minutes=40)        # past the 30-minute alert spacing
    check(cshub, lem(last_poll=later), later)
    s = st(cshub)
    assert s["on"] is False and s["ended_at"] == cs_status.iso(later)
    assert _alerts(cshub)[-1] == ("vetting-off", "GC-2: LEM is reading it again",
                                  "New results go out as usual.")
    (ev,) = [e for e in store.instrument_events.list(instrument_id="gc2", db=cshub.db)
             if e["kind"] == "vetting_off"]
    assert ev["by"] == vetting.LEM_CHECK_BY


def test_never_off_while_results_wait(cshub):
    check(cshub, lem(last_poll=T0 - timedelta(hours=1)), T0)
    sid = _held(cshub)
    for minutes in (10, 20, 30):
        t = T0 + timedelta(minutes=minutes)
        check(cshub, lem(last_poll=t), t)
        assert st(cshub)["on"] is True, minutes
    store.samples.update(sid, vetted_at=store.now_iso(), vetted_by="Ryan C", db=cshub.db)
    t = T0 + timedelta(minutes=40)
    check(cshub, lem(last_poll=t), t)
    assert st(cshub)["on"] is False


def test_a_person_turned_it_on_so_only_a_person_turns_it_off(cshub):
    vetting.turn_on("gc2", by="Ryan C (10.0.0.5)", reason="LEM numbers look wrong", db=cshub.db,
                    now=T0)
    check(cshub, lem(last_poll=T0), T0 + timedelta(minutes=1))
    assert st(cshub)["on"] is True and st(cshub)["by"] == "Ryan C (10.0.0.5)"


def test_a_manual_off_sticks_until_lem_is_seen_reading_again(cshub):
    stale = lem(last_poll=T0 - timedelta(hours=2))
    check(cshub, stale, T0)
    assert st(cshub)["on"]
    vetting.turn_off("gc2", by="Ryan C (10.0.0.5)", db=cshub.db, now=T0 + timedelta(minutes=1))
    for minutes in (2, 3, 60):
        check(cshub, stale, T0 + timedelta(minutes=minutes))
        assert st(cshub)["on"] is False, minutes
    t = T0 + timedelta(minutes=70)
    check(cshub, lem(last_poll=t), t)                         # reading: the check re-arms
    t2 = t + timedelta(minutes=45)
    check(cshub, lem(last_poll=t), t2)                        # stopped again
    assert st(cshub)["on"] is True and st(cshub)["since"] == cs_status.iso(t)


def test_a_manual_on_rearms_the_check(cshub):
    stale = lem(last_poll=T0 - timedelta(hours=2))
    check(cshub, stale, T0)
    vetting.turn_off("gc2", by="Ryan C", db=cshub.db, now=T0)
    vetting.turn_on("gc2", by="Ryan C", reason="back on", db=cshub.db, now=T0)
    vetting.turn_off("gc2", by=vetting.LEM_CHECK_BY, db=cshub.db, now=T0)   # (as the check would)
    check(cshub, stale, T0 + timedelta(minutes=1))
    assert st(cshub)["on"] is True


def test_the_check_never_raises(cshub, monkeypatch):
    monkeypatch.setattr(cs_store.vetting, "turn_on", lambda *a, **k: 1 / 0)
    out = check(cshub, lem(last_poll=T0 - timedelta(hours=2)), T0)
    assert out["errors"] == ["gc2"]


def test_a_listed_machine_with_no_last_poll_gets_the_grace(cshub):
    """Re-review fix 2: no check-in at all is "unknown", not "stopped"."""
    check(cshub, lem(last_poll=T0 - timedelta(minutes=3)), T0)            # known first
    nopoll = lem()                                                         # listed, no last_poll
    check(cshub, nopoll, T0 + timedelta(minutes=1))
    check(cshub, nopoll, T0 + timedelta(minutes=30))
    assert st(cshub)["on"] is False and _alerts(cshub) == []              # 29 min: grace
    check(cshub, nopoll, T0 + timedelta(minutes=31))
    s = st(cshub)
    assert s["on"] and s["since"] == cs_status.iso(T0 - timedelta(minutes=3))   # the last known poll


def test_a_last_poll_alternating_fresh_and_missing_never_flaps(cshub):
    """The reviewer's probe: fresh / missing every minute turns nothing on."""
    t, seen = T0, []
    for i in range(40):
        check(cshub, lem(last_poll=t - timedelta(seconds=30)) if i % 2 == 0 else lem(), t)
        seen.append(st(cshub)["on"])
        t += timedelta(minutes=1)
    assert not any(seen) and _alerts(cshub) == []
