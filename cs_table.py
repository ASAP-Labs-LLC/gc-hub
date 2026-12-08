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


def note_refusal(conn, iid: str, seq: dict, run: dict, table: Any, now) -> Optional[str]:
    """In report_run's transaction: a run refused over someone's table. Keeps what the
    table holds for the offer and returns the run's words (None: not that refusal)."""
    t = clean_table(table)
    if t is None:
        return None
    qcs = _qc_names(conn, seq["id"])
    _save(KV_TABLE.format(iid=iid), dict(t, at=iso(now), run_id=run["id"], seq_id=seq["id"],
                                         qc_names=qcs), conn)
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
    try:
        if isinstance(run_id, int):
            sequences.resolve_run(seq_id, run_id, action="retry", by=by, db=db)
        if cs_store.sequences.get(seq_id, db=db)["state"] == "paused":
            sequences.resume(seq_id, by=by, db=db)
    except (Refused, NotFound) as exc:          # a person moved on meanwhile: theirs stands
        log.info("after emptying ChemStation's table on %s: %s", iid, getattr(exc, "message", exc))

