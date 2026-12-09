"""v9.5.2: "Empty ChemStation's table (a copy is kept)" and "Put that table back".

Ryan's first hub sequence on GC-2 was refused at 17:31: the lab's 60-row table was
back in ChemStation (the trial had put it back), and he read the refusal as an
error. The agent never writes over someone's table on its own; that stays. Its
refusal now carries what the table holds (``{count, first, seq_on}``), and here:

- the run's words say it as the rule (``words``), naming the QC sample as "the QC
  sample", never by its name;
- what the table holds is kept per GC (``KV_TABLE``) for the offer, until the table
  is emptied or another run starts;
- ``empty`` sends the GC's PC "empty-table" with the rows the person was shown (the
  agent refuses a table that changed since), admin only; ``reported`` records who
  emptied it once the PC says so (an instrument event, ``KV_COPY``) and resumes the
  sequence, the refused run tried again;
- ``put_back`` sends "put-table-back" (only while a copy is kept and not put back)."""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

import cs_control
import cs_status
import cs_store
import store
from cs_status import NotFound, Refused, iso, utc_now

log = logging.getLogger("cs_table")

OPS = ("empty-table", "put-table-back")
KV_TABLE = "cs_lab_table:{iid}"      # what someone's table held when a run was refused
KV_COPY = "cs_table_copy:{iid}"      # the copy the GC's PC kept when it emptied it
QC_WORDS = "the QC sample"
RULE = ("ChemStation's sequence table still holds a sequence the hub didn't write ({rows}). "
        "The hub never writes over it.")


def _db(db):
    return cs_control._db(db)


def _load(key: str, db) -> Optional[dict]:
    raw = store.settings_kv.get(key, db=db)
    try:
        v = json.loads(raw) if raw else None
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def _save(key: str, value: Optional[dict], db) -> None:
    store.settings_kv.set(key, json.dumps(value) if value is not None else "", db=db)


def clean_table(raw: Any) -> Optional[dict]:
    """The agent's ``table`` ({count, first, seq_on}), checked; else None."""
    if not isinstance(raw, dict):
        return None
    count, first = raw.get("count"), raw.get("first")
    if not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= 10000:
        return None
    if not isinstance(first, list) or len(first) > 3 or not all(
            isinstance(x, str) and len(x) <= 100 for x in first):
        return None
    return {"count": count, "first": list(first), "seq_on": raw.get("seq_on") is True}


def _shown(names, qc_names) -> list:
    """The first rows' names as the page says them: the QC sample never by its name."""
    qcs = {q.casefold() for q in qc_names if q}
    return [QC_WORDS if n.casefold() in qcs else n for n in names]


def words(table: dict, qc_names=()) -> str:
    """The rule, said plainly: "… (60 rows: Blank, the QC sample, 42100 …). …"."""
    n = table["count"]
    shown = _shown(table["first"], qc_names)
    rows = "%d row%s" % (n, "" if n == 1 else "s")
    if shown:
        rows += ": " + ", ".join(shown) + (" …" if n > len(shown) else "")
    return RULE.format(rows=rows)


def _qc_names(conn, seq_id: int) -> list:
    return [r["name"] for r in cs_store.runs.list_for(seq_id, db=conn) if r["kind"] == "qc"]


def note_refusal(conn, iid: str, seq: dict, run: Optional[dict], table: Any, now, *,
                 source: Optional[str] = None) -> Optional[str]:
    """In report_run's transaction: a run refused over someone's table. Keeps what the
    table holds for the offer and returns the run's words (None: not that refusal).
    v10.5: ``run`` None with ``source`` "write-table": a sent table refused (no run)."""
    t = clean_table(table)
    if t is None:
        return None
    qcs = _qc_names(conn, seq["id"])
    rec = dict(t, at=iso(now), run_id=run["id"] if run else None, seq_id=seq["id"],
               qc_names=qcs)
    if source:
        rec["from"] = source
    _save(KV_TABLE.format(iid=iid), rec, conn)
    return words(t, qcs)


def forget_refusal(conn, iid: str) -> None:
    """Another run started: ChemStation's table is the hub's now."""
    if _load(KV_TABLE.format(iid=iid), conn) is not None:
        _save(KV_TABLE.format(iid=iid), None, conn)


def view(iid: str, db=None) -> dict:
    """{lab_table: {count, first (as the page says them), seq_on, run_id, at} | None,
    table_copy: {rows, first, by, at, kept} | None}."""
    db = _db(db)
    t = _load(KV_TABLE.format(iid=iid), db)
    lab = None
    if t is not None:
        lab = {"count": t["count"], "first": _shown(t["first"], t.get("qc_names") or ()),
               "seq_on": bool(t.get("seq_on")), "run_id": t.get("run_id"),
               "seq_id": t.get("seq_id"), "at": t.get("at"),
               "words": words(t, t.get("qc_names") or ())}
    c = _load(KV_COPY.format(iid=iid), db)
    copy = None
    if c is not None and not c.get("restored_at"):
        copy = {k: c.get(k) for k in ("rows", "first", "by", "at", "kept")}
        copy["first"] = _shown(copy["first"] or [], c.get("qc_names") or ())
    return {"lab_table": lab, "table_copy": copy}


