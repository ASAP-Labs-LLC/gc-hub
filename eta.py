"""The finish-time estimate (spec §13 "ETA", master plan §3.6). Pure: the
caller passes ``now`` and the gaps; times are aware UTC ``datetime``s in and
ISO strings out."""
from __future__ import annotations

import math
import statistics
from datetime import datetime, timedelta

DEFAULT_CYCLE_MIN = 20.0
FALLBACK_CAP_MIN = 90.0
SEQUENCE_GAPS_USED = 20
SEQUENCE_GAPS_NEEDED = 5
HOLD_REASONS = ("paused", "qc-only", "needs-a-person")


def _minutes(values) -> list[float]:
    """The usable gaps: finite numbers above zero (never bools)."""
    out = []
    for value in values or ():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isfinite(value) and value > 0:
            out.append(float(value))
    return out


def cycle_minutes(sequence_gaps_min: list[float], day_gaps_min: list[float]) -> float:
    """One run's cycle time on this GC and method.

    The median of the last 20 start-to-start gaps of runs that followed one
    another in a sequence, when there are at least 5; else the median gap
    between consecutive same-day injections, at most 90; else 20. Gaps that
    are not positive finite numbers are ignored.
    """
    in_sequence = _minutes(sequence_gaps_min)[-SEQUENCE_GAPS_USED:]
    if len(in_sequence) >= SEQUENCE_GAPS_NEEDED:
        return float(statistics.median(in_sequence))
    same_day = _minutes(day_gaps_min)
    if same_day:
        return min(float(statistics.median(same_day)), FALLBACK_CAP_MIN)
    return DEFAULT_CYCLE_MIN


def _cycle(value) -> float:
    usable = _minutes([value])
    return usable[0] if usable else DEFAULT_CYCLE_MIN


def _iso(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat()


def estimate(now: datetime, *, current_started_at: datetime | None,
             current_cycle_min: float | None, waiting_cycles_min: list[float],
             hold_reason: str | None, held_since: datetime | None) -> dict:
    """``{"finish_at", "minutes_left", "on_hold", "hold_reason", "was_due_at"}``.

    Time left = the current run's ``max(0, cycle - elapsed)`` (a run started
    "in the future" has its whole cycle left; a missing cycle is 20) plus
    each waiting run's cycle (a missing or unusable one is 20).

    * On hold (``hold_reason`` in ``HOLD_REASONS``): ``finish_at`` and
      ``minutes_left`` are ``None``; ``was_due_at`` is the finish this
      estimate gave at ``held_since`` (``None`` without it).
    * Any other reason (``waiting-qc`` included) is not a hold: the estimate
      continues, and ``hold_reason`` comes back ``None``.
    * Nothing running and nothing waiting: ``finish_at`` ``None``,
      ``minutes_left`` ``0.0``.
    """
    waiting = [_cycle(c) for c in waiting_cycles_min or ()]
    has_work = current_started_at is not None or bool(waiting)

    def left_at(moment: datetime) -> float:
        current = 0.0
        if current_started_at is not None:
            elapsed = max(0.0, (moment - current_started_at).total_seconds() / 60.0)
            current = max(0.0, _cycle(current_cycle_min) - elapsed)
        return current + sum(waiting)

    if hold_reason in HOLD_REASONS:
        was_due = None
        if held_since is not None and has_work:
            was_due = _iso(held_since + timedelta(minutes=left_at(held_since)))
        return {"finish_at": None, "minutes_left": None, "on_hold": True,
                "hold_reason": hold_reason, "was_due_at": was_due}
    if not has_work:
        return {"finish_at": None, "minutes_left": 0.0, "on_hold": False, "hold_reason": None,
                "was_due_at": None}
    left = left_at(now)
    return {"finish_at": _iso(now + timedelta(minutes=left)), "minutes_left": round(left, 1),
            "on_hold": False, "hold_reason": None, "was_due_at": None}
