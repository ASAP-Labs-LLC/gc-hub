"""cs_status.py: the hub's view of each GC's ChemStation (v9; spec §4, §8, §15;
contract §5, §6).

* ``clean_block`` validates the heartbeat's ``chemstation`` block: unknown
  keys dropped, strings capped at 200, a bad ``bridge`` stores the whole block
  as ``{"bridge": "dde-error", "detail": "bad block"}``.
* ``record_block`` stores it (``cs_store.agent_cs``) and refreshes the live
  summary; ``heartbeat_answer`` is what the heartbeat adds (``cs_config``,
  ``cs_sequence``); ``status`` is ``GET /api/instruments/<id>/chemstation``.
* ``add_events`` / ``set_inventory`` (the agent's timeline and method list)
  and ``link_sample`` (a sample ↔ its run, inside ``pipeline.submit``'s
  transaction) are added by later tasks.
* ``live_summary`` is ``/api/live``'s ``chemstation`` (memory only), filled by
  ``note_live`` on each heartbeat, event and decision, and by the ticker.
* ``alert`` is lane H's one way to queue an alert: after the commit, never
  raising (contract §6 locking rule).
* ``Refused`` / ``NotFound`` / ``BadRequest``: the three refusals every lane H
  module raises (409 / 404 / 400); ``sequences.Refused`` is this class.
* Time helpers. Store stamps are aware UTC ISO strings (``iso``); agent and
  injection times are naive hub-local ``YYYY-MM-DD HH:MM:SS``
  (``local_text``, ``to_local``), as ``samples.injection_dt`` is stored.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import admin_auth
import cs_rules
import cs_settings
import cs_store
import live
import store

log = logging.getLogger("cs_status")

BRIDGE_STATES = ("ok", "disabled", "no-chemstation", "dde-error", "cp-busy-stuck")
BAD_BLOCK = {"bridge": "dde-error", "detail": "bad block"}
TEXT_MAX = 200
_STR_KEYS = ("service", "cp_status", "acq_status", "acq_status_since", "method", "data_file",
             "sample", "inst_name", "polled_at", "detail")     # detail: v9.1's log bridge
CMDLINE_STATES = ("ok", "not-found")      # v9.4: the command line (kept only when sent)
# v9.5 (spec §28): the GC Hub macro's state on the GC PC (the agent's macrostate.STATES;
# kept only when sent), and its version as gchub.mac names it
MACRO_STATES = ("ok", "not-installed", "installed-not-running", "stopped", "offline", "stale",
                "closed", "starting")            # v9.5.1: starting, the minute after it opens
MACRO_VERSION_RE = re.compile(r"[0-9A-Za-z.+\-]{1,40}")
_INT_KEYS = ("method_on", "sequence_on")
_BOOL_KEYS = ("control_enabled", "abort_supported", "vial_supported")
_RUN_STATES = ("starting", "running")
PC_RUN_STATES = ("sequence", "run")  # v10.2/v10.3.2: sequence or single run started at the GC
LIVE_KEYS = ("state", "since", "sequence_id", "gate_reason", "eta", "qc_only",
             "service", "sequence_on", "start_stage", "run_status",
             "pc_run", "pc_data_file")      # v9.1: the log's own sequence; v10.2: started at the GC


# ── refusals ────────────────────────────────────────────────────────────────

class Refused(Exception):
    """A refusal the person can act on: 409 ``{"error": message, "reason": reason}``."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


class NotFound(LookupError):
    """An unknown instrument, sequence, run or request: 404."""


class BadRequest(ValueError):
    """A malformed argument: 400."""


# ── time ────────────────────────────────────────────────────────────────────

