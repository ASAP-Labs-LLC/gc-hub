"""The words of every alert (spec §12, master plan §3.7; sent by Web Push since v9.3). Pure.

No customer names or Lab IDs, ever (decision D7): ``compose`` reads only
``ALLOWED_FACTS`` and re-renders each one: numbers through ``format``, the
instrument and person names only when they pass a strict character check,
cuts, ChemStation states, finish times and reason codes only from fixed
lists. Anything else is dropped or replaced by fixed words.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping

import cs_rules

EVENTS = {  # event: priority (urgent: stays on screen until clicked; high, default)
    "qc-failed": "urgent", "sequence-paused": "urgent", "qc-late": "urgent", "qc-no-limits": "urgent",
    "agent-offline": "urgent", "pc-used": "high", "agent-restarted": "high",
    "sequence-started": "default", "run-starting": "default",
    "sequence-progress": "default", "sequence-heartbeat": "default",
    "sequence-finished": "default",
    "qc-only-ended": "default",
    "offline-runs": "default",
    # lane W (spec D19, §23): LEM-down vetting per GC
    "vetting-on": "high", "vetting-off": "default",
    # v9.1 (spec §24): from ChemStation's own log, during ChemStation's own sequences
    "gc-stuck": "urgent", "gc-error": "urgent", "cs-closed-unexpectedly": "urgent",
    "cs-crashed": "urgent", "cs-closed": "default", "run-aborted": "urgent",
    "test": "default"}
ALLOWED_FACTS = ("instrument", "cut", "value", "low", "high", "vial", "minutes", "state",
                 "runs", "done", "total", "percent", "finish", "person", "reason_code")
CUT_LABELS = ("IBP", "5%", "10%", "20%", "30%", "40%", "50%", "60%", "70%", "80%", "90%",
              "95%", "FBP")
REASON_CODES = ("stuck", "error", "no-injection", "refused", "failed", "unknown",
                "table-occupied",
                "external-run", "restarted", "agent-offline",
                "lem-stopped", "lem-missing", "lem-unreachable",   # lane W: why vetting turned on
                "instrument-error", "instrument-error-stopped")    # v9.1: a run aborted
CS_STATES = ("STANDBY", "PRERUN", "INJECTING", "RUN", "POSTRUN", "NOTREADY", "ERROR", "BREAK",
             "READY", "BUSY")
_NAME_RE = re.compile(r"[A-Za-z0-9 _.\-]{1,40}")
_TIME_RE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_CUT_TAIL_RE = re.compile(r"(?:^|\s)(ibp|fbp|(\d{1,2})%(?: recovery)?)$")


def _name(value, fallback: str | None) -> str | None:
    """A name from the hub's own records, or ``fallback`` when it is absent or
    holds anything but letters, digits, space, ``_ . -`` (1–40)."""
    if value is None:
        return fallback
    if isinstance(value, str) and _NAME_RE.fullmatch(value.strip()):
        return value.strip()
    return fallback


def _cut(value) -> str | None:
    """A known cut label, from a label or a LEM test name's ending."""
    if not isinstance(value, str):
        return None
    if value in CUT_LABELS:
        return value
    match = _CUT_TAIL_RE.search(value.rsplit(",", 1)[-1].strip().casefold())
    if match is None:
        return None
    label = match.group(1).upper() if match.group(2) is None else f"{int(match.group(2))}%"
    return label if label in CUT_LABELS else None


BIG = 1_000_000            # |x| at or past this shows as ">999999" (never a 300-digit body)


