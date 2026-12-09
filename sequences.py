"""sequences.py: sequences and runs on a GC (v9; spec §7, §10, §18, D17; contract §6).

The hub decides, the agent acts. Every change to a sequence or its runs is
one ``store.write_txn``. ``next_for_agent`` reads the facts, asks
``gate.decide`` and marks the go run ``starting`` (attempt + 1, data file)
together with its lease in that same transaction. Alerts go out only after
the commit, through ``cs_status.alert``. ``view`` is read-only."""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import admin_auth
import alerts
import cs_control
import cs_rules
import cs_status
import cs_store
import cs_table
import eta
import gate
import live
import run_setup
import run_setup_rules
import sequence_rules
import store
from cs_status import BadRequest, NotFound, Refused, iso, parse_iso, utc_now  # noqa: F401 (contract: sequences.Refused)

log = logging.getLogger("sequences")

AUTO_BY = "ChemStation"
HUB_BY = "hub"
PROBLEM_STATES = ("failed", "refused", "unknown")
IN_FLIGHT = ("starting", "running")
NAME_MAX = 100
METHOD_MAX = 64
LEASE_HOURS = 12
PROGRESS_MIN_SAMPLES = 10
PROGRESS_MILESTONES = (25, 50, 75)
HEARTBEAT_INTERVAL = timedelta(hours=1)
HEARTBEAT_SKIP_TAIL_MINUTES = 5


def _db(db):
    return db if db is not None else admin_auth.hub_db()


def _inst(iid: str, conn) -> dict:
    inst = cs_store.cs_instrument.get(iid, db=conn)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    return inst


def _name(inst: dict) -> str:
    return inst.get("name") or inst["id"]


def _seq(seq_id: Any, conn) -> dict:
    seq = cs_store.sequences.get(seq_id, db=conn) if isinstance(seq_id, int) else None
    if seq is None:
        raise NotFound(f"unknown sequence {seq_id}")
    return seq


def _published(iid: str) -> None:
    live.publish("sequence", {"instrument_id": iid})


def _agent_live(conn, iid: str, now: datetime) -> bool:
    row = conn.execute("SELECT last_seen FROM agents WHERE instrument_id=?", (iid,)).fetchone()
    return live.agent_liveness(row[0] if row else None, now.timestamp())[0]


# ── drafts and checks ───────────────────────────────────────────────────────

def _clean_rows(runs: Any) -> list:
    if not isinstance(runs, list):
        raise BadRequest("runs must be a list")
    if len(runs) > sequence_rules.MAX_RUNS:
        raise BadRequest(f"a sequence holds at most {sequence_rules.MAX_RUNS} runs")
    out = []
    for i, r in enumerate(runs, start=1):
        if not isinstance(r, dict):
            raise BadRequest(f"run {i} must be an object")
        name, kind, vial = r.get("name"), r.get("kind", "sample"), r.get("vial")
        if not isinstance(name, str) or len(name) > NAME_MAX:
            raise BadRequest(f"run {i}: name must be text of at most {NAME_MAX} characters")
        if kind not in sequence_rules.RUN_KINDS:
            raise BadRequest(f"run {i}: kind must be one of {', '.join(sequence_rules.RUN_KINDS)}")
        if vial is not None and (isinstance(vial, bool) or not isinstance(vial, int)):
            raise BadRequest(f"run {i}: vial must be a whole number or empty")
        out.append({"name": name.strip(), "kind": kind, "vial": vial})
    return out


def _clean_method(method: Any) -> Optional[str]:
    if method in (None, ""):
        return None
    if not isinstance(method, str) or len(method) > METHOD_MAX:
        raise BadRequest("method must be a method name such as SIMDISTB.M")
    return method.strip()


def _draft_row(r: dict, v: dict) -> dict:
    return {"name": r["name"], "kind": r["kind"], "vial": v["vial"],
            "vial_pinned": 1 if v["pinned"] else 0, "method": None, "batch_id": None,
            "added_in_qc_only": 0, "note": None}


def save_draft(iid: str, *, runs: Any, method: Any, by: str, db=None) -> dict:
    """Save the GC's one draft (created on first save); vials by
    ``sequence_rules.assign_vials`` (a typed vial is pinned)."""
    rows = _clean_rows(runs)
    method = _clean_method(method)
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            inst = _inst(iid, conn)
            vials = sequence_rules.assign_vials(rows, inst["settings"])
            draft = cs_store.sequences.draft_for(iid, db=conn)
            if draft is None:
                seq_id = cs_store.sequences.create(iid, state="draft", by=by, method=method,
                                                   at=iso(now), db=conn)
            else:
                seq_id = draft["id"]
                cs_store.sequences.update(seq_id, method=method, pause_reason=None, db=conn)
            cs_store.runs.replace_all(seq_id, [_draft_row(r, v) for r, v in zip(rows, vials)],
                                      db=conn)
    _published(iid)
    return view(seq_id, db=db, now=now)


def discard_draft(iid: str, *, by: str, db=None) -> None:
    db = _db(db)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            _inst(iid, conn)
            draft = cs_store.sequences.draft_for(iid, db=conn)
            if draft is None:
                raise NotFound("there is no draft to discard")
            cs_store.sequences.delete_draft(draft["id"], db=conn)
    log.info("draft %s of %s discarded by %s", draft["id"], iid, by)
    _published(iid)


def already_run(conn, names: list) -> dict:
    """``{lab id: "Ran on GC-1 2026-11-30"}`` for names with a final run in the hub
    (``check_runs`` adds " · run again?")."""
    titles = {r["id"]: r.get("name") or r["id"] for r in store.instruments.list(db=conn)}
    out: dict = {}
    for name in dict.fromkeys(n for n in names if n):
        for s in store.samples.with_lab_id(name, nocase=True, db=conn):
            if s["status"] == "final":
                out[name] = (f"Ran on {titles.get(s['instrument_id'], s['instrument_id'])} "
                             f"{str(s['injection_dt'])[:10]}")
                break
    return out


def _check(conn, inst: dict, rows: list, method: Optional[str]) -> dict:
    settings = inst["settings"]
    method = method or settings.get("default_method")
    inventory = cs_store.inventory.names(inst["id"], db=conn)
    already = already_run(conn, [r["name"] for r in rows if r["kind"] == "sample"])
    out = sequence_rules.check_runs(rows, settings, inventory, method, already)
    return dict(out, method=method, tray_size=settings["tray_size"], inventory_size=len(inventory))


def check(iid: str, *, runs: Any, method: Any, db=None) -> dict:
    """``POST /api/sequences/check``: ``sequence_rules.check_runs`` plus context; no writes."""
    rows = _clean_rows(runs)
    method = _clean_method(method)
    with store.connection(_db(db)) as conn:
        return _check(conn, _inst(iid, conn), rows, method)


# ── the gate's facts ────────────────────────────────────────────────────────

def run_verdict(conn, r: dict) -> Optional[dict]:
    """Plan §3.9 "Attempts": the first verdict of the run's CURRENT attempt's
    sample (``sample_id``; ``retry`` clears it), never an older attempt's."""
    if r.get("kind") != "qc" or r.get("sample_id") is None:
        return None
    return cs_store.verdicts.first_for_sample(r["sample_id"], db=conn)


def _run_fact(r: dict, conn) -> gate.RunFact:
    verdict = None
    if r["kind"] == "qc":
        v = run_verdict(conn, r)
        verdict = v["outcome"] if v else None
    return gate.RunFact(id=r["id"], position=r["position"], kind=r["kind"], state=r["state"],
                        vial=r["vial"], resolution=r.get("resolution"), verdict=verdict,
                        ended_at=parse_iso(r.get("ended_at")))


def gate_facts(iid: str, seq: dict, run_rows: list, *, db, now) -> gate.GateFacts:
    """Everything ``gate.decide`` reads, from ``db`` (inside the caller's
    transaction for ``/next``); never fetches LEM (``run_setup.control_ok``)."""
    inst = _inst(iid, db)
    settings = inst["settings"]
    ok, item = run_setup.control_ok(iid, db=db, now=now)
    trial_until = parse_iso(inst.get("trial_until"))
    since_local = cs_status.to_local(inst["qc_only_ended_at"]) if inst.get("qc_only_ended_at") else None
    latest = cs_store.verdicts.latest_first(iid, since_local=since_local, db=db)
    return gate.GateFacts(
        seq_state=seq["state"], runs=tuple(_run_fact(r, db) for r in run_rows), control_ok=ok,
        control_item=item, trial_open=bool(trial_until is not None and now < trial_until),
        blank_vial=settings["blank_vial"], qc_only=inst.get("qc_only") is not None,
        latest_first_verdict=(latest or {}).get("outcome"),
        verdict_minutes=settings["verdict_minutes"], now=now)


# ── the view ────────────────────────────────────────────────────────────────

def _verdict_view(v: Optional[dict]) -> Optional[dict]:
    if not v:
        return None
    return {"id": v["id"], "outcome": v["outcome"], "reason": v.get("reason"),
            "cuts": v.get("cuts"), "at": v.get("at"), "revision": v.get("revision")}


def _gate_view(conn, iid: str, seq: dict, run_rows: list, now: datetime) -> Optional[dict]:
    if seq["state"] in cs_store.ACTIVE:
        d = gate.decide(gate_facts(iid, seq, run_rows, db=conn, now=now))
        return {"decision": d.decision, "reason": d.reason, "run_id": d.run_id, "item": d.item,
                "late": d.late}
    if seq["state"] in ("finished", "cancelled"):
        return {"decision": "stop", "reason": "stopped", "run_id": None, "item": None,
                "late": False}
    return None


def _sequence_gaps(conn, iid: str, method: Optional[str]) -> list:
    """Start-to-start minutes of consecutive runs of this GC and method in a
    sequence, newest first, at most 20 (spec §13)."""
    gaps: list = []
    seqs = sorted(cs_store.sequences.list_for(iid, states=None, limit=20, db=conn),
                  key=lambda s: s["id"], reverse=True)
    for s in seqs:
        starts = sorted(t for t in (parse_iso(r.get("started_at"))
                                    for r in cs_store.runs.list_for(s["id"], db=conn)
                                    if r["state"] != "removed"
                                    and (r.get("method") or s.get("method")) == method)
                        if t is not None)
        gaps += [(b - a).total_seconds() / 60 for a, b in reversed(list(zip(starts, starts[1:])))]
        if len(gaps) >= 20:
            break
    return gaps[:20]


def _day_gaps(conn, iid: str) -> list:
    """Minutes between consecutive injections of this GC on the same day."""
    times = []
    for (text,) in conn.execute("SELECT injection_dt FROM samples WHERE instrument_id=? "
                                "ORDER BY injection_dt DESC LIMIT 200", (iid,)).fetchall():
        try:
            times.append(datetime.fromisoformat(text))
        except (TypeError, ValueError):
            continue
    times.sort()
    return [(b - a).total_seconds() / 60 for a, b in zip(times, times[1:])
            if a.date() == b.date() and b > a]


def _held_since(hold: Optional[str], seq: dict, inst: dict, run_rows: list) -> Optional[datetime]:
    if hold == "paused":
        return parse_iso(seq.get("paused_at"))
    if hold == "qc-only":
        return parse_iso((inst.get("qc_only") or {}).get("since"))
    if hold == "needs-a-person":
        ends = [parse_iso(r.get("ended_at")) for r in run_rows
                if r["state"] in PROBLEM_STATES and r.get("resolution") is None]
        ends = [e for e in ends if e is not None]
        return max(ends) if ends else None
    return None


def _eta(conn, inst: dict, seq: dict, run_rows: list, gate_out: Optional[dict],
         now: datetime) -> Optional[dict]:
    if seq["state"] in ("finished", "cancelled"):
        return None
    method = seq.get("method") or inst["settings"].get("default_method")
    cycle = eta.cycle_minutes(_sequence_gaps(conn, inst["id"], method), _day_gaps(conn, inst["id"]))
    current = next((r for r in run_rows if r["state"] in IN_FLIGHT), None)
    waiting = [r for r in run_rows if r["state"] == "waiting"]
    hold = None
    if (gate_out and gate_out["decision"] == "hold"
            and gate_out["reason"] in ("paused", "qc-only", "needs-a-person")):
        hold = gate_out["reason"]
    return eta.estimate(now, current_started_at=parse_iso(current["started_at"]) if current else None,
                        current_cycle_min=cycle if current else None,
                        waiting_cycles_min=[cycle] * len(waiting), hold_reason=hold,
                        held_since=_held_since(hold, seq, inst, run_rows))


