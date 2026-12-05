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
RUN_STATES = ("waiting", "starting", "running", "ended", "failed", "refused", "unknown",
              "removed", "skipped")
RUN_KINDS = ("sample", "test", "qc", "blank", "cal")      # sequence_rules.RUN_KINDS (kept in step by a test)
QC_RESOLUTIONS = ("rerun-qc", "treat-as-failed")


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
    """Removed, skipped, resolved, or ended. A ``qc`` run is settled only when
    it ended with a pass or fail first verdict or was resolved ``rerun-qc`` or
    ``treat-as-failed``: ``ran`` (or any other resolution) without a verdict
    leaves it unsettled. A waiting, starting or running run, a state or kind
    this module does not know, is never settled."""
    if r.state in ("removed", "skipped"):
        return True
    if r.state not in RUN_STATES or r.kind not in RUN_KINDS:
        return False
    if r.state == "waiting" or r.state in IN_FLIGHT:
        return False
    if r.kind == "qc":
        return (r.state == "ended" and r.verdict in JUDGED) or r.resolution in QC_RESOLUTIONS
    return r.resolution is not None or r.state == "ended"


def all_settled(runs: Iterable[RunFact]) -> bool:
    """Every run settled (true for no runs): the caller then finishes the sequence."""
    return all(settled(r) for r in runs)


def _in_order(runs: Iterable[RunFact]) -> list[RunFact]:
    return sorted(runs, key=lambda r: (r.position, r.id))


def next_waiting(runs: Iterable[RunFact]) -> RunFact | None:
    """The ``waiting`` run with the lowest position, or ``None``."""
    return next((r for r in _in_order(runs) if r.state == "waiting"), None)


def _unknown(r: RunFact) -> bool:
    """A state outside the nine, or (for a run still in play) a kind outside ``RUN_KINDS``."""
    return r.state not in RUN_STATES or (
        r.kind not in RUN_KINDS and r.state not in ("removed", "skipped"))


def _coverage(f: GateFacts, runs: list[RunFact], sample: RunFact) -> Decision | None:
    """Why ``sample`` may not start (a hold), or ``None`` when it may.

    QC only on holds every sample. Otherwise the nearest ``qc`` run before it (highest position below it, not
    ``removed``) decides: first verdict ``pass`` with resolution none or
    ``ran`` covers it, but only when the run ``ended`` (or is ``unknown``
    and resolved ``ran``); ``fail`` or ``treat-as-failed`` → ``qc-only``;
    anything else (no verdict, ``no-verdict``, ``rerun-qc``, skipped) →
    ``waiting-qc`` (``late`` as in row 6). No such run: QC only is on or the
    latest first verdict is a fail → ``qc-only``.
    """
    if f.qc_only:
        return Decision("hold", "qc-only")     # QC only holds every sample
    key = (sample.position, sample.id)
    before = [r for r in runs if r.kind == "qc" and r.state != "removed"
              and (r.position, r.id) < key]
    if not before:
        if f.qc_only or f.latest_first_verdict == "fail":
            return Decision("hold", "qc-only")
        return None
    q = before[-1]
    if q.resolution == "treat-as-failed":
        return Decision("hold", "qc-only")
    if q.state != "skipped" and q.resolution != "rerun-qc":
        counted = q.state == "ended" or (q.state == "unknown" and q.resolution == "ran")
        if q.verdict == "pass" and q.resolution in (None, "ran") and counted:
            return None
        if q.verdict == "fail":
            return Decision("hold", "qc-only")
    late = q.ended_at is not None and f.now - q.ended_at > timedelta(minutes=f.verdict_minutes)
    return Decision("hold", "waiting-qc", run_id=q.id, late=late)


