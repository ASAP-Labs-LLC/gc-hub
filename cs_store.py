"""cs_store.py: every read and write of the schema-v5 tables and columns (v9.0,
the ChemStation bridge; spec ``docs/superpowers/specs/2026-12-01-chemstation-
bridge-sequences-qc-design.md`` §6, contracts in the v9 master plan §4).

``store.py`` owns the schema (its ``MIGRATIONS`` step v5); this module is the
data access for what that step added, in ``store``'s style: namespaces of
static methods and a keyword-only ``db`` (``store.Db``: None for the hub's
database, a path for a short-lived connection, or an open connection). Every
write goes through ``store._writing(db)``: inside ``store.write_txn(conn)``
pass ``db=conn`` and the write commits or rolls back with the caller's change.
Stdlib and ``store`` only. ``cs_settings`` is imported on use (in
``cs_instrument.get``/``set_settings``) because it imports ``distill``, and with
it numpy and netCDF4.

Conventions
===========

* **Rows are plain dicts.** JSON columns are decoded: ``agents.chemstation``,
  ``cs_requests.args``/``detail``/``status_after`` and
  ``qc_verdicts.cuts``/``limits`` are stored as ``json.dumps(value,
  sort_keys=True)`` (``None`` as NULL) and read back as the value given (an
  undecodable cell reads as ``None``). ``cs_timeline.detail`` is the agent's
  text, stored as given. ``instruments.cs_settings`` goes in through
  ``cs_settings.clean`` and comes out through ``cs_settings.from_row``. 0/1
  columns read back as stored (ints), except in ``cs_instrument.get``.
* **Two time domains, normalised on the way in**, so the SQL's string
  comparisons hold whatever form a caller uses:
  - *hub stamps* (UTC, ``store._ts``: ``YYYY-MM-DDTHH:MM:SS.ffffff+00:00``):
    the ``at``, ``now``, ``seen``, ``seen_at``, ``received_at``, ``until``,
    ``expires_at``, ``next_try_at`` and ``older_than`` arguments,
    ``requests.last_by_op``'s ``since``, and the request and verdict stamps
    given to ``update``. A naive time raises ``ValueError``.
  - *instrument-clock times* (naive local, ``store.local_dt``:
    ``YYYY-MM-DD HH:MM:SS``, the form of ``samples.injection_dt``):
    ``cs_timeline.at``, ``qc_verdicts.injection_dt``, ``timeline.list_for``'s
    ``since`` and ``verdicts``' ``since_local``/``before_local``. ``T`` or a
    space may be passed; an aware time raises ``ValueError``.
  Other ``**fields`` values (``sequences``, ``sequence_runs``) are stored as
  given: the caller owns their domain.
* **Refusals.** A state, op or outcome outside the tuples below, an unknown
  column in ``**fields`` or a run row, or a malformed timeline event:
  ``ValueError``. A write naming a row or an instrument that does not exist:
  ``KeyError``. The schema's unique indexes (one draft and one
  starting/running/paused sequence per instrument, one run per data file, one
  verdict per sample revision) raise ``sqlite3.IntegrityError``; a timeline
  seq already stored is ignored and a dedupe key already used answers None.

API (master plan §4)::

    cs_instrument.get(iid) -> dict | None
        # {id, name, enabled, lem_machine_uid, settings (cs_settings.from_row),
        #  settings_saved, control_enabled, trial_until, trial_by,
        #  qc_only: {since, by, reason} | None, qc_only_ended_at}
    cs_instrument.set_settings(iid, settings) / set_control(iid, on) / set_trial(iid, until, by)
    cs_instrument.start_qc_only(iid, *, by, reason, at) -> bool     # False if already on
    cs_instrument.end_qc_only(iid, *, at) -> bool                    # False if not on
    agent_cs.record(iid, block, seen) / agent_cs.get(iid) -> (block, cs_seen)
    sequences.create(iid, *, state, by, method, carrier=False, at) -> int
    sequences.get(seq_id) / draft_for(iid) / active_for(iid) / list_for(iid, *, states, limit)
    sequences.update(seq_id, **fields) / delete_draft(seq_id) -> bool
    runs.list_for(seq_id) / get(run_id) / by_data_file(name) / used_vials(seq_id) -> set
    runs.replace_all(seq_id, rows) -> [ids]                # drafts only
    runs.insert(seq_id, rows, *, at_position) -> [ids] / move(seq_id, order) / update(run_id, **fields)
    runs.link_candidates(iid, lab_id) -> [runs]
    verdicts.add(*, sample_id, revision, ...) -> int / update(verdict_id, **fields)
    verdicts.first_for_sample / first_for_run / for_sample
    verdicts.latest_first(iid, *, since_local=None) / last_pass(iid, *, before_local)
    verdicts.no_verdict_in_active() -> [verdicts]
    # lane H: timeline.max_seq(iid) -> int (-1 none), runs.by_sample(sample_id),
    #         verdicts.list_for(iid, *, limit=20) (newest injection first)
    requests.add(*, iid, op, args, by, at, expires_at) -> dict / get(rid)
    requests.take_next(iid, *, now) / update(rid, **fields) / expire(*, now) -> [requests]
    requests.cancel_undelivered(iid, *, except_id) -> int / list_for(iid) / last_by_op(iid)
    timeline.add_many(iid, events, *, received_at) -> int / list_for / stats / prune
    inventory.replace(iid, names, *, seen_at) / names(iid) -> set
    checklist.set(iid, item, *, done, by, at, note=None) / get(iid) -> {item: tick}
    outbox.add(...) -> int | None / due(*, now, limit=20) / sent / retry / failed
    # v9.3: sent/retry/failed(..., devices={sub_id: outcome}); set_devices; outbox.devices(row)
    # lane W (LEM-down vetting, spec §23):
    vetting.get(iid) -> {on, since, by, reason, ended_at} | None / on_ids() -> set
    vetting.turn_on(iid, *, since, by, reason) -> bool / turn_off(iid, *, at) -> bool
    vetting.hold(sample_id, *, db=conn)                  # inside the final write's write_txn
    vetting.rehold(sample_id, *, db=conn) -> bool        # a new revision: the approval taken back
    vetting.busy(sample_ids) -> {ids with a queued/running job}
    vetting.waiting(iid) -> [samples] / waiting_counts() -> {iid: n}
    vetting.qc_candidates(iid, names, *, upto, after=None) / qc_names(iid)
    vetting.run_links(ids) / flags_for(ids)               # one query each
    vetting.sent_since(iid, *, since_local, limit=200) -> (total, [samples])
    vetting.mark_vetted(ids, *, at, by, approval_id, db=conn) -> int
    vetting.add_approval(*, iid, at, by, comment, sample_ids, qc_sample_id, qc_outcome,
                         qc_overridden) -> int / approval(id) -> dict | None
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any, Iterable, Optional, Sequence

import store

SEQ_STATES: tuple[str, ...] = ("draft", "starting", "running", "paused", "finished", "cancelled")
ACTIVE: tuple[str, ...] = ("starting", "running", "paused")
RUN_STATES: tuple[str, ...] = ("waiting", "starting", "running", "ended", "failed", "refused",
                               "unknown", "removed", "skipped")
REQUEST_OPS: tuple[str, ...] = ("wake", "load-method", "abort",
                                # v9.4 (spec §27): phase 0's steps from the Setup page
                                "read-table", "write-test-table", "run-test", "abort-test",
                                "restore-table", "clear-kept-table",
                                # v9.5 (spec §28): the GC Hub macro, from the Setup page
                                "macro-check", "install-macro",
                                # v9.5.2: someone's table emptied (a copy kept) and put back
                                "empty-table", "put-table-back",
                                # v10.5: "Send table to ChemStation" (nothing starts)
                                "write-table")
REQUEST_STATES: tuple[str, ...] = ("pending", "delivered", "accepted", "done", "refused",
                                   "failed", "expired", "cancelled")
OUTBOX_STATES: tuple[str, ...] = ("pending", "sent", "failed")
VERDICT_OUTCOMES: tuple[str, ...] = ("pass", "fail", "no-verdict")
RUN_KINDS: tuple[str, ...] = ("sample", "test", "qc", "blank", "cal")
# What a run row given to runs.replace_all / runs.insert may carry (name and kind required).
RUN_ROW_KEYS = frozenset({"name", "kind", "vial", "vial_pinned", "method", "batch_id",
                          "added_in_qc_only", "note"})

_ACTIVE_SQL = "(" + ", ".join(f"'{s}'" for s in ACTIVE) + ")"


# ── helpers ─────────────────────────────────────────────────────────────────

def _utc(value: Any) -> Optional[str]:
    """A hub stamp in the store's canonical UTC form; None stays None."""
    return store._ts(value)


