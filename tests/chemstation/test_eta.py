"""eta (master plan §3.6, spec §13): cycle times and the finish estimate."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import eta

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)


def test_constants():
    assert eta.DEFAULT_CYCLE_MIN == 20.0 and eta.FALLBACK_CAP_MIN == 90.0
    assert eta.HOLD_REASONS == ("paused", "qc-only", "needs-a-person")


def test_cycle_median_of_sequence_gaps_when_five_or_more():
    assert eta.cycle_minutes([30, 31, 29, 33, 30], [10, 10]) == 30.0
    assert eta.cycle_minutes([30, 31, 29, 33, 30, 28], []) == 30.0


def test_cycle_uses_only_the_last_20_sequence_gaps():
    gaps = [100.0] * 5 + [25.0] * 20
    assert eta.cycle_minutes(gaps, []) == 25.0
    gaps = [25.0] * 5 + [100.0] * 11 + [25.0] * 9   # all 25: median 25; last 20: 100
    assert eta.cycle_minutes(gaps, []) == 100.0


def test_cycle_four_sequence_gaps_fall_back_to_the_day():
    assert eta.cycle_minutes([30, 30, 30, 30], [40, 44, 50]) == 44.0


def test_cycle_day_gaps_capped_at_90():
    assert eta.cycle_minutes([], [95, 120, 200]) == 90.0


def test_cycle_nothing_known_is_20():
    assert eta.cycle_minutes([], []) == 20.0
    assert eta.cycle_minutes(None, None) == 20.0


def test_cycle_ignores_unusable_gaps():
    junk = [0, -5, float("nan"), float("inf"), True, "30", None]
    assert eta.cycle_minutes(junk + [30, 30, 30, 30], junk) == 20.0
    assert eta.cycle_minutes(junk, junk + [33]) == 33.0


def est(**kw):
    values = dict(current_started_at=None, current_cycle_min=None, waiting_cycles_min=[],
                  hold_reason=None, held_since=None)
    values.update(kw)
    return eta.estimate(NOW, **values)


def test_estimate_current_run_plus_waiting():
    out = est(current_started_at=NOW - timedelta(minutes=5), current_cycle_min=20.0,
              waiting_cycles_min=[20.0, 20.0])
    assert out == {"finish_at": "2026-12-01T15:55:00+00:00", "minutes_left": 55.0,
                   "on_hold": False, "hold_reason": None, "was_due_at": None}


def test_estimate_current_run_over_its_cycle_counts_zero():
    out = est(current_started_at=NOW - timedelta(minutes=30), current_cycle_min=20.0,
              waiting_cycles_min=[25.0])
    assert (out["finish_at"], out["minutes_left"]) == ("2026-12-01T15:25:00+00:00", 25.0)


def test_estimate_current_run_started_in_the_future_has_its_whole_cycle():
    out = est(current_started_at=NOW + timedelta(minutes=3), current_cycle_min=18.0)
    assert out["minutes_left"] == 18.0


def test_estimate_current_run_without_a_cycle_uses_20():
    out = est(current_started_at=NOW - timedelta(minutes=2), current_cycle_min=None)
    assert out["minutes_left"] == 18.0


def test_estimate_waiting_only():
    out = est(waiting_cycles_min=[20.0, 30.5, None, -1])
    assert out["minutes_left"] == 90.5
    assert out["finish_at"] == "2026-12-01T16:30:30+00:00"


def test_estimate_nothing_left():
    assert est() == {"finish_at": None, "minutes_left": 0.0, "on_hold": False,
                     "hold_reason": None, "was_due_at": None}


@pytest.mark.parametrize("reason", ["paused", "qc-only", "needs-a-person"])
def test_estimate_on_hold_shows_when_it_was_due(reason):
    out = est(current_started_at=NOW - timedelta(minutes=40), current_cycle_min=20.0,
              waiting_cycles_min=[20.0, 20.0], hold_reason=reason,
              held_since=NOW - timedelta(minutes=30))
    # At the hold (14:30) the run (started 14:20) had 10 min left, plus 40 waiting.
    assert out == {"finish_at": None, "minutes_left": None, "on_hold": True,
                   "hold_reason": reason, "was_due_at": "2026-12-01T15:20:00+00:00"}


def test_estimate_on_hold_without_held_since():
    out = est(waiting_cycles_min=[20.0], hold_reason="paused", held_since=None)
    assert (out["on_hold"], out["was_due_at"], out["finish_at"]) == (True, None, None)


def test_estimate_on_hold_with_nothing_left():
    out = est(hold_reason="qc-only", held_since=NOW)
    assert (out["on_hold"], out["was_due_at"]) == (True, None)


@pytest.mark.parametrize("reason", ["waiting-qc", "run-in-progress", "no-limits",
                                    "control-off", "nothing-to-run", "go"])
def test_estimate_other_reasons_are_not_a_hold(reason):
    out = est(current_started_at=NOW - timedelta(minutes=5), current_cycle_min=20.0,
              waiting_cycles_min=[20.0], hold_reason=reason, held_since=NOW)
    assert out == {"finish_at": "2026-12-01T15:35:00+00:00", "minutes_left": 35.0,
                   "on_hold": False, "hold_reason": None, "was_due_at": None}