def decide(f: GateFacts) -> Decision:
    """Spec §10, first match wins:

    1. sequence not starting/running/paused (cancelled, finished, or a draft
       the agent still asks about) → stop ``stopped``;
    2. control not ok → hold ``control-off`` (with the item), unless a trial
       window is open, only the switch is off (``control_item is None``) and
       the next waiting run is a ``blank`` on ``blank_vial``;
    3. paused → hold ``paused``;
    4. a run starting or running → hold ``run-in-progress`` (also a run whose
       report was lost: it stays ``starting`` until the outbox delivers it);
    5. a failed/refused/unknown run with no resolution, or a run whose state
       or kind is unknown → hold ``needs-a-person``;
    6. a ``qc`` run that ended and is not settled (a ``ran`` resolution does
       not settle it): no verdict yet → hold ``waiting-qc``
       (``late`` past ``verdict_minutes``); a verdict that is not pass or fail
       → hold ``no-limits``;
    7. the next waiting run is a ``sample`` and the nearest ``qc`` run before
       it has not passed (``_coverage``: a failed one → ``qc-only``, an
       unjudged one → ``waiting-qc``); with no ``qc`` before it, QC only on or
       a failed latest first verdict → ``qc-only``;
    8. no waiting run → hold ``nothing-to-run``;
    9. go with the first waiting run by position.
    """
    runs = _in_order(f.runs)
    upcoming = next_waiting(runs)
    if f.seq_state not in ACTIVE:
        return Decision("stop", "stopped")
    if not f.control_ok:
        trial = (f.trial_open and f.control_item is None and upcoming is not None
                 and upcoming.kind == "blank" and upcoming.vial == f.blank_vial)
        if not trial:
            return Decision("hold", "control-off", item=f.control_item)
    if f.seq_state == "paused":
        return Decision("hold", "paused")
    if any(r.state in IN_FLIGHT for r in runs):
        return Decision("hold", "run-in-progress")
    for r in runs:
        if _unknown(r) or (r.state in NEEDS_A_PERSON and r.resolution is None):
            return Decision("hold", "needs-a-person", run_id=r.id)
    for r in runs:
        if r.kind == "qc" and r.state in ("ended", "failed", "refused", "unknown") \
                and not settled(r):
            if r.verdict is None:
                late = (r.ended_at is not None
                        and f.now - r.ended_at > timedelta(minutes=f.verdict_minutes))
                return Decision("hold", "waiting-qc", run_id=r.id, late=late)
            if r.verdict not in JUDGED:
                return Decision("hold", "no-limits", run_id=r.id)
    if upcoming is not None and upcoming.kind == "sample":
        held = _coverage(f, runs, upcoming)
        if held is not None:
            return held
    if upcoming is None:
        return Decision("hold", "nothing-to-run")
    return Decision("go", "go", run_id=upcoming.id)


MAX_LEASE = 50


def lease(f: GateFacts, go_run_id: int) -> tuple[int, ...]:
    """The runs the agent may start on its own after the ``go`` for
    ``go_run_id`` while the hub is unreachable (spec D17, §10 "The lease").

    The ``waiting`` runs after the go run in position order, each one the
    gate would pass once the runs before it end normally: it stops after the
    first ``qc`` run (included: nothing starts after a QC nobody has judged)
    and before a ``sample`` that ``_coverage`` would hold (with the current
    verdicts), and before a run of an unknown kind. Empty when a waiting run
    sits before the go run. Empty when the go run is a
    ``qc`` run (or unknown), while a trial window is open, unless the sequence
    is ``running`` with control ok, and while any run other than the go run is
    neither settled nor waiting. At most ``MAX_LEASE`` runs.
    """
    if f.trial_open or f.seq_state != "running" or not f.control_ok:
        return ()
    runs = _in_order(f.runs)
    if any(r.id != go_run_id and r.state != "waiting" and not settled(r) for r in runs):
        return ()
    go = next((r for r in runs if r.id == go_run_id), None)
    if go is None or go.kind == "qc":
        return ()
    if any(r.state == "waiting" and (r.position, r.id) < (go.position, go.id) for r in runs):
        return ()                      # a lost-go re-send: the go run is not the next one
    out: list[int] = []
    for r in runs:
        if (r.position, r.id) <= (go.position, go.id) or r.state != "waiting":
            continue
        if r.kind not in RUN_KINDS or (r.kind == "sample" and _coverage(f, runs, r) is not None):
            break
        out.append(r.id)
        if r.kind == "qc" or len(out) == MAX_LEASE:
            break
    return tuple(out)


MAX_TABLE = 199          # with the go run, ChemStation's table holds at most 200 rows


def table(f: GateFacts, go_run_id: int) -> tuple[int, ...]:
    """v9.4 (spec §27): the runs after the ``go`` for ``go_run_id`` that the
    agent writes into ChemStation's sequence table with it, in position order.

    Like ``lease`` (only ``waiting`` runs, none before the go run, every other
    run settled or waiting, ``running`` with control ok, none in a trial),
    but it runs on past a ``qc`` run: the agent pauses ChemStation when a QC
    row's run starts, and resumes only on the hub's next go. A ``sample``
    stops the table when QC only is on, or when no ``qc`` run in the table
    comes before it and ``_coverage`` would hold it now; a run of an unknown
    kind stops it too. At most ``MAX_TABLE`` runs."""
    if f.trial_open or f.seq_state != "running" or not f.control_ok:
        return ()
    runs = _in_order(f.runs)
    if any(r.id != go_run_id and r.state != "waiting" and not settled(r) for r in runs):
        return ()
    go = next((r for r in runs if r.id == go_run_id), None)
    if go is None or go.kind not in RUN_KINDS:
        return ()
    if any(r.state == "waiting" and (r.position, r.id) < (go.position, go.id) for r in runs):
        return ()
    out: list[int] = []
    qc_in_table = go.kind == "qc"
    for r in runs:
        if (r.position, r.id) <= (go.position, go.id) or r.state != "waiting":
            continue
        if r.kind not in RUN_KINDS:
            break
        if r.kind == "sample" and (f.qc_only or (not qc_in_table
                                                 and _coverage(f, runs, r) is not None)):
            break
        out.append(r.id)
        qc_in_table = qc_in_table or r.kind == "qc"
        if len(out) == MAX_TABLE:
            break
    return tuple(out)
