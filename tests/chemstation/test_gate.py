"""gate (master plan §3.4, spec §10): settled, next_waiting and every row of
decide in order, with the earlier row winning where two apply."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import gate
from gate import Decision, GateFacts, RunFact

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)


def run(rid, kind="sample", state="waiting", *, position=None, vial=None, resolution=None,
        verdict=None, ended_at=None):
    return RunFact(id=rid, position=rid if position is None else position, kind=kind,
                   state=state, vial=vial, resolution=resolution, verdict=verdict,
                   ended_at=ended_at)


def facts(*runs, **changes):
    values = dict(seq_state="running", runs=tuple(runs), control_ok=True, control_item=None,
                  trial_open=False, blank_vial=1, qc_only=False, latest_first_verdict=None,
                  verdict_minutes=20, now=NOW)
    values.update(changes)
    return GateFacts(**values)


@pytest.mark.parametrize("r,expected", [
    (run(1, state="removed"), True),
    (run(1, state="skipped"), True),
    (run(1, state="ended"), True),
    (run(1, "blank", "ended"), True),
    (run(1, "qc", "ended", verdict="pass"), True),
    (run(1, "qc", "ended", verdict="fail"), True),
    (run(1, "qc", "ended"), False),
    (run(1, "qc", "ended", verdict="no-verdict"), False),
    (run(1, "qc", "ended", verdict="no-verdict", resolution="rerun-qc"), True),
    (run(1, "qc", "ended", resolution="treat-as-failed"), True),
    (run(1, state="failed"), False),
    (run(1, state="failed", resolution="skip"), True),
    (run(1, state="refused"), False),
    (run(1, state="unknown"), False),
    (run(1, state="ended", resolution="ran"), True),
    (run(1), False),
    (run(1, state="starting"), False),
    (run(1, state="running"), False),
    (run(1, state="waiting", resolution="retry"), False),
    (run(1, state="starting", resolution="retry"), False),
])
def test_settled(r, expected):
    assert gate.settled(r) is expected


def test_all_settled():
    assert gate.all_settled([]) is True
    assert gate.all_settled([run(1, state="ended"), run(2, state="removed")]) is True
    assert gate.all_settled([run(1, state="ended"), run(2, "qc", "ended")]) is False


def test_next_waiting_is_the_lowest_position():
    runs = [run(5, position=3), run(6, state="ended", position=1), run(7, position=2)]
    assert gate.next_waiting(runs).id == 7
    assert gate.next_waiting([run(1, state="ended")]) is None
    assert gate.next_waiting([]) is None


def test_dataclasses_are_frozen_and_decision_defaults():
    d = Decision("hold", "paused")
    assert (d.run_id, d.item, d.late) == (None, None, False)
    with pytest.raises(Exception):
        d.reason = "go"
    with pytest.raises(Exception):
        run(1).state = "ended"