def utc_now(now: Optional[datetime] = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """An aware datetime as the store's canonical UTC stamp."""
    return store._ts(dt)


def parse_iso(text: Any) -> Optional[datetime]:
    """A store stamp (aware) as a datetime; None when absent or unreadable."""
    if not isinstance(text, str) or not text:
        return None
    try:
        dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def local_text(value: Any) -> Optional[str]:
    """A naive local time (the agent's ``YYYY-MM-DDTHH:MM:SS``, or the space
    form) as ``samples.injection_dt``'s ``YYYY-MM-DD HH:MM:SS``; None if it is
    not one (an offset or ``Z`` is refused: agent times are local)."""
    if not isinstance(value, str) or not value or len(value) > 40:
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if dt.tzinfo is not None:
        return None
    return store.local_dt(dt.replace(microsecond=0))


def to_local(value: Any) -> Optional[str]:
    """A store stamp (or aware datetime) as hub-local ``YYYY-MM-DD HH:MM:SS``."""
    dt = value if isinstance(value, datetime) else parse_iso(value)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return store.local_dt(dt.astimezone().replace(tzinfo=None, microsecond=0))


def agent_local_to_utc(value: Any) -> Optional[datetime]:
    """An agent's naive local time as an aware UTC datetime (the agent and the
    hub keep local time on the same lab clock; skew is shown on /api/agents)."""
    text = local_text(value)
    if text is None:
        return None
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def _db(db):
    return db if db is not None else admin_auth.hub_db()


# ── the block ───────────────────────────────────────────────────────────────

# v9.5.2 (Ryan: "it could read what step in the process it is in, like 'data capture: time
# elapsed:' with a timer"): the agent's stage in plain words, ChemStation's RT (minutes in
# the run) and when it was logged, the run's likely length, the vial and the sequence line
RUN_STATUS_KEYS = ("stage", "run_time_min", "run_time_at", "expected_run_min", "vial",
                   "seq_line")


def _minutes(v: Any, top: float = 600.0) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and \
        0 <= v <= top else None


def _whole_or_none(v: Any, top: int) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= top else None


SEQ_RUN_STATES = ("running", "ended", "failed")
SEQ_RUN_MAX = 50
SEQ_TABLE_STATES = ("ended", "running", "waiting")
SEQ_TABLE_MAX = 200
_ALS_KEYS = ("post_washes_a", "post_washes_b", "slow_plunger", "sample_overlap",
             "recommended_abort_wait_s")
_TIMING_KEYS = ("run_min", "postrun_min", "equil_min", "notready_min", "inject_min")


def _clean_seq_table(raw: Any) -> Optional[dict]:
    """v10.4: ChemStation's sequence table snapshot (name, current line, rows)."""
    if not isinstance(raw, dict):
        return None
    raw_rows = raw.get("rows")
    if not isinstance(raw_rows, list):
        return None
    rows = []
    for item in raw_rows[:SEQ_TABLE_MAX]:
        if not isinstance(item, dict):
            continue
        state = item.get("state")
        if state not in SEQ_TABLE_STATES:
            continue
        line = _whole_or_none(item.get("line"), 9999)
        if not line:
            line = len(rows) + 1
        nm = item.get("name")
        df = item.get("data_file")
        rows.append({
            "line": line,
            "vial": _whole_or_none(item.get("vial"), 9999),
            "name": nm[:80] if isinstance(nm, str) else "",
            "data_file": df[:80] if isinstance(df, str) and df else None,
            "state": state,
        })
    name = raw.get("name")
    curr_df = raw.get("curr_data_file")
    total = _whole_or_none(raw.get("total"), 9999)
    return {
        "name": name[:100] if isinstance(name, str) and name else None,
        "current_line": _whole_or_none(raw.get("current_line"), 9999),
        "total": total if total is not None else len(rows),
        "curr_data_file": curr_df[:80] if isinstance(curr_df, str) and curr_df else None,
        "rows": rows,
    }


def _clean_als_info(raw: Any) -> Optional[dict]:
    """v10.4: autosampler timing hints read from ChemStation's method."""
    if not isinstance(raw, dict) or not any(k in raw for k in _ALS_KEYS):
        return None
    slow = raw.get("slow_plunger")
    overlap = raw.get("sample_overlap")
    return {
        "post_washes_a": _whole_or_none(raw.get("post_washes_a"), 999),
        "post_washes_b": _whole_or_none(raw.get("post_washes_b"), 999),
        "slow_plunger": slow if isinstance(slow, bool) else False,
        "sample_overlap": overlap if isinstance(overlap, bool) else None,
        "recommended_abort_wait_s": _whole_or_none(raw.get("recommended_abort_wait_s"), 3600),
    }


def _clean_method_timings(raw: Any) -> Optional[dict]:
    """v10.4.1: per-phase durations (minutes) parsed from ChemStation's method."""
    if not isinstance(raw, dict) or not any(k in raw for k in _TIMING_KEYS):
        return None
    out = {k: _minutes(raw.get(k)) for k in _TIMING_KEYS}
    return out if any(v is not None for v in out.values()) else None


def _clean_seq_runs(raw: Any) -> Optional[list]:
    """v10.3.2: runs observed in ChemStation's active sequence or single run."""
    if not isinstance(raw, list) or not raw:
        return None
    out = []
    for item in raw[-SEQ_RUN_MAX:]:
        if not isinstance(item, dict):
            continue
        state = item.get("state")
        started = local_text(item.get("started_at"))
        if state not in SEQ_RUN_STATES or started is None:
            continue
        line = _whole_or_none(item.get("line"), 9999)
        if not line:
            line = len(out) + 1
        df = item.get("data_file")
        out.append({
            "line": line,
            "vial": _whole_or_none(item.get("vial"), 9999),
            "started_at": started,
            "ended_at": local_text(item.get("ended_at")),
            "data_file": df[:80] if isinstance(df, str) and df else None,
            "state": state,
        })
    return out or None


def _run_status(raw: dict) -> dict:
    stage = raw.get("stage")
    return {"stage": stage[:80] if isinstance(stage, str) else None,
            "run_time_min": _minutes(raw.get("run_time_min")),
            "run_time_at": local_text(raw.get("run_time_at")),
            "expected_run_min": _minutes(raw.get("expected_run_min")),
            "vial": _whole_or_none(raw.get("vial"), 9999),
            "seq_line": _whole_or_none(raw.get("seq_line"), 9999)}


def clean_block(raw: Any) -> Optional[dict]:
    """The heartbeat's ``chemstation`` block, cleaned (contract §5)."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("bridge") not in BRIDGE_STATES:
        return dict(BAD_BLOCK)
    out: dict = {"bridge": raw["bridge"]}
    for k in _STR_KEYS:
        v = raw.get(k)
        out[k] = v[:TEXT_MAX] if isinstance(v, str) else None
    for k in _INT_KEYS:
        v = raw.get(k)
        out[k] = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 9 else None
    for k in _BOOL_KEYS:
        v = raw.get(k)
        out[k] = v if isinstance(v, bool) else None
    if "cmdline" in raw or "cmdline_detail" in raw:      # a v9.4 agent's log bridge
        out["cmdline"] = raw.get("cmdline") if raw.get("cmdline") in CMDLINE_STATES else None
        v = raw.get("cmdline_detail")
        out["cmdline_detail"] = v[:TEXT_MAX] if isinstance(v, str) else None
    if any(k in raw for k in ("macro", "macro_detail", "macro_version")):    # a v9.5 agent
        out["macro"] = raw.get("macro") if raw.get("macro") in MACRO_STATES else None
        v = raw.get("macro_detail")
        out["macro_detail"] = v[:TEXT_MAX] if isinstance(v, str) else None
        v = raw.get("macro_version")
        out["macro_version"] = v if isinstance(v, str) and MACRO_VERSION_RE.fullmatch(v) else None
    if "stage" in raw or "run_time_min" in raw:       # v9.5.2: what ChemStation is doing now
        out.update(_run_status(raw))
    if "pc_run" in raw or "pc_data_file" in raw:      # v10.2: a sequence started at the GC
        pc = raw.get("pc_run")
        out["pc_run"] = pc if pc in PC_RUN_STATES else None
        v = raw.get("pc_data_file")
        out["pc_data_file"] = v[:TEXT_MAX] if out["pc_run"] and isinstance(v, str) and v else None
    if "seq_runs" in raw:                             # v10.3.2: runs observed in active GC run/seq
        out["seq_runs"] = _clean_seq_runs(raw.get("seq_runs"))
    if "seq_table" in raw:                            # v10.4: ChemStation's full sequence table
        out["seq_table"] = _clean_seq_table(raw.get("seq_table"))
    if "als_info" in raw:                             # v10.4: autosampler timing info
        out["als_info"] = _clean_als_info(raw.get("als_info"))
    if "method_timings" in raw:                       # v10.4.1: method per-phase durations
        out["method_timings"] = _clean_method_timings(raw.get("method_timings"))
    if "table_note" in raw:              # v9.4 round 3: why the lab's table wasn't put back
        v = raw.get("table_note")
        out["table_note"] = v[:TEXT_MAX] if isinstance(v, str) else None
    run = raw.get("run")
    out["run"] = None
    if (isinstance(run, dict) and isinstance(run.get("id"), int)
            and not isinstance(run.get("id"), bool) and run.get("state") in _RUN_STATES):
        out["run"] = {"id": run["id"], "state": run["state"]}
    return out


def cs_name(inst: dict) -> str:
    """ChemStation's own name for the GC (``cs_settings.cs_inst_name``), else
    the hub's display name: what a go sends as ``instrument_name`` and what run
    setup item 2 compares with ``_InstName$`` (Contract note 10)."""
    return (inst.get("settings") or {}).get("cs_inst_name") or inst.get("name") or inst["id"]


def _state_of(block: Optional[dict]) -> Optional[str]:
    if not block:
        return None
    if block.get("bridge") == "ok" and block.get("acq_status"):
        return block["acq_status"]
    return block.get("bridge")


# ── v10.1.1: a run status's age, on the GC's own clock ─────────────────────
# The GC stamps polled_at and run_time_at on its own clock, which may be off the hub's by
# minutes. The hub never compares the two clocks (its one-clock rule, as for agent ages):
# at each heartbeat it takes agent_time − polled_at (both the GC's: skew cancels) and keeps
# it in the stored block as ``polled_age_s``; the block's cs_seen is the hub's own receive
# time, so the age when asked is that plus the hub's time since (hub clock − hub clock).
POLLED_AGE_MAX_S = 86400.0


def polled_age_s(block: Any, agent_time: Any) -> Optional[float]:
    """How old the block's run status was when the agent sent it: ``agent_time −
    polled_at`` on the GC's own clock (0 at least, a day at most); None if either is missing."""
    pa = local_text((block or {}).get("polled_at")) if isinstance(block, dict) else None
    at = local_text(agent_time)
    if pa is None or at is None:
        return None
    d = (datetime.fromisoformat(at) - datetime.fromisoformat(pa)).total_seconds()
    return max(0.0, min(d, POLLED_AGE_MAX_S))


def run_status_age_s(block: Optional[dict], seen: Any, now: datetime) -> Optional[float]:
    """The run status's age now: its age when sent (``polled_age_s``, 0 for an agent that
    sends no agent_time) plus the hub's time since it received it (``seen``, the hub's
    clock); None without a stage."""
    if not block or not block.get("stage"):
        return None
    got = parse_iso(seen)
    if got is None:
        return None
    age0 = block.get("polled_age_s")
    age0 = float(age0) if isinstance(age0, (int, float)) and not isinstance(age0, bool) else 0.0
    return round(age0 + max(0.0, (now - got).total_seconds()), 1)


def _live_run_status(block: Optional[dict], seen: Any) -> Optional[dict]:
    """The live summary's run_status (v9.5.2), with what its age needs (served as
    ``age_s`` by ``live_summary``, never these internals)."""
    if not block or not block.get("stage"):
        return None
    out = dict(_run_status(block), polled_at=local_text(block.get("polled_at")),
               _block_age={"stage": block.get("stage"), "polled_age_s": block.get("polled_age_s")},
               _seen=seen)
    if block.get("seq_runs"):
        out["seq_runs"] = block["seq_runs"]
    if block.get("seq_table"):
        out["seq_table"] = block["seq_table"]
    if block.get("als_info"):
        out["als_info"] = block["als_info"]
    if block.get("method_timings"):
        out["method_timings"] = block["method_timings"]
    return out


def _polled_age_from_hb(pa: Optional[str], hb_agent_time: Any, hb_last_seen: Any,
                        now: datetime) -> Optional[float]:
    """Age of ``pa`` (GC clock) at ``now`` (hub clock), using the agent's last
    heartbeat (``hb_agent_time`` on the GC clock, ``hb_last_seen`` on the hub clock):
    ``(hb_agent_time − pa) + (now − hb_last_seen)``. One clock per subtraction so
    any GC clock skew cancels; None if either reference is absent or out of range."""
    at = local_text(hb_agent_time)
    seen_dt = parse_iso(hb_last_seen)
    if pa is None or at is None or seen_dt is None:
        return None
    hub_diff = (now - seen_dt).total_seconds()
    if hub_diff < -5.0 or hub_diff > POLLED_AGE_MAX_S:
        return None
    gc_diff = (datetime.fromisoformat(at) - datetime.fromisoformat(pa)).total_seconds()
    return max(0.0, min(gc_diff + hub_diff, POLLED_AGE_MAX_S))


def _same_block(a: dict, b: dict) -> bool:
    """Two cleaned blocks are equal aside from the hub's internal ``polled_age_s``."""
    return ({k: v for k, v in a.items() if k != "polled_age_s"}
            == {k: v for k, v in b.items() if k != "polled_age_s"})


def store_block_in(conn, iid: str, block: dict, now: datetime, *,
                   agent_time: Any = None, queued_at: Any = None,
                   allow_same: bool = False) -> Optional[tuple[dict, str]]:
    """Store ``block`` inside an existing write transaction ``conn`` if it is not
    stale against the stored block, carrying/computing ``polled_age_s`` on one
    clock at a time. Returns ``(stored_block, seen_iso)`` or ``None`` if ignored.

    Ordering rule (v10.2, GC clock only):
    - When both the stored and incoming blocks carry ``polled_at``:
      * strictly older (``new < stored``) is always ignored (late outbox reports
        never overwrite a newer heartbeat).
      * equal (``new == stored``) is ignored unless ``agent_time`` is supplied
        (a live heartbeat on a stuck bridge refreshes ``cs_seen`` and advances
        ``polled_age_s``) or ``allow_same`` is set (synchronous ``/next`` whose
        control/bridge state changed) and the block actually differs — in which
        case any existing age is carried forward so it never resets to 0.
    - When either ``polled_at`` is missing (older agents, or a bridge-down block
      before its first poll), timestamps cannot be compared, so the incoming block
      is stored safely."""
    row = conn.execute(
        "SELECT chemstation, cs_seen, agent_time, last_seen FROM agents WHERE instrument_id=?",
        (iid,),
    ).fetchone()
    cur = cs_store._load(row[0]) if row else None
    cur_seen = row[1] if row else None
    hb_at = row[2] if row else None
    hb_seen = row[3] if row else None
    new_pa = local_text(block.get("polled_at"))
    cur_pa = local_text(cur.get("polled_at")) if isinstance(cur, dict) else None
    same_poll = cur_pa is not None and new_pa is not None and new_pa == cur_pa
    if cur_pa is not None and new_pa is not None:
        if new_pa < cur_pa:
            return None
        if same_poll and agent_time is None:
            if not allow_same or _same_block(block, cur):
                return None
    saved = dict(block)
    if saved.get("stage"):
        age0: Optional[float] = None
        if agent_time is not None:
            age0 = polled_age_s(saved, agent_time)
        elif same_poll and isinstance(cur, dict) and cur.get("stage"):
            age0 = run_status_age_s(cur, cur_seen, now)
        else:
            age0 = _polled_age_from_hb(new_pa, hb_at, hb_seen, now)
            if age0 is None and queued_at is not None:
                age0 = polled_age_s(saved, queued_at)
        saved["polled_age_s"] = age0
    seen_iso = iso(now)
    cs_store.agent_cs.record(iid, saved, seen_iso, db=conn)
    return saved, seen_iso


def record_block(iid: str, block: Optional[dict], *, db=None, now=None,
                 agent_time: Any = None, queued_at: Any = None) -> bool:
    """Store a cleaned block (``None``: nothing to store) if it is not stale
    against the stored block, and publish it live. Returns True when stored."""
    if block is None:
        return False
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            saved = store_block_in(conn, iid, block, now,
                                   agent_time=agent_time, queued_at=queued_at)
    if saved is None:
        return False
    block_recorded(iid, saved[0], seen=saved[1])
    return True


def block_recorded(iid: str, block: dict, *, seen: Any = None) -> None:
    """After a block was stored (by ``record_block``, or inside ``/next``'s
    transaction): the live summary and the live event. ``seen``: the hub's receive
    time (v10.1.1: the run status with it, so the cards hear of it at once)."""
    fields = dict(state=_state_of(block), since=local_text(block.get("acq_status_since")),
                  service=block.get("service"), sequence_on=block.get("sequence_on"),
                  pc_run=block.get("pc_run"), pc_data_file=block.get("pc_data_file"))
    if seen is not None:
        fields["run_status"] = _live_run_status(block, seen)
    note_live(iid, **fields)
    live.publish("instrument", {"instrument_id": iid})


def status(iid: str, *, db=None, now=None) -> dict:
    """``GET /api/instruments/<id>/chemstation``: the block, its age, whether it
    is live (seen within ``live.LIVE_SECONDS``), the time in this state, and
    ``bridge_locked`` (v9.0.1: the lock's reason while locked, else None)."""
    now = utc_now(now)
    block, seen = cs_store.agent_cs.get(iid, db=_db(db))
    seen_dt = parse_iso(seen)
    age = max(0, int(round((now - seen_dt).total_seconds()))) if seen_dt else None
    since = local_text((block or {}).get("acq_status_since"))
    in_state = None
    if since is not None:
        local_now = now.astimezone().replace(tzinfo=None)
        in_state = max(0, int((local_now - datetime.fromisoformat(since)).total_seconds()))
    # v10.2: polled_age_s is internal to the hub; served as run_status_age_s, not inside block
    out_block = ({k: v for k, v in block.items() if k != "polled_age_s"}
                 if isinstance(block, dict) else block)
    return {"instrument_id": iid, "block": out_block, "seen": seen, "age_s": age,
            "live": age is not None and age <= live.LIVE_SECONDS, "state": _state_of(block),
            "since": since, "time_in_state_s": in_state,
            # v10.1.1: the run status's age on the GC's own clock plus the hub's since (never mixed)
            "run_status_age_s": run_status_age_s(block, seen, now),
            "bridge_locked": cs_rules.BRIDGE_LOCKED_TEXT if cs_rules.BRIDGE_LOCKED else None}


BRIDGE_LOCK_BY = "hub (v9.0.1 bridge lock)"


def _stored_on(text) -> bool:
    """Would a hub without the lock (v9.0.0) read this stored ``cs_settings``
    as bridge on, or with a DDE service?"""
    try:
        raw = json.loads(text) if isinstance(text, str) else None
    except (ValueError, RecursionError):
        return False
    if not isinstance(raw, dict):
        return False
    service = raw.get("dde_service")
    return raw.get("bridge_enabled") is True or (isinstance(service, str) and bool(service.strip()))


def enforce_bridge_lock(*, db=None, iid: Optional[str] = None) -> list:
    """v9.0.1: while ``cs_rules.BRIDGE_LOCKED``, store every GC's (or ``iid``'s)
    saved ChemStation settings with ``bridge_enabled`` false and ``dde_service``
    null, in one transaction, so a hub rolled back to v9.0.0 reads them off
    too. Other keys are kept as stored; a GC never saved stays unsaved. Each
    rewrite adds a ``cs_settings_saved`` event by ``BRIDGE_LOCK_BY``. Returns
    the ids rewritten (logged once); ``[]`` when unlocked or nothing was on."""
    if not cs_rules.BRIDGE_LOCKED:
        return []
    changed = []
    sql = "SELECT id, cs_settings FROM instruments WHERE cs_settings IS NOT NULL"
    args: tuple = ()
    if iid is not None:
        sql, args = sql + " AND id=?", (iid,)
    with store.connection(_db(db)) as conn:
        with store.write_txn(conn):
            for row_id, text in conn.execute(sql + " ORDER BY id", args).fetchall():
                if not _stored_on(text):
                    continue
                raw = json.loads(text)
                raw.update(bridge_enabled=False, dde_service=None)
                conn.execute("UPDATE instruments SET cs_settings=?, updated_at=? WHERE id=?",
                             (json.dumps(raw, sort_keys=True), store.now_iso(), row_id))
                store.instrument_events.add(conn, row_id, "cs_settings_saved", by=BRIDGE_LOCK_BY,
                                            detail={"keys": ["bridge_enabled", "dde_service"],
                                                    "bridge_lock": True})
                changed.append(row_id)
    if changed:
        log.warning("bridge lock: the ChemStation bridge of %s stored off (bridge_enabled false, "
                    "dde_service null): %s", ", ".join(changed), cs_rules.BRIDGE_LOCKED_TEXT)
    return changed


def sequence_rev(seq_id: int, *, db=None) -> str:
    """v10.4.3: compact hash of the sequence's planned queue (id, position, vial)
    for all non-removed, non-skipped runs. Invariant under normal run lifecycle
    transitions (waiting -> starting -> running -> ended/failed/unknown/refused),
    so starting a run never triggers a spurious mid-block reload; changes whenever
    an operator adds, removes/skips, reorders, or changes a vial."""
    planned = sorted(
        (r for r in cs_store.runs.list_for(seq_id, db=_db(db))
         if r["state"] not in ("removed", "skipped")),
        key=lambda r: (r["position"], r["id"]),
    )
    sig = ",".join(f"{r['id']}:{r['position']}:{r['vial']}" for r in planned)
    return hashlib.sha1(sig.encode()).hexdigest()[:12]


def heartbeat_answer(iid: str, *, db=None) -> dict:
    """``{"cs_config", "cs_sequence"}`` for the heartbeat's answer (contract §5):
    ``cs_config`` is None until the run setup settings were saved once (the raw
    column, Contract note 4; v9.0.1: while locked, the defaults with ``enabled``
    False instead), and carries v9.1's ``log_enabled`` (the GC's
    ``log_bridge``: read ChemStation's own log); ``cs_sequence`` names the active sequence, never
    for a disabled instrument. While ``cs_rules.BRIDGE_LOCKED`` (v9.0.1)
    ``enabled`` is always False and ``dde_service`` None, whatever the row says,
    and a stored row that reads on is rewritten off (``enforce_bridge_lock``)."""
    db = _db(db)
    row = store.instruments.get(iid, db=db)
    if row is None:
        return {"cs_config": None, "cs_sequence": None}
    cfg = None
    if row.get("cs_settings"):
        if cs_rules.BRIDGE_LOCKED and _stored_on(row["cs_settings"]):
            enforce_bridge_lock(db=db, iid=iid)          # a row this read would send: store it off
        s = cs_settings.from_row(row["cs_settings"])
        locked = cs_rules.BRIDGE_LOCKED
        cfg = {"enabled": bool(s["bridge_enabled"]) and not locked,
               "instrument": s["cs_instrument"],
               "dde_service": None if locked else s["dde_service"],
               "stuck_minutes": s["stuck_minutes"],
               "log_enabled": bool(s["log_bridge"]),
               # v9.5: phase 0's choices for the GC Hub macro (safe defaults until then)
               "macro_mode": s["macro_mode"], "macro_cp_guard": bool(s["macro_cp_guard"]),
               "macro_cmd_encoding": s["macro_cmd_encoding"],
               "macro_install_allowed": bool(s["macro_install_allowed"]),
               "abort_wait_s": s["abort_wait_s"]}
    elif cs_rules.BRIDGE_LOCKED:
        # never saved: an explicit off (the defaults), not None, so an agent
        # that still has chemstation.enabled on (v9.0.0's) turns it off
        d = cs_settings.DEFAULTS
        cfg = {"enabled": False, "instrument": d["cs_instrument"], "dde_service": None,
               "stuck_minutes": d["stuck_minutes"], "log_enabled": False,
               "macro_mode": d["macro_mode"], "macro_cp_guard": d["macro_cp_guard"],
               "macro_cmd_encoding": d["macro_cmd_encoding"],
               "macro_install_allowed": d["macro_install_allowed"],
               "abort_wait_s": d["abort_wait_s"]}
    seq = cs_store.sequences.active_for(iid, db=db) if row.get("enabled", 1) else None
    # v9.4: the state too (paused pauses ChemStation's own sequence; older agents read the id)
    # v10.4.3: rev hashes planned non-removed/non-skipped runs so normal run starts never flip rev
    cs_seq = None
    if seq:
        cs_seq = {"id": seq["id"], "state": seq["state"], "rev": sequence_rev(seq["id"], db=db)}
    return {"cs_config": cfg, "cs_sequence": cs_seq}


# ── live (memory only) ──────────────────────────────────────────────────────

_live_lock = threading.Lock()
_LIVE: dict = {}


def note_live(iid: str, **fields) -> None:
    """Merge ``fields`` (``LIVE_KEYS``) into the instrument's live summary."""
    try:
        with _live_lock:
            cur = _LIVE.setdefault(iid, dict.fromkeys(LIVE_KEYS))
            for k, v in fields.items():
                if k in LIVE_KEYS:
                    cur[k] = copy.deepcopy(v)
    except Exception:  # noqa: BLE001 - live is never worth failing a caller
        log.exception("cs_status: live note for %s failed", iid)


def live_summary(*, db=None, now=None) -> dict:
    """``{iid: {state, since, sequence_id, gate_reason, eta, qc_only}}`` from
    memory (``/api/live`` never reads SQLite). v10.1.1: a ``run_status`` carries
    ``age_s`` (``run_status_age_s``), computed now, as ``/api/live``'s agents carry
    ``last_seen_age_s``; its internals are never served."""
    with _live_lock:
        out = copy.deepcopy(_LIVE)
    t = utc_now(now)
    for entry in out.values():
        rs = entry.get("run_status") if isinstance(entry, dict) else None
        if isinstance(rs, dict):
            rs["age_s"] = run_status_age_s(rs.pop("_block_age", None), rs.pop("_seen", None), t)
    return out


def reset_live() -> None:
    """Tests only."""
    with _live_lock:
        _LIVE.clear()


# ── alerts ──────────────────────────────────────────────────────────────────

def alert(iid: Optional[str], event: str, facts: dict, *, dedupe_key: Optional[str] = None,
          db=None, now=None) -> Optional[int]:
    """Queue an alert (``alerts.enqueue``) after a commit. Logs and returns None
    on any failure; never raises (contract §6)."""
    try:
        import alerts
        facts = {k: v for k, v in (facts or {}).items() if v is not None}
        return alerts.enqueue(iid, event, facts, dedupe_key=dedupe_key, db=db, now=now)
    except Exception:  # noqa: BLE001
        log.exception("cs_status: alert %s for %s could not be queued", event, iid)
        return None

# ── events and inventory (contract §5) ─────────────────────────────────────

EVENT_KINDS = ("state", "pre-run", "post-run", "method-loaded", "cs-closed", "stuck", "error",
               "no-injection", "external-run")
PROBLEM_KINDS = ("stuck", "error", "no-injection", "external-run")
LOG_ALERT_KINDS = ("stuck", "error", "cs-closed")     # v9.1: from ChemStation's own log
_MINUTES_RE = re.compile(r"for over (\d{1,4}) min")
_VIAL_RE = re.compile(r"\(vial (\d{1,3})\)")
ABORT_INSTRUMENT = "A run was stopped by an instrument error"   # the agent's logrules words
ABORT_PERSON = "A run was stopped at the PC"
MAX_EVENTS = 500
MAX_METHODS = 500
SEQ_MAX = 2 ** 63


def _timeline_row(ev: dict, seq: int, at: str) -> dict:
    """One cs_timeline row in both spellings (Contract note 3)."""
    def text(key):
        v = ev.get(key)
        return v[:TEXT_MAX] if isinstance(v, str) else None
    frm, to = text("from"), text("to")
    return {"agent_seq": seq, "seq": seq, "at": at, "kind": ev["kind"], "from_state": frm,
            "from": frm, "to_state": to, "to": to, "method": text("method"),
            "data_file": text("data_file"), "detail": text("detail")}


def _clean_events(events: Any) -> tuple:
    """``(rows to store, highest seq in the batch or -1)``; ``BadRequest`` for
    a malformed batch. An unknown kind or an unreadable time is acked but not
    stored (a newer agent keeps draining its outbox)."""
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        raise BadRequest(f"events must be a list of at most {MAX_EVENTS}")
    rows, last = [], -1
    for i, ev in enumerate(events):
        if not isinstance(ev, dict):
            raise BadRequest(f"event {i + 1} must be an object")
        seq = ev.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq < SEQ_MAX:
            raise BadRequest(f"event {i + 1} needs a whole-number seq")
        if seq <= last:
            raise BadRequest("seq must increase within a batch")
        last = seq
        at = local_text(ev.get("at"))
        if ev.get("kind") in EVENT_KINDS and at is not None:
            rows.append(_timeline_row(ev, seq, at))
    return rows, last


SEQ_BASE_KEY = "cs_seq_base:{iid}"    # settings_kv: this agent's epoch (a reinstall restarts seq)


def _seq_base(conn, iid: str) -> int:
    raw = store.settings_kv.get(SEQ_BASE_KEY.format(iid=iid), db=conn)
    try:
        base = int(raw) if raw is not None else 0
    except (TypeError, ValueError):
        base = 0
    return max(0, base)


_EVENT_FIELDS = ("at", "kind", "from_state", "to_state", "method", "data_file", "detail")


def _stored(conn, iid: str, agent_seq: int) -> Optional[tuple]:
    """The stored event at ``agent_seq`` as ``_EVENT_FIELDS``, or None."""
    r = conn.execute(f"SELECT {', '.join(_EVENT_FIELDS)} FROM cs_timeline "
                     "WHERE instrument_id=? AND agent_seq=?", (iid, agent_seq)).fetchone()
    return tuple(r) if r else None


def _event(row: dict) -> tuple:
    return tuple(row.get(k) for k in _EVENT_FIELDS)


FUTURE_SLACK = timedelta(minutes=10)    # an agent time past the hub's clock + this is not trusted


def _epoch(conn, iid: str, rows: list, now: datetime) -> int:
    """The seq base for this batch; a new one when the batch comes from a
    reinstalled agent (its ledger restarted), placing the whole batch after
    everything stored, so nothing is dropped:

    * any event whose seq collides with a stored row of a DIFFERENT event
      (time, kind or data differ) starts a new epoch, whatever its time;
    * else the first event not dated more than 10 minutes past the hub's
      clock, at or below the stored maximum with no stored row there, does too.

    A re-send (the same events at those seqs) keeps the base. Only the stored
    rows decide, never time order."""
    base = _seq_base(conn, iid)
    if not rows:
        return base
    top = cs_store.timeline.max_seq(iid, db=conn)
    restarted = False
    for r in rows:
        if base + r["agent_seq"] > top:
            break
        held = _stored(conn, iid, base + r["agent_seq"])
        if held is not None and held != _event(r):
            restarted = True
            break
    if not restarted:
        latest = store.local_dt(now.astimezone().replace(tzinfo=None, microsecond=0) + FUTURE_SLACK)
        probe = next((r for r in rows if r["at"] <= latest), None)
        restarted = (probe is not None and base + probe["agent_seq"] <= top
                     and _stored(conn, iid, base + probe["agent_seq"]) is None)
    if not restarted:
        return base
    new = top + 1 - rows[0]["agent_seq"]
    store.settings_kv.set(SEQ_BASE_KEY.format(iid=iid), str(new), db=conn)
    log.warning("cs_status: the agent of %s restarted its event numbering at %s; "
                "its events are stored after seq %s", iid, rows[0]["agent_seq"], top)
    return new


def add_events(iid: str, events: Any, *, db=None, now=None) -> int:
    """Store the agent's events and return ``acked_seq`` (in the agent's own
    numbering; an empty batch: the highest stored). Events already stored are
    ignored; a reinstalled agent's restarted numbering gets a new epoch base
    (``_epoch``). A newly stored ``stuck``/``error``/``no-injection``/
    ``external-run`` pauses an active sequence (if running) and alerts once
    per pause (spec §10)."""
    import sequences
    rows, last = _clean_events(events)
    db = _db(db)
    now = utc_now(now)
    problems: list = []
    seq_id = vial = pause_key = None
    name = iid
    paused = False
    fresh: list = []
    with store.connection(db) as conn:
        with store.write_txn(conn):
            base = _epoch(conn, iid, rows, now)
            for r in rows:
                n = base + r["agent_seq"]
                if _stored(conn, iid, n) is None:
                    fresh.append(dict(r, agent_seq=n, seq=n))
            if fresh:
                cs_store.timeline.add_many(iid, fresh, received_at=iso(now), db=conn)
            # deduplicated by the stored rows (seq and epoch) only, never by
            # time: a future-dated event must not hide a later hard stop.
            # v10.4.3: ABORT_PERSON ("A run was stopped at the PC") fires on both
            # user stops and the agent's own StopMethod (e.g. mid-block reload);
            # seqrunner itself reports STOPPED_AT_PC when a person stops a hub
            # block, so never turn ABORT_PERSON into a false "ChemStation reported
            # an error" pause.
            problems = [
                r for r in fresh
                if r["kind"] in PROBLEM_KINDS
                and not (r["kind"] == "error" and (r.get("detail") or "").startswith(ABORT_PERSON))
            ]
            seq = cs_store.sequences.active_for(iid, db=conn) if problems else None
            if seq is not None:
                inst = cs_store.cs_instrument.get(iid, db=conn)
                name = (inst or {}).get("name") or iid
                seq_id = seq["id"]
                vial = sequences.current_vial(conn, seq)
                if seq["state"] in ("starting", "running"):
                    sequences.pause(seq_id, by="ChemStation", reason=problems[0]["kind"], conn=conn)
                    paused = True
                paused_at = cs_store.sequences.get(seq_id, db=conn)["paused_at"]
                pause_key = f"cs-pause:{iid}:{seq_id}:{paused_at}"
            stored_top = cs_store.timeline.max_seq(iid, db=conn)
    if fresh:
        live.publish("instrument", {"instrument_id": iid})
    from_log = bool(fresh) and _reads_the_log(iid, db)
    if from_log:
        # review item 3: the log's problems always alert through the log path;
        # a hub sequence (can't run while control is locked) never silences them
        _log_alerts(iid, fresh, db=db, now=now)
    if seq_id is not None:
        if paused:
            live.publish("sequence", {"instrument_id": iid})
        if from_log:
            return max(last, stored_top - base, 0)
        # one alert per pause (lane H review): the key names the pause, so more
        # problems while the sequence stays paused add none
        p = problems[0]
        alert(iid, "pc-used" if p["kind"] == "external-run" else "sequence-paused",
              {"instrument": name, "reason_code": p["kind"], "vial": vial,
               "state": p.get("to_state") or p.get("from_state")},
              dedupe_key=pause_key, db=db, now=now)
    return max(last, stored_top - base, 0)


def _reads_the_log(iid: str, db) -> bool:
    """The GC's agent reads ChemStation's log (its block's ``service``)."""
    try:
        block, _seen = cs_store.agent_cs.get(iid, db=db)
    except Exception:  # noqa: BLE001
        log.exception("cs_status: the block of %s could not be read", iid)
        return False
    return isinstance(block, dict) and block.get("service") == "log"


def _log_alerts(iid: str, rows: list, *, db, now) -> None:
    """v9.1 (spec §24): a GC whose agent reads ChemStation's log (its block's
    ``service`` is ``"log"``) runs ChemStation's own sequences, so with no hub
    sequence active its ``stuck``/``error``/``cs-closed`` events alert by
    themselves, one alert per stored event (the key names its seq). A run a
    person stopped at the PC is kept in the timeline with no alert. The
    caller checks the block (``_reads_the_log``)."""
    rows = [r for r in rows if r["kind"] in LOG_ALERT_KINDS]
    if not rows:
        return
    try:
        inst = cs_store.cs_instrument.get(iid, db=db)
        name = (inst or {}).get("name") or iid
    except Exception:  # noqa: BLE001 - an alert is never worth failing the events
        log.exception("cs_status: log alerts for %s", iid)
        return
    for r in rows:
        detail = r.get("detail") or ""
        facts: dict = {"instrument": name}
        if r["kind"] == "stuck":
            event = "gc-stuck"
            m, v = _MINUTES_RE.search(detail), _VIAL_RE.search(detail)
            facts.update(state=r.get("to_state"), minutes=int(m.group(1)) if m else None,
                         vial=int(v.group(1)) if v else None)
        elif r["kind"] == "error" and detail.startswith(ABORT_PERSON):
            continue                     # a person stopped the run at the PC: kept, no alert
        elif r["kind"] == "error" and detail.startswith(ABORT_INSTRUMENT):
            event = "run-aborted"                # its own switch (review item 6)
            v = _VIAL_RE.search(detail)
            facts["reason_code"] = ("instrument-error-stopped" if "the sequence stopped" in detail
                                    else "instrument-error")
            if v:
                facts["vial"] = int(v.group(1))
        elif r["kind"] == "error":
            event = "gc-error"
            facts["state"] = r.get("to_state")
        else:
            event = ("cs-crashed" if "crashed" in detail
                     else "cs-closed-unexpectedly" if "unexpectedly" in detail else "cs-closed")
        alert(iid, event, facts, dedupe_key=f"cs-log:{iid}:{r['agent_seq']}", db=db, now=now)


def set_inventory(iid: str, names: Any, *, db=None, now=None) -> int:
    """Replace the PC's method list with the valid names in ``names``."""
    if not isinstance(names, list) or len(names) > MAX_METHODS:
        raise BadRequest(f"methods must be a list of at most {MAX_METHODS} names")
    kept = list(dict.fromkeys(n for n in names if isinstance(n, str) and cs_rules.valid_method(n)))
    cs_store.inventory.replace(iid, kept, seen_at=iso(utc_now(now)), db=_db(db))
    live.publish("instrument", {"instrument_id": iid})
    return len(kept)

# ── run ↔ sample (spec §8) ──────────────────────────────────────────────────

LINK_SLACK = timedelta(minutes=2)


def _run_instrument(conn, run: dict) -> Optional[str]:
    seq = cs_store.sequences.get(run["sequence_id"], db=conn)
    return seq["instrument_id"] if seq else None


def _names_current_file(run: dict, source_name: Optional[str], run_folder: Optional[str]) -> bool:
    """Plan §3.9 "Attempts": the CDF is the run's CURRENT attempt's file: its
    stem is the run's ``data_file``, or its folder is ``<data file>.D``
    (case-insensitive). The Lab ID alone never links (an older attempt has it too)."""
    data_file = str(run.get("data_file") or "").casefold()
    if not data_file:
        return False
    stem = Path(source_name).stem.casefold() if source_name else ""
    return stem == data_file or (run_folder or "").strip().casefold() == data_file + ".d"


def _header_run(conn, iid: str, run_id: int, source_name: Optional[str],
                run_folder: Optional[str]):
    """The X-GC-Run run when it is this instrument's, unlinked, and the file is
    its current attempt's (Contract note 5, plan §3.9)."""
    run = cs_store.runs.get(run_id, db=conn)
    if run is None or run.get("sample_id") is not None:
        return None
    if _run_instrument(conn, run) != iid:
        return None
    return run if _names_current_file(run, source_name, run_folder) else None


def _folder_run(conn, iid: str, run_folder: str):
    """X-GC-Run-Folder without a usable X-GC-Run: the unlinked run of this
    instrument whose CURRENT data file is the folder's name without ``.D``
    (case-insensitive), or None."""
    name = (run_folder or "").strip()
    if not name.casefold().endswith(".d") or len(name) < 3:
        return None
    return store._row(conn.execute(
        "SELECT r.* FROM sequence_runs r JOIN sequences s ON s.id = r.sequence_id "
        "WHERE s.instrument_id=? AND r.sample_id IS NULL AND r.data_file IS NOT NULL "
        "AND r.data_file = ? COLLATE NOCASE ORDER BY r.id DESC LIMIT 1",
        (iid, name[:-2])).fetchone())


def _name_time_run(conn, iid: str, lab_id: str, injection_dt: str):
    """No header (spec §8): the unlinked run of this instrument named
    ``lab_id`` (casefold) whose CURRENT attempt's start..end (± 2 min) holds
    the injection time, whatever the file is called (the export's name is a
    phase-0 unknown). ``retry`` clears the window, so an older attempt's CDF
    can't match the new one. The latest start wins."""
    try:
        inj = datetime.fromisoformat(injection_dt)
    except (TypeError, ValueError):
        return None
    best, best_start = None, None
    for r in cs_store.runs.link_candidates(iid, lab_id, db=conn):
        start = parse_iso(r.get("started_at"))
        if r.get("sample_id") is not None or start is None:
            continue
        end = parse_iso(r.get("ended_at"))
        lo = start.astimezone().replace(tzinfo=None) - LINK_SLACK
        hi = (end.astimezone().replace(tzinfo=None) if end else datetime.now()) + LINK_SLACK
        if lo <= inj <= hi and (best_start is None or start > best_start):
            best, best_start = r, start
    return best


def _can_auto_reconcile(run: dict) -> bool:
    """v10.4: exact data_file match heals waiting, unknown, or start-timeout failed
    runs (never deliberately aborted/stopped runs or already-resolved runs)."""
    if run.get("resolution") is not None:
        return False
    state = run.get("state")
    if state in ("waiting", "unknown"):
        return True
    if state == "failed":
        detail = run.get("state_detail")
        if detail is None or not str(detail).strip():
            return True
        low = str(detail).lower()
        if "aborted" in low:
            return False
        return "did not start" in low or "within" in low
    return False


def link_sample(conn, iid: str, sample_id: int, *, run_id: Optional[int], lab_id: str,
                injection_dt: str, source_name: Optional[str],
                run_folder: Optional[str] = None) -> Optional[int]:
    """Link a just-received sample to its run inside ``pipeline.submit``'s
    transaction (``conn``); the run id, or None (a manual run). With X-GC-Run
    only the run's current data file links it; X-GC-Run-Folder alone links the
    run whose current data file it names, else (and without a header) the
    run's name and its current attempt's window decide."""
    exact_match = False
    if run_id is not None:
        run = _header_run(conn, iid, run_id, source_name, run_folder)
        exact_match = run is not None
    else:
        run = _folder_run(conn, iid, run_folder) if run_folder else None
        if run is not None:
            exact_match = True
        else:            # a folder that names no run: the name and the window
            run = _name_time_run(conn, iid, lab_id, injection_dt)
    if run is None:
        return None
    why = cs_store.stopped_run_why(run)            # v9.5.1: reported stopped before its CDF came
    if why:
        cs_store.runs.update(run["id"], sample_id=sample_id, db=conn)
        store.samples.mark_stopped(sample_id, why, db=conn)
        return run["id"]
    if exact_match and _can_auto_reconcile(run):
        cs_store.runs.update(
            run["id"],
            sample_id=sample_id,
            state="ended",
            ended_at=iso(agent_local_to_utc(injection_dt) or utc_now()),
            state_detail=None,
            note="completed in ChemStation; matched by data file",
            db=conn,
        )
    else:
        cs_store.runs.update(run["id"], sample_id=sample_id, db=conn)
    return run["id"]


def refresh_live(*, db=None, now=None) -> None:
    """Rebuild every instrument's live summary from the store (the ticker,
    every 15 s; also right after a hub restart)."""
    import sequences
    db = _db(db)
    now = utc_now(now)
    for row in store.instruments.list(db=db):
        iid = row["id"]
        try:
            block, _seen = cs_store.agent_cs.get(iid, db=db)
            inst = cs_store.cs_instrument.get(iid, db=db)
            seq = cs_store.sequences.active_for(iid, db=db)
            fields = {"qc_only": bool(inst and inst.get("qc_only")),
                      "sequence_id": seq["id"] if seq else None, "gate_reason": None, "eta": None}
            if block:
                fields.update(state=_state_of(block), since=local_text(block.get("acq_status_since")),
                              service=block.get("service"), sequence_on=block.get("sequence_on"),
                              pc_run=block.get("pc_run"), pc_data_file=block.get("pc_data_file"),
                              # v9.5.2: what ChemStation is doing now (v9.6's tray and cards)
                              run_status=_live_run_status(block, _seen))
            if seq is not None:
                v = sequences.view(seq["id"], db=db, now=now)
                fields.update(gate_reason=(v["gate"] or {}).get("reason"), eta=v["eta"],
                              start_stage=v.get("start_stage"))          # v9.5.2
            note_live(iid, **fields)
        except Exception:  # noqa: BLE001 - one GC never stops the others
            log.exception("cs_status: live refresh for %s failed", iid)