def _stamp(fields: dict) -> None:
    """Every ``*_at`` field in ``fields`` into the canonical UTC form, in place
    (None stays None; a naive or unreadable time is a ``ValueError``)."""
    for key in fields:
        if key.endswith("_at"):
            fields[key] = _utc(fields[key])


def _local(value: Any) -> Optional[str]:
    """An instrument-clock time in ``samples.injection_dt``'s form; None stays None."""
    return None if value is None else store.local_dt(value)


def _dump(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, sort_keys=True)


def _load(text: Any) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _decoded(row: Optional[dict], cols: Sequence[str]) -> Optional[dict]:
    if row is not None:
        for c in cols:
            row[c] = _load(row.get(c))
    return row


def _check(value: Any, allowed: Sequence[str], what: str) -> None:
    if value not in allowed:
        raise ValueError(f"unknown {what} {value!r}")


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _limit(limit: Any, most: int) -> int:
    return max(1, min(int(limit), most))


def _require_instrument(conn: sqlite3.Connection, iid: str) -> None:
    if conn.execute("SELECT 1 FROM instruments WHERE id=?", (iid,)).fetchone() is None:
        raise KeyError(f"instrument {iid!r} is missing")


def _assignments(fields: dict, allowed: frozenset, json_cols: Sequence[str],
                 what: str) -> tuple[str, list]:
    """``("a"=?, "b"=?, [values])`` for an UPDATE; ``ValueError`` on another column."""
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"cannot update {what} columns: {sorted(bad)}")
    cols = sorted(fields)
    return (", ".join(f'"{c}"=?' for c in cols),
            [_dump(fields[c]) if c in json_cols else fields[c] for c in cols])


def _update_one(conn: sqlite3.Connection, table: str, key: Any, assignments: str, args: list,
                what: str) -> None:
    """UPDATE one row by ``id``; ``KeyError`` when there is no such row."""
    n = conn.execute(f'UPDATE "{table}" SET {assignments} WHERE id=?', [*args, key]).rowcount
    if n != 1:
        raise KeyError(f"{what} {key!r} is missing")


# ── agents (the v5 columns) ─────────────────────────────────────────────────

class agent_cs:  # noqa: N801  (a namespace, as in store.py)
    """The ChemStation status block each agent's heartbeat carries
    (``agents.chemstation``) and when it came (``cs_seen``). The heartbeat's
    own columns are ``ingest_api``'s and are never touched here."""

    @staticmethod
    def record(iid: str, block: Optional[dict], seen: Any, *, db: store.Db = None) -> None:
        seen = _utc(seen)
        with store._writing(db) as conn:
            conn.execute("INSERT INTO agents(instrument_id, chemstation, cs_seen) VALUES (?, ?, ?) "
                         "ON CONFLICT(instrument_id) DO UPDATE SET "
                         "chemstation=excluded.chemstation, cs_seen=excluded.cs_seen",
                         (iid, _dump(block), seen))

    @staticmethod
    def get(iid: str, *, db: store.Db = None) -> tuple[Optional[dict], Optional[str]]:
        """``(block, cs_seen)``; ``(None, None)`` when the agent never sent one."""
        with store.connection(db) as conn:
            r = conn.execute("SELECT chemstation, cs_seen FROM agents WHERE instrument_id=?",
                             (iid,)).fetchone()
        return (None, None) if r is None else (_load(r[0]), r[1])


# ── instruments (the v5 columns) ────────────────────────────────────────────

class cs_instrument:  # noqa: N801
    """The v5 columns of ``instruments``: the bridge settings, the control
    switch, the supervised trial window and QC only. Every write also sets
    ``updated_at`` (as ``store.instruments.upsert`` does)."""

    @staticmethod
    def get(iid: str, *, db: store.Db = None) -> Optional[dict]:
        """The instrument's bridge view; ``settings_saved`` is False while
        ``cs_settings`` was never saved (``settings`` is then the defaults)."""
        import cs_settings  # on use: it imports distill (numpy, netCDF4)
        with store.connection(db) as conn:
            r = store._row(conn.execute("SELECT * FROM instruments WHERE id=?", (iid,)).fetchone())
        if r is None:
            return None
        since = r["qc_only_since"]
        return {
            "id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]),
            "lem_machine_uid": r["lem_machine_uid"],
            "settings": cs_settings.from_row(r["cs_settings"]),
            "settings_saved": r["cs_settings"] is not None,
            "control_enabled": bool(r["cs_control_enabled"]),
            "trial_until": r["cs_trial_until"], "trial_by": r["cs_trial_by"],
            "qc_only": None if since is None else {
                "since": since, "by": r["qc_only_by"], "reason": r["qc_only_reason"]},
            "qc_only_ended_at": r["qc_only_ended_at"],
        }

    @staticmethod
    def set_settings(iid: str, settings: dict, *, db: store.Db = None) -> None:
        """Store ``cs_settings.clean(settings)`` as JSON (sorted keys).
        ``settings`` is the whole settings dict: merge a partial change into
        ``get(...)["settings"]`` first. ``clean``'s ``CsSettingsError`` is
        raised before anything is written."""
        import cs_settings  # on use: it imports distill (numpy, netCDF4)
        text = json.dumps(cs_settings.clean(settings), sort_keys=True)
        with store._writing(db) as conn:
            _update_one(conn, "instruments", iid, "cs_settings=?, updated_at=?",
                        [text, store.now_iso()], "instrument")

    @staticmethod
    def set_control(iid: str, on: bool, *, db: store.Db = None) -> None:
        """The hub-side control switch (``cs_control_enabled`` 1/0)."""
        with store._writing(db) as conn:
            _update_one(conn, "instruments", iid, "cs_control_enabled=?, updated_at=?",
                        [1 if on else 0, store.now_iso()], "instrument")

    @staticmethod
    def set_trial(iid: str, until: Any, by: Optional[str], *, db: store.Db = None) -> None:
        """Open the supervised trial window until ``until`` (UTC) by ``by``;
        ``until=None`` closes it (both columns NULL: "NULL when none")."""
        until = _utc(until)
        with store._writing(db) as conn:
            _update_one(conn, "instruments", iid,
                        "cs_trial_until=?, cs_trial_by=?, updated_at=?",
                        [until, by if until is not None else None, store.now_iso()], "instrument")

    @staticmethod
    def start_qc_only(iid: str, *, by: str, reason: str, at: Any, db: store.Db = None) -> bool:
        """Turn QC only on; ``False`` (nothing written) when it is already on."""
        at = _utc(at)
        with store._writing(db) as conn:
            n = conn.execute("UPDATE instruments SET qc_only_since=?, qc_only_by=?, "
                             "qc_only_reason=?, updated_at=? WHERE id=? AND qc_only_since IS NULL",
                             (at, by, reason, store.now_iso(), iid)).rowcount
            if n:
                return True
            _require_instrument(conn, iid)
            return False

    @staticmethod
    def end_qc_only(iid: str, *, at: Any, db: store.Db = None) -> bool:
        """Turn QC only off (``qc_only_since``/``_by``/``_reason`` NULL,
        ``qc_only_ended_at`` = ``at``); ``False`` (nothing written) when it is off."""
        at = _utc(at)
        with store._writing(db) as conn:
            n = conn.execute("UPDATE instruments SET qc_only_since=NULL, qc_only_by=NULL, "
                             "qc_only_reason=NULL, qc_only_ended_at=?, updated_at=? "
                             "WHERE id=? AND qc_only_since IS NOT NULL",
                             (at, store.now_iso(), iid)).rowcount
            if n:
                return True
            _require_instrument(conn, iid)
            return False


