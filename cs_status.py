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
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Optional

import admin_auth
import cs_settings
import cs_store
import live
import store

log = logging.getLogger("cs_status")

BRIDGE_STATES = ("ok", "disabled", "no-chemstation", "dde-error", "cp-busy-stuck")
BAD_BLOCK = {"bridge": "dde-error", "detail": "bad block"}
TEXT_MAX = 200
_STR_KEYS = ("service", "cp_status", "acq_status", "acq_status_since", "method", "data_file",
             "sample", "inst_name", "polled_at")
_INT_KEYS = ("method_on", "sequence_on")
_BOOL_KEYS = ("control_enabled", "abort_supported", "vial_supported")
_RUN_STATES = ("starting", "running")
LIVE_KEYS = ("state", "since", "sequence_id", "gate_reason", "eta", "qc_only")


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


def record_block(iid: str, block: Optional[dict], *, db=None, now=None) -> None:
    """Store a cleaned block (``None``: nothing to store) and publish it live."""
    if block is None:
        return
    now = utc_now(now)
    cs_store.agent_cs.record(iid, block, iso(now), db=_db(db))
    note_live(iid, state=_state_of(block), since=local_text(block.get("acq_status_since")))
    live.publish("instrument", {"instrument_id": iid})


def status(iid: str, *, db=None, now=None) -> dict:
    """``GET /api/instruments/<id>/chemstation``: the block, its age, whether it
    is live (seen within ``live.LIVE_SECONDS``) and the time in this state."""
    now = utc_now(now)
    block, seen = cs_store.agent_cs.get(iid, db=_db(db))
    seen_dt = parse_iso(seen)
    age = max(0, int(round((now - seen_dt).total_seconds()))) if seen_dt else None
    since = local_text((block or {}).get("acq_status_since"))
    in_state = None
    if since is not None:
        local_now = now.astimezone().replace(tzinfo=None)
        in_state = max(0, int((local_now - datetime.fromisoformat(since)).total_seconds()))
    return {"instrument_id": iid, "block": block, "seen": seen, "age_s": age,
            "live": age is not None and age <= live.LIVE_SECONDS, "state": _state_of(block),
            "since": since, "time_in_state_s": in_state}


def heartbeat_answer(iid: str, *, db=None) -> dict:
    """``{"cs_config", "cs_sequence"}`` for the heartbeat's answer (contract §5):
    ``cs_config`` is None until the run setup settings were saved once (the raw
    column, Contract note 4); ``cs_sequence`` names the active sequence, never
    for a disabled instrument."""
    db = _db(db)
    row = store.instruments.get(iid, db=db)
    if row is None:
        return {"cs_config": None, "cs_sequence": None}
    cfg = None
    if row.get("cs_settings"):
        s = cs_settings.from_row(row["cs_settings"])
        cfg = {"enabled": bool(s["bridge_enabled"]), "instrument": s["cs_instrument"],
               "dde_service": s["dde_service"], "stuck_minutes": s["stuck_minutes"]}
    seq = cs_store.sequences.active_for(iid, db=db) if row.get("enabled", 1) else None
    return {"cs_config": cfg, "cs_sequence": {"id": seq["id"]} if seq else None}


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
    memory (``/api/live`` never reads SQLite)."""
    with _live_lock:
        return copy.deepcopy(_LIVE)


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