def view(seq_id: int, *, db=None, now=None) -> dict:
    """``GET /api/sequences/<id>``: the sequence, its runs (with first
    verdicts), the gate's answer now, the ETA and the rack's reserved vials."""
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        seq = _seq(seq_id, conn)
        inst = _inst(seq["instrument_id"], conn)
        run_rows = cs_store.runs.list_for(seq_id, db=conn)
        runs_out = []
        for r in run_rows:
            runs_out.append(dict(r, verdict=_verdict_view(run_verdict(conn, r))))
        gate_out = _gate_view(conn, inst["id"], seq, run_rows, now)
        estimate = _eta(conn, inst, seq, run_rows, gate_out, now)
        agent_live = _agent_live(conn, inst["id"], now)
        lease = lease_view(seq, run_rows, agent_live=agent_live, now=now)
        in_tbl = _in_table(conn, inst["id"], seq, run_rows)
        in_table = [r["id"] for r in sorted(run_rows, key=lambda x: (x["position"], x["id"]))
                    if r["id"] in in_tbl]
        table_sent = cs_table.sent_view(inst["id"], seq_id, db=conn)
        table_actions = _table_actions_view(conn, inst, seq, run_rows, now)
    s = inst["settings"]
    prog = _progress_view(inst["id"], seq_id, run_rows, now)
    return {"sequence": dict(seq, instrument_name=_name(inst)), "runs": runs_out, "gate": gate_out,
            "eta": estimate, "rack": {"tray_size": s["tray_size"], "blank_vial": s["blank_vial"],
                                      "qc_vial": s["qc_vial"], "cal_vial": s["cal_vial"]},
            "agent_live": agent_live, "lease": lease,
            "in_table": in_table, "table_sent": table_sent, "table_actions": table_actions,
            "progress": prog,                                                  # v9.5.1
            "abort_words": _abort_words(inst["id"], now),                       # v9.5.2
            "start_stage": start_stage(inst["id"], _name(inst), run_rows, prog,
                                       cs_store.agent_cs.get(inst["id"], db=db)[0], now),
            **_table_view(inst["id"], db)}                                     # v9.5.2

def _table_view(iid: str, db) -> dict:
    """v9.5.2: someone's table the hub was refused over (the offer to empty it), and the
    copy kept when it was emptied (to put it back): cs_table.view."""
    import cs_table
    return cs_table.view(iid, db=db)


def tray(iid: str, *, db=None, now=None) -> dict:
    """v9.6 ``GET /api/instruments/<iid>/tray``: the GC's sampler for the
    Instruments cards and the GC page. ``rack`` (its "Tray and vials"
    settings), ``qc_only`` and ``view``: ``view(...)`` of the active sequence
    (``kind`` "active"), else of its draft ("draft"), else None. (The run status
    comes with /api/live's ChemStation summary, not here.)"""
    db = _db(db)
    with store.connection(db) as conn:
        inst = _inst(iid, conn)
        active = cs_store.sequences.active_for(iid, db=conn)
        draft = None if active else cs_store.sequences.draft_for(iid, db=conn)
    s = inst["settings"]
    seq = active or draft
    return {"instrument_id": iid,
            "rack": {"tray_size": s["tray_size"], "blank_vial": s["blank_vial"],
                     "qc_vial": s["qc_vial"], "cal_vial": s["cal_vial"]},
            "qc_only": inst.get("qc_only") is not None,
            "kind": "active" if active else ("draft" if draft else None),
            "view": view(seq["id"], db=db, now=now) if seq else None}


# ── start ───────────────────────────────────────────────────────────────────

HOLD_TEXT = {
    "control-off": "Remote control is off for {name}{item}.",
    "qc-only": "{name} is in QC only: a customer sample can't run next.",
    "paused": "The sequence on {name} is paused.",
    "run-in-progress": "A run is in progress on {name}.",
    "needs-a-person": "A run on {name} needs a person.",
    "no-limits": "LEM's limits for the QC are missing.",
    "nothing-to-run": "There is nothing to run.",
}


def _hold_message(d, name: str) -> str:
    # v9.2: the setup page's line that holds it, by its title (never "item <n>")
    item = f": {run_setup_rules.LINE_TITLES.get(d.item, 'a setup line')} isn't done" if d.item else ""
    return HOLD_TEXT.get(d.reason, "{name} can't start now.").format(name=name, item=item)


def _start_refusal(conn, inst: dict, seq: dict, run_rows: list, now: datetime) -> None:
    """Raise ``Refused`` when the sequence must not start now (spec §7); while
    the v9.0.1 bridge lock holds, always, with the lock's reason."""
    iid, name = inst["id"], _name(inst)
    lock = run_setup.control_lock(iid, db=conn, now=now)     # v9.5: the macro and its steps
    if lock is not None:
        raise Refused("control-locked", f"Remote control isn't available on {name} yet. {lock}")
    if not _agent_live(conn, iid, now):
        raise Refused("agent-offline", f"{name}'s PC hasn't checked in for over 90 seconds; "
                                       f"start the sequence when its agent is running.")
    block, _seen = cs_store.agent_cs.get(iid, db=conn)
    if not block or block.get("bridge") != "ok":
        raise Refused("bridge", f"ChemStation isn't answering on {name} "
                                f"({(block or {}).get('bridge') or 'no status yet'}).")
    if block.get("method_on") == 1 or block.get("sequence_on") == 1:
        if block.get("pc_run") == "sequence":
            raise Refused("gc-busy",
                          f"{name} is busy: ChemStation is running a sequence started at the GC.")
        if block.get("pc_run") == "run":
            raise Refused("gc-busy",
                          f"{name} is busy: ChemStation is running a run started at the GC.")
        raise Refused("gc-busy", f"{name} is busy: a run or a ChemStation sequence is in progress.")
    d = gate.decide(gate_facts(iid, dict(seq, state="running"), run_rows, db=conn, now=now))
    if d.decision != "go" and d.reason != "waiting-qc":
        raise Refused(d.reason, _hold_message(d, name))


ABORT_NOT_HUBS = ("{name} isn't running the hub's sequence now: the hub stops only its own runs; "
                  "a run started at the PC is stopped at the PC.")


def abort_refusal(iid: str, *, db=None, now=None) -> None:
    """Review fix 7: raise ``Refused`` unless an Abort may go to the GC now:
    remote control unlocked on it, allowed at its PC (the agent's last
    report), and a run of its active hub sequence starting or running, or
    (round 3) leased into ChemStation's table by a block go: between a
    block's runs (post-run, cool-down) ChemStation still runs the hub's own
    block. Never a person's run."""
    db = _db(db)
    now = utc_now(now)
    inst = _inst(iid, db)
    name = _name(inst)
    lock = run_setup.control_lock(iid, db=db, now=now)
    if lock is not None:
        raise Refused("control-locked", f"Remote control isn't available on {name}. {lock}")
    block, _seen = cs_store.agent_cs.get(iid, db=db)
    if not block or block.get("control_enabled") is not True:
        raise Refused("consent", f"Remote control isn't allowed at {name}'s PC (its tray: Allow "
                                 "remote control).")
    seq = cs_store.sequences.active_for(iid, db=db)
    rows = cs_store.runs.list_for(seq["id"], db=db) if seq else []
    if not any(r["state"] in IN_FLIGHT for r in rows) and not (
            seq and _in_table(db, iid, seq, rows)):
        raise Refused("not-hub-run", ABORT_NOT_HUBS.format(name=name))
    return None


def wake_agent(iid: str, by: str, db) -> None:
    try:
        cs_control.issue(iid, "wake", {}, by=by, db=db)
    except Exception:  # noqa: BLE001 - the agent also finds it in its next heartbeat
        log.exception("sequences: wake request for %s failed", iid)


def _finish_text(v: dict) -> Optional[str]:
    finish = parse_iso((v.get("eta") or {}).get("finish_at"))
    return finish.astimezone().strftime("%H:%M") if finish else None


def start(iid: str, *, by: str, db=None, now=None) -> dict:
    """The draft becomes ``starting`` and the agent gets a ``wake``; the
    agent's first ``/next`` makes it ``running`` (2 minutes, else back to the
    draft: ``tick``). Refused (409) as ``_start_refusal`` says."""
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            inst = _inst(iid, conn)
            draft = cs_store.sequences.draft_for(iid, db=conn)
            if draft is None:
                raise Refused("no-draft", f"{_name(inst)} has no draft to start.")
            if cs_store.sequences.active_for(iid, db=conn) is not None:
                raise Refused("busy", f"Another sequence is already starting, running or paused "
                                      f"on {_name(inst)}.")
            run_rows = cs_store.runs.list_for(draft["id"], db=conn)
            rows = [{"name": r["name"], "kind": r["kind"],
                     "vial": r["vial"] if r["vial_pinned"] else None} for r in run_rows]
            checked = _check(conn, inst, rows, draft.get("method"))
            if not checked["ok"]:
                raise Refused("check", checked["errors"][0]["message"])
            _start_refusal(conn, inst, draft, run_rows, now)
            for r, v in zip(run_rows, checked["vials"]):
                cs_store.runs.update(r["id"], vial=v["vial"], vial_pinned=1 if v["pinned"] else 0,
                                     method=checked["method"], db=conn)
            cs_store.sequences.update(draft["id"], state="starting", started_at=iso(now),
                                      method=checked["method"], pause_reason=None,
                                      first_ask_at=None, db=conn)
            store.instrument_events.add(conn, iid, "sequence_started", by=by, detail={
                "sequence_id": draft["id"], "runs": len(run_rows)})
    log.info("sequence %s on %s started by %s (%d runs)", draft["id"], iid, by, len(run_rows))
    wake_agent(iid, by, db)
    v = view(draft["id"], db=db, now=now)
    cs_status.alert(iid, "sequence-started", {"instrument": _name(inst), "runs": len(run_rows),
                                              "finish": _finish_text(v)}, db=db, now=now)
    cs_status.note_live(iid, sequence_id=draft["id"], gate_reason=(v["gate"] or {}).get("reason"))
    _published(iid)
    return v

# ── pausing primitives (inside a transaction) ───────────────────────────────

def _pause_in(conn, seq: dict, *, by: str, reason: str, now: datetime) -> dict:
    if seq["state"] not in cs_store.ACTIVE:
        raise Refused("not-active", "Only a starting, running or paused sequence can be paused.")
    if seq["state"] != "paused":
        cs_store.sequences.update(seq["id"], state="paused", paused_at=iso(now), paused_by=by,
                                  pause_reason=reason, db=conn)
        store.instrument_events.add(conn, seq["instrument_id"], "sequence_paused", by=by,
                                    detail={"sequence_id": seq["id"], "reason": reason})
    return cs_store.sequences.get(seq["id"], db=conn)


def _auto_pause(conn, seq: dict, reason: str, now: datetime, *, by: str = AUTO_BY) -> bool:
    """Pause a starting/running sequence for a problem; False when it was not
    running (already paused, finished, cancelled)."""
    seq = cs_store.sequences.get(seq["id"], db=conn)
    if seq is None or seq["state"] not in IN_FLIGHT:
        return False
    _pause_in(conn, seq, by=by, reason=reason, now=now)
    return True


def current_vial(conn, seq: dict) -> Optional[int]:
    """The vial of the run starting or running, else of the next waiting run."""
    rows = cs_store.runs.list_for(seq["id"], db=conn)
    run = (next((r for r in rows if r["state"] in IN_FLIGHT), None)
           or next((r for r in rows if r["state"] == "waiting"), None))
    return run["vial"] if run else None


def _ran_count(rows: list) -> int:
    return sum(1 for r in rows if r["state"] == "ended")


def _progress_counts(rows: list) -> tuple[int, int, int]:
    """``(done, total, sample_total)`` across non-removed runs."""
    active = [r for r in rows if r["state"] != "removed"]
    done = sum(1 for r in active if r["state"] in ("ended", "skipped"))
    samples = sum(1 for r in active if r.get("kind") == "sample")
    return done, len(active), samples


def _seq_update_prefix(iid: str, seq_id: int) -> str:
    return f"seq-update:{iid}:{seq_id}:"


def _maybe_finish(conn, seq: dict, now: datetime) -> bool:
    """Finish an active sequence with nothing waiting or in flight and every
    run settled (spec §7)."""
    seq = cs_store.sequences.get(seq["id"], db=conn)
    if seq is None or seq["state"] not in cs_store.ACTIVE:
        return False
    rows = cs_store.runs.list_for(seq["id"], db=conn)
    if any(r["state"] in ("waiting",) + IN_FLIGHT for r in rows):
        return False
    if not gate.all_settled(tuple(_run_fact(r, conn) for r in rows)):
        return False
    cs_store.sequences.update(seq["id"], state="finished", ended_at=iso(now),
                              lease_expires_at=None, db=conn)
    cs_table.clear_sent(seq["instrument_id"], conn, seq["id"])
    store.instrument_events.add(conn, seq["instrument_id"], "sequence_finished", by=HUB_BY,
                                detail={"sequence_id": seq["id"], "runs": _ran_count(rows)})
    return True


# ── /next ───────────────────────────────────────────────────────────────────

LOST_GO_AFTER = timedelta(seconds=15)


def _answer(decision: str, reason: str, *, run: Optional[dict] = None,
            item: Optional[int] = None) -> dict:
    return {"decision": decision, "reason": reason, "run": run, "item": item, "lease": [],
            "lease_expires_at": None}


def _payload(inst: dict, r: dict, method: Optional[str], data_file: str) -> dict:
    return {"id": r["id"], "vial": r["vial"], "name": r["name"], "kind": r["kind"],
            "method": method, "data_file": data_file, "instrument_name": cs_status.cs_name(inst)}


def _payload_problem(p: dict, settings: dict) -> Optional[str]:
    if not cs_rules.valid_sample_name(p["name"]):
        return f"the name {p['name']!r} is not one ChemStation accepts"
    if not cs_rules.valid_method(p["method"]):
        return "it has no valid method"
    if not cs_rules.valid_data_file(p["data_file"]):
        return "its data file name is not allowed"
    if not cs_rules.valid_vial(p["vial"], settings["tray_size"]):
        return "it has no valid vial"
    if not cs_rules.valid_sample_name(p["instrument_name"]):
        return "the GC's name is not one ChemStation accepts"
    return None