def _number(value):
    """An ``int`` or finite ``float`` (never a ``bool`` or a string), else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _shown(number, spec: str) -> str:
    if abs(number) >= BIG:
        return ">999999" if number > 0 else "<-999999"
    return format(float(number), spec)


def _reading(value) -> str | None:
    number = _number(value)
    return None if number is None else _shown(number, ".1f")


def _minutes(value) -> str | None:
    number = _number(value)
    return None if number is None or number < 0 else _shown(number, ".0f")


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _vial(value) -> str | None:
    ok = cs_rules.valid_vial(value, cs_rules.TRAY_MAX)
    return str(value) if ok else None


def _count_str(n: int) -> str:
    return ">999999" if n >= BIG else str(n)


def _runs(n: int) -> str:
    return f"{n} run" if n == 1 else f"{_count_str(n)} runs"


def compose(event: str, facts: Mapping) -> tuple[str, str, str]:
    """``(title, body, priority)`` for one alert; ``ValueError`` for an unknown event."""
    if event not in EVENTS:
        raise ValueError(f"unknown alert event: {event!r}")
    raw = facts if isinstance(facts, Mapping) else {}
    f = {key: raw.get(key) for key in ALLOWED_FACTS}
    gc = _name(f["instrument"], None)
    who = gc or "The GC"
    person = _name(f["person"], "someone")
    cut = _cut(f["cut"])
    value, low, high = _reading(f["value"]), _reading(f["low"]), _reading(f["high"])
    vial, minutes = _vial(f["vial"]), _minutes(f["minutes"])
    runs = _count(f["runs"])
    done, total = _count(f["done"]), _count(f["total"])
    percent = (f["percent"] if isinstance(f["percent"], int)
               and not isinstance(f["percent"], bool)
               and f["percent"] in (25, 50, 75) else None)
    state = f["state"] if f["state"] in CS_STATES else None
    finish = f["finish"] if isinstance(f["finish"], str) and _TIME_RE.fullmatch(f["finish"]) else None
    code = f["reason_code"] if f["reason_code"] in REASON_CODES else None
    ratio = f"({_count_str(done)}/{_count_str(total)})" if done is not None and total else None
    eta_tail = f", done ~{finish}" if finish else ""

    if event == "qc-failed":
        title = f"{who}: QC failed, sequence held"
        what = f"QC {cut}" if cut else "A QC cut"
        limits = f"limits {low}–{high}" if low is not None and high is not None else None
        if value is not None:
            first = f"{what} read {value} ({limits})." if limits else \
                f"{what} read {value}, outside LEM's limits."
        else:
            first = f"{what} had no value ({limits})." if limits else \
                f"{what} was outside LEM's limits."
        held = f"Held before vial {vial}" if vial else "Held before the next vial"
        body = f"{first} {held}; nothing else injected. {who} is QC only."
    elif event == "sequence-paused":
        title = f"{who}: sequence paused"
        at = f" at vial {vial}" if vial else ""
        if code == "stuck":
            body = ("Stuck" + (f" in {state}" if state else "")
                    + (f" for {minutes} min" if minutes else "") + f"{at}.")
        elif code == "error":
            body = f"ChemStation showed {state or 'an error'}{at}."
        elif code == "no-injection":
            body = f"Vial {vial} did not inject." if vial else "A vial did not inject."
        elif code == "refused":
            body = f"The GC PC refused to start vial {vial}." if vial else \
                "The GC PC refused to start the next vial."
        elif code == "table-occupied":
            body = (f"ChemStation still holds an older sequence table; empty it on the run page "
                    f"to start vial {vial}." if vial else
                    "ChemStation still holds an older sequence table; empty it on the run page.")
        elif code == "failed":
            body = f"Vial {vial} did not start." if vial else "A vial did not start."
        elif code == "unknown":
            body = f"The GC PC lost track of vial {vial}; check it before resuming." if vial else \
                "The GC PC lost track of the run in progress; check it before resuming."
        elif code == "external-run":
            body = "A run was started at the PC."
        elif code == "restarted":
            body = "The agent on the GC PC restarted mid-sequence."
        elif code == "agent-offline":
            body = "The GC PC stopped answering."
        elif f["person"] is not None:
            body = f"Paused by {person}."
        else:
            body = "A person needs to look at it."
    elif event == "qc-late":
        title = (f"{who}: no QC result after {minutes} min" if minutes
                 else f"{who}: QC result is late")
        body = ("The next vial waits for the QC verdict. Re-run the QC or treat it as failed "
                "on the run page.")
    elif event == "qc-no-limits":
        title = f"{who}: can't judge QC, LEM's limits are unavailable"
        body = "The next vial waits. The QC is judged again when LEM's limits are back."
    elif event == "agent-offline":
        title = f"{who}: the GC PC stopped answering"
        quiet = f" for {minutes} min" if minutes else ""
        then = (f"It may run on its own up to vial {vial}, then waits." if vial
                else "It starts nothing until it is back.")
        body = f"No word from the GC PC{quiet} while a sequence is active. {then}"
    elif event == "pc-used":
        title = f"{who}: sequence paused, a run was started at the PC"
        seen = (f"ChemStation went to {state} with no run from the hub." if state
                else "Someone started a run at the GC PC.")
        body = f"{seen} Resume on the run page when the PC is free."
    elif event == "agent-restarted":
        title = f"{who}: sequence paused, the agent restarted"
        body = (f"The GC PC lost track of vial {vial}; check it before resuming." if vial
                else "The agent on the GC PC restarted mid-sequence. Resume on the run page.")
    elif event == "sequence-started":
        title = f"{who}: sequence started"
        parts = _runs(runs) if runs is not None else ""
        if finish:
            parts = f"{parts}, done ~{finish}" if parts else f"Done ~{finish}"
        body = f"{parts}." if parts else "Started."
        if f["person"] is not None:
            body = f"{body} Started by {person}."
    elif event == "run-starting":
        title = f"{who}: run starting"
        lead = f"Vial {vial} is starting" if vial else "Starting on ChemStation"
        tail = []
        if runs is not None:
            tail.append(_runs(runs))
        if finish:
            tail.append(f"done ~{finish}")
        body = f"{lead} ({', '.join(tail)})." if tail else f"{lead}."
    elif event == "sequence-progress":
        if percent == 25:
            lead = f"{who}: 25% done"
            body = f"{who} is off to a great start — cruising right along{eta_tail}."
        elif percent == 50:
            lead = f"{who}: halfway there"
            body = f"{who} hit the halfway mark and everything looks good{eta_tail}."
        elif percent == 75:
            lead = f"{who}: 75% done"
            body = f"{who} is on the home stretch{eta_tail}!"
        else:
            lead = f"{who}: progress update"
            body = f"{who} is moving right along{eta_tail}."
        title = f"{lead} {ratio}" if ratio else lead
    elif event == "sequence-heartbeat":
        title = f"{who}: running smoothly {ratio}" if ratio else f"{who}: still running"
        body = (f"{who} is happily chugging away {ratio}{eta_tail}." if ratio
                else f"{who} is happily chugging away{eta_tail}.")
    elif event == "sequence-finished":
        title = (f"{who}: sequence finished, {_runs(runs)}" if runs is not None
                 else f"{who}: sequence finished")
        if runs == 1:
            body = "Way to go! 1 run is in the books — nothing left to run."
        elif runs:
            body = f"Way to go! All {_runs(runs)} are in the books — nothing left to run."
        else:
            body = "Way to go! Every run is settled and nothing is left to run."
    elif event == "offline-runs":
        title = f"{who}: ran on its own while the hub was unreachable"
        body = (f"{who} ran {_runs(runs)} while the hub was unreachable." if runs is not None
                else f"{who} ran on its own while the hub was unreachable.")
        body += " The results are on the run page."
    elif event == "qc-only-ended":
        title = (f"{who}: QC only ended by {person}" if f["person"] is not None
                 else f"{who}: QC only ended")
        body = "Customer samples can run again."
    elif event == "gc-stuck":
        title = f"{who}: stuck in {state}" if state else f"{who}: stuck"
        if state and minutes:
            body = (f"ChemStation has been in {state} for over {minutes} min during its sequence"
                    + (f", at vial {vial}" if vial else "") + ". Check the GC.")
        else:
            body = "ChemStation is stuck during its sequence. Check the GC."
    elif event == "run-aborted":
        title = f"{who}: a run was stopped by an instrument error"
        body = (f"Vial {vial} was stopped" if vial else "A run was stopped") + " by an instrument error."
        if code == "instrument-error-stopped":
            body += " The sequence stopped."
        body += " Check the GC."
    elif event == "gc-error":
        title = f"{who}: ChemStation shows an error"
        body = "ChemStation has been in ERROR for over a minute. Check the GC."
    elif event == "cs-crashed":
        title = f"{who}: ChemStation crashed"
        body = (f"Windows recorded a ChemStation crash. Nothing runs on {who} until someone "
                "opens ChemStation again.")
    elif event in ("cs-closed-unexpectedly", "cs-closed"):
        title = (f"{who}: ChemStation closed unexpectedly" if event == "cs-closed-unexpectedly"
                 else f"{who}: ChemStation was closed")
        body = f"Nothing runs on {who} until someone opens ChemStation again."
    elif event == "vetting-on":
        waits = "New results wait for approval in the hub."
        if f["person"] is not None:
            title = f"{who}: results wait for approval"
            body = f"Vetting turned on by {person}. {waits}"
        else:
            title = (f"{who}: LEM can't be reached" if code == "lem-unreachable"
                     else f"{who}: LEM isn't reading it")
            body = waits
    elif event == "vetting-off":
        title = (f"{who}: vetting turned off by {person}" if f["person"] is not None
                 else f"{who}: LEM is reading it again")
        body = "New results go out as usual."
        if runs:
            body += (" 1 result still waits for approval." if runs == 1 else
                     f" {'>999999' if runs >= BIG else runs} results still wait for approval.")
    else:  # "test"
        title = f"{gc}: test alert" if gc else "GC hub: test alert"
        body = "Alerts from the GC hub reach this device."
        if f["person"] is not None:
            body = f"{body} Sent by {person}."
    return title, body, EVENTS[event]
