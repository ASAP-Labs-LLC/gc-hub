"""The gate (spec §10, master plan §3.4): one pure answer to every
``POST /api/agent/chemstation/sequences/<id>/next``.

``decide`` walks spec §10's rows in order and the first that applies wins.
It returns codes only (``Decision.reason``); the run page words them
(``static/js/run_view.js``). Times are aware UTC ``datetime``s.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

ACTIVE = ("starting", "running", "paused")
IN_FLIGHT = ("starting", "running")
NEEDS_A_PERSON = ("failed", "refused", "unknown")
JUDGED = ("pass", "fail")


@dataclass(frozen=True)
class RunFact:
    id: int
    position: int
    kind: str                  # RUN_KINDS
    state: str                 # waiting|starting|running|ended|failed|refused|unknown|removed|skipped
    vial: int | None
    resolution: str | None     # retry|skip|ran|rerun-qc|treat-as-failed|None
    verdict: str | None        # qc runs: first verdict outcome pass|fail|no-verdict, else None
    ended_at: datetime | None


@dataclass(frozen=True)
class GateFacts:
    seq_state: str
    runs: tuple[RunFact, ...]
    control_ok: bool           # cs_control_enabled AND run_setup items 1,2,3,5,8 pass
    control_item: int | None   # the first failing item (None when only the switch is off)
    trial_open: bool
    blank_vial: int
    qc_only: bool
    latest_first_verdict: str | None   # GC's newest first verdict since QC only last ended
    verdict_minutes: int
    now: datetime


@dataclass(frozen=True)
class Decision:
    decision: str              # go|hold|stop
    reason: str                # stopped|control-off|paused|run-in-progress|needs-a-person|
                               # waiting-qc|no-limits|qc-only|nothing-to-run|go
    run_id: int | None = None  # go: the run to start; needs-a-person/waiting-qc/no-limits: the run
    item: int | None = None    # control-off: the failing checklist item
    late: bool = False         # waiting-qc past verdict_minutes


def settled(r: RunFact) -> bool:
    """Removed, skipped, resolved, or ended (a ``qc`` run only with a pass or
    fail verdict). A waiting, starting or running run is never settled, even
    with a resolution left on it."""
    if r.state == "waiting" or r.state in IN_FLIGHT:
        return False
    if r.state in ("removed", "skipped") or r.resolution is not None:
        return True
    return r.state == "ended" and (r.kind != "qc" or r.verdict in JUDGED)


def all_settled(runs: Iterable[RunFact]) -> bool:
    """Every run settled (true for no runs): the caller then finishes the sequence."""
    return all(settled(r) for r in runs)


def _in_order(runs: Iterable[RunFact]) -> list[RunFact]:
    return sorted(runs, key=lambda r: (r.position, r.id))


def next_waiting(runs: Iterable[RunFact]) -> RunFact | None:
    """The ``waiting`` run with the lowest position, or ``None``."""
    return next((r for r in _in_order(runs) if r.state == "waiting"), None)