def _unstarted_in_table(r: dict) -> bool:
    """v9.4: a waiting run that was written into ChemStation's table and never
    started (a hold unleased it; its row is still there): it keeps its name,
    so the agent can resume ChemStation's paused sequence. A retried run
    always gets a new name."""
    return (r["state"] == "waiting" and bool(r.get("data_file")) and not r.get("started_at")
            and r.get("note") != "retried")


def _unstarted_sent(r: dict, sent) -> bool:
    """v10.5: a waiting run of the table the hub sent ("Send table to ChemStation"):
    its name is the one in ChemStation's table, even a retried run's (its new name was
    given when the table was sent)."""
    return (r["id"] in sent and r["state"] == "waiting" and bool(r.get("data_file"))
            and not r.get("started_at"))


def _assignment(inst: dict, seq: dict, r: dict, now: datetime, keep: bool = False,
                sent=frozenset()) -> tuple:
    """``(payload, fields)``: a waiting run that is leased keeps its attempt and
    data file (D17); with ``keep`` (v9.4 table mode) so does one that never
    started (v10.5: or one of the table the hub sent, ``sent``); any other gets
    attempt + 1 and a new name."""
    if (r["state"] == "waiting" and r.get("leased_at") and r.get("data_file")) or (
            keep and (_unstarted_in_table(r) or _unstarted_sent(r, sent))):
        data_file, fields = r["data_file"], {}
    else:
        attempt = int(r.get("attempt") or 0) + 1
        data_file = sequence_rules.data_file_name(inst["id"], r["id"], attempt)
        fields = {"attempt": attempt, "data_file": data_file}
    method = r.get("method") or seq.get("method") or inst["settings"].get("default_method")
    return _payload(inst, r, method, data_file), fields


def _with_lease(conn, inst: dict, seq: dict, go_run_id: int, facts, now: datetime,
                answer: dict) -> dict:
    """D17: ``gate.lease`` after the go, each run given its data file (kept
    while it stays leased and unstarted); runs that dropped out lose
    ``leased_at`` (Contract note 22); ``lease_expires_at`` = now + 12 h."""
    leased = []
    for rid in gate.lease(facts, go_run_id):
        r = cs_store.runs.get(rid, db=conn)
        if r is None or r["state"] != "waiting":
            break
        p, fields = _assignment(inst, seq, r, now)
        if _payload_problem(p, inst["settings"]):
            break
        if fields:
            fields["leased_at"] = iso(now)
            cs_store.runs.update(rid, db=conn, **fields)
        leased.append(p)
    keep = {p["id"] for p in leased}
    for r in cs_store.runs.list_for(seq["id"], db=conn):
        if r["state"] == "waiting" and r.get("leased_at") and r["id"] not in keep:
            cs_store.runs.update(r["id"], leased_at=None, db=conn)
    expires = iso(now + timedelta(hours=LEASE_HOURS)) if leased else None
    cs_store.sequences.update(seq["id"], lease_expires_at=expires, db=conn)
    answer["lease"], answer["lease_expires_at"] = leased, expires
    return answer


def _with_table(conn, inst: dict, seq: dict, go_run_id: int, facts, now: datetime,
                answer: dict, sent=frozenset()) -> dict:
    """v9.4: ``gate.table`` after the go, each run given its data file and
    leased (so its reports are accepted without a go of its own; kept while
    it stays in the table and unstarted); runs that dropped out lose
    ``leased_at``; ``lease_expires_at`` = now + 12 h. ``lease`` stays empty:
    the agent drives ChemStation's own sequence, one block at a time."""
    rows = []
    for rid in gate.table(facts, go_run_id):
        r = cs_store.runs.get(rid, db=conn)
        if r is None or r["state"] != "waiting":
            break
        p, fields = _assignment(inst, seq, r, now, keep=True, sent=sent)
        if _payload_problem(p, inst["settings"]):
            break
        fields["leased_at"] = iso(now)
        cs_store.runs.update(rid, db=conn, **fields)
        rows.append(p)
    keep = {p["id"] for p in rows}
    for r in cs_store.runs.list_for(seq["id"], db=conn):
        if r["state"] == "waiting" and r.get("leased_at") and r["id"] not in keep:
            cs_store.runs.update(r["id"], leased_at=None, db=conn)
    expires = iso(now + timedelta(hours=LEASE_HOURS)) if rows else None
    cs_store.sequences.update(seq["id"], lease_expires_at=expires, db=conn)
    answer["table"], answer["lease"], answer["lease_expires_at"] = rows, [], expires
    answer["rev"] = cs_status.sequence_rev(seq["id"], db=conn)
    return answer


def _void_lease(conn, seq_id: int) -> None:
    """Any answer but a go voids the agent's lease; the hub mirrors it."""
    for r in cs_store.runs.list_for(seq_id, db=conn):
        if r["state"] == "waiting" and r.get("leased_at"):
            cs_store.runs.update(r["id"], leased_at=None, db=conn)
    seq = cs_store.sequences.get(seq_id, db=conn)
    if seq is not None and seq.get("lease_expires_at"):
        cs_store.sequences.update(seq_id, lease_expires_at=None, db=conn)


def lease_view(seq: dict, run_rows: list, *, agent_live: bool, now: datetime) -> Optional[dict]:
    """The runs the GC may still start on its own: only while the agent is
    silent and its lease has not expired (spec §10 "The lease")."""
    if agent_live or seq.get("state") not in cs_store.ACTIVE:
        return None
    expires = parse_iso(seq.get("lease_expires_at"))
    if expires is None or expires <= now:
        return None
    leased = sorted((r for r in run_rows if r["state"] == "waiting" and r.get("leased_at")),
                    key=lambda r: r["position"])
    if not leased:
        return None
    return {"through_run_id": leased[-1]["id"], "through_vial": leased[-1]["vial"],
            "run_ids": [r["id"] for r in leased], "expires_at": seq["lease_expires_at"]}


def _go(conn, inst: dict, seq: dict, run_id: int, facts, now: datetime, after: list,
        table: bool = False, sent=frozenset()) -> dict:
    run = cs_store.runs.get(run_id, db=conn)
    payload, fields = _assignment(inst, seq, run, now, keep=table, sent=sent)
    problem = _payload_problem(payload, inst["settings"])
    if problem:
        cs_store.runs.update(run["id"], state="refused", ended_at=iso(now),
                             state_detail=f"the hub could not send this run: {problem}", db=conn)
        if _auto_pause(conn, seq, "refused", now, by=HUB_BY):
            after.append(("sequence-paused", {"instrument": _name(inst), "reason_code": "refused",
                                              "vial": run["vial"]}, None))
        return _answer("hold", "needs-a-person")
    fields.update(state="starting", started_at=iso(now), ended_at=None, state_detail=None,
                  method=payload["method"])
    cs_store.runs.update(run["id"], db=conn, **fields)
    cs_table.clear_sent(inst["id"], conn, seq["id"])     # v10.5: the go takes over a sent table
    if table:
        return _with_table(conn, inst, seq, run["id"], facts, now, _answer("go", "go", run=payload),
                           sent=sent)
    return _with_lease(conn, inst, seq, run["id"], facts, now, _answer("go", "go", run=payload))


def _lost_go(run_rows: list, block: Optional[dict], now: datetime) -> Optional[dict]:
    """Contract note 23: the one ``starting`` run, when the agent's status
    shows nothing in flight and the go is over 15 s old."""
    if block is None or block.get("run") is not None:
        return None
    starting = [r for r in run_rows if r["state"] == "starting"]
    if len(starting) != 1:
        return None
    went = parse_iso(starting[0].get("started_at"))
    if went is None or now - went < LOST_GO_AFTER:
        return None
    return starting[0]


def _go_again(conn, inst: dict, seq: dict, run: dict, facts, now: datetime,
              table: bool = False) -> dict:
    log.warning("sequences: re-sending the go for run %s of %s (the first answer was lost)",
                run["id"], inst["id"])
    method = run.get("method") or seq.get("method") or inst["settings"].get("default_method")
    follow = _with_table if table else _with_lease
    return follow(conn, inst, seq, run["id"], facts, now,
                  _answer("go", "go", run=_payload(inst, run, method, run["data_file"])))


def _next_in(conn, inst: dict, seq: dict, restarted: bool, block: Optional[dict],
             now: datetime, after: list, table: bool = False) -> dict:
    if seq["state"] == "draft":
        return _answer("stop", "stopped")
    if seq["state"] in cs_store.ACTIVE:
        fields: dict = {}
        if seq.get("first_ask_at") is None:
            fields["first_ask_at"] = iso(now)
        if seq["state"] == "starting":
            fields["state"] = "running"
        if fields:
            cs_store.sequences.update(seq["id"], db=conn, **fields)
        if restarted and seq.get("first_ask_at") is not None and seq["state"] == "running":
            if _auto_pause(conn, seq, "restarted", now):
                after.append(("agent-restarted", {"instrument": _name(inst),
                                                  "reason_code": "restarted",
                                                  "vial": current_vial(conn, seq)}, None))
        seq = cs_store.sequences.get(seq["id"], db=conn)
    run_rows = cs_store.runs.list_for(seq["id"], db=conn)
    facts = gate_facts(inst["id"], seq, run_rows, db=conn, now=now)
    d = gate.decide(facts)
    if d.decision == "go":
        sent = _sent_ids(conn, inst["id"], seq["id"]) if table else frozenset()
        return _go(conn, inst, seq, d.run_id, facts, now, after, table=table, sent=sent)
    if d.reason == "run-in-progress" and not restarted:
        lost = _lost_go(run_rows, block, now)
        if lost is not None:
            return _go_again(conn, inst, seq, lost, facts, now, table=table)
    if d.reason == "nothing-to-run" and _maybe_finish(conn, seq, now):
        after.append(("sequence-finished", {"instrument": _name(inst),
                                            "runs": _ran_count(run_rows)},
                      f"sequence-finished:{seq['id']}"))
        return _answer("stop", "stopped")
    return _answer(d.decision, d.reason, item=d.item)


def next_for_agent(iid: str, seq_id: int, *, restarted: bool, status: Optional[dict], db=None,
                   now=None, table: bool = False) -> tuple:
    """``POST /api/agent/chemstation/sequences/<id>/next`` (contract §5):
    ``(status, answer)``. The facts, the decision and the go's marks are one
    transaction (BEGIN IMMEDIATE: two asks never both get a go). v9.4: with
    ``table`` (an agent driving ChemStation's own sequence) every answer
    carries ``table`` (a go's following runs, ``_with_table``; else [])."""
    db = _db(db)
    now = utc_now(now)
    block = cs_status.clean_block(status) if status is not None else None
    after: list = []
    saved_block = None
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = cs_store.sequences.get(seq_id, db=conn)
            if seq is None or seq["instrument_id"] != iid:
                return 404, {"error": "unknown sequence"}
            inst = _inst(iid, conn)
            if block is not None:      # the ask's own status counts for the gate (control_ok)
                saved_block = cs_status.store_block_in(conn, iid, block, now, allow_same=True)
            _offline_note(conn, inst, seq, after)
            answer = _next_in(conn, inst, seq, bool(restarted), block, now, after, table=table)
            if answer["decision"] != "go":
                _void_lease(conn, seq_id)
            if table:
                answer.setdefault("table", [])
    if saved_block is not None:
        cs_status.block_recorded(iid, saved_block[0], seen=saved_block[1])
    for event, facts, key in after:
        cs_status.alert(iid, event, facts, dedupe_key=key, db=db, now=now)
    cs_status.note_live(iid, sequence_id=seq_id, gate_reason=answer["reason"])
    _published(iid)
    return 200, answer

# ── run reports ─────────────────────────────────────────────────────────────

REPORT_MAP = {"started": "starting", "running": "running", "ended": "ended", "failed": "failed",
              "refused": "refused", "unknown": "unknown"}
_RANK = {"waiting": 0, "starting": 1, "running": 2, "ended": 3, "failed": 3, "refused": 3,
         "unknown": 3}


def _record_late(conn, iid: str, seq: dict, run: dict, new: str, stamp: Optional[str],
                 error: Optional[str], offline: bool) -> None:
    """A run the wedged-run rule marked unknown reports late: its true state
    is kept, and the sequence stays paused for a person with a note."""
    late = "its report came late (after the hub had marked it unknown)"
    fields: dict = {"state": new, "state_detail": (f"finished; {late}" if new == "ended"
                                                   else f"{error or new}; {late}")}
    if stamp is not None:
        fields["ended_at"] = stamp
    if offline:
        fields["offline"] = 1
    cs_store.runs.update(run["id"], db=conn, **fields)
    cur = cs_store.sequences.get(seq["id"], db=conn)
    if cur is not None and cur["state"] in IN_FLIGHT:
        _pause_in(conn, cur, by=HUB_BY, reason=LATE_PAUSE_NOTE, now=utc_now())
    elif cur is not None and cur["state"] == "paused":
        cs_store.sequences.update(seq["id"], pause_reason=LATE_PAUSE_NOTE, db=conn)
    log.warning("sequences: run %s of %s reported %s after it was marked unknown", run["id"],
                iid, new)