def _inst_name(iid: str, db) -> str:
    inst = cs_store.cs_instrument.get(iid, db=db)
    if inst is None:
        raise NotFound(f"unknown instrument {iid!r}")
    return cs_status.cs_name(inst)


def empty(iid: str, *, by: str, expect: Any, db=None) -> dict:
    """Ask the GC's PC to keep a copy and empty ChemStation's table: only the table the
    person was shown (``expect.count``); the agent checks it is still that table."""
    db = _db(db)
    t = _load(KV_TABLE.format(iid=iid), db)
    if t is None:
        raise Refused("no-table", "The hub has no word of someone's table in ChemStation on "
                                  "this GC; nothing was sent.")
    count = expect.get("count") if isinstance(expect, dict) else None
    first = expect.get("first") if isinstance(expect, dict) else None
    # the review: the rows the person was shown (as the page says them), not only how many
    if count != t["count"] or first != _shown(t["first"], t.get("qc_names") or ()):
        raise Refused("table-changed", "The page showed another table than the hub last heard "
                                       "of; reload the page and look again. Nothing was sent.")
    req = cs_control.issue(iid, "empty-table", {"inst_name": _inst_name(iid, db),
                                                "count": t["count"], "first": t["first"]},
                           by=by, db=db)
    log.warning("emptying ChemStation's table on %s (%d rows) asked by %s", iid, t["count"], by)
    return req


def put_back(iid: str, *, by: str, db=None) -> dict:
    """Ask the GC's PC to put the kept copy back into an empty table."""
    db = _db(db)
    c = _load(KV_COPY.format(iid=iid), db)
    if c is None or c.get("restored_at"):
        raise Refused("no-copy", "No emptied table is kept for this GC; nothing was sent.")
    return cs_control.issue(iid, "put-table-back", {"inst_name": _inst_name(iid, db)},
                            by=by, db=db)


def reported(iid: str, req: dict, state: str, result: Any, *, db=None, now=None) -> None:
    """The GC's PC answered: a table emptied (who, the copy, then the sequence resumed
    with its refused run tried again) or put back. An empty that failed with a copy kept
    (an agent restart in it) still offers the copy back."""
    if state in ("failed", "refused") and req["op"] == "empty-table" and \
            isinstance(result, dict) and isinstance(result.get("kept"), str):
        db = _db(db)
        t = _load(KV_TABLE.format(iid=iid), db) or {}
        _save(KV_COPY.format(iid=iid), {
            "rows": t.get("count"), "first": t.get("first") or [], "kept": result["kept"],
            "by": req.get("issued_by") or "the hub", "at": iso(utc_now(now)),
            "qc_names": t.get("qc_names") or [], "unsure": True}, db)
        return
    if state != "done":
        return
    import sequences
    db = _db(db)
    now = utc_now(now)
    by = req.get("issued_by") or "the hub"
    r = result if isinstance(result, dict) else {}
    if req["op"] == "put-table-back":
        c = _load(KV_COPY.format(iid=iid), db)
        if c is not None:
            c["restored_at"] = iso(now)
            _save(KV_COPY.format(iid=iid), c, db)
        with store.connection(db) as conn:
            with store.write_txn(conn):
                store.instrument_events.add(conn, iid, "cs_table_put_back", by=by,
                                            detail={"rows": r.get("rows")})
        return
    t = _load(KV_TABLE.format(iid=iid), db) or {}
    if r.get("emptied") is True:
        _save(KV_COPY.format(iid=iid), {
            "rows": r.get("rows"), "first": r.get("first") or t.get("first") or [],
            "kept": r.get("kept"), "by": by, "at": iso(now),
            "qc_names": t.get("qc_names") or []}, db)
        with store.connection(db) as conn:
            with store.write_txn(conn):
                store.instrument_events.add(conn, iid, "cs_table_emptied", by=by, detail={
                    "rows": r.get("rows"), "kept": r.get("kept"), "request": req["id"]})
    _save(KV_TABLE.format(iid=iid), None, db)
    seq_id, run_id = t.get("seq_id"), t.get("run_id")
    if not isinstance(seq_id, int):
        return
    if t.get("from") == "write-table":
        # v10.5: it was a "Send table" that was refused: send it again; nothing starts
        try:
            sequences.send_table(seq_id, by=by, db=db)
        except (Refused, NotFound) as exc:
            log.info("after emptying ChemStation's table on %s, the table wasn't sent again: %s",
                     iid, getattr(exc, "message", exc))
        return
    try:
        if isinstance(run_id, int):
            sequences.resolve_run(seq_id, run_id, action="retry", by=by, db=db)
        if cs_store.sequences.get(seq_id, db=db)["state"] == "paused":
            sequences.resume(seq_id, by=by, db=db)
    except (Refused, NotFound) as exc:          # a person moved on meanwhile: theirs stands
        log.info("after emptying ChemStation's table on %s: %s", iid, getattr(exc, "message", exc))



