"""sequences.py: sequences and runs on a GC (v9; spec §7, §10, §18, D17; contract §6).

The hub decides, the agent acts. Every change to a sequence or its runs is
one ``store.write_txn``. ``next_for_agent`` reads the facts, asks
``gate.decide`` and marks the go run ``starting`` (attempt + 1, data file)
together with its lease in that same transaction. Alerts go out only after
the commit, through ``cs_status.alert``. ``view`` is read-only."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Optional

import admin_auth
import cs_control
import cs_rules
import cs_status
import cs_store
import eta
import gate
import live
import run_setup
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

def _run_fact(r: dict, conn) -> gate.RunFact:
    verdict = None
    if r["kind"] == "qc":
        v = cs_store.verdicts.first_for_run(r["id"], db=conn)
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
            v = cs_store.verdicts.first_for_run(r["id"], db=conn) if r["kind"] == "qc" else None
            runs_out.append(dict(r, verdict=_verdict_view(v)))
        gate_out = _gate_view(conn, inst["id"], seq, run_rows, now)
        estimate = _eta(conn, inst, seq, run_rows, gate_out, now)
    s = inst["settings"]
    return {"sequence": dict(seq, instrument_name=_name(inst)), "runs": runs_out, "gate": gate_out,
            "eta": estimate, "rack": {"tray_size": s["tray_size"], "blank_vial": s["blank_vial"],
                                      "qc_vial": s["qc_vial"], "cal_vial": s["cal_vial"]}}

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
    item = f" (run setup item {d.item})" if d.item else ""
    return HOLD_TEXT.get(d.reason, "{name} can't start now.").format(name=name, item=item)


def _start_refusal(conn, inst: dict, seq: dict, run_rows: list, now: datetime) -> None:
    """Raise ``Refused`` when the sequence must not start now (spec §7)."""
    iid, name = inst["id"], _name(inst)
    if not _agent_live(conn, iid, now):
        raise Refused("agent-offline", f"{name}'s PC hasn't checked in for over 90 seconds; "
                                       f"start the sequence when its agent is running.")
    block, _seen = cs_store.agent_cs.get(iid, db=conn)
    if not block or block.get("bridge") != "ok":
        raise Refused("bridge", f"ChemStation isn't answering on {name} "
                                f"({(block or {}).get('bridge') or 'no status yet'}).")
    if block.get("method_on") == 1 or block.get("sequence_on") == 1:
        raise Refused("gc-busy", f"{name} is busy: a run or a ChemStation sequence is in progress.")
    d = gate.decide(gate_facts(iid, dict(seq, state="running"), run_rows, db=conn, now=now))
    if d.decision != "go" and d.reason != "waiting-qc":
        raise Refused(d.reason, _hold_message(d, name))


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