# v9.5.1: what the GC's PC is doing for a block it was sent (writing it into ChemStation,
# reading it back), said on the run page while it lasts; in memory only (it is gone in a
# minute anyway), the newest per GC
PROGRESS: dict = {}
PROGRESS_FRESH_S = 60.0
PROGRESS_STATES = ("waiting", "starting")
PROGRESS_MAX = 200


def reset_progress() -> None:
    PROGRESS.clear()


def _report_progress(iid: str, run_id: int, report: dict, *, db, now) -> tuple:
    """A block's progress (no state changes): kept for its sequence's view."""
    text, data_file = report.get("progress"), report.get("data_file")
    if not isinstance(text, str) or not text.strip() or not cs_rules.valid_data_file(data_file):
        return 400, {"error": "progress must be words, with the run's data file"}
    with store.connection(db) as conn:
        run = cs_store.runs.get(run_id, db=conn)
        seq = cs_store.sequences.get(run["sequence_id"], db=conn) if run else None
        if run is None or seq is None or seq["instrument_id"] != iid:
            return 404, {"error": "unknown run"}
        if run.get("data_file") != data_file or run["state"] not in PROGRESS_STATES:
            return 409, {"error": "the run isn't being started"}
    PROGRESS[iid] = {"seq_id": seq["id"], "run_id": run_id, "text": text.strip()[:PROGRESS_MAX],
                     "at": now}
    _published(iid)
    return 200, {"ok": True}


# ── v9.5.2: a sequence start in stages (Ryan: "it took forever to start and that needs
#    a loading bar too": GC-2's hub took ~7 s, then ChemStation waited ~3 min for the GC) ──
STARTED: dict = {}      # (iid, run_id) -> when the agent said ChemStation started it
INJECTED: dict = {}     # (iid, run_id) -> when the agent said its vial was injected
STAGE_USUAL_S = {1: 30, 2: 120, 3: 60, 4: 240}
ACQ_WORDS = {"NOTREADY": "Not Ready", "PRERUN": "Pre-run", "STANDBY": "Standby",
             "RUN": "Run", "POSTRUN": "Post-run", "INJECTING": "Injecting", "ERROR": "Error"}
_PROG = re.compile(r"^(Writing the hub's block|Reading it back): row (\d+) of (\d+)$")


ABORT_WORDS: dict = {}  # iid -> {rid, text, at}: an abort waiting for the autosampler
ABORT_WORDS_FRESH_S = 30.0


def reset_stages() -> None:
    """Tests only."""
    STARTED.clear()
    INJECTED.clear()
    ABORT_WORDS.clear()


def note_abort_words(iid: str, rid: str, text: str, now) -> None:
    """v9.5.2: the agent's words for an abort it holds until the autosampler has put the
    vial back ("Stopping once the autosampler has put vial 1 back (0:40 left)")."""
    ABORT_WORDS[iid] = {"rid": rid, "text": text, "at": now}


def _abort_words(iid: str, now) -> Optional[dict]:
    w = ABORT_WORDS.get(iid)
    if not w or (now - w["at"]).total_seconds() > ABORT_WORDS_FRESH_S:
        return None
    return {"text": w["text"], "age_s": round((now - w["at"]).total_seconds(), 1)}


def _since(at, now) -> float:
    return max(0.0, round((now - at).total_seconds(), 1)) if at is not None else 0.0


def start_stage(iid: str, gc: str, run_rows: list, prog: Optional[dict], block: Optional[dict],
                now) -> Optional[dict]:
    """The run being started, in stages ({n, text, since_s, usual_s, slow, action}):
    0 a refusal (its words; ``action`` "empty-table" for someone's table, else
    "resolve"), 1 sent, 2 writing the block, 3 read back and checked, 4 ChemStation
    getting the GC ready, 5 injected. None with nothing starting."""
    r = next((x for x in run_rows if x["state"] in IN_FLIGHT), None)
    if r is None:
        last = next((x for x in reversed(run_rows) if x["state"] == "refused"
                     and x.get("resolution") is None and x.get("note") != "retried"), None)
        if last is None:
            return None
        import cs_table
        lab = cs_table.view(iid)["lab_table"]
        return {"n": 0, "text": last.get("state_detail") or "Refused.", "since_s": 0.0,
                "usual_s": None, "slow": None, "run_id": last["id"],
                "action": "empty-table" if lab and lab.get("run_id") == last["id"] else "resolve"}
    key = (iid, r["id"])
    sent = parse_iso(r.get("started_at"))
    out = {"run_id": r["id"], "action": None, "slow": None}
    if r["state"] == "running":
        at = INJECTED.get(key) or sent
        when = cs_status.to_local(at)[11:16] if at is not None else None
        return dict(out, n=5, text="Injected vial %s" % r["vial"] + (" at " + when if when else ""),
                    since_s=_since(at, now), usual_s=None)
    m = _PROG.match(prog["text"]) if prog and prog.get("run_id") == r["id"] else None
    started = STARTED.get(key)
    if m and started is None:
        k, n = int(m.group(2)), int(m.group(3))
        if m.group(1).startswith("Writing"):
            out.update(n=2, text="Writing the block to ChemStation (%d of %d)" % (k, n))
        else:
            out.update(n=3, text="Read back and checked" if k >= n else "Reading it back (%d of %d)"
                       % (k, n))
        since = sent
    elif started is not None or (block or {}).get("sequence_on") == 1:
        since = started or sent
        out.update(n=4, text="Started: ChemStation is getting the GC ready")
    else:
        since = sent
        out.update(n=1, text="Sent to %s's computer" % gc)
    out["since_s"], out["usual_s"] = _since(since, now), STAGE_USUAL_S[out["n"]]
    if out["since_s"] > 2 * out["usual_s"]:
        if out["n"] == 1:
            out["slow"] = "Taking longer than usual: %s's computer hasn't taken it yet" % gc
        else:
            acq = (block or {}).get("acq_status")
            out["slow"] = "Taking longer than usual: ChemStation shows " + (
                ACQ_WORDS.get(acq, acq) if acq else "nothing yet")
    return out


def _progress_view(iid: str, seq_id: int, run_rows: list, now) -> Optional[dict]:
    p = PROGRESS.get(iid)
    if not p or p["seq_id"] != seq_id or (now - p["at"]).total_seconds() > PROGRESS_FRESH_S:
        return None
    run = next((r for r in run_rows if r["id"] == p["run_id"]), None)
    if run is None or run["state"] not in PROGRESS_STATES:
        return None
    return {"run_id": p["run_id"], "text": p["text"],
            "age_s": round((now - p["at"]).total_seconds(), 1)}


def report_run(iid: str, run_id: int, report: Any, *, db=None, now=None) -> tuple:
    """``POST /api/agent/chemstation/runs/<id>`` (contract §5): ``(status, answer)``."""
    if isinstance(report, dict) and report.get("state") == "progress":
        return _report_progress(iid, run_id, report, db=_db(db), now=utc_now(now))
    if (PROGRESS.get(iid) or {}).get("run_id") == run_id:
        PROGRESS.pop(iid, None)            # the run's own report (started, refused...) says it
    late: list = []
    try:
        return _report_run(iid, run_id, report, db=db, now=now, late=late)
    finally:
        if late:                      # after the commit: a late report changed the run
            _published(iid)


def _report_run(iid: str, run_id: int, report: Any, *, db, now, late: list) -> tuple:
    """``POST /api/agent/chemstation/runs/<id>`` (contract §5): ``(status, answer)``."""
    if not isinstance(report, dict):
        return 400, {"error": "expected a JSON object"}
    state = report.get("state")
    if state not in REPORT_MAP:
        return 400, {"error": "state must be one of " + ", ".join(REPORT_MAP)}
    data_file = report.get("data_file")
    if not cs_rules.valid_data_file(data_file):
        return 400, {"error": "data_file must be the run's data file name"}
    offline = report.get("offline") is True
    error = report.get("error")
    error = error[:500] if isinstance(error, str) and error else None
    at = cs_status.agent_local_to_utc(report.get("at"))
    raw_after = report.get("status_after")
    after_block = cs_status.clean_block(raw_after) if raw_after is not None else None
    db = _db(db)
    now = utc_now(now)
    stamp = iso(at or now)
    after: list = []
    out_state = None
    early = False
    with store.connection(db) as conn:
        with store.write_txn(conn):
            run = cs_store.runs.get(run_id, db=conn)
            seq = cs_store.sequences.get(run["sequence_id"], db=conn) if run else None
            if run is None or seq is None or seq["instrument_id"] != iid:
                return 404, {"error": "unknown run"}
            cur = run["state"]
            if run.get("data_file") != data_file or cur in ("removed", "skipped"):
                return 409, {"error": "stale attempt"}
            if report.get("state") == "started":                 # v9.5.2: the start's stages
                STARTED.setdefault((iid, run_id), at or now)
            elif report.get("state") == "running":
                INJECTED.setdefault((iid, run_id), at or now)
            # Lane H review: the hub voided the lease (a hold the agent never got)
            # but the agent ran the run's current attempt from it: keep the
            # report, and pause the sequence for a person.
            held = cur == "waiting" and not run.get("leased_at")
            new = REPORT_MAP[state]
            pc_started = False
            if held and new != cur and _RANK[new] > _RANK.get(cur, 0) and _follow_pc_start(
                    conn, iid, seq, run, now):
                held = False                 # v10.5: the table the hub sent, run at the PC
                pc_started = seq["state"] == "paused"
            if state == "started":
                cs_table.forget_refusal(conn, iid)
            if new == cur:
                fields = {}
                if new == "starting" and at is not None:
                    fields["started_at"] = stamp          # the agent's own start time
                if offline and not run.get("offline"):
                    fields["offline"] = 1
                if fields:
                    cs_store.runs.update(run_id, db=conn, **fields)
                if state == "started":
                    inst = _inst(iid, conn)
                    _queue_run_starting(conn, inst, seq, run, now, after)
                out_state, early = cur, True
            elif _RANK[new] < _RANK.get(cur, 0):
                return 200, {"ok": True, "run_state": cur}      # an older report: nothing changes
            elif (cur == "unknown" and run.get("state_detail") == WEDGED_TEXT
                    and new in ("ended", "failed", "refused")):
                # the ticker marked it unknown while its report waited in the
                # agent's outbox: record what happened; a person still decides
                _record_late(conn, iid, seq, run, new, stamp if at is not None else None,
                             error, offline)
                late.append(new)
                return 200, {"ok": True, "run_state": new}
            elif _RANK.get(cur, 0) == 3:
                # a late report for a run that already ended (e.g. unknown after
                # ended): nothing changes, and the agent stops resending it
                log.info("sequences: run %s already %s; a late %s report changes nothing",
                         run_id, cur, new)
                return 200, {"ok": True, "run_state": cur}
            else:
                fields = {"state": new}
                if offline:
                    fields["offline"] = 1
                if cur == "waiting" or new == "starting":
                    fields["started_at"] = stamp
                if _RANK[new] == 3:
                    fields["ended_at"] = stamp
                    STARTED.pop((iid, run_id), None)      # v9.5.2: its start is over
                    INJECTED.pop((iid, run_id), None)
                table_refusal = False
                if new in PROBLEM_STATES:
                    fields["state_detail"] = error or new
                    if new == "refused":
                        w = cs_table.note_refusal(conn, iid, seq, run, report.get("table"), now)
                        if w:
                            fields["state_detail"] = w
                            table_refusal = True
                elif held:
                    fields["state_detail"] = HELD_TEXT
                cs_store.runs.update(run_id, db=conn, **fields)
                why = cs_store.stopped_run_why(dict(run, **fields))
                if why and run.get("sample_id") is not None:     # v9.5.1: its CDF came first
                    store.samples.mark_stopped(run["sample_id"], why, db=conn)
                inst = _inst(iid, conn)
                if state == "started" or pc_started:
                    _queue_run_starting(conn, inst, cs_store.sequences.get(seq["id"], db=conn) or seq,
                                        run, now, after)
                if held:
                    log.warning("sequences: run %s of %s ran while the hub had held it", run_id, iid)
                    _auto_pause(conn, seq, "ran-while-held", now, by=HUB_BY)
                    after.append(("sequence-paused", {"instrument": _name(inst), "vial": run["vial"]},
                                  f"ran-while-held:{data_file}"))
                if new in PROBLEM_STATES and _auto_pause(conn, seq, new, now):
                    # one problem, one alert: only when this report paused it (an
                    # event that already paused for the same problem has alerted).
                    # v10.5: when ChemStation just still holds someone's old table right
                    # after Start (<= 2 min), the Run page immediately shows "Empty table"
                    # — don't blast a false-alarm urgent "refused to start vial 1" push.
                    started_at = parse_iso(seq.get("started_at"))
                    just_started = (table_refusal and started_at is not None
                                    and now - started_at <= timedelta(seconds=120))
                    if not just_started:
                        paused_at = cs_store.sequences.get(seq["id"], db=conn)["paused_at"]
                        reason_code = "table-occupied" if table_refusal else new
                        after.append(("sequence-paused",
                                      {"instrument": _name(inst), "reason_code": reason_code,
                                       "vial": run["vial"]},
                                      f"cs-pause:{iid}:{seq['id']}:{paused_at}"))
                elif new == "ended":
                    updated_rows = cs_store.runs.list_for(seq["id"], db=conn)
                    if _maybe_finish(conn, seq, now):
                        after.append(("sequence-finished", {
                            "instrument": _name(inst),
                            "runs": _ran_count(updated_rows)},
                            f"sequence-finished:{seq['id']}"))
                        _offline_note(conn, inst, seq, after)    # the agent may never ask /next again
                    else:
                        _queue_progress_milestone(
                            conn, inst, cs_store.sequences.get(seq["id"], db=conn) or seq,
                            updated_rows, now, after)
                if _RANK[new] == 3:
                    _forget_sent_when_done(conn, iid, seq["id"])
                out_state = new
    if not early and after_block is not None:
        cs_status.record_block(iid, after_block, db=db, now=now, queued_at=report.get("at"))
    for event, facts, key in after:
        cs_status.alert(iid, event, facts, dedupe_key=key, db=db, now=now)
    if not early:
        _published(iid)
    return 200, {"ok": True, "run_state": out_state}