# ── v10.5: "Send table to ChemStation" (sequences.send_table) ───────────────
# The block the hub sent into ChemStation's table without starting it, per GC:
# {seq_id, run_ids (in order), rev, at, by, state, request_id, words?}. ``state``:
# "pending" (asked), "sent" (the agent wrote it), "refused" (with the words) or
# "started" (the operator pressed Run at the PC: the hub follows it; not shown).
KV_SENT = "cs_table_sent:{iid}"
SENT_SHOWN = ("pending", "sent", "refused")
DIDNT_TAKE = "The GC's PC didn't take the table in time; nothing was written."
NOT_WRITTEN = "The GC's PC didn't write the table."


def load_sent(iid: str, db) -> Optional[dict]:
    v = _load(KV_SENT.format(iid=iid), db)
    if v is None or not isinstance(v.get("seq_id"), int) or not isinstance(v.get("run_ids"), list):
        return None
    return v


def save_sent(iid: str, value: Optional[dict], db) -> None:
    _save(KV_SENT.format(iid=iid), value, db)


def clear_sent(iid: str, db, seq_id: Optional[int] = None) -> bool:
    """Forget the sent table (only ``seq_id``'s when given); True when one was kept."""
    v = load_sent(iid, db)
    if v is None or (seq_id is not None and v["seq_id"] != seq_id):
        return False
    save_sent(iid, None, db)
    return True


def effective_sent(v: dict, db) -> dict:
    """A pending table whose request died (expired, cancelled, or ended without its
    report hook: the hub gave up on it) reads as refused, with the words why."""
    if v.get("state") != "pending" or not v.get("request_id"):
        return v
    req = cs_store.requests.get(v["request_id"], db=db)
    if req is None:
        return v
    if req["state"] in ("expired", "cancelled"):
        return dict(v, state="refused", words=DIDNT_TAKE)
    if req["state"] in ("failed", "refused"):
        return dict(v, state="refused", words=req.get("error") or NOT_WRITTEN)
    return v


def sent_view(iid: str, seq_id: int, db=None) -> Optional[dict]:
    """``{at, by, rows, state, words}`` for the run page, or None."""
    db = _db(db)
    v = load_sent(iid, db)
    if v is None or v["seq_id"] != seq_id:
        return None
    v = effective_sent(v, db)
    if v.get("state") not in SENT_SHOWN:
        return None
    return {"at": v.get("at"), "by": v.get("by"), "rows": len(v["run_ids"]),
            "state": v["state"], "words": v.get("words") if v["state"] == "refused" else None}


def sent_reported(iid: str, req: dict, state: str, result: Any, *, error: Optional[str] = None,
                  detail: Optional[str] = None, db=None, now=None) -> None:
    """The GC's PC answered a ``write-table``: done (the table is in ChemStation, an
    instrument event ``table_sent``) or refused/failed (with its words; over someone's
    table, ``note_refusal`` keeps it so the page offers to empty it)."""
    if state not in ("done", "refused", "failed"):
        return
    args = req.get("args") or {}
    db = _db(db)
    now = utc_now(now)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            v = load_sent(iid, conn)
            if (v is None or v["seq_id"] != args.get("seq_id") or v.get("state") != "pending"
                    or v.get("request_id") not in (None, req["id"])):
                return                                   # an older request: nothing changes
            v["request_id"] = req["id"]
            if state == "done":
                r = result if isinstance(result, dict) else {}
                rows = r.get("rows")
                if not isinstance(rows, int) or isinstance(rows, bool):
                    rows = len(v["run_ids"])
                v.update(state="sent", sent_at=iso(now), words=None)
                save_sent(iid, v, conn)
                store.instrument_events.add(conn, iid, "table_sent",
                                            by=req.get("issued_by") or "the hub",
                                            detail={"sequence_id": v["seq_id"], "rows": rows})
                forget_refusal(conn, iid)            # ChemStation's table is the hub's now
                return
            seq = cs_store.sequences.get(v["seq_id"], db=conn)
            said = None
            if seq is not None and isinstance(result, dict):
                said = note_refusal(conn, iid, seq, None, result.get("table"), now,
                                    source="write-table")
            v.update(state="refused", words=said or error or detail or NOT_WRITTEN)
            save_sent(iid, v, conn)
    log.info("write-table on %s: %s", iid, state)