# ── sequences ───────────────────────────────────────────────────────────────

_SEQ_FIELDS = frozenset({"state", "method", "created_by", "updated_at", "started_at", "ended_at",
                         "paused_at", "paused_by", "pause_reason", "qc_only_carrier",
                         "first_ask_at", "lease_expires_at"})


class sequences:  # noqa: N801
    """Sequences (``SEQ_STATES``). At most one ``draft`` and one ``ACTIVE``
    sequence per instrument (partial unique indexes: ``IntegrityError``)."""

    @staticmethod
    def create(iid: str, *, state: str, by: Optional[str], method: Optional[str],
               carrier: bool = False, at: Any, db: store.Db = None) -> int:
        _check(state, SEQ_STATES, "sequence state")
        at = _utc(at)
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            cur = conn.execute(
                "INSERT INTO sequences(instrument_id, state, method, created_by, created_at, "
                "updated_at, qc_only_carrier) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (iid, state, method, by, at, at, 1 if carrier else 0))
            return int(cur.lastrowid)

    @staticmethod
    def get(seq_id: int, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute("SELECT * FROM sequences WHERE id=?",
                                           (seq_id,)).fetchone())

    @staticmethod
    def draft_for(iid: str, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute(
                "SELECT * FROM sequences WHERE instrument_id=? AND state='draft'",
                (iid,)).fetchone())

    @staticmethod
    def active_for(iid: str, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute(
                f"SELECT * FROM sequences WHERE instrument_id=? AND state IN {_ACTIVE_SQL} "
                "ORDER BY id DESC LIMIT 1", (iid,)).fetchone())

    @staticmethod
    def list_for(iid: str, *, states: Optional[Sequence[str]] = None, limit: int = 20,
                 db: store.Db = None) -> list[dict]:
        """Newest first. ``states`` (each one of ``SEQ_STATES``) filters; None = all."""
        sql, args = "SELECT * FROM sequences WHERE instrument_id=?", [iid]
        if states is not None:
            states = list(states)
            for s in states:
                _check(s, SEQ_STATES, "sequence state")
            if not states:
                return []
            sql += f" AND state IN ({store._in(states)})"
            args += states
        with store.connection(db) as conn:
            return store._rows(conn.execute(sql + " ORDER BY id DESC LIMIT ?",
                                            [*args, _limit(limit, 500)]))

    @staticmethod
    def update(seq_id: int, *, db: store.Db = None, **fields: Any) -> None:
        """Set columns (any but ``id``, ``instrument_id``, ``created_at``);
        ``updated_at`` is now unless given. Nothing given: nothing written."""
        if not fields:
            return
        if "state" in fields:
            _check(fields["state"], SEQ_STATES, "sequence state")
        _stamp(fields)
        fields.setdefault("updated_at", store.now_iso())
        sets, args = _assignments(fields, _SEQ_FIELDS, (), "sequence")
        with store._writing(db) as conn:
            _update_one(conn, "sequences", seq_id, sets, args, "sequence")

    @staticmethod
    def delete_draft(seq_id: int, *, db: store.Db = None) -> bool:
        """Delete a ``draft`` and its runs; ``False`` (nothing deleted) for any
        other state or an unknown id."""
        with store._writing(db) as conn:
            r = conn.execute("SELECT state FROM sequences WHERE id=?", (seq_id,)).fetchone()
            if r is None or r[0] != "draft":
                return False
            conn.execute("DELETE FROM sequence_runs WHERE sequence_id=?", (seq_id,))
            conn.execute("DELETE FROM sequences WHERE id=?", (seq_id,))
            return True


# ── sequence runs ───────────────────────────────────────────────────────────

_RUN_FIELDS = frozenset({"position", "vial", "vial_pinned", "name", "kind", "method", "attempt",
                         "data_file", "state", "state_detail", "batch_id", "added_in_qc_only",
                         "started_at", "ended_at", "sample_id", "resolution", "resolved_by",
                         "note", "leased_at", "offline", "updated_at"})
_RUN_INSERT = ("INSERT INTO sequence_runs(sequence_id, position, vial, vial_pinned, name, kind, "
               "method, batch_id, added_in_qc_only, note, updated_at) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")


def _run_values(seq_id: int, position: int, row: dict, now: str) -> tuple:
    bad = set(row) - RUN_ROW_KEYS
    if bad:
        raise ValueError(f"unknown run fields: {sorted(bad)}")
    if row.get("kind") is not None:
        _check(row["kind"], RUN_KINDS, "run kind")
    return (seq_id, position, row.get("vial"), 1 if row.get("vial_pinned") else 0,
            row.get("name"), row.get("kind"), row.get("method"), row.get("batch_id"),
            1 if row.get("added_in_qc_only") else 0, row.get("note"), now)


def _require_sequence(conn: sqlite3.Connection, seq_id: int) -> str:
    """The sequence's state; ``KeyError`` when there is no such sequence."""
    r = conn.execute("SELECT state FROM sequences WHERE id=?", (seq_id,)).fetchone()
    if r is None:
        raise KeyError(f"sequence {seq_id!r} is missing")
    return r[0]


# v9.5.1: how the agent says a run was stopped before its end (seqrunner: the hub's
# abort; logrules.ABORT_PERSON / ABORT_INSTRUMENT)
STOPPED_DETAILS = ("aborted", "A run was stopped at the PC", "A run was stopped by an instrument error",
                   # the review of 32cb3c6
                   "ChemStation's sequence stopped during the run", "ChemStation closed during the run")


def stopped_run_why(run: Optional[dict]) -> Optional[str]:
    """Why ``run`` is a stopped run (failed, with one of ``STOPPED_DETAILS``), else None."""
    detail = str((run or {}).get("state_detail") or "")
    if (run or {}).get("state") in ("failed", "unknown") and detail.startswith(STOPPED_DETAILS):
        return "a stopped run (%s): never a blank or a result" % detail
    return None


class runs:  # noqa: N801
    """A sequence's runs (``RUN_STATES``), ordered by ``position``. A row given
    to ``replace_all``/``insert`` carries only ``RUN_ROW_KEYS`` (``name`` and
    ``kind`` required: ``IntegrityError`` without them); new runs are
    ``waiting``, attempt 0. Removed runs keep their row and position."""

    @staticmethod
    def list_for(seq_id: int, *, db: store.Db = None) -> list[dict]:
        with store.connection(db) as conn:
            return store._rows(conn.execute(
                "SELECT * FROM sequence_runs WHERE sequence_id=? ORDER BY position, id",
                (seq_id,)))

    @staticmethod
    def get(run_id: int, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute("SELECT * FROM sequence_runs WHERE id=?",
                                           (run_id,)).fetchone())

    @staticmethod
    def replace_all(seq_id: int, rows: Sequence[dict], *, db: store.Db = None) -> list[int]:
        """A draft's runs become ``rows`` (positions 1..n); ``ValueError``
        unless the sequence is a draft."""
        now = store.now_iso()
        values = [_run_values(seq_id, i, row, now) for i, row in enumerate(rows, start=1)]
        with store._writing(db) as conn:
            state = _require_sequence(conn, seq_id)
            if state != "draft":
                raise ValueError(f"sequence {seq_id} is {state}, not a draft: "
                                 "its runs are edited one by one")
            conn.execute("DELETE FROM sequence_runs WHERE sequence_id=?", (seq_id,))
            return [int(conn.execute(_RUN_INSERT, v).lastrowid) for v in values]

    @staticmethod
    def update(run_id: int, *, db: store.Db = None, **fields: Any) -> None:
        """Set columns (any but ``id``, ``sequence_id``); ``updated_at`` is now
        unless given. Nothing given: nothing written."""
        if not fields:
            return
        if "state" in fields:
            _check(fields["state"], RUN_STATES, "run state")
        _stamp(fields)
        fields.setdefault("updated_at", store.now_iso())
        sets, args = _assignments(fields, _RUN_FIELDS, (), "run")
        with store._writing(db) as conn:
            _update_one(conn, "sequence_runs", run_id, sets, args, "run")

    @staticmethod
    def used_vials(seq_id: int, *, db: store.Db = None) -> set[int]:
        """The vials of the sequence's runs that are not ``removed``."""
        with store.connection(db) as conn:
            return {r[0] for r in conn.execute(
                "SELECT DISTINCT vial FROM sequence_runs WHERE sequence_id=? "
                "AND state<>'removed' AND vial IS NOT NULL", (seq_id,))}

    @staticmethod
    def by_data_file(data_file: str, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return store._row(conn.execute("SELECT * FROM sequence_runs WHERE data_file=?",
                                           (data_file,)).fetchone())

    @staticmethod
    def insert(seq_id: int, rows: Sequence[dict], *, at_position: int,
               db: store.Db = None) -> list[int]:
        """Insert ``rows`` from ``at_position`` (1-based), moving every run at
        or after it down by ``len(rows)``."""
        if not _whole(at_position) or at_position < 1:
            raise ValueError("at_position must be a whole number from 1")
        now = store.now_iso()
        values = [_run_values(seq_id, at_position + i, row, now) for i, row in enumerate(rows)]
        with store._writing(db) as conn:
            _require_sequence(conn, seq_id)
            if values:
                conn.execute("UPDATE sequence_runs SET position=position+?, updated_at=? "
                             "WHERE sequence_id=? AND position>=?",
                             (len(values), now, seq_id, at_position))
            return [int(conn.execute(_RUN_INSERT, v).lastrowid) for v in values]

    @staticmethod
    def move(seq_id: int, order: Iterable[int], *, db: store.Db = None) -> None:
        """Put the sequence's ``waiting`` runs in ``order`` (each waiting run's
        id once), in the positions the waiting runs hold now; every other run
        keeps its place. ``ValueError`` for any other list."""
        ids = list(order)
        if not all(_whole(i) for i in ids):
            raise ValueError("order must be a list of run ids")
        now = store.now_iso()
        with store._writing(db) as conn:
            _require_sequence(conn, seq_id)
            waiting = conn.execute("SELECT id, position FROM sequence_runs WHERE sequence_id=? "
                                   "AND state='waiting' ORDER BY position, id",
                                   (seq_id,)).fetchall()
            if len(ids) != len(set(ids)) or set(ids) != {r[0] for r in waiting}:
                raise ValueError("order must name every waiting run of the sequence once")
            for (_rid, position), run_id in zip(waiting, ids):
                conn.execute("UPDATE sequence_runs SET position=?, updated_at=? WHERE id=?",
                             (position, now, run_id))

    @staticmethod
    def by_sample(sample_id: int, *, db: store.Db = None) -> Optional[dict]:
        """The run ``sample_id`` is linked to (the newest if two), or None."""
        with store.connection(db) as conn:
            return store._row(conn.execute("SELECT * FROM sequence_runs WHERE sample_id=? "
                                           "ORDER BY id DESC LIMIT 1", (sample_id,)).fetchone())

    @staticmethod
    def link_candidates(iid: str, lab_id: str, *, db: store.Db = None) -> list[dict]:
        """Runs of ``iid``'s sequences named ``lab_id`` (ASCII case-insensitive,
        SQLite NOCASE) that have started, newest start first. The caller checks
        the injection time against each run's start and end."""
        with store.connection(db) as conn:
            return store._rows(conn.execute(
                "SELECT r.* FROM sequence_runs r JOIN sequences s ON s.id = r.sequence_id "
                "WHERE s.instrument_id=? AND r.name = ? COLLATE NOCASE "
                "AND r.started_at IS NOT NULL ORDER BY r.started_at DESC, r.id DESC",
                (iid, lab_id)))


# ── QC verdicts ─────────────────────────────────────────────────────────────

_VERDICT_FIELDS = frozenset({"run_id", "qc_name", "injection_dt", "at", "outcome", "reason",
                             "cuts", "limits", "first", "updated_at"})
_VERDICT_JSON = ("cuts", "limits")


def _verdict_one(db: store.Db, sql: str, args: Sequence[Any]) -> Optional[dict]:
    with store.connection(db) as conn:
        return _decoded(store._row(conn.execute(sql, args).fetchone()), _VERDICT_JSON)


def _verdict_all(db: store.Db, sql: str, args: Sequence[Any]) -> list[dict]:
    with store.connection(db) as conn:
        return [_decoded(r, _VERDICT_JSON) for r in store._rows(conn.execute(sql, args))]


class verdicts:  # noqa: N801
    """QC verdicts, one per (sample, revision). ``first`` = 1 marks the verdict
    of the sample's first final revision: the one the gate uses. Times by
    ``injection_dt`` (instrument clock), compared strictly."""

    @staticmethod
    def add(*, sample_id: int, revision: int, instrument_id: str, run_id: Optional[int],
            qc_name: str, injection_dt: Any, at: Any, outcome: str, reason: Optional[str],
            cuts: Any, limits: Any, first: bool, db: store.Db = None) -> int:
        _check(outcome, VERDICT_OUTCOMES, "verdict outcome")
        values = (sample_id, revision, instrument_id, run_id, qc_name, _local(injection_dt),
                  _utc(at), outcome, reason, _dump(cuts), _dump(limits), 1 if first else 0)
        with store._writing(db) as conn:
            _require_instrument(conn, instrument_id)
            cur = conn.execute(
                "INSERT INTO qc_verdicts(sample_id, revision, instrument_id, run_id, qc_name, "
                "injection_dt, at, outcome, reason, cuts, limits, first) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values)
            return int(cur.lastrowid)

    @staticmethod
    def update(verdict_id: int, *, db: store.Db = None, **fields: Any) -> None:
        """Re-judge in place: set columns (any but ``id``, ``sample_id``,
        ``revision``, ``instrument_id``); ``updated_at`` is now unless given."""
        if not fields:
            return
        if "outcome" in fields:
            _check(fields["outcome"], VERDICT_OUTCOMES, "verdict outcome")
        if "first" in fields:
            fields["first"] = 1 if fields["first"] else 0
        if "injection_dt" in fields:
            fields["injection_dt"] = _local(fields["injection_dt"])
        if "at" in fields:
            fields["at"] = _utc(fields["at"])
        fields.setdefault("updated_at", store.now_iso())
        sets, args = _assignments(fields, _VERDICT_FIELDS, _VERDICT_JSON, "qc_verdicts")
        with store._writing(db) as conn:
            _update_one(conn, "qc_verdicts", verdict_id, sets, args, "verdict")

    @staticmethod
    def first_for_sample(sample_id: int, *, db: store.Db = None) -> Optional[dict]:
        return _verdict_one(db, "SELECT * FROM qc_verdicts WHERE sample_id=? AND first=1 "
                                "ORDER BY revision, id LIMIT 1", (sample_id,))

    @staticmethod
    def first_for_run(run_id: int, *, db: store.Db = None) -> Optional[dict]:
        """The run's newest first verdict (a retried run can have had samples
        before)."""
        return _verdict_one(db, "SELECT * FROM qc_verdicts WHERE run_id=? AND first=1 "
                                "ORDER BY id DESC LIMIT 1", (run_id,))

    @staticmethod
    def for_sample(sample_id: int, *, db: store.Db = None) -> list[dict]:
        """Every revision's verdict, oldest revision first."""
        return _verdict_all(db, "SELECT * FROM qc_verdicts WHERE sample_id=? "
                                "ORDER BY revision, id", (sample_id,))

    @staticmethod
    def latest_first(iid: str, *, since_local: Any = None, db: store.Db = None) -> Optional[dict]:
        """The instrument's first verdict with the newest injection time
        (after ``since_local`` when given); never one without an injection time."""
        sql = ("SELECT * FROM qc_verdicts WHERE instrument_id=? AND first=1 "
               "AND injection_dt IS NOT NULL")
        args: list = [iid]
        if since_local is not None:
            sql += " AND injection_dt > ?"
            args.append(_local(since_local))
        return _verdict_one(db, sql + " ORDER BY injection_dt DESC, id DESC LIMIT 1", args)

    @staticmethod
    def last_pass(iid: str, *, before_local: Any, db: store.Db = None) -> Optional[dict]:
        """The instrument's newest passing first verdict injected before ``before_local``."""
        return _verdict_one(db, "SELECT * FROM qc_verdicts WHERE instrument_id=? AND first=1 "
                                "AND outcome='pass' AND injection_dt < ? "
                                "ORDER BY injection_dt DESC, id DESC LIMIT 1",
                            (iid, _local(before_local)))

    @staticmethod
    def list_for(iid: str, *, limit: int = 20, db: store.Db = None) -> list[dict]:
        """``iid``'s verdicts, newest injection first (JSON columns decoded)."""
        return _verdict_all(db, "SELECT * FROM qc_verdicts WHERE instrument_id=? "
                                "ORDER BY injection_dt DESC, id DESC LIMIT ?",
                            (iid, _limit(limit, 500)))

    @staticmethod
    def no_verdict_in_active(*, db: store.Db = None) -> list[dict]:
        """First ``no-verdict`` verdicts whose run is in a starting, running or
        paused sequence (any instrument): the ones a fresh LEM answer re-judges."""
        return _verdict_all(db, "SELECT v.* FROM qc_verdicts v "
                                "JOIN sequence_runs r ON r.id = v.run_id "
                                "JOIN sequences s ON s.id = r.sequence_id "
                                "WHERE v.first=1 AND v.outcome='no-verdict' "
                                f"AND s.state IN {_ACTIVE_SQL} ORDER BY v.id", ())


# ── control requests ────────────────────────────────────────────────────────

_REQUEST_JSON = ("args", "detail", "status_after")
_REQUEST_FIELDS = frozenset({"state", "expires_at", "delivered_at", "accepted_at",
                             "finished_at", "detail", "error", "status_after"})
_REQUEST_STAMPS = ("expires_at", "delivered_at", "accepted_at", "finished_at")


def _request(conn: sqlite3.Connection, rid: str) -> Optional[dict]:
    return _decoded(store._row(conn.execute("SELECT * FROM cs_requests WHERE id=?",
                                            (rid,)).fetchone()), _REQUEST_JSON)


class requests:  # noqa: N801
    """Control requests (``REQUEST_OPS``, ``REQUEST_STATES``): the hub issues,
    the agent's long-poll takes one (``delivered``) and reports on it."""

    @staticmethod
    def add(*, iid: str, op: str, args: Any, by: Optional[str], at: Any, expires_at: Any,
            db: store.Db = None) -> dict:
        _check(op, REQUEST_OPS, "control op")
        rid = "csr_" + secrets.token_hex(8)
        issued, expires = _utc(at), _utc(expires_at)
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            conn.execute("INSERT INTO cs_requests(id, instrument_id, op, args, state, issued_by, "
                         "issued_at, expires_at) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)",
                         (rid, iid, op, _dump(args), by, issued, expires))
            return _request(conn, rid)

    @staticmethod
    def get(rid: str, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            return _request(conn, rid)

    @staticmethod
    def has_pending(iid: str, *, now: Any, db: store.Db = None) -> bool:
        """Lane H: whether ``iid`` has a ``pending`` request not yet expired (a
        plain read: the long-poll takes the write lock only when this is true)."""
        with store.connection(db) as conn:
            return conn.execute("SELECT 1 FROM cs_requests WHERE instrument_id=? AND "
                                "state='pending' AND expires_at > ? LIMIT 1",
                                (iid, _utc(now))).fetchone() is not None

    @staticmethod
    def take_next(iid: str, *, now: Any, db: store.Db = None) -> Optional[dict]:
        """The instrument's next ``pending`` request not yet expired, marked
        ``delivered`` (``delivered_at`` = ``now``): an ``abort`` first, then the
        oldest. None when there is none."""
        now = _utc(now)
        with store._writing(db) as conn:
            r = conn.execute("SELECT id FROM cs_requests WHERE instrument_id=? AND state='pending' "
                             "AND expires_at > ? ORDER BY CASE WHEN op='abort' THEN 0 ELSE 1 END, "
                             "issued_at, rowid LIMIT 1", (iid, now)).fetchone()
            if r is None:
                return None
            conn.execute("UPDATE cs_requests SET state='delivered', delivered_at=? WHERE id=?",
                         (now, r[0]))
            return _request(conn, r[0])

    @staticmethod
    def update(rid: str, *, db: store.Db = None, **fields: Any) -> None:
        """Set ``state``, its stamps, ``detail``, ``error``, ``status_after``."""
        if not fields:
            return
        if "state" in fields:
            _check(fields["state"], REQUEST_STATES, "request state")
        for c in _REQUEST_STAMPS:
            if fields.get(c) is not None:
                fields[c] = _utc(fields[c])
        sets, args = _assignments(fields, _REQUEST_FIELDS, _REQUEST_JSON, "cs_requests")
        with store._writing(db) as conn:
            _update_one(conn, "cs_requests", rid, sets, args, "request")

    @staticmethod
    def expire(*, now: Any, db: store.Db = None) -> list[dict]:
        """Every ``pending`` or ``delivered`` request at or past ``expires_at``
        (any instrument) becomes ``expired`` (``finished_at`` = ``now``); returns them."""
        now = _utc(now)
        with store._writing(db) as conn:
            ids = [r[0] for r in conn.execute(
                "SELECT id FROM cs_requests WHERE state IN ('pending', 'delivered') "
                "AND expires_at <= ? ORDER BY issued_at, rowid", (now,))]
            for rid in ids:
                conn.execute("UPDATE cs_requests SET state='expired', finished_at=? WHERE id=?",
                             (now, rid))
            return [_request(conn, rid) for rid in ids]

    @staticmethod
    def accepted(*, db: store.Db = None) -> list[dict]:
        """Every ``accepted`` request (any instrument), oldest first (v9.4 round 3:
        the hub ends one the agent took but never finished)."""
        with store.connection(db) as conn:
            ids = [r[0] for r in conn.execute(
                "SELECT id FROM cs_requests WHERE state='accepted' ORDER BY accepted_at, rowid")]
            return [_request(conn, rid) for rid in ids]

    @staticmethod
    def cancel_undelivered(iid: str, *, except_id: str, db: store.Db = None) -> int:
        """An abort supersedes: the instrument's other ``pending`` requests
        become ``cancelled`` (``finished_at`` = now). Returns how many."""
        with store._writing(db) as conn:
            return conn.execute("UPDATE cs_requests SET state='cancelled', finished_at=? "
                                "WHERE instrument_id=? AND state='pending' AND id<>?",
                                (store.now_iso(), iid, except_id)).rowcount

    @staticmethod
    def list_for(iid: str, *, limit: int = 50, db: store.Db = None) -> list[dict]:
        """Newest first."""
        with store.connection(db) as conn:
            return [_decoded(r, _REQUEST_JSON) for r in store._rows(conn.execute(
                "SELECT * FROM cs_requests WHERE instrument_id=? "
                "ORDER BY issued_at DESC, rowid DESC LIMIT ?", (iid, _limit(limit, 500))))]

    @staticmethod
    def last_by_op(iid: str, *, since: Any = None, db: store.Db = None) -> dict[str, dict]:
        """``{op: newest request of that op}`` (issued at or after ``since``)."""
        sql, args = "SELECT * FROM cs_requests WHERE instrument_id=?", [iid]
        if since is not None:
            sql += " AND issued_at >= ?"
            args.append(_utc(since))
        out: dict = {}
        with store.connection(db) as conn:
            for r in store._rows(conn.execute(sql + " ORDER BY issued_at DESC, rowid DESC", args)):
                out.setdefault(r["op"], _decoded(r, _REQUEST_JSON))
        return out


# ── the ChemStation timeline ────────────────────────────────────────────────

_TIMELINE_INSERT = ("INSERT INTO cs_timeline(instrument_id, agent_seq, at, kind, "
                    "from_state, to_state, method, data_file, detail, received_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(instrument_id, agent_seq) DO NOTHING")
_TIMELINE_TEXT = (("from", "from_state"), ("to", "to_state"), ("method", "method"),
                  ("data_file", "data_file"), ("detail", "detail"))


class timeline:  # noqa: N801
    """The agent's ChemStation events, one row per ``(instrument_id, agent_seq)``."""

    @staticmethod
    def add_many(iid: str, events: Sequence[dict], *, received_at: Any,
                 db: store.Db = None) -> int:
        """Store the agent's events (the wire's ``seq, at, kind, from, to,
        method, data_file, detail``; the column names ``agent_seq``,
        ``from_state``, ``to_state`` are read too). A seq already stored for
        ``iid`` is ignored: the first copy stays. Returns the highest seq of
        ``events`` (each one is now stored), or for no events the instrument's
        highest stored seq (0 if none). A malformed event (seq not a whole
        number >= 0; no ``at`` or ``kind``; an aware or unreadable ``at``; a
        text field that is not text) raises ``ValueError`` and nothing is stored."""
        received = _utc(received_at)
        if received is None:
            raise ValueError("received_at is required")
        rows = []
        for i, e in enumerate(events):
            if not isinstance(e, dict):
                raise ValueError(f"event {i} is not an object")
            seq = e["seq"] if "seq" in e else e.get("agent_seq")
            if not _whole(seq) or seq < 0:
                raise ValueError(f"event {i}: seq must be a whole number >= 0")
            kind, at = e.get("kind"), e.get("at")
            if not isinstance(kind, str) or not kind:
                raise ValueError(f"event {i}: kind is required")
            if at is None:
                raise ValueError(f"event {i}: at is required")
            texts = []
            for wire, column in _TIMELINE_TEXT:
                value = e[wire] if wire in e else e.get(column)
                if value is not None and not isinstance(value, str):
                    raise ValueError(f"event {i}: {wire} must be text")
                texts.append(value)
            rows.append((iid, seq, _local(at), kind, *texts, received))
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            conn.executemany(_TIMELINE_INSERT, rows)
            if rows:
                return max(r[1] for r in rows)
            r = conn.execute("SELECT MAX(agent_seq) FROM cs_timeline WHERE instrument_id=?",
                             (iid,)).fetchone()
            return int(r[0] or 0)

    @staticmethod
    def max_seq(iid: str, *, db: store.Db = None) -> int:
        """The highest ``agent_seq`` stored for ``iid``, -1 when none (lane H:
        only events newer than this pause or alert)."""
        with store.connection(db) as conn:
            r = conn.execute("SELECT MAX(agent_seq) FROM cs_timeline WHERE instrument_id=?",
                             (iid,)).fetchone()
        return -1 if r is None or r[0] is None else int(r[0])

    @staticmethod
    def list_for(iid: str, *, since: Any = None, limit: int = 500,
                 db: store.Db = None) -> list[dict]:
        """The newest ``limit`` events at or after ``since`` (instrument clock),
        oldest first."""
        sql, args = "SELECT * FROM cs_timeline WHERE instrument_id=?", [iid]
        if since is not None:
            sql += " AND at >= ?"
            args.append(_local(since))
        with store.connection(db) as conn:
            rows = store._rows(conn.execute(sql + " ORDER BY at DESC, agent_seq DESC LIMIT ?",
                                            [*args, _limit(limit, 5000)]))
        rows.reverse()
        return rows

    @staticmethod
    def stats(iid: str, *, db: store.Db = None) -> dict:
        """``{"days", "runs_started", "runs_ended", "first_at", "last_at"}``:
        days = distinct dates of ``at``; a run start is a ``state`` event into
        ``RUN``, a run end a ``state`` event out of ``RUN`` (ChemStation's
        ACQSTATUS$, any case)."""
        with store.connection(db) as conn:
            r = conn.execute(
                "SELECT COUNT(DISTINCT substr(at, 1, 10)), "
                "SUM(CASE WHEN kind='state' AND upper(to_state)='RUN' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN kind='state' AND upper(from_state)='RUN' THEN 1 ELSE 0 END), "
                "MIN(at), MAX(at) FROM cs_timeline WHERE instrument_id=?", (iid,)).fetchone()
        return {"days": int(r[0] or 0), "runs_started": int(r[1] or 0),
                "runs_ended": int(r[2] or 0), "first_at": r[3], "last_at": r[4]}

    @staticmethod
    def prune(*, older_than: Any, db: store.Db = None) -> int:
        """Delete events the hub received before ``older_than`` (UTC); returns how many."""
        cutoff = _utc(older_than)
        with store._writing(db) as conn:
            return conn.execute("DELETE FROM cs_timeline WHERE received_at < ?",
                                (cutoff,)).rowcount


# ── the PC's method list and the manual setup ticks ─────────────────────────

class inventory:  # noqa: N801
    """The method names on the GC PC, replaced whole by each upload."""

    @staticmethod
    def replace(iid: str, names: Iterable[str], *, seen_at: Any, db: store.Db = None) -> None:
        seen = _utc(seen_at)
        if seen is None:
            raise ValueError("seen_at is required")
        if isinstance(names, (str, bytes)):
            raise ValueError("names must be a list of method names, not one string")
        listed = list(names)
        if not all(isinstance(n, str) and n for n in listed):
            raise ValueError("method names must be non-empty text")
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            conn.execute("DELETE FROM cs_inventory WHERE instrument_id=?", (iid,))
            conn.executemany("INSERT INTO cs_inventory(instrument_id, name, seen_at) "
                             "VALUES (?, ?, ?) ON CONFLICT(instrument_id, name) DO NOTHING", [(iid, n, seen) for n in listed])

    @staticmethod
    def names(iid: str, *, db: store.Db = None) -> set[str]:
        with store.connection(db) as conn:
            return {r[0] for r in conn.execute(
                "SELECT name FROM cs_inventory WHERE instrument_id=?", (iid,))}


class checklist:  # noqa: N801
    """The run setup items a person ticks (spec §14: 7 and 9). A ticked item
    has a row; unticking deletes it."""

    @staticmethod
    def set(iid: str, item: int, *, done: bool, by: Optional[str], at: Any,
            note: Optional[str] = None, db: store.Db = None) -> None:
        if not _whole(item) or item < 1:
            raise ValueError("item must be a whole number from 1")
        at = _utc(at)
        with store._writing(db) as conn:
            _require_instrument(conn, iid)
            if done:
                conn.execute("INSERT INTO cs_checklist(instrument_id, item, done_by, done_at, note) "
                             "VALUES (?, ?, ?, ?, ?) ON CONFLICT(instrument_id, item) DO UPDATE "
                             "SET done_by=excluded.done_by, done_at=excluded.done_at, "
                             "note=excluded.note", (iid, item, by, at, note))
            else:
                conn.execute("DELETE FROM cs_checklist WHERE instrument_id=? AND item=?",
                             (iid, item))

    @staticmethod
    def get(iid: str, *, db: store.Db = None) -> dict[int, dict]:
        """``{item: {"done_by", "done_at", "note"}}`` for the ticked items."""
        with store.connection(db) as conn:
            return {r[0]: {"done_by": r[1], "done_at": r[2], "note": r[3]}
                    for r in conn.execute("SELECT item, done_by, done_at, note FROM cs_checklist "
                                          "WHERE instrument_id=? ORDER BY item", (iid,))}


# ── the alert outbox ────────────────────────────────────────────────────────

def _devices_sql(assignments: str, args: list, devices: Optional[dict]) -> tuple:
    if devices is None:
        return assignments, args
    return assignments + ", devices=?", [*args, json.dumps(devices, sort_keys=True)]


class outbox:  # noqa: N801
    """Alerts waiting to be sent (``OUTBOX_STATES``; by Web Push since v9.3).
    ``tries`` counts failed attempts: ``retry`` and ``failed`` add one, ``sent``
    does not. ``devices`` (schema v6) is each device's outcome for the alert,
    ``{"<subscription id>": "sent"|"retry"|"gone"|"failed"}``, written by
    ``sent``/``retry``/``failed`` when given (``alerts.Sender``)."""

    @staticmethod
    def devices(row: dict) -> Optional[dict]:
        """A row's ``devices`` (None before its first try, or unreadable)."""
        try:
            val = json.loads(row.get("devices") or "null")
        except (TypeError, ValueError):
            return None
        return val if isinstance(val, dict) else None

    @staticmethod
    def add(*, at: Any, iid: Optional[str], event: str, title: str, body: str, priority: str,
            click: Optional[str], dedupe_key: Optional[str] = None,
            db: store.Db = None) -> Optional[int]:
        """Queue an alert, due at once; None (nothing written) when
        ``dedupe_key`` was used before. Decided by the INSERT's own
        ON CONFLICT on that key alone: a NULL title or body still raises, never vanishes."""
        at = _utc(at)
        with store._writing(db) as conn:
            if iid is not None:
                _require_instrument(conn, iid)
            cur = conn.execute(
                "INSERT INTO alert_outbox(at, instrument_id, event, title, body, priority, click, "
                "dedupe_key, state, tries, next_try_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?) "
                "ON CONFLICT(dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING",
                (at, iid, event, title, body, priority, click, dedupe_key, at))
            return int(cur.lastrowid) if cur.rowcount else None

    @staticmethod
    def newest_at(*, key_prefix: str, exclude_error: Optional[str] = None,
                  db: store.Db = None) -> Optional[str]:
        """Lane H: the newest ``at`` of an alert whose ``dedupe_key`` starts with
        ``key_prefix`` (any state; optionally skipping rows whose ``error`` matches
        ``exclude_error``), or None."""
        sql = "SELECT MAX(at) FROM alert_outbox WHERE dedupe_key IS NOT NULL AND substr(dedupe_key, 1, ?) = ?"
        args: list[Any] = [len(key_prefix), key_prefix]
        if exclude_error is not None:
            sql += " AND COALESCE(error, '') != ?"
            args.append(exclude_error)
        with store.connection(db) as conn:
            r = conn.execute(sql, args).fetchone()
        return r[0] if r else None

    @staticmethod
    def newest(*, key_prefix: str, db: store.Db = None) -> Optional[dict]:
        """Lane W: ``{event, at}`` of the newest alert whose ``dedupe_key``
        starts with ``key_prefix`` (any state), or None."""
        with store.connection(db) as conn:
            r = conn.execute("SELECT event, at FROM alert_outbox WHERE dedupe_key IS NOT NULL "
                             "AND substr(dedupe_key, 1, ?) = ? ORDER BY at DESC, id DESC LIMIT 1",
                             (len(key_prefix), key_prefix)).fetchone()
        return {"event": r[0], "at": r[1]} if r else None

    @staticmethod
    def due(*, now: Any, limit: int = 20, db: store.Db = None) -> list[dict]:
        """``pending`` alerts whose ``next_try_at`` is at or before ``now``, soonest first."""
        with store.connection(db) as conn:
            return store._rows(conn.execute(
                "SELECT * FROM alert_outbox WHERE state='pending' AND next_try_at <= ? "
                "ORDER BY next_try_at, id LIMIT ?", (_utc(now), _limit(limit, 500))))

    @staticmethod
    def set_devices(alert_id: int, devices: dict, *, db: store.Db = None) -> None:
        """Save the devices' outcomes alone (mid-row, after each delivery)."""
        with store._writing(db) as conn:
            _update_one(conn, "alert_outbox", alert_id, "devices=?",
                        [json.dumps(devices, sort_keys=True)], "alert")

    @staticmethod
    def sent(alert_id: int, *, at: Any, devices: Optional[dict] = None,
             db: store.Db = None) -> None:
        at = _utc(at)
        with store._writing(db) as conn:
            _update_one(conn, "alert_outbox", alert_id,
                        *_devices_sql("state='sent', sent_at=?", [at], devices), "alert")

    @staticmethod
    def retry(alert_id: int, *, next_try_at: Any, error: str, devices: Optional[dict] = None,
              db: store.Db = None) -> None:
        nxt = _utc(next_try_at)
        with store._writing(db) as conn:
            _update_one(conn, "alert_outbox", alert_id,
                        *_devices_sql("tries=tries+1, next_try_at=?, error=?", [nxt, error],
                                      devices), "alert")

    @staticmethod
    def failed(alert_id: int, *, error: str, devices: Optional[dict] = None,
               db: store.Db = None) -> None:
        with store._writing(db) as conn:
            _update_one(conn, "alert_outbox", alert_id,
                        *_devices_sql("state='failed', tries=tries+1, error=?", [error], devices),
                        "alert")


# ── LEM-down vetting (lane W, spec D19, §23) ────────────────────────────────

class vetting:  # noqa: N801
    """The vetting columns of ``instruments`` (on since, by, why, last ended)
    and ``samples`` (held, approved), and ``vetting_approvals`` (the audit:
    one row per approval; ``sample_ids`` JSON). The rules are ``vetting.py``."""

    @staticmethod
    def get(iid: str, *, db: store.Db = None) -> Optional[dict]:
        """``{on, since, by, reason, ended_at}``, or None for an unknown instrument."""
        with store.connection(db) as conn:
            r = conn.execute("SELECT vetting_since, vetting_by, vetting_reason, vetting_ended_at "
                             "FROM instruments WHERE id=?", (iid,)).fetchone()
        if r is None:
            return None
        return {"on": r[0] is not None, "since": r[0], "by": r[1], "reason": r[2],
                "ended_at": r[3]}

    @staticmethod
    def on_ids(*, db: store.Db = None) -> set[str]:
        """The instruments with vetting on."""
        with store.connection(db) as conn:
            return {r[0] for r in conn.execute(
                "SELECT id FROM instruments WHERE vetting_since IS NOT NULL")}

    @staticmethod
    def turn_on(iid: str, *, since: Any, by: str, reason: str, db: store.Db = None) -> bool:
        """On since ``since`` (UTC); ``False`` (nothing written) when already on."""
        since = _utc(since)
        with store._writing(db) as conn:
            n = conn.execute("UPDATE instruments SET vetting_since=?, vetting_by=?, "
                             "vetting_reason=?, updated_at=? WHERE id=? AND vetting_since IS NULL",
                             (since, by, reason, store.now_iso(), iid)).rowcount
            if n:
                return True
            _require_instrument(conn, iid)
            return False

    @staticmethod
    def turn_off(iid: str, *, at: Any, db: store.Db = None) -> bool:
        """Off (since/by/reason NULL, ``vetting_ended_at`` = ``at``); ``False`` when off."""
        at = _utc(at)
        with store._writing(db) as conn:
            n = conn.execute("UPDATE instruments SET vetting_since=NULL, vetting_by=NULL, "
                             "vetting_reason=NULL, vetting_ended_at=?, updated_at=? "
                             "WHERE id=? AND vetting_since IS NOT NULL",
                             (at, store.now_iso(), iid)).rowcount
            if n:
                return True
            _require_instrument(conn, iid)
            return False

    @staticmethod
    def hold(sample_id: int, *, db: sqlite3.Connection) -> None:
        """Hold one sample for approval. Only inside the caller's ``write_txn``
        (the transaction that makes it final: spec §23)."""
        store._require_txn(db, "cs_store.vetting.hold")
        if db.execute("UPDATE samples SET vetting_hold=1 WHERE id=?", (sample_id,)).rowcount != 1:
            raise KeyError(f"sample {sample_id!r} is missing")

    @staticmethod
    def rehold(sample_id: int, *, db: sqlite3.Connection) -> bool:
        """Take an approved sample's approval back (``vetted_at``/``_by``/
        ``vetting_approval_id`` NULL; the ``vetting_approvals`` row stays as
        history), inside the caller's ``write_txn``. True when it had one."""
        store._require_txn(db, "cs_store.vetting.rehold")
        return db.execute("UPDATE samples SET vetted_at=NULL, vetted_by=NULL, "
                          "vetting_approval_id=NULL WHERE id=? AND vetting_hold=1 "
                          "AND vetted_at IS NOT NULL", (sample_id,)).rowcount == 1

    @staticmethod
    def busy(sample_ids: Sequence[int], *, db: store.Db = None) -> set[int]:
        """The samples with a job queued or running (being processed again)."""
        ids = [int(i) for i in sample_ids]
        if not ids:
            return set()
        marks = ", ".join("?" for _ in ids)
        with store.connection(db) as conn:
            return {r[0] for r in conn.execute(
                f"SELECT DISTINCT sample_id FROM jobs WHERE sample_id IN ({marks}) "
                "AND state IN ('queued', 'running')", ids)}

    @staticmethod
    def waiting(iid: str, *, db: store.Db = None) -> list[dict]:
        """The instrument's held, unapproved samples, in injection order."""
        with store.connection(db) as conn:
            return store._rows(conn.execute(
                "SELECT * FROM samples WHERE instrument_id=? AND vetting_hold=1 "
                "AND vetted_at IS NULL ORDER BY injection_dt, id", (iid,)))

    @staticmethod
    def waiting_counts(*, db: store.Db = None) -> dict[str, int]:
        """``{instrument_id: held unapproved samples}`` (only instruments with any)."""
        with store.connection(db) as conn:
            return {r[0]: r[1] for r in conn.execute(
                "SELECT instrument_id, COUNT(*) FROM samples WHERE vetting_hold=1 "
                "AND vetted_at IS NULL GROUP BY instrument_id")}

    @staticmethod
    def qc_candidates(iid: str, names: Iterable[str], *, upto: str, after: Optional[str] = None,
                      newest: Optional[int] = None, db: store.Db = None) -> list[dict]:
        """The instrument's samples that may be QC runs, injected at or before
        ``upto`` (and after ``after``; naive local), oldest first (with
        ``newest``, only that many of the newest): those with a verdict, those
        linked to a ``qc`` run, and those whose Lab ID is one of ``names``
        (ASCII case-insensitive); never a sample linked to a run of another
        kind. Each row adds ``run_kind`` (``qc`` or None) and ``sequence_id``."""
        names = sorted({n.strip() for n in names if isinstance(n, str) and n.strip()})
        marks = ", ".join("?" for _ in names)
        by_name = f" OR s.lab_id COLLATE NOCASE IN ({marks})" if names else ""
        where, args = "s.instrument_id=? AND s.injection_dt <= ?", [iid, upto]
        if after is not None:
            where += " AND s.injection_dt > ?"
            args.append(after)
        with store.connection(db) as conn:
            return store._rows(conn.execute(
                "SELECT s.id, s.lab_id, s.injection_dt, s.status, s.current_revision, s.is_blank, "
                "s.vetting_hold, s.vetted_at, "
                "(SELECT r.kind FROM sequence_runs r WHERE r.sample_id=s.id "
                " ORDER BY r.id DESC LIMIT 1) AS run_kind, "
                "(SELECT r.sequence_id FROM sequence_runs r WHERE r.sample_id=s.id "
                " ORDER BY r.id DESC LIMIT 1) AS sequence_id "
                f"FROM samples s WHERE {where} AND COALESCE((SELECT r.kind FROM sequence_runs r "
                "WHERE r.sample_id=s.id ORDER BY r.id DESC LIMIT 1), 'qc') = 'qc' AND ("
                "EXISTS (SELECT 1 FROM qc_verdicts v WHERE v.sample_id=s.id) "
                "OR EXISTS (SELECT 1 FROM sequence_runs r WHERE r.sample_id=s.id AND r.kind='qc')"
                f"{by_name}) ORDER BY s.injection_dt DESC, s.id DESC LIMIT ?",
                [*args, *names, newest if newest is not None else -1]))[::-1]

    @staticmethod
    def qc_names(iid: str, *, db: store.Db = None) -> set[str]:
        """Every QC name the hub has judged on this instrument (casefolded)."""
        with store.connection(db) as conn:
            return {str(r[0]).strip().casefold() for r in conn.execute(
                "SELECT DISTINCT qc_name FROM qc_verdicts WHERE instrument_id=?", (iid,))}

    @staticmethod
    def run_links(sample_ids: Sequence[int], *, db: store.Db = None) -> dict[int, dict]:
        """``{sample_id: {kind, sequence_id}}`` of the run each sample is linked
        to (the newest if two), in one query."""
        ids = sorted({int(i) for i in sample_ids})
        if not ids:
            return {}
        marks = ", ".join("?" for _ in ids)
        out: dict = {}
        with store.connection(db) as conn:
            for r in conn.execute(f"SELECT sample_id, kind, sequence_id FROM sequence_runs "
                                  f"WHERE sample_id IN ({marks}) ORDER BY id", ids):
                out[r[0]] = {"kind": r[1], "sequence_id": r[2]}    # the newest wins
        return out

    @staticmethod
    def flags_for(sample_ids: Sequence[int], *, db: store.Db = None) -> dict[int, Any]:
        """``{sample_id: flags}`` (``sample_cache.flags``, decoded) in one query."""
        ids = sorted({int(i) for i in sample_ids})
        if not ids:
            return {}
        marks = ", ".join("?" for _ in ids)
        with store.connection(db) as conn:
            return {r[0]: _load(r[1]) for r in conn.execute(
                f"SELECT sample_id, flags FROM sample_cache WHERE sample_id IN ({marks})", ids)}

    @staticmethod
    def sent_since(iid: str, *, since_local: str, limit: int = 200,
                   db: store.Db = None) -> tuple[int, list[dict]]:
        """``(total, samples)``: the instrument's samples injected at or after
        ``since_local`` that are not held and have an export row (they went
        out), the newest ``limit`` of them, newest first."""
        sql = ("FROM samples s WHERE s.instrument_id=? AND s.injection_dt >= ? "
               "AND s.vetting_hold=0 AND EXISTS (SELECT 1 FROM export_rows e "
               "WHERE e.sample_id=s.id)")
        with store.connection(db) as conn:
            total = conn.execute(f"SELECT COUNT(*) {sql}", (iid, since_local)).fetchone()[0]
            rows = store._rows(conn.execute(
                f"SELECT s.id, s.lab_id, s.injection_dt, s.status {sql} "
                "ORDER BY s.injection_dt DESC, s.id DESC LIMIT ?",
                (iid, since_local, _limit(limit, 1000))))
        return total, rows

    @staticmethod
    def mark_vetted(sample_ids: Sequence[int], *, at: Any, by: str, approval_id: int,
                    db: sqlite3.Connection) -> int:
        """Approve held, unapproved samples (inside the caller's ``write_txn``);
        how many changed. A sample already approved or not held is untouched."""
        store._require_txn(db, "cs_store.vetting.mark_vetted")
        at = _utc(at)
        n = 0
        for sid in sample_ids:
            n += db.execute("UPDATE samples SET vetted_at=?, vetted_by=?, vetting_approval_id=? "
                            "WHERE id=? AND vetting_hold=1 AND vetted_at IS NULL",
                            (at, by, approval_id, sid)).rowcount
        return n

    @staticmethod
    def add_approval(*, iid: str, at: Any, by: str, comment: str, sample_ids: Sequence[int],
                     qc_sample_id: Optional[int], qc_outcome: Optional[str],
                     qc_overridden: bool, db: store.Db = None) -> int:
        with store._writing(db) as conn:
            return conn.execute(
                "INSERT INTO vetting_approvals(instrument_id, approved_at, approved_by, comment, "
                "sample_ids, qc_sample_id, qc_outcome, qc_overridden) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (iid, _utc(at), by, comment, json.dumps([int(i) for i in sample_ids]),
                 qc_sample_id, qc_outcome, 1 if qc_overridden else 0)).lastrowid

    @staticmethod
    def approval(approval_id: int, *, db: store.Db = None) -> Optional[dict]:
        with store.connection(db) as conn:
            r = store._row(conn.execute("SELECT * FROM vetting_approvals WHERE id=?",
                                        (approval_id,)).fetchone())
        return _decoded(r, ("sample_ids",))