def _queue_run_starting(conn, inst: dict, seq: dict, run: dict, now: datetime, after: list) -> None:
    """v10.5: emit one default-priority ``run-starting`` alert when ChemStation
    actually confirms a block is starting (initial start, after empty-table, resume,
    re-send, auto-update resume, or PC-started sent table)."""
    run_rows = cs_store.runs.list_for(seq["id"], db=conn)
    remaining = sum(1 for r in run_rows if r["state"] in ("waiting",) + IN_FLIGHT)
    est = _eta(conn, inst, seq, run_rows, None, now)
    facts = {"instrument": _name(inst), "vial": run.get("vial"), "runs": remaining,
             "finish": _finish_text({"eta": est})}
    key = f"run-starting:{inst['id']}:{seq['id']}:{run['id']}:{run.get('attempt') or 0}"
    after.append(("run-starting", facts, key))


def _queue_progress_milestone(conn, inst: dict, seq: dict, run_rows: list,
                              now: datetime, after: list) -> None:
    """v10.5.2: emit a 25% / 50% / 75% progress alert for active sequences with
    more than 10 samples. At most one alert per milestone, never backwards or
    backfilling skipped lower milestones."""
    if seq["state"] != "running" or inst.get("qc_only") is not None:
        return
    if any(r["state"] in PROBLEM_STATES and r.get("resolution") is None for r in run_rows):
        return
    done, total, samples = _progress_counts(run_rows)
    if samples <= PROGRESS_MIN_SAMPLES or total <= 0 or done <= 0 or done >= total:
        return
    pct = (done * 100) // total
    crossed = [m for m in PROGRESS_MILESTONES if pct >= m]
    if not crossed:
        return
    milestone = crossed[-1]
    prefix = _seq_update_prefix(inst["id"], seq["id"])
    if any(cs_store.outbox.newest_at(key_prefix=f"{prefix}m:{m}", db=conn) is not None
           for m in PROGRESS_MILESTONES if m >= milestone):
        return
    est = _eta(conn, inst, seq, run_rows, None, now)
    facts = {"instrument": _name(inst), "done": done, "total": total,
             "percent": milestone, "finish": _finish_text({"eta": est})}
    after.append(("sequence-progress", facts, f"{prefix}m:{milestone}"))


HELD_TEXT = "ran while the hub had held it"
PC_START_BY = "ChemStation (started at the PC)"


def _sent_ids(conn, iid: str, seq_id: int) -> frozenset:
    """v10.5: the run ids of the table the hub sent for ``seq_id`` (any state)."""
    v = cs_table.load_sent(iid, conn)
    return frozenset(v["run_ids"]) if v is not None and v["seq_id"] == seq_id else frozenset()


def _follow_pc_start(conn, iid: str, seq: dict, run: dict, now: datetime) -> bool:
    """v10.5 (decision 2): a run of the table the hub sent (written, "sent") reports
    in while the sequence is paused (or running): the operator pressed Run at the PC.
    The hub follows it as its own run: the rest of the sent block is leased, a paused
    sequence runs again (``sequence_resumed`` by ChemStation), and the report is
    accepted (never "ran while held"). True when it applies."""
    v = cs_table.load_sent(iid, conn)
    if (v is None or v["seq_id"] != seq["id"] or v.get("state") not in ("sent", "started")
            or run["id"] not in v["run_ids"]):
        return False
    cur = cs_store.sequences.get(seq["id"], db=conn)
    if cur is None or cur["state"] not in ("paused", "running"):
        return False
    for rid in v["run_ids"]:
        r = cs_store.runs.get(rid, db=conn) if rid != run["id"] else None
        if r is not None and r["state"] == "waiting" and r.get("data_file") and not r.get("leased_at"):
            cs_store.runs.update(rid, leased_at=iso(now), db=conn)
    cs_store.sequences.update(seq["id"], lease_expires_at=iso(now + timedelta(hours=LEASE_HOURS)),
                              db=conn)
    if cur["state"] == "paused":
        cs_store.sequences.update(seq["id"], state="running", paused_at=None, paused_by=None,
                                  pause_reason=None, db=conn)
        store.instrument_events.add(conn, iid, "sequence_resumed", by=PC_START_BY,
                                    detail={"sequence_id": seq["id"], "table_sent": True})
        log.info("sequences: the table sent for sequence %s was started at %s's PC; following it",
                 seq["id"], iid)
    if v.get("state") != "started":
        v.update(state="started", started_at=iso(now))
        cs_table.save_sent(iid, v, conn)
    return True


def _forget_sent_when_done(conn, iid: str, seq_id: int) -> None:
    """v10.5: the sent block finished (none of its runs waits or is in flight)."""
    v = cs_table.load_sent(iid, conn)
    if v is None or v["seq_id"] != seq_id:
        return
    for rid in v["run_ids"]:
        r = cs_store.runs.get(rid, db=conn)
        if r is not None and r["state"] in ("waiting",) + IN_FLIGHT:
            return
    cs_table.save_sent(iid, None, conn)


def _forget_sent_if_changed(conn, iid: str, seq_id: int) -> None:
    """v10.5: runs edited (the revision changed): the sent table is not the hub's
    block any more."""
    v = cs_table.load_sent(iid, conn)
    if v is not None and v["seq_id"] == seq_id and v.get("rev") != cs_status.sequence_rev(
            seq_id, db=conn):
        cs_table.save_sent(iid, None, conn)


def _offline_note(conn, inst: dict, seq: dict, after: list) -> None:
    """Contract note 24: after reports flagged offline, one default-priority
    alert per sequence and offline period: the offline runs started since this
    sequence's last offline-runs alert (its outbox row; so a lease the hub
    voided, or a sequence the offline runs finished, still counts). The key
    names the period's first run, so the alert goes at most once."""
    prefix = f"offline-runs:{seq['id']}:"
    since = parse_iso(cs_store.outbox.newest_at(key_prefix=prefix, db=conn))
    fresh = []
    for r in cs_store.runs.list_for(seq["id"], db=conn):
        started = parse_iso(r.get("started_at"))
        if r.get("offline") and started is not None and (since is None or started > since):
            fresh.append(r["id"])
    if fresh:
        after.append(("offline-runs", {"instrument": _name(inst), "runs": len(fresh)},
                      f"{prefix}{min(fresh)}"))

# ── pause, resume, cancel ───────────────────────────────────────────────────

LEASED_TEXT = "The GC may already be running it; wait until it checks in."
TABLE_TEXT = ("ChemStation is running this from its own sequence table: pause the sequence first "
              "(ChemStation stops after the run in progress), then change it.")
RESOLVE_ACTIONS = ("retry", "skip", "ran", "rerun-qc", "treat-as-failed")


def pause(seq_id: int, *, by: str, reason: str, db=None, conn=None) -> dict:
    """Pause before the next vial (the run in progress finishes). With ``conn``
    (inside a caller's transaction) returns the sequence row; else the view."""
    now = utc_now()
    if conn is not None:
        return _pause_in(conn, _seq(seq_id, conn), by=by, reason=reason, now=now)
    db = _db(db)
    with store.connection(db) as c:
        with store.write_txn(c):
            seq = _pause_in(c, _seq(seq_id, c), by=by, reason=reason, now=now)
    _published(seq["instrument_id"])
    return view(seq_id, db=db)


def _resume_fields(seq: dict, now: datetime) -> dict:
    fields = {"state": "running" if seq.get("first_ask_at") else "starting",
              "paused_at": None, "paused_by": None, "pause_reason": None}
    if fields["state"] == "starting":
        fields["started_at"] = iso(now)       # a fresh 2 minutes for the first ask
    return fields


def resume(seq_id: int, *, by: str, db=None) -> dict:
    """v10.5: a table the hub sent stays known (its runs keep their names on the
    next go, which forgets it: ``_go``)."""
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            if seq["state"] != "paused":
                raise Refused("not-paused", "Only a paused sequence can be resumed.")
            cs_store.sequences.update(seq_id, db=conn, **_resume_fields(seq, now))
            store.instrument_events.add(conn, seq["instrument_id"], "sequence_resumed", by=by,
                                        detail={"sequence_id": seq_id})
    wake_agent(seq["instrument_id"], by, db)
    _published(seq["instrument_id"])
    return view(seq_id, db=db)


def cancel(seq_id: int, *, by: str, confirm: Any, db=None) -> dict:
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            inst = _inst(seq["instrument_id"], conn)
            if seq["state"] not in cs_store.ACTIVE:
                raise Refused("not-active", "Only a starting, running or paused sequence can be "
                                            "cancelled (discard a draft instead).")
            if not isinstance(confirm, str) or confirm.strip().casefold() != _name(inst).casefold():
                raise Refused("confirm", f"Type the GC's name ({_name(inst)}) to cancel.")
            cs_store.sequences.update(seq_id, state="cancelled", ended_at=iso(now),
                                      lease_expires_at=None, db=conn)
            cs_table.clear_sent(inst["id"], conn, seq_id)
            store.instrument_events.add(conn, inst["id"], "sequence_cancelled", by=by,
                                        detail={"sequence_id": seq_id})
    log.warning("sequence %s on %s cancelled by %s", seq_id, seq["instrument_id"], by)
    _published(seq["instrument_id"])
    return view(seq_id, db=db)


# ── v10.5: send table only, agent /table read-only, re-send & continue ──────

def _cs_block_busy(conn, iid: str) -> bool:
    block, _seen = cs_store.agent_cs.get(iid, db=conn)
    if not block:
        return False
    return bool(block.get("sequence_on") == 1 or block.get("run") is not None
                or block.get("acq_status") in ("INJECTING", "RUN"))


def _send_table_check(conn, inst: dict, seq: dict, run_rows: list, now: datetime) -> tuple:
    """Shared precondition check for ``send_table`` and ``view().table_actions.send``."""
    name = _name(inst)
    if seq["state"] != "paused":
        raise Refused("not-paused", "Pause the sequence first to send the table without starting.")
    if any(r["state"] in IN_FLIGHT for r in run_rows):
        raise Refused("run-in-progress", f"A run is in progress on {name}.")
    if not _agent_live(conn, inst["id"], now):
        raise Refused("agent-offline", f"{name}'s PC is offline.")
    v = cs_table.load_sent(inst["id"], conn)
    if v is not None and v["seq_id"] == seq["id"]:
        eff = cs_table.effective_sent(v, conn)
        if eff.get("state") == "pending":
            raise Refused("sending", "The table is already being sent to ChemStation.")
    if _cs_block_busy(conn, inst["id"]):
        raise Refused("gc-busy", f"ChemStation on {name} is busy right now.")
    block, _seen = cs_store.agent_cs.get(inst["id"], db=conn)
    if block and block.get("pc_run"):
        raise Refused("gc-busy", f"ChemStation on {name} is running at the PC right now.")
    facts = gate_facts(inst["id"],
                       dict(seq, state="running", paused_at=None, pause_reason=None),
                       run_rows, db=conn, now=now)
    d = gate.decide(facts)
    if d.decision != "go":
        raise Refused(d.reason, _hold_message(d, name))
    return facts, d


def _resend_table_check(conn, inst: dict, seq: dict, run_rows: list, now: datetime) -> list:
    """Shared precondition check for ``resend_table`` and ``view().table_actions.resend``.
    Returns unresolved refused/failed runs in position order."""
    name = _name(inst)
    if seq["state"] not in cs_store.ACTIVE:
        raise Refused("not-active", "Only a starting, running or paused sequence can be re-sent.")
    if not _agent_live(conn, inst["id"], now):
        raise Refused("agent-offline", f"{name}'s PC is offline.")
    if any(r["state"] in IN_FLIGHT for r in run_rows):
        raise Refused("run-in-progress", f"A run is in progress on {name}.")
    ordered = sorted(run_rows, key=lambda x: (x["position"], x["id"]))
    unk = next((r for r in ordered if r["state"] == "unknown" and r.get("resolution") is None), None)
    if unk is not None:
        raise Refused("unknown-runs",
                      f"Choose It ran, Retry or Skip for vial {unk['vial']} first: "
                      "it may have injected.")
    if _cs_block_busy(conn, inst["id"]):
        raise Refused("gc-busy", f"ChemStation on {name} is busy right now.")
    return [r for r in ordered if r["state"] in ("refused", "failed") and r.get("resolution") is None]


def _table_actions_view(conn, inst: dict, seq: dict, run_rows: list, now: datetime) -> dict:
    if seq["state"] not in cs_store.ACTIVE:
        return {}
    out = {}
    for key, fn in (("send", _send_table_check), ("resend", _resend_table_check)):
        try:
            fn(conn, inst, seq, run_rows, now)
            out[key] = {"ok": True, "why": None}
        except Refused as exc:
            out[key] = {"ok": False, "why": exc.message}
    return out


def send_table(seq_id: int, *, by: str, db=None, now=None) -> dict:
    """v10.5 (Feature A): assign data files for the next block (up to and including the
    next QC, same rules as a normal go), keep state=waiting with no leases, and issue a
    ``write-table`` control request so the agent writes ChemStation's table without
    pressing Run."""
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            inst = _inst(seq["instrument_id"], conn)
            run_rows = cs_store.runs.list_for(seq_id, db=conn)
            facts, d = _send_table_check(conn, inst, seq, run_rows, now)
            sent = _sent_ids(conn, inst["id"], seq_id)
            go_run = cs_store.runs.get(d.run_id, db=conn)
            p0, f0 = _assignment(inst, seq, go_run, now, keep=True, sent=sent)
            prob0 = _payload_problem(p0, inst["settings"])
            if prob0:
                raise Refused("run", f"The hub could not send vial {go_run['vial']}: {prob0}")
            f0["method"] = p0["method"]
            cs_store.runs.update(go_run["id"], db=conn, **f0)
            run_ids = [go_run["id"]]
            for rid in gate.table(facts, d.run_id):
                r = cs_store.runs.get(rid, db=conn)
                if r is None or r["state"] != "waiting":
                    break
                p, fields = _assignment(inst, seq, r, now, keep=True, sent=sent)
                if _payload_problem(p, inst["settings"]):
                    break
                fields["method"] = p["method"]
                cs_store.runs.update(rid, db=conn, **fields)
                run_ids.append(rid)
            rev = cs_status.sequence_rev(seq_id, db=conn)
            rec = {"seq_id": seq_id, "run_ids": run_ids, "rev": rev, "at": iso(now), "by": by,
                   "state": "pending", "request_id": None}
            cs_table.save_sent(inst["id"], rec, conn)
    req = cs_control.issue(inst["id"], "write-table", {"seq_id": seq_id, "rev": rev},
                           by=by, db=db, now=now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            cur = cs_table.load_sent(inst["id"], conn)
            if (cur is not None and cur["seq_id"] == seq_id and cur.get("state") == "pending"
                    and cur.get("request_id") is None and cur.get("rev") == rev):
                cur["request_id"] = req["id"]
                cs_table.save_sent(inst["id"], cur, conn)
    _published(inst["id"])
    return dict(view(seq_id, db=db, now=now), request=cs_control.public(req))


def table_for_agent(iid: str, seq_id: int, *, db=None, now=None) -> tuple:
    """v10.5 ``POST /api/agent/chemstation/sequences/<id>/table``: read-only fetch of
    the block queued by ``send_table`` (same JSON shape as a ``/next`` go answer plus
    ``write_only: True``)."""
    db = _db(db)
    with store.connection(db) as conn:
        seq = cs_store.sequences.get(seq_id, db=conn)
        if seq is None or seq["instrument_id"] != iid:
            return 404, {"error": "unknown sequence"}
        v = cs_table.load_sent(iid, conn)
        if v is None or v["seq_id"] != seq_id:
            return 409, {"error": "No table is being sent for this sequence.", "reason": "not-sent"}
        eff = cs_table.effective_sent(v, conn)
        if eff.get("state") != "pending":
            return 409, {"error": "No table is waiting to be written for this sequence.",
                         "reason": "not-sent"}
        rev = cs_status.sequence_rev(seq_id, db=conn)
        if v.get("rev") != rev:
            return 409, {"error": "The sequence changed after Send table was clicked.",
                         "reason": "not-sent"}
        inst = _inst(iid, conn)
        payloads = []
        for rid in v["run_ids"]:
            r = cs_store.runs.get(rid, db=conn)
            if r is None or r["state"] != "waiting" or not r.get("data_file"):
                return 409, {"error": "A run in the sent table is no longer waiting.",
                             "reason": "not-sent"}
            method = r.get("method") or seq.get("method") or inst["settings"].get("default_method")
            p = _payload(inst, r, method, r["data_file"])
            if _payload_problem(p, inst["settings"]):
                return 409, {"error": "A run in the sent table can no longer be written.",
                             "reason": "not-sent"}
            payloads.append(p)
        if not payloads:
            return 409, {"error": "Nothing to write for this sequence.", "reason": "not-sent"}
        return 200, {"decision": "go", "reason": "go", "run": payloads[0], "table": payloads[1:],
                     "lease": [], "lease_expires_at": None, "rev": rev, "write_only": True}


def _retry_in(conn, seq_id: int, iid: str, run_id: int, by: str, *, move_front: bool = True) -> None:
    STARTED.pop((iid, run_id), None)              # v9.5.2: a new start
    INJECTED.pop((iid, run_id), None)
    # plan §3.9 "Attempts": the old attempt's sample, file and window go with it
    cs_store.runs.update(run_id, state="waiting", resolution=None, resolved_by=by,
                         note="retried", state_detail=None, started_at=None,
                         ended_at=None, leased_at=None, sample_id=None,
                         data_file=None, db=conn)
    if move_front:
        waiting = [r["id"] for r in sorted(cs_store.runs.list_for(seq_id, db=conn),
                                           key=lambda r: r["position"])
                   if r["state"] == "waiting"]
        cs_store.runs.move(seq_id, [run_id] + [i for i in waiting if i != run_id], db=conn)


def resend_table(seq_id: int, *, by: str, db=None, now=None) -> dict:
    """v10.5 (Feature C): retry unresolved refused/failed runs, void old leases,
    forget any sent-table record, resume if paused, and wake the agent to write a fresh
    table from the next waiting run."""
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            inst = _inst(seq["instrument_id"], conn)
            run_rows = cs_store.runs.list_for(seq_id, db=conn)
            to_retry = _resend_table_check(conn, inst, seq, run_rows, now)
            retry_ids = [r["id"] for r in to_retry]
            for rid in retry_ids:
                _retry_in(conn, seq_id, inst["id"], rid, by, move_front=False)
            if retry_ids:
                waiting = [r["id"] for r in sorted(cs_store.runs.list_for(seq_id, db=conn),
                                                   key=lambda r: (r["position"], r["id"]))
                           if r["state"] == "waiting"]
                retry_set = set(retry_ids)
                cs_store.runs.move(seq_id, retry_ids + [i for i in waiting if i not in retry_set],
                                   db=conn)
            _void_lease(conn, seq_id)
            cs_table.clear_sent(inst["id"], conn, seq_id)
            cs_table.forget_refusal(conn, inst["id"])
            if seq["state"] == "paused":
                cs_store.sequences.update(seq_id, db=conn, **_resume_fields(seq, now))
            store.instrument_events.add(conn, inst["id"], "sequence_resent", by=by,
                                        detail={"sequence_id": seq_id, "retried": retry_ids})
    wake_agent(inst["id"], by, db)
    _published(inst["id"])
    return view(seq_id, db=db, now=now)


# ── edit runs (vials are frozen once started) ──────────────────────────────

VIAL_TEXT = {"clash": "Vial {vial} is already used by another run.",
             "over-tray": "Vial {vial} is past the tray's last vial.",
             "no-vial": "No free vial is left in the tray.",
             "reserved": "Vial {vial} is kept for another kind of run (the blank, QC or CAL vial)."}
QC_FIRST_TEXT = "Keep a QC before the samples: this would leave a sample with no QC before it."
QC_SKIP_TEXT = "A QC run can't be skipped: re-run it, or treat it as failed."
FRONT_KINDS = ("blank", "test")          # plan §3.9: only these may be inserted at the front
FRONT_TEXT = "Only a blank or a test run can go at the front of the queue."


def _front_position(rows: list) -> int:
    waiting = [r["position"] for r in rows if r["state"] == "waiting"]
    return min(waiting) if waiting else max((r["position"] for r in rows), default=0) + 1


def qc_only_position(rows: list) -> int:
    """Contract note 13: after the last waiting QC-only run, else first."""
    added = [r["position"] for r in rows if r["state"] == "waiting" and r.get("added_in_qc_only")]
    return max(added) + 1 if added else _front_position(rows)


def insert_rows(conn, seq: dict, inst: dict, rows: list, *, position: int,
                added_in_qc_only: bool, reuse_same_name: bool = False) -> list:
    """Insert runs at ``position`` with frozen-vial rules
    (``sequence_rules.vial_for_insert``). ``reuse_same_name`` ("Put back in
    the queue"): a typed vial is a preference that may repeat a vial only runs
    of the same name used; on a clash the run gets a free vial instead."""
    # every run's vial, removed runs included: Remove leaves the tube in the tray
    # (lane U review), so a removed run's vial never goes to a new run
    existing = [r for r in cs_store.runs.list_for(seq["id"], db=conn) if r.get("vial") is not None]
    given: set = set()
    out = []
    for r in rows:
        if reuse_same_name:
            used = {x["vial"] for x in existing if x["name"].casefold() != r["name"].casefold()}
        else:
            used = {x["vial"] for x in existing}
        used |= given
        vial, problem = sequence_rules.vial_for_insert(r["kind"], r.get("vial"), used,
                                                       inst["settings"])
        typed = r.get("vial") is not None and problem is None
        if problem and reuse_same_name and r.get("vial") is not None:
            vial, problem = sequence_rules.vial_for_insert(r["kind"], None, used, inst["settings"])
        if problem:
            # plan §3.9: a run typed onto another kind's saved vial is "reserved"
            raise Refused("reserved" if problem == "reserved" else "vial",
                          VIAL_TEXT.get(problem, "No vial for this run.").format(
                              vial=r.get("vial") if r.get("vial") is not None else vial))
        given.add(vial)
        out.append({"name": r["name"], "kind": r["kind"], "vial": vial,
                    "vial_pinned": 1 if typed else 0, "method": seq.get("method"),
                    "batch_id": r.get("batch_id"), "added_in_qc_only": 1 if added_in_qc_only else 0,
                    "note": r.get("note")})
    return cs_store.runs.insert(seq["id"], out, at_position=position, db=conn)


def _ids(arg: Any, what: str) -> list:
    if (not isinstance(arg, list) or not arg
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in arg)
            or len(set(arg)) != len(arg)):
        raise BadRequest(f"{what} takes a list of run ids, each once")
    return list(arg)


def _insert(conn, seq: dict, inst: dict, rows: list, arg: Any) -> dict:
    if not isinstance(arg, dict):
        raise BadRequest('insert takes {"rows": [...], "after": run id | null, "front": bool}')
    new = _clean_rows(arg.get("rows"))
    if not new:
        raise BadRequest("insert needs at least one row")
    for r in new:
        if not cs_rules.valid_sample_name(r["name"]):
            raise BadRequest(f"{r['name']!r} is not a name ChemStation accepts")
    after = arg.get("after")
    if after is not None:
        target = next((r for r in rows if r["id"] == after), None)
        if target is None:
            raise NotFound(f"run {after} is not in this sequence")
        position = target["position"] + 1
    elif arg.get("front") is True:
        if any(r["kind"] not in FRONT_KINDS for r in new):
            raise Refused("front", FRONT_TEXT)
        position = _front_position(rows)
    else:
        position = max((r["position"] for r in rows), default=0) + 1
    ids = insert_rows(conn, seq, inst, new, position=position,
                      added_in_qc_only=inst.get("qc_only") is not None)
    return {"inserted": ids}


def _remove(conn, rows: list, arg: Any, leased: set) -> dict:
    ids = _ids(arg, "remove")
    by_id = {r["id"]: r for r in rows}
    for rid in ids:
        r = by_id.get(rid)
        if r is None:
            raise NotFound(f"run {rid} is not in this sequence")
        if r["state"] != "waiting":
            raise Refused("not-waiting", "Only waiting runs can be removed.")
        if rid in leased:
            raise Refused("leased", LEASED_TEXT)
    for rid in ids:
        cs_store.runs.update(rid, state="removed", leased_at=None, db=conn)
    return {"removed": ids}


def _move(conn, seq_id: int, rows: list, arg: Any, leased: set) -> dict:
    order = _ids(arg, "move")
    waiting = [r["id"] for r in sorted(rows, key=lambda r: r["position"]) if r["state"] == "waiting"]
    if sorted(order) != sorted(waiting):
        raise BadRequest("move takes every waiting run id once, in the new order")
    for rid in leased:
        if rid in waiting and waiting.index(rid) != order.index(rid):
            raise Refused("leased", LEASED_TEXT)
    cs_store.runs.move(seq_id, order, db=conn)
    return {"moved": order}


def samples_without_qc(rows: list) -> set:
    """Plan §3.9: the waiting ``sample`` runs with no ``qc`` run (any state but
    ``removed``) before them in position order."""
    seen_qc, out = False, set()
    for r in sorted(rows, key=lambda x: (x["position"], x["id"])):
        if r["state"] == "removed":
            continue
        if r["kind"] == "qc":
            seen_qc = True
        elif r["kind"] == "sample" and r["state"] == "waiting" and not seen_qc:
            out.add(r["id"])
    return out


def _waiting_order(rows: list) -> list:
    return [r["id"] for r in sorted(rows, key=lambda x: (x["position"], x["id"]))
            if r["state"] == "waiting"]


def check_qc_first(before: list, after: list) -> None:
    """Refuse (``qc-first``, the caller's transaction rolls back) when the edit
    from ``before`` to ``after`` leaves a waiting sample with no QC before it
    that the edit added or moved, or that lost its QC through it. An added
    sample is never in ``before``, so it is always checked. A sample already
    without one, and untouched, never blocks an unrelated edit."""
    old_order, new_order = _waiting_order(before), _waiting_order(after)
    old_index = {rid: i for i, rid in enumerate(old_order)}
    moved = {rid for i, rid in enumerate(new_order)
             if rid in old_index and old_index[rid] != i and len(old_order) == len(new_order)}
    lacking_before = samples_without_qc(before)
    if any(rid in moved or rid not in lacking_before for rid in samples_without_qc(after)):
        raise Refused("qc-first", QC_FIRST_TEXT)


def _in_table(conn, iid: str, seq: dict, rows: list) -> set:
    """v9.4: the waiting runs ChemStation holds in its own sequence table and
    may start without asking (a table-mode agent, the sequence runs): leased
    by a table go. Paused, they may change (the agent compares the hub's runs
    with its table before it resumes). v9.5: any macro-driven agent's (its
    block has ``macro``), whatever the macro says now: the runs are still in
    ChemStation's table while it doesn't answer for a moment."""
    if seq["state"] not in IN_FLIGHT:
        return set()
    block, _seen = cs_store.agent_cs.get(iid, db=conn)
    if not block or not ("macro" in block or block.get("cmdline") == "ok"):
        return set()
    return {r["id"] for r in rows if r["state"] == "waiting" and r.get("leased_at")}


def edit_runs(seq_id: int, op: Any, *, by: str, db=None) -> dict:
    """``{"insert": {...}}`` | ``{"remove": [ids]}`` | ``{"move": [ids]}`` on
    a starting/running/paused sequence; vials never move (spec §7)."""
    if not isinstance(op, dict) or len(op) != 1 or next(iter(op)) not in ("insert", "remove", "move"):
        raise BadRequest('send exactly one of "insert", "remove" or "move"')
    kind, arg = next(iter(op.items()))
    db = _db(db)
    now = utc_now()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            if seq["state"] not in cs_store.ACTIVE:
                raise Refused("not-active", "Runs change only while the sequence is starting, "
                                            "running or paused (edit the draft instead).")
            inst = _inst(seq["instrument_id"], conn)
            rows = cs_store.runs.list_for(seq_id, db=conn)
            lv = lease_view(seq, rows, agent_live=_agent_live(conn, inst["id"], now), now=now)
            leased = set(lv["run_ids"]) if lv else set()
            in_table = _in_table(conn, inst["id"], seq, rows)      # v9.4
            if kind == "insert":
                detail = _insert(conn, seq, inst, rows, arg)
            else:
                try:
                    detail = (_remove(conn, rows, arg, leased | in_table) if kind == "remove"
                              else _move(conn, seq_id, rows, arg, leased | in_table))
                except Refused as exc:
                    if exc.reason == "leased" and in_table:
                        raise Refused("in-table", TABLE_TEXT)
                    raise
            check_qc_first(rows, cs_store.runs.list_for(seq_id, db=conn))   # rolls back
            _forget_sent_if_changed(conn, inst["id"], seq_id)
            store.instrument_events.add(conn, inst["id"], "sequence_edited", by=by,
                                        detail=dict(detail, sequence_id=seq_id))
    if kind in ("insert", "move"):
        wake_agent(inst["id"], by, db)       # v10.5: the agent reloads ChemStation's table
    _published(seq["instrument_id"])
    return view(seq_id, db=db)


def _find_sample_for_data_file(conn, iid: str, data_file: str) -> Optional[dict]:
    """Find the newest non-stopped sample of ``iid`` whose ``source_name`` stem
    matches ``data_file`` (case-insensitive, stripping ``.cdf``/``.CDF``)."""
    df_cf = data_file.strip().casefold()
    if not df_cf:
        return None
    esc = df_cf.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = store._rows(conn.execute(
        "SELECT id, lab_id, injection_dt, source_name, status FROM samples "
        "WHERE instrument_id=? AND status!='stopped' AND source_name IS NOT NULL "
        "AND (LOWER(source_name) IN (?, ?) "
        "     OR LOWER(source_name) LIKE ? ESCAPE '\\' "
        "     OR LOWER(source_name) LIKE ? ESCAPE '\\') "
        "ORDER BY id DESC",
        (iid, df_cf + ".cdf", df_cf, f"%/{esc}.cdf", f"%\\{esc}.cdf"),
    ))
    for row in rows:
        stem = Path(str(row["source_name"]).replace("\\", "/")).stem.casefold()
        if stem == df_cf:
            return row
    return None


def reconcile(seq_id: int, *, by: str, db=None, now=None) -> dict:
    """v10.4: reconcile waiting/failed/unknown runs of an active sequence
    against completed CDF samples already stored for this GC."""
    db = _db(db)
    now = utc_now(now)
    count = 0
    finished = False
    ran_count = 0
    after: list = []
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            if seq["state"] not in cs_store.ACTIVE:
                raise Refused("not-active", "Only a starting, running or paused sequence can be "
                                            "reconciled.")
            inst = _inst(seq["instrument_id"], conn)
            for r in cs_store.runs.list_for(seq_id, db=conn):
                if r["state"] not in ("waiting", "failed", "unknown") or r.get("resolution") is not None:
                    continue
                if cs_store.stopped_run_why(r):
                    continue
                if r["state"] == "failed" and "aborted" in (r.get("state_detail") or "").lower():
                    continue
                sample = None
                if r.get("sample_id") is not None:
                    cand = store.samples.get(r["sample_id"], db=conn)
                    if cand is not None and cand.get("status") != "stopped":
                        sample = cand
                if sample is None and r.get("data_file"):
                    sample = _find_sample_for_data_file(conn, seq["instrument_id"], str(r["data_file"]))
                if sample is None:
                    continue
                ended = iso(cs_status.agent_local_to_utc(sample.get("injection_dt")) or now)
                cs_store.runs.update(
                    r["id"],
                    state="ended",
                    sample_id=sample["id"],
                    ended_at=ended,
                    state_detail=None,
                    note="reconciled from completed CDF",
                    db=conn,
                )
                count += 1
            store.instrument_events.add(
                conn, inst["id"], "sequence_edited", by=by,
                detail={"sequence_id": seq_id, "action": "reconcile", "reconciled": count},
            )
            finished = _maybe_finish(conn, seq, now)
            updated_rows = cs_store.runs.list_for(seq_id, db=conn)
            if finished:
                ran_count = _ran_count(updated_rows)
            elif count > 0:
                _queue_progress_milestone(
                    conn, inst, cs_store.sequences.get(seq_id, db=conn) or seq,
                    updated_rows, now, after)
            _forget_sent_if_changed(conn, inst["id"], seq_id)
    if finished:
        cs_status.alert(inst["id"], "sequence-finished",
                        {"instrument": _name(inst), "runs": ran_count},
                        dedupe_key=f"sequence-finished:{seq_id}", db=db, now=now)
    for event, facts, key in after:
        cs_status.alert(inst["id"], event, facts, dedupe_key=key, db=db, now=now)
    _published(seq["instrument_id"])
    return dict(view(seq_id, db=db, now=now), reconciled=count)


def skip_runs(seq_id: int, run_ids: Any, *, by: str, db=None) -> dict:
    """v10.4: bulk-skip waiting runs (marking them ``removed``); still refuses
    offline-leased runs, but allows removing ``in_table`` runs while ChemStation
    is online and running, waking the agent so it reloads the sequence table
    after the current injection finishes."""
    ids = _ids(run_ids, "run_ids")
    db = _db(db)
    now = utc_now()
    hit_in_table = False
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            if seq["state"] not in cs_store.ACTIVE:
                raise Refused("not-active", "Runs change only while the sequence is starting, "
                                            "running or paused (edit the draft instead).")
            inst = _inst(seq["instrument_id"], conn)
            rows = cs_store.runs.list_for(seq_id, db=conn)
            lv = lease_view(seq, rows, agent_live=_agent_live(conn, inst["id"], now), now=now)
            leased = set(lv["run_ids"]) if lv else set()
            in_table = _in_table(conn, inst["id"], seq, rows)
            by_id = {r["id"]: r for r in rows}
            for rid in ids:
                r = by_id.get(rid)
                if r is None:
                    raise NotFound(f"run {rid} is not in this sequence")
                if r["state"] != "waiting":
                    raise Refused("not-waiting", "Only waiting runs can be skipped.")
                if rid in leased:
                    raise Refused("leased", LEASED_TEXT)
            hit_in_table = any(rid in in_table for rid in ids)
            for rid in ids:
                cs_store.runs.update(rid, state="removed", leased_at=None, db=conn)
            check_qc_first(rows, cs_store.runs.list_for(seq_id, db=conn))
            _forget_sent_if_changed(conn, inst["id"], seq_id)
            store.instrument_events.add(
                conn, inst["id"], "sequence_edited", by=by,
                detail={"removed": ids, "sequence_id": seq_id, "bulk_skip": True,
                        "reloading_table": bool(hit_in_table)},
            )
    if hit_in_table:
        wake_agent(inst["id"], by, db)
    _published(seq["instrument_id"])
    return dict(view(seq_id, db=db), removed=ids, reloading_table=bool(hit_in_table))


# ── resolve (every hold has a way out; a QC is never passed by hand) ───────

def _qc_time(conn, run: dict, now: datetime) -> str:
    """A QC run's time on the instrument clock, for "ran before a failed QC":
    its sample's injection, else its start, else its end, else now."""
    if run.get("sample_id") is not None:
        s = store.samples.get(run["sample_id"], db=conn)
        if s and s.get("injection_dt"):
            return store.local_dt(s["injection_dt"])
    for key in ("started_at", "ended_at"):
        if run.get(key):
            local = cs_status.to_local(run[key])
            if local:
                return local
    return cs_status.to_local(now)


def resolve_run(seq_id: int, run_id: int, *, action: Any, by: str, db=None) -> dict:
    if action not in RESOLVE_ACTIONS:
        raise BadRequest("action must be one of " + ", ".join(RESOLVE_ACTIONS))
    import qc_check
    db = _db(db)
    now = utc_now()
    finished = qc_only = False
    ran_count = 0
    noted: list = []
    after: list = []
    with store.connection(db) as conn:
        with store.write_txn(conn):
            seq = _seq(seq_id, conn)
            run = cs_store.runs.get(run_id, db=conn) if isinstance(run_id, int) else None
            if run is None or run["sequence_id"] != seq_id:
                raise NotFound(f"run {run_id} is not in this sequence")
            inst = _inst(seq["instrument_id"], conn)
            if action == "skip" and run["kind"] == "qc":
                raise Refused("qc-skip", QC_SKIP_TEXT)
            if action in ("retry", "skip", "ran"):
                if run["state"] not in PROBLEM_STATES or run.get("resolution") is not None:
                    raise Refused("action", "Only a failed, refused or unknown run can be retried, "
                                            "skipped or marked as run.")
                if action == "ran" and run["state"] != "unknown":
                    raise Refused("action", "Only an unknown run can be marked as run.")
            else:
                v = run_verdict(conn, run)
                if (run["kind"] != "qc" or run["state"] != "ended" or run.get("resolution")
                        or (v and v["outcome"] in ("pass", "fail"))):
                    raise Refused("action", "Only a QC run that ended without a verdict can be "
                                            "re-run or treated as failed.")
            if action == "retry":
                _retry_in(conn, seq_id, seq["instrument_id"], run_id, by)
            elif action == "skip":
                cs_store.runs.update(run_id, state="skipped", resolution="skip", resolved_by=by,
                                     db=conn)
            elif action == "ran":
                cs_store.runs.update(run_id, state="ended", ended_at=run.get("ended_at") or iso(now),
                                     resolution=None if run["kind"] == "qc" else "ran",
                                     resolved_by=by, note="it ran (a person said so)", db=conn)
            elif action == "rerun-qc":
                cs_store.runs.update(run_id, resolution="rerun-qc", resolved_by=by, note="no result",
                                     db=conn)
                insert_rows(conn, seq, inst, [{"name": run["name"], "kind": "qc", "vial": None,
                                               "batch_id": run.get("batch_id")}],
                            position=_front_position(cs_store.runs.list_for(seq_id, db=conn)),
                            added_in_qc_only=inst.get("qc_only") is not None)
            else:
                cs_store.runs.update(run_id, resolution="treat-as-failed", resolved_by=by, db=conn)
                qc_only = qc_check.start_qc_only(inst["id"], by=by, reason="QC treated as failed",
                                                 conn=conn)
                noted = qc_check.note_samples_before(conn, inst["id"], _qc_time(conn, run, now))
                current = cs_store.sequences.get(seq_id, db=conn)
                if current["state"] in IN_FLIGHT:
                    _pause_in(conn, current, by=by, reason="qc-failed", now=now)
                store.instrument_events.add(conn, inst["id"], "qc_failed", by=by,
                                            detail={"run_id": run_id, "treated_as_failed": True})
            store.instrument_events.add(conn, inst["id"], "run_resolved", by=by, detail={
                "sequence_id": seq_id, "run_id": run_id, "action": action})
            if action in ("skip", "ran"):
                finished = _maybe_finish(conn, seq, now)
                updated_rows = cs_store.runs.list_for(seq_id, db=conn)
                if finished:
                    ran_count = _ran_count(updated_rows)
                else:
                    _queue_progress_milestone(
                        conn, inst, cs_store.sequences.get(seq_id, db=conn) or seq,
                        updated_rows, now, after)
            _forget_sent_if_changed(conn, inst["id"], seq_id)
    if qc_only:
        live.publish("qc", {"instrument_id": inst["id"]})
        cs_status.note_live(inst["id"], qc_only=True)
    if noted:
        live.publish_samples(noted)
    if finished:
        cs_status.alert(inst["id"], "sequence-finished",
                        {"instrument": _name(inst), "runs": ran_count},
                        dedupe_key=f"sequence-finished:{seq_id}", db=db, now=now)
    for event, facts, key in after:
        cs_status.alert(inst["id"], event, facts, dedupe_key=key, db=db, now=now)
    _published(inst["id"])
    return view(seq_id, db=db)

# ── tick (cs_ticker, every 15 s) ────────────────────────────────────────────

STARTING_TIMEOUT = timedelta(minutes=2)
NO_ANSWER = ("{name}: the sequence did not start: the GC PC didn't answer within 2 minutes. "
             "Nothing ran; it is back in the draft.")


def _notify(level: str, message: str) -> None:
    try:
        import notifications
        notifications.get_store().add(level, message)
    except Exception:  # noqa: BLE001
        log.exception("sequences: notification failed")


def _agent_last_seen(conn, iid: str) -> Optional[str]:
    row = conn.execute("SELECT last_seen FROM agents WHERE instrument_id=?", (iid,)).fetchone()
    return row[0] if row else None


def _tick_trial(db, inst: dict, now: datetime, out: dict) -> None:
    until = parse_iso(inst.get("trial_until"))
    if until is None or until > now:
        return
    with store.connection(db) as conn:
        with store.write_txn(conn):
            cs_store.cs_instrument.set_trial(inst["id"], None, None, db=conn)
            store.instrument_events.add(conn, inst["id"], "cs_trial", by=HUB_BY,
                                        detail={"ended": "expired"})
    out["trials_ended"] += 1
    live.publish("instrument", {"instrument_id": inst["id"]})


def _tick_starting(db, inst: dict, seq: dict, now: datetime, out: dict) -> bool:
    began = parse_iso(seq.get("started_at"))
    if (seq["state"] != "starting" or seq.get("first_ask_at") is not None or began is None
            or now - began < STARTING_TIMEOUT):
        return False
    with store.connection(db) as conn:
        with store.write_txn(conn):
            cur = cs_store.sequences.get(seq["id"], db=conn)
            if cur["state"] != "starting" or cur.get("first_ask_at") is not None:
                return False
            if cur.get("qc_only_carrier") or cs_store.sequences.draft_for(inst["id"], db=conn):
                cs_store.sequences.update(seq["id"], state="cancelled", ended_at=iso(now),
                                          pause_reason="no-answer", db=conn)
                store.instrument_events.add(conn, inst["id"], "sequence_cancelled", by=HUB_BY,
                                            detail={"sequence_id": seq["id"], "reason": "no-answer"})
            else:
                cs_store.sequences.update(seq["id"], state="draft", started_at=None,
                                          pause_reason="no-answer", db=conn)
                store.instrument_events.add(conn, inst["id"], "sequence_edited", by=HUB_BY,
                                            detail={"sequence_id": seq["id"], "reverted": "no-answer"})
    out["reverted"] += 1
    _notify("warning", NO_ANSWER.format(name=_name(inst)))
    _published(inst["id"])
    return True


WEDGED_TEXT = "the GC PC shows no run in progress"
WEDGED_MIN_WAIT = timedelta(minutes=10)
LATE_PAUSE_NOTE = ("the run did finish: its report came after the hub had marked it unknown; "
                   "check it, then resume")
_mismatch_lock = threading.Lock()
_mismatch_since: dict = {}     # (store, iid, run id) -> when the agent's fresh status first lacked it


def _tick_wedged(db, inst: dict, seq: dict, now: datetime, out: dict) -> None:
    """Integration review: a run left ``starting``/``running`` while the
    agent's live, fresh status shows no run (or another run) for longer than
    ``stuck_minutes`` is marked ``unknown``: the sequence pauses for a person,
    with one alert. (A go lost on the wire is re-sent sooner: Contract note 23.)"""
    iid = inst["id"]
    where = str(db)
    rows = cs_store.runs.list_for(seq["id"], db=db)
    flight = [r for r in rows if r["state"] in IN_FLIGHT]
    block, seen = cs_store.agent_cs.get(iid, db=db)
    seen_dt = parse_iso(seen)
    fresh = (isinstance(block, dict) and seen_dt is not None
             and abs((now - seen_dt).total_seconds()) <= live.LIVE_SECONDS)
    shown = (block or {}).get("run") if fresh else None
    # at least 10 min: after a hub outage the agent's queued reports retry with
    # backoff (up to 300 s) while its heartbeats already show no run
    limit = max(timedelta(minutes=inst["settings"]["stuck_minutes"]), WEDGED_MIN_WAIT)
    with _mismatch_lock:
        for key in [k for k in _mismatch_since if k[:2] == (where, iid)
                    and k[2] not in {r["id"] for r in flight}]:
            del _mismatch_since[key]
    for r in flight:
        key = (where, iid, r["id"])
        missing = fresh and (not isinstance(shown, dict) or shown.get("id") != r["id"])
        with _mismatch_lock:
            if not missing:
                _mismatch_since.pop(key, None)
                continue
            first = _mismatch_since.setdefault(key, now)
        if now - first <= limit:
            continue
        paused_at = None
        with store.connection(db) as conn:
            with store.write_txn(conn):
                cur = cs_store.runs.get(r["id"], db=conn)
                if cur is None or cur["state"] not in IN_FLIGHT:
                    continue
                cs_store.runs.update(r["id"], state="unknown", ended_at=iso(now),
                                     state_detail=WEDGED_TEXT, db=conn)
                if _auto_pause(conn, seq, "unknown", now, by=HUB_BY):
                    paused_at = cs_store.sequences.get(seq["id"], db=conn)["paused_at"]
        with _mismatch_lock:
            _mismatch_since.pop(key, None)
        out["wedged"] += 1
        log.warning("sequences: run %s of %s marked unknown (%s for %s)", r["id"], iid,
                    WEDGED_TEXT, now - first)
        if paused_at is not None:
            cs_status.alert(iid, "sequence-paused", {"instrument": _name(inst),
                                                     "reason_code": "unknown", "vial": r["vial"]},
                            dedupe_key=f"cs-pause:{iid}:{seq['id']}:{paused_at}", db=db, now=now)
        _published(iid)


def _tick_alerts(db, inst: dict, seq: dict, now: datetime, out: dict) -> None:
    iid, name = inst["id"], _name(inst)
    with store.connection(db) as conn:
        rows = cs_store.runs.list_for(seq["id"], db=conn)
        late = []
        for r in rows:
            ended = parse_iso(r.get("ended_at"))
            if (r["kind"] == "qc" and r["state"] == "ended" and r.get("resolution") is None
                    and ended is not None
                    and now - ended > timedelta(minutes=inst["settings"]["verdict_minutes"])
                    and run_verdict(conn, r) is None):
                late.append(r)
        last_seen = _agent_last_seen(conn, iid)
        lease = lease_view(seq, rows, agent_live=False, now=now)
    block, _seen = cs_store.agent_cs.get(iid, db=db)
    for r in late:
        if cs_status.alert(iid, "qc-late", {"instrument": name,
                                            "minutes": inst["settings"]["verdict_minutes"]},
                           dedupe_key=f"qc-late:{r['id']}", db=db, now=now) is not None:
            out["late"] += 1
    is_live, age = live.agent_liveness(last_seen, now.timestamp())
    if not is_live:
        facts = {"instrument": name, "minutes": (age or 0) // 60, "reason_code": "agent-offline"}
        if lease is not None:
            facts.update(vial=lease["through_vial"], runs=len(lease["run_ids"]))
        if cs_status.alert(iid, "agent-offline", facts, dedupe_key=f"agent-offline:{iid}:{last_seen}",
                           db=db, now=now) is not None:
            out["offline"] += 1
    elif block is not None and block.get("bridge") != "ok":
        if cs_status.alert(iid, "agent-offline", {"instrument": name, "state": block.get("bridge"),
                                                  "reason_code": "agent-offline"},
                           dedupe_key=f"cs-down:{iid}:{seq['id']}", db=db, now=now) is not None:
            out["offline"] += 1


def _tick_finish(db, inst: dict, seq: dict, now: datetime, out: dict) -> None:
    with store.connection(db) as conn:
        with store.write_txn(conn):
            done = _maybe_finish(conn, seq, now)
            runs = _ran_count(cs_store.runs.list_for(seq["id"], db=conn)) if done else 0
    if done:
        out["finished"] += 1
        cs_status.alert(inst["id"], "sequence-finished", {"instrument": _name(inst), "runs": runs},
                        dedupe_key=f"sequence-finished:{seq['id']}", db=db, now=now)
        _published(inst["id"])


def _last_resumed_at(conn, iid: str, seq_id: int) -> Optional[datetime]:
    for ev in store.instrument_events.list(iid, limit=50, db=conn):
        if (ev["kind"] == "sequence_resumed"
                and (ev.get("detail") or {}).get("sequence_id") == seq_id):
            return parse_iso(ev.get("at"))
    return None


def _tick_heartbeat(db, inst: dict, seq: dict, now: datetime, out: dict) -> None:
    """v10.5.2: hourly 'happily chugging away' status update while a sequence is
    actively running without holds or problems. Resets its 60-minute timer on
    start, resume, any enabled milestone alert, or previous heartbeat."""
    iid = inst["id"]
    with store.connection(db) as conn:
        cur = cs_store.sequences.get(seq["id"], db=conn)
        if cur is None or cur["state"] != "running" or inst.get("qc_only") is not None:
            return
        rows = cs_store.runs.list_for(cur["id"], db=conn)
        if any(r["state"] in PROBLEM_STATES and r.get("resolution") is None for r in rows):
            return
        done, total, _ = _progress_counts(rows)
        if total <= 0 or done >= total:
            return
        if not any(r["state"] in IN_FLIGHT or r["state"] == "ended" for r in rows):
            return
        last_seen = _agent_last_seen(conn, iid)
        is_live, _ = live.agent_liveness(last_seen, now.timestamp())
        if not is_live:
            return
        block, _seen = cs_store.agent_cs.get(iid, db=conn)
        if block is not None and block.get("bridge") != "ok":
            return
        d = gate.decide(gate_facts(iid, cur, rows, db=conn, now=now))
        if d.decision != "go" and d.reason != "run-in-progress":
            return
        prefix = _seq_update_prefix(iid, cur["id"])
        started_at = parse_iso(cur.get("started_at"))
        first_ask_at = parse_iso(cur.get("first_ask_at"))
        resumed_at = _last_resumed_at(conn, iid, cur["id"])
        last_hb = parse_iso(cs_store.outbox.newest_at(key_prefix=f"{prefix}h:", db=conn))
        last_ms = parse_iso(cs_store.outbox.newest_at(
            key_prefix=f"{prefix}m:", exclude_error=alerts.TURNED_OFF, db=conn))
        anchors = [t for t in (started_at, first_ask_at, resumed_at, last_hb, last_ms)
                   if t is not None]
        if not anchors:
            return
        anchor = max(anchors)
        if now - anchor < HEARTBEAT_INTERVAL:
            return
        est = _eta(conn, inst, cur, rows, None, now)
        if (total - done) == 1 and est is not None:
            mins = est.get("minutes_left")
            if mins is not None and mins <= HEARTBEAT_SKIP_TAIL_MINUTES:
                return
        origin = started_at or first_ask_at
        step_s = int(HEARTBEAT_INTERVAL.total_seconds())
        slot = (max(1, int((now - origin).total_seconds() // step_s)) if origin is not None
                else int(now.timestamp() // step_s))
        facts = {"instrument": _name(inst), "done": done, "total": total,
                 "finish": _finish_text({"eta": est})}
        key = f"{prefix}h:{slot}"
    if cs_status.alert(iid, "sequence-heartbeat", facts, dedupe_key=key, db=db, now=now) is not None:
        out["heartbeats"] += 1


def tick(*, db=None, now=None) -> dict:
    """The ticker's pass: request expiry, the 2-minute start timeout, QC
    result late, agent/ChemStation offline, trial expiry, finishing, and
    hourly running check-ins."""
    db = _db(db)
    now = utc_now(now)
    out = {"expired": cs_control.expire_due(db=db, now=now), "reverted": 0, "late": 0,
           "offline": 0, "trials_ended": 0, "finished": 0, "wedged": 0, "heartbeats": 0}
    for row in store.instruments.list(db=db):
        try:
            inst = cs_store.cs_instrument.get(row["id"], db=db)
            if inst is None:
                continue
            _tick_trial(db, inst, now, out)
            seq = cs_store.sequences.active_for(row["id"], db=db)
            if seq is None or _tick_starting(db, inst, seq, now, out):
                continue
            _tick_wedged(db, inst, seq, now, out)
            _tick_alerts(db, inst, seq, now, out)
            _tick_finish(db, inst, seq, now, out)
            _tick_heartbeat(db, inst, seq, now, out)
        except Exception:  # noqa: BLE001 - one GC never stops the others
            log.exception("sequences: tick for %s failed", row["id"])
    return out
