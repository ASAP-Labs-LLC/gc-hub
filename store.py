"""store.py: the hub's SQLite store (phase 2; schema v2 since phase 4).

SQLite is the source of truth (spec D6). This module owns the schema, its
additive migrations, short-lived connections, and small typed helpers. It is
stdlib-only apart from ``paths`` and has no import-time side effects.

API summary
===========

Every helper takes a keyword-only ``db`` argument, which is one of:

* ``None``: the default database, ``paths.data_dir()/gc.db`` (``RuntimeError``
  if ``GC_DATA_DIR`` is unset);
* a path (``str``/``Path``): a short-lived connection is opened for this one
  call and closed again; writes run in their own ``BEGIN IMMEDIATE``;
* an open ``sqlite3.Connection``: used as is and never closed. Inside
  ``write_txn(conn)`` the write joins that transaction; otherwise it gets its
  own ``BEGIN IMMEDIATE``.

**Inside ``write_txn(conn)`` always pass ``db=conn``.** Opening any new
connection on a thread that holds a write transaction raises
``RuntimeError("... pass db=conn inside write_txn")`` at once: a second
connection would either wait ``busy_timeout`` for the lock its own thread
holds, or read the pre-transaction state. **Never call network, corrections
or other slow code inside ``write_txn``**; compute first, then write.

Connections and transactions::

    open_db(path=None, *, create=False, readonly=False) -> sqlite3.Connection
        # WAL, busy_timeout=10000, synchronous=NORMAL, foreign_keys=ON, row_factory=Row,
        # autocommit (isolation_level=None). The file must exist unless create=True
        # (only migrate creates it).
    connection(db=None)                   # context manager: open_db + close
    write_txn(conn)                       # BEGIN IMMEDIATE ... COMMIT; ROLLBACK on exception
                                          # or COMMIT failure; nested = SAVEPOINT
    migrate(path=None) -> int             # creates/upgrades; additive; PRAGMA user_version
    backup_nightly(path=None, keep=14, *, settings_path=None, now=None) -> Path
    default_db_path() -> Path
    now_iso() -> str                      # UTC 'YYYY-MM-DDTHH:MM:SS.ffffff+00:00'
    local_dt(value) -> str                # naive local 'YYYY-MM-DD HH:MM:SS' (injection_dt form)
    is_backfill(live_since, injection_dt) -> bool
    GATE_SQL                              # "status='final' AND (backfill=0 OR released_at IS NOT NULL)
                                          #  AND (vetting_hold=0 OR vetted_at IS NOT NULL)"

Samples and revisions::

    samples.insert_received(instrument_id, lab_id, injection_dt, injection_dt_source, *,
        cdf_sha256, cdf_path, method_name=None, source_name=None, is_blank=0, backfill=0,
        status='received', legacy_injection_dt=None, time_corrected=0,
        legacy_unverified=0, received_at=None, time_unverifiable=0, db=None) -> int (sample id)
    samples.get(sample_id, *, db) -> dict | None
    samples.find_by_sha(sha256, *, db) -> dict | None          # across ALL instruments
    samples.find_by_key(instrument_id, lab_id, injection_dt, *, db) -> dict | None
    samples.find_by_legacy(instrument_id, lab_id, dt, *, db) -> list[dict]
        # injection_dt = dt OR legacy_injection_dt = dt; legacy matches first
    samples.latest_blank(instrument_id, at, method_names, *, exclude_sample_id=None, db) -> dict | None
        # same-time ties: highest cdf_sha256 (content, not arrival)
    samples.is_gated(sample_id, *, db) -> bool                 # the export/QBench gate
    samples.methods_seen(instrument_id, *, db) -> list[{method_name, count, first_seen, last_seen}]
    samples.set_status(sample_id, status, *, error=None, db)   # error cleared unless given
    samples.update(sample_id, *, db, **fields)                 # whitelisted columns only
    samples.search(q=None, instrument=None, date_from=None, date_to=None, status=None,
                   limit=100, offset=0, *, method_name=None, backfill=None,
                   time_unverifiable=None, db) -> list[dict]
    samples.count(<same filters>, *, db) -> int
    add_revision(conn, sample_id, results, *, reason, by=None, d86_uncorrected=None,
                 calibration_used=None, blank_used=None, corrections_used=None,
                 best_fit=None, fit_score=None, flags=None, processed_at=None, notes=None,
                 cdf_sha256=<sample's>, cdf_path=<sample's>,        # the CDF that produced it
                 blank_cdf_sha256=<blank's>, blank_cdf_path=<blank's>) -> int   # the blank file subtracted
                 # MUST run inside write_txn(conn); bumps samples.current_revision
    get_revision(sample_id, revision=None, *, db) -> dict | None   # None = current
    list_revisions(sample_id, *, db) -> list[dict]                 # ascending

Instruments and corrections (D4b)::

    instruments.get(instrument_id, *, db) -> dict | None
    instruments.list(enabled_only=False, *, db) -> list[dict]      # ordered by id
    instruments.upsert(fields: dict, *, db) -> dict                 # 'id' required; partial update
    corrections.read(instrument_id, *, db) -> {values, updated_at, updated_by} | None
    corrections.set_all(conn, instrument_id, values, *, by, reason) -> int (cuts changed)
    corrections.audit(instrument_id, limit=100, *, db) -> list[dict]   # newest first
    instrument_events.add(db, instrument_id, kind, *, by, detail=None, at=None) -> int  # v4
    instrument_events.list(instrument_id=None, limit=100, *, db) -> list[dict]  # newest first
    instrument_events.latest_by_kind(instrument_id, *, db) -> {kind: event}

Exports (the ledger; file writing is exports.py)::

    export_rows.append_pending(conn, instrument_id, sample_id, revision, line) -> int (seq)
    export_rows.pending_hub_appends(instrument_id, *, db) -> list[dict]   # seq ascending
    export_rows.mark_hub_appended(seq | [seq, ...], *, at=None, db)
    export_rows.rows_after(instrument_id, seq, limit=500, *, db) -> list[dict]
    # row dicts: {seq, instrument_id, sample_id, revision, line, hub_appended_at}

Jobs (durable queue)::

    jobs.enqueue(kind, payload, not_before=None, *, sample_id=None, db) -> int
    jobs.enqueue_for_status(instrument_id, status, *, method_name=None, kind='process', db) -> int
    jobs.claim_next(now=None, *, kind=None, exclude_instruments=(), db) -> dict | None
        # atomic; payload decoded; a paused instrument's jobs are skipped
    jobs.complete(job_id, *, db)
    jobs.fail(job_id, error, retry_at=None, *, db)   # retry_at -> queued again, else 'failed'
    jobs.requeue_stale_running(*, db) -> int
    jobs.prune_done(older_than, *, db) -> int
    jobs.get(job_id, *, db) / jobs.list(state=None, kind=None, *, db)

Small tables::

    sample_cache.get(sample_id, *, db) / sample_cache.put(sample_id, *, db, **fields)
    settings_kv.get(key, default=None, *, db) / .set(key, value, *, db) / .delete(key, *, db)
    import_runs.start(instrument_id, *, by, sources, db) -> int      # 2D history import runs
    import_runs.finish(run_id, counts, *, stopped=None, db)
    import_runs.progress(run_id, counts, *, db)      # counts so far (after each batch)
    import_runs.unfinished(*, db) -> list[dict]      # finished_at IS NULL
    import_runs.list(instrument_id=None, *, db) -> list[dict]       # newest first
    conflicts.add(instrument_id, lab_id, injection_dt, existing_sample_id, cdf_sha256,
                  cdf_path, *, received_at=None, db) -> int
    conflicts.list(instrument_id=None, unresolved_only=True, *, db) -> list[dict]
    conflicts.find_by_sha(sha256, unresolved_only=True, *, db) -> dict | None
    conflicts.get(conflict_id, *, db) -> dict | None
    conflicts.set_error(conflict_id, error, *, db)          # why the last Replace failed (None clears)
    conflicts.resolve(conflict_id, resolution, *, by, db)   # 'kept-existing' | 'replaced'; clears error

Comments and the report log (schema v2, phase 4; the rules are ``comments.py``)::

    comment_presets.list(include_inactive=False, *, db) -> list[dict]   # sort, id
    comment_presets.get(preset_id, *, db) -> dict | None
    comment_presets.count_active(*, db) -> int
    comment_presets.add(text, *, created_by=None, db) -> int           # sorted last
    comment_presets.update(preset_id, *, db, text=..., active=..., sort=...)  # ValueError if missing
    comment_presets.reorder(ids, *, db)                                 # sort = position
    sample_comments.add(sample_id, *, text, source, author_initials, author_ip, revision,
                        preset_id=None, t0=None, t1=None, created_at=None, db) -> int
    sample_comments.get(comment_id, *, db) -> dict | None
    sample_comments.list(sample_id, include_deleted=False, *, db) -> list[dict]  # created_at, id
    sample_comments.count_active(sample_id, *, db) -> int
    sample_comments.soft_delete(comment_id, *, deleted_by_initials, deleted_by_ip, db) -> bool
        # False if already deleted; the row is never removed (comments feed reports)
    report_log.add(sample_id, *, kind, db, **fields) -> int    # kind in REPORT_KINDS
    report_log.list(sample_id, *, db) -> list[dict]            # oldest first

Conventions and decisions (where the spec left a choice)
========================================================

* **Rows come back as plain ``dict``s**, detached from the connection.
  JSON columns (``method_map``, ``results``, ``flags``...) are returned as the
  stored TEXT; helpers accept a ``dict``/``list`` and encode it with
  ``json.dumps`` (a ``str`` is stored verbatim). The one exception is
  ``jobs`` rows, whose ``payload`` is decoded (left as TEXT if undecodable).
* **Two time domains.**
  - *Store timestamps* (``received_at``, ``created_at``/``updated_at``,
    ``processed_at``, ``resolved_at``, ``hub_appended_at``, jobs'
    ``not_before``/``finished_at``, corrections' ``updated_at``/``changed_at``)
    are tz-aware UTC, ``now_iso()`` form, so they sort as strings. Jobs
    **reject** naive datetimes and offset-less strings (``ValueError``).
  - *Instrument-clock times* (``injection_dt``, ``legacy_injection_dt``,
    ``instruments.live_since`` and the ``search`` date bounds) are naive
    local ``datetime.isoformat(sep=" ")``, e.g. ``2026-10-01 00:00:00``,
    because that is how the CDF/CSV hold injection times. ``live_since`` and
    the date bounds are normalised to that form (``local_dt``), so string
    comparison with ``injection_dt`` is correct: the ISO ``T`` form would
    sort after the same moment written with a space. An aware value (or an
    offset/``Z`` string) is refused with ``ValueError``.
* **Statuses are validated in code** (``STATUSES``), with no CHECK
  constraint, so a later release can add one additively; this code reads
  unknown statuses without complaint. ``INJECTION_DT_SOURCES`` is
  ``('cdf', 'mtime', 'csv')``; ``'csv'`` is result-only imports.
* **``method_name``** is stored normalised (trimmed, basename, upper-case;
  the caller normalises). ``''`` means the CDF had none; NULL only for
  result-only imports. ``insert_received`` turns ``None`` into ``''`` for a
  CDF-backed sample.
* **``is_blank``** means a *genuine* blank. It is decided **once, in
  ``pipeline.submit`` at receive time, from the CDF bytes** (the name rule
  plus ``is_plausible_blank``), and passed to ``insert_received`` — not at
  process time — so blank selection never depends on processing order.
  ``latest_blank`` also requires a stored CDF, and normalises ``at`` with
  ``local_dt``.
* **Integrity errors are not wrapped.** ``insert_received`` raises
  ``sqlite3.IntegrityError`` on a duplicate ``cdf_sha256`` (any instrument)
  or a duplicate (instrument, lab ID, injection time). Check and insert
  inside one ``write_txn``.
* ``samples.time_unverifiable`` (0/1, beyond the spec text; Lane D) marks a
  result-only import whose CSV time could be a v1 misparse, so its correct
  injection time can't be established.
* ``samples.review_note`` (TEXT, beyond the spec; 2A1 T2) is a
  human-readable note that a final result may need a look (e.g. an
  earlier-injected blank arrived after it was processed). No revision is
  touched. ``sample_results.notes`` (JSON, beyond the spec) records how a
  revision was computed, e.g. ``{"blank_rejected": {"sample_id", "reason"}}``.
* ``agents.package_sha256`` (beyond the spec; 2B1) is the sha256 of the
  package the agent reports running; ``ingest_api`` owns the ``agents`` rows.
* ``sample_results.cdf_sha256``/``cdf_path`` (beyond the spec; 2D) record the
  CDF each revision was computed from (NULL for a result-only import), so a
  conflict Replace leaves a trail; ``blank_cdf_sha256``/``blank_cdf_path``
  the blank file it subtracted (a blank sample's file can be replaced). ``conflicts.error`` (beyond the spec) is
  the last failed Replace attempt's message, cleared when it is resolved.
* ``import_runs`` (beyond the spec; 2D) records each real history-import
  run: instrument, who, when, sources (``processed_dir``, ``results_csv``,
  ``csv_sha256``, aliases) and the summary counts, ``stopped`` if it ended
  early.
* ``samples.time_corrected`` is an INTEGER flag (0/1). The spec's comment on
  that line (``'cdf'|'mtime'``) belongs to ``injection_dt_source``.
* ``samples.id``, ``export_rows.seq`` and ``corrections_audit.id`` are
  ``AUTOINCREMENT``: never reused, even after a delete.
* Foreign keys beyond the spec's explicit ones: ``sample_results.blank_used``,
  ``conflicts.existing_sample_id`` and ``jobs.sample_id`` → ``samples``;
  ``export_rows`` → ``instruments``, ``samples`` and ``(sample_id, revision)``
  → ``sample_results``; ``agents``, ``instrument_corrections``,
  ``standards``, ``conflicts.instrument_id`` → ``instruments``;
  ``sample_cache`` → ``samples``. ``corrections_audit`` has none (append-only
  history must survive anything).
* **Jobs.** States ``queued``, ``running``, ``done``, ``failed``,
  ``superseded`` (no CHECK). Two columns beyond the spec: ``sample_id``
  (nullable) and ``finished_at``. At most one *queued* job per
  ``(kind, sample_id)`` (partial unique index): ``enqueue`` of a duplicate
  returns the existing job, replaces its payload (last intent wins) and
  keeps the earlier ``not_before`` (NULL = now). ``enqueue_for_status``
  only brings a queued job forward to now and keeps its payload, since its
  own payload is the bare ``{"sample_id"}``. A running job re-queued while a twin is
  queued becomes ``superseded``. A conflict-Replace payload (``reason
  'replace'``) is sticky: a plain ``enqueue`` keeps it, and a superseded
  Replace job hands its payload to the surviving twin. ``claim_next`` marks a job with an
  undecodable payload ``failed`` and moves on. ``requeue_stale_running``
  treats every ``running`` job as stale: call it only at start-up.
* **Corrections (D4b).** ``set_all`` writes only the cuts whose value
  changed, with one timestamp, and one audit row per changed cut
  (``old_value`` NULL on first insert). The reason is required. Checking for all 11 cuts and
  the ±50 °C limit is ``corrections.py``'s job; the store only refuses
  non-finite numbers.
* Column names that are SQL keywords (``export_rows."row"``,
  ``sample_results."by"``) are always quoted. ``export_rows.row`` is exposed
  as ``line`` by the helpers.
* **Backups.** Pre-migrate copies go to ``<db dir>/backups/pre-migrate-<from
  version>-<UTC stamp>.db`` via the SQLite backup API (includes WAL frames),
  only when the file already existed and a migration is pending. Nightly:
  ``<db dir>/backups/gc-<YYYY-MM-DD>.db`` by ``VACUUM INTO`` from a read-only
  connection (a second run the same day replaces that day's file), plus
  ``settings-<YYYY-MM-DD>.json`` copied from ``paths.settings_file()``.
  Pruning keeps the newest ``keep`` (≥ 1) ``gc-*.db`` files and the settings
  copies of the days kept; pre-migrate copies are never pruned.
* **Schema v2** (phase 4) adds ``comment_presets`` (its four seeds are INSERTs
  inside the v2 step, so they are written exactly once), ``sample_comments``
  (soft delete: ``deleted_at``/``deleted_by_*``; the text is copied from a
  preset, never referenced) and ``report_log`` (one row per report PDF).
  v2.0.0 (schema v1 code) starts on a v2 database: it ignores the new tables.
* **Schema v3** (sign-in) adds ``web_sessions`` (``token_hash`` is the sha256
  of the cookie value, UNIQUE and nullable so a diagnostics copy can null it;
  ``expires_at`` is the absolute limit) and the nullable columns
  ``sample_comments.author_name``/``deleted_by_name`` and
  ``report_log.user_name``. v2.0.0 still starts on a v3 database — and then
  serves with no login at all (DEPLOY.md: pause the tunnel before a rollback).
* **Schema v4** (v4.0, the setup guide) adds ``instrument_events``
  (``instrument_id, kind, by, at, detail``; ``kind`` one of ``EVENT_KINDS``,
  ``by`` = ``web_auth.actor()``, ``detail`` JSON). v3.0.0 (schema v3 code)
  starts on a v4 database and ignores it (``tests/store/v3_0_0``).
* **Schema v5** (v9.0, the ChemStation bridge) adds the bridge's latest status
  per agent (``agents.chemstation`` JSON, ``cs_seen``); per GC on
  ``instruments`` the bridge settings (``cs_settings`` JSON, validated by
  ``cs_settings.clean``), the control switch ``cs_control_enabled`` (0/1), the
  supervised trial window (``cs_trial_until``/``cs_trial_by``) and QC only
  (``qc_only_since``/``qc_only_by``/``qc_only_reason``, ``qc_only_since`` NULL
  when off, ``qc_only_ended_at``); and the tables ``cs_checklist``,
  ``cs_timeline`` (one row per ``(instrument_id, agent_seq)``),
  ``cs_inventory``, ``cs_requests``, ``sequences`` (at most one ``draft`` and
  one ``starting``/``running``/``paused`` per instrument: partial unique
  indexes; ``lease_expires_at``), ``sequence_runs`` (``data_file`` unique when
  set; ``leased_at``, ``offline``), ``qc_verdicts`` (one per ``(sample_id,
  revision)``) and ``alert_outbox`` (``dedupe_key`` unique when set). Lane W
  (LEM-down vetting, spec D19) adds ``instruments.vetting_since``/``_by``/
  ``_reason``/``_ended_at``, ``samples.vetting_hold``/``vetted_at``/
  ``vetted_by``/``vetting_approval_id`` and the ``vetting_approvals`` audit
  table (never purged), and the gate's vetting clause. Every read
  and write of them is ``cs_store.py``. v8.3.0 (schema v4 code) starts on a v5
  database and ignores them (``tests/store/v8_3_0``); its purge refuses a v5
  database (tables referencing samples it does not handle), the safe answer.
* **Schema v6** (v9.3, alerts through Web Push, spec §26) adds
  ``push_subscriptions`` (one row per device with alerts on: its push
  ``endpoint`` (unique), the browser's ``p256dh``/``auth`` keys, the signed-in
  ``user_name``, a ``label``, and the last delivery and error) and
  ``alert_outbox.devices`` (JSON: each device's outcome for that alert).
  v9.2.0 (schema v5 code) starts on a v6 database and ignores both; its ntfy
  settings row ``alerts_ntfy`` is left as it was (``tests/store/v9_2_0``).
* **Rollback safety.** ``migrate`` on a database whose ``user_version`` is
  higher than ``len(MIGRATIONS)`` logs a warning and carries on. It raises
  ``SchemaError`` only if a table or column this code needs is missing.
  Each migration step is one transaction with its ``user_version`` bump.
"""
from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Sequence, Union

import paths

log = logging.getLogger("store")

DB_FILENAME = "gc.db"
BUSY_TIMEOUT_MS = 10000

STATUSES: tuple[str, ...] = (
    "received", "awaiting_calibration", "pending_corrections", "final",
    "raw_only", "error", "other_method", "review_method",
    # v9.5.1: a run the agent reported stopped (the hub's abort, a person at the PC, an
    # instrument error): never a blank, never computed, exported or uploaded
    "stopped",
    # v9.5.2 review: a run far shorter than a full run (a stopped run whose report came
    # after its CDF): never computed, exported or uploaded unless a person asks
    "short_run",
)
INJECTION_DT_SOURCES: tuple[str, ...] = ("cdf", "mtime", "csv")
CONFLICT_RESOLUTIONS: tuple[str, ...] = ("kept-existing", "replaced")
COMMENT_SOURCES: tuple[str, ...] = ("preset", "free", "annotation")
REPORT_KINDS: tuple[str, ...] = ("download", "zip", "qbench")
REVISION_REASONS: tuple[str, ...] = (
    "processed", "reprocess", "import", "export-lims", "corrections-released", "replace",
)
# The export/QBench gate, the one definition. Lane W (spec §23): a result held
# while LEM wasn't reading its GC (vetting_hold) also needs a person's approval.
GATE_SQL = ("status='final' AND (backfill=0 OR released_at IS NOT NULL) "
            "AND (vetting_hold=0 OR vetted_at IS NOT NULL)")
# instrument_events.kind (schema v4): the setup guide's "done by" and the
# Instruments page's Activity feed. Written by the operation that did it.
EVENT_KINDS: tuple[str, ...] = (
    "created", "installer", "token_revoked", "calibration_cdf", "calibration_saved",
    "corrections_saved", "method_mapped", "export_path", "export_adopted", "live_since",
    "export_hub_only", "purge",
    # schema v5 (v9.0): the ChemStation bridge, sequences and QC (lane H writes them)
    "cs_settings_saved", "cs_control_changed", "cs_request", "cs_setup_ticked", "cs_trial",
    "sequence_started", "sequence_paused", "sequence_resumed", "sequence_cancelled",
    "sequence_finished", "sequence_edited", "run_resolved", "qc_verdict", "qc_failed",
    "qc_only_started", "qc_only_ended",
    # lane W (spec D19, §23): LEM-down vetting on/off and each approval
    "vetting_on", "vetting_off", "vetting_approved",
    # v9.5.2: someone's table in ChemStation emptied from the hub (a copy kept), put back
    "cs_table_emptied", "cs_table_put_back",
    # v10.2: the LabVision tests a GC's "From LabVision" list asks for (labvision_choice;
    # no schema step: the kind is only text, and older code lists such a row as it is)
    "labvision_tests",
    # v10.5: the hub's block written into ChemStation's table (nothing started), and
    # "Re-send table and continue" (only text, as v10.2's)
    "table_sent", "sequence_resent",
)

Db = Union[None, str, os.PathLike, sqlite3.Connection]
PathLike = Union[None, str, os.PathLike]


class SchemaError(RuntimeError):
    """The database lacks a table or column this code needs."""


# ── schema ──────────────────────────────────────────────────────────────────

def _sql_text(text: str) -> str:
    """A SQL string literal (quotes doubled), for the seed INSERTs in MIGRATIONS."""
    return "'" + text.replace("'", "''") + "'"


# MIGRATIONS[i] takes user_version i to i + 1. Additive only: CREATE TABLE,
# CREATE INDEX, ALTER TABLE ... ADD COLUMN. Never drop, rename or rewrite.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (  # v1
        """CREATE TABLE instruments(
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'D2887',
            enabled INTEGER NOT NULL DEFAULT 1,
            live_since TEXT,
            calibration_cdf TEXT,
            calibration_assignments TEXT,
            calibration_sensitivity REAL NOT NULL DEFAULT 50,
            lem_machine_uid TEXT,
            token_hash TEXT,
            token_issued_at TEXT,
            export_path TEXT,
            method_map TEXT,
            created_at TEXT,
            updated_at TEXT)""",
        """CREATE TABLE samples(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instrument_id TEXT NOT NULL REFERENCES instruments(id),
            lab_id TEXT NOT NULL,
            injection_dt TEXT NOT NULL,
            injection_dt_source TEXT NOT NULL,
            method_name TEXT,
            legacy_injection_dt TEXT,
            time_corrected INTEGER NOT NULL DEFAULT 0,
            cdf_sha256 TEXT UNIQUE,
            cdf_path TEXT,
            legacy_unverified INTEGER NOT NULL DEFAULT 0,
            source_name TEXT,
            is_blank INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            backfill INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            current_revision INTEGER,
            released_at TEXT,
            released_by TEXT,
            qbench_revision INTEGER,
            qbench_uploaded_at TEXT,
            received_at TEXT NOT NULL,
            time_unverifiable INTEGER NOT NULL DEFAULT 0,
            review_note TEXT,
            UNIQUE(instrument_id, lab_id, injection_dt))""",
        "CREATE INDEX samples_status ON samples(status)",
        "CREATE INDEX samples_inst_dt ON samples(instrument_id, injection_dt)",
        "CREATE INDEX samples_dt ON samples(injection_dt)",
        "CREATE INDEX samples_lab ON samples(lab_id)",
        "CREATE INDEX samples_legacy ON samples(instrument_id, lab_id, legacy_injection_dt)",
        "CREATE INDEX samples_blanks ON samples(instrument_id, injection_dt) WHERE is_blank=1",
        "CREATE INDEX samples_methods ON samples(instrument_id, method_name)",
        """CREATE TABLE sample_results(
            sample_id INTEGER NOT NULL REFERENCES samples(id),
            revision INTEGER NOT NULL,
            results TEXT NOT NULL,
            d86_uncorrected TEXT,
            calibration_used TEXT,
            blank_used INTEGER REFERENCES samples(id),
            corrections_used TEXT,
            best_fit TEXT,
            fit_score REAL,
            flags TEXT,
            reason TEXT NOT NULL,
            "by" TEXT,
            processed_at TEXT NOT NULL,
            notes TEXT,
            cdf_sha256 TEXT,
            cdf_path TEXT,
            blank_cdf_sha256 TEXT,
            blank_cdf_path TEXT,
            PRIMARY KEY(sample_id, revision))""",
        "CREATE INDEX sample_results_sha ON sample_results(cdf_sha256)",
        """CREATE TABLE conflicts(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT REFERENCES instruments(id),
            lab_id TEXT,
            injection_dt TEXT,
            existing_sample_id INTEGER REFERENCES samples(id),
            cdf_sha256 TEXT,
            cdf_path TEXT,
            received_at TEXT,
            resolved TEXT,
            resolved_by TEXT,
            resolved_at TEXT,
            error TEXT)""",
        "CREATE INDEX conflicts_sha ON conflicts(cdf_sha256)",
        """CREATE TABLE export_rows(
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            instrument_id TEXT NOT NULL REFERENCES instruments(id),
            sample_id INTEGER NOT NULL REFERENCES samples(id),
            revision INTEGER NOT NULL,
            "row" TEXT NOT NULL,
            hub_appended_at TEXT,
            FOREIGN KEY(sample_id, revision) REFERENCES sample_results(sample_id, revision))""",
        "CREATE INDEX export_rows_inst_seq ON export_rows(instrument_id, seq)",
        "CREATE INDEX export_rows_pending ON export_rows(instrument_id, seq) WHERE hub_appended_at IS NULL",
        """CREATE TABLE jobs(
            id INTEGER PRIMARY KEY,
            kind TEXT,
            payload TEXT,
            state TEXT,
            attempts INTEGER,
            not_before TEXT,
            last_error TEXT,
            created_at TEXT,
            sample_id INTEGER REFERENCES samples(id),
            finished_at TEXT)""",
        "CREATE INDEX jobs_state ON jobs(state, not_before, id)",
        "CREATE UNIQUE INDEX jobs_queued_sample ON jobs(kind, sample_id) WHERE state='queued'",
        """CREATE TABLE agents(
            instrument_id TEXT PRIMARY KEY REFERENCES instruments(id),
            version TEXT,
            state TEXT,
            queue_size INTEGER,
            rejected_count INTEGER,
            last_file TEXT,
            last_error TEXT,
            host TEXT,
            agent_time TEXT,
            last_seen TEXT,
            results_seq INTEGER,
            pending_command TEXT,
            package_sha256 TEXT)""",
        """CREATE TABLE instrument_corrections(
            instrument_id TEXT NOT NULL REFERENCES instruments(id),
            cut TEXT NOT NULL,
            value REAL NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT,
            PRIMARY KEY(instrument_id, cut))""",
        """CREATE TABLE corrections_audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instrument_id TEXT NOT NULL,
            cut TEXT NOT NULL,
            old_value REAL,
            new_value REAL,
            changed_at TEXT NOT NULL,
            changed_by TEXT,
            reason TEXT NOT NULL)""",
        "CREATE INDEX corrections_audit_inst ON corrections_audit(instrument_id, id)",
        """CREATE TABLE standards(
            id INTEGER PRIMARY KEY,
            name TEXT,
            instrument_id TEXT REFERENCES instruments(id),
            cdf_path TEXT,
            added_at TEXT)""",
        """CREATE TABLE sample_cache(
            sample_id INTEGER PRIMARY KEY REFERENCES samples(id),
            rules_fingerprint TEXT,
            flags TEXT,
            bestfit_fingerprint TEXT,
            best_fit TEXT,
            fit_score REAL)""",
        """CREATE TABLE settings_kv(
            key TEXT PRIMARY KEY,
            value TEXT)""",
        """CREATE TABLE import_runs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instrument_id TEXT NOT NULL REFERENCES instruments(id),
            started_at TEXT NOT NULL,
            finished_at TEXT,
            "by" TEXT,
            sources TEXT,
            counts TEXT,
            stopped TEXT)""",
    ),
    (  # v2 (phase 4): comment presets (seeded here, once), sample comments, report log
        """CREATE TABLE comment_presets(
            id INTEGER PRIMARY KEY,
            text TEXT NOT NULL,
            sort INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            created_by TEXT,
            created_at TEXT,
            updated_at TEXT)""",
        """CREATE TABLE sample_comments(
            id INTEGER PRIMARY KEY,
            sample_id INTEGER NOT NULL REFERENCES samples(id),
            revision INTEGER,
            text TEXT NOT NULL,
            preset_id INTEGER,
            source TEXT NOT NULL,
            t0 REAL,
            t1 REAL,
            author_initials TEXT NOT NULL,
            author_ip TEXT,
            created_at TEXT NOT NULL,
            deleted_at TEXT,
            deleted_by_initials TEXT,
            deleted_by_ip TEXT)""",
        "CREATE INDEX sample_comments_sample ON sample_comments(sample_id, created_at)",
        """CREATE TABLE report_log(
            id INTEGER PRIMARY KEY,
            sample_id INTEGER NOT NULL REFERENCES samples(id),
            revision INTEGER,
            kind TEXT NOT NULL,
            standard_name TEXT,
            params_json TEXT,
            ranges_json TEXT,
            windows_json TEXT,
            bullets_json TEXT,
            bullets_text TEXT,
            conclusion TEXT,
            conclusion_edited INTEGER,
            comment_ids_json TEXT,
            app_version TEXT,
            pdf_sha256 TEXT,
            created_at TEXT NOT NULL,
            author_initials TEXT,
            author_ip TEXT)""",
        "CREATE INDEX report_log_sample ON report_log(sample_id, created_at)",
        # The seeds live in this step (same transaction as the tables), so they
        # are inserted exactly once, never again at start-up. Worded for a
        # report: QBench PDFs may reach customers. Timestamps in now_iso() form.
        *(f"""INSERT INTO comment_presets(text, sort, active, created_by, created_at, updated_at)
              VALUES ({_sql_text(text)}, {sort}, 1, 'seed',
                      strftime('%Y-%m-%dT%H:%M:%f000+00:00', 'now'),
                      strftime('%Y-%m-%dT%H:%M:%f000+00:00', 'now'))"""
          for sort, text in enumerate((
              "Sample appears to be a renewable fuel, not conventional petroleum diesel.",
              "Sample appears to be gasoline.",
              "Possible contamination; results should be interpreted with caution.",
              "Re-run requested.",
          ), start=1)),
    ),
    (  # v3 (sign-in): browser sessions, and the signed-in name on comments/reports
        # token_hash is UNIQUE but nullable: the diagnostics bundle's DB copy
        # nulls it. Only the sha256 of the cookie value is ever stored.
        """CREATE TABLE web_sessions(
            id INTEGER PRIMARY KEY,
            token_hash TEXT UNIQUE,
            name TEXT NOT NULL,
            method TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            ip TEXT,
            user_agent TEXT,
            revoked_at TEXT)""",
        "CREATE INDEX web_sessions_name ON web_sessions(name)",
        "ALTER TABLE sample_comments ADD COLUMN author_name TEXT",
        "ALTER TABLE sample_comments ADD COLUMN deleted_by_name TEXT",
        "ALTER TABLE report_log ADD COLUMN user_name TEXT",
    ),
    (  # v4 (v4.0, the setup guide): who did what to an instrument, and when
        # No foreign key: an event row must never stop a migration or a restore.
        """CREATE TABLE instrument_events(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            "by" TEXT,
            at TEXT NOT NULL,
            detail TEXT)""",
        "CREATE INDEX instrument_events_inst ON instrument_events(instrument_id, id)",
        "CREATE INDEX instrument_events_at ON instrument_events(at)",
    ),
    (  # v5 (v9.0, the ChemStation bridge): live status, sequences, QC verdicts, alerts
        "ALTER TABLE agents ADD COLUMN chemstation TEXT",
        "ALTER TABLE agents ADD COLUMN cs_seen TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_settings TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_control_enabled INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE instruments ADD COLUMN cs_trial_until TEXT",
        "ALTER TABLE instruments ADD COLUMN cs_trial_by TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_since TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_by TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_reason TEXT",
        "ALTER TABLE instruments ADD COLUMN qc_only_ended_at TEXT",
        """CREATE TABLE cs_checklist(
            instrument_id TEXT NOT NULL,
            item INTEGER NOT NULL,
            done_by TEXT,
            done_at TEXT,
            note TEXT,
            PRIMARY KEY(instrument_id, item))""",
        """CREATE TABLE cs_timeline(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            agent_seq INTEGER NOT NULL,
            at TEXT NOT NULL,
            kind TEXT NOT NULL,
            from_state TEXT,
            to_state TEXT,
            method TEXT,
            data_file TEXT,
            detail TEXT,
            received_at TEXT NOT NULL)""",
        "CREATE UNIQUE INDEX cs_timeline_seq ON cs_timeline(instrument_id, agent_seq)",
        "CREATE INDEX cs_timeline_at ON cs_timeline(instrument_id, at)",
        """CREATE TABLE cs_inventory(
            instrument_id TEXT NOT NULL,
            name TEXT NOT NULL,
            seen_at TEXT NOT NULL,
            PRIMARY KEY(instrument_id, name))""",
        """CREATE TABLE cs_requests(
            id TEXT PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            op TEXT NOT NULL,
            args TEXT,
            state TEXT NOT NULL,
            issued_by TEXT,
            issued_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            delivered_at TEXT,
            accepted_at TEXT,
            finished_at TEXT,
            detail TEXT,
            error TEXT,
            status_after TEXT)""",
        "CREATE INDEX cs_requests_inst ON cs_requests(instrument_id, state, issued_at)",
        """CREATE TABLE sequences(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            state TEXT NOT NULL,
            method TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            started_at TEXT,
            ended_at TEXT,
            paused_at TEXT,
            paused_by TEXT,
            pause_reason TEXT,
            qc_only_carrier INTEGER NOT NULL DEFAULT 0,
            first_ask_at TEXT,
            lease_expires_at TEXT)""",
        "CREATE INDEX sequences_inst ON sequences(instrument_id, state, id)",
        "CREATE UNIQUE INDEX sequences_one_active ON sequences(instrument_id) "
        "WHERE state IN ('starting', 'running', 'paused')",
        "CREATE UNIQUE INDEX sequences_one_draft ON sequences(instrument_id) WHERE state='draft'",
        """CREATE TABLE sequence_runs(
            id INTEGER PRIMARY KEY,
            sequence_id INTEGER NOT NULL REFERENCES sequences(id),
            position INTEGER NOT NULL,
            vial INTEGER,
            vial_pinned INTEGER NOT NULL DEFAULT 0,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            method TEXT,
            attempt INTEGER NOT NULL DEFAULT 0,
            data_file TEXT,
            state TEXT NOT NULL DEFAULT 'waiting',
            state_detail TEXT,
            batch_id TEXT,
            added_in_qc_only INTEGER NOT NULL DEFAULT 0,
            started_at TEXT,
            ended_at TEXT,
            sample_id INTEGER REFERENCES samples(id),
            resolution TEXT,
            resolved_by TEXT,
            note TEXT,
            leased_at TEXT,
            offline INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT)""",
        "CREATE INDEX sequence_runs_seq ON sequence_runs(sequence_id, position)",
        "CREATE UNIQUE INDEX sequence_runs_file ON sequence_runs(data_file) WHERE data_file IS NOT NULL",
        "CREATE INDEX sequence_runs_sample ON sequence_runs(sample_id)",
        """CREATE TABLE qc_verdicts(
            id INTEGER PRIMARY KEY,
            sample_id INTEGER NOT NULL REFERENCES samples(id),
            revision INTEGER NOT NULL,
            instrument_id TEXT NOT NULL,
            run_id INTEGER,
            qc_name TEXT NOT NULL,
            injection_dt TEXT,
            at TEXT NOT NULL,
            outcome TEXT NOT NULL,
            reason TEXT,
            cuts TEXT,
            limits TEXT,
            first INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT)""",
        "CREATE UNIQUE INDEX qc_verdicts_rev ON qc_verdicts(sample_id, revision)",
        "CREATE INDEX qc_verdicts_inst ON qc_verdicts(instrument_id, first, injection_dt)",
        """CREATE TABLE alert_outbox(
            id INTEGER PRIMARY KEY,
            at TEXT NOT NULL,
            instrument_id TEXT,
            event TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            priority TEXT NOT NULL,
            click TEXT,
            dedupe_key TEXT,
            state TEXT NOT NULL DEFAULT 'pending',
            tries INTEGER NOT NULL DEFAULT 0,
            next_try_at TEXT NOT NULL,
            sent_at TEXT,
            error TEXT)""",
        "CREATE INDEX alert_outbox_due ON alert_outbox(state, next_try_at)",
        "CREATE UNIQUE INDEX alert_outbox_dedupe ON alert_outbox(dedupe_key) WHERE dedupe_key IS NOT NULL",
        # lane W (spec D19, §23): LEM-down vetting. Per GC: on since (NULL when off), by
        # whom and why, when it last ended. Per sample: held, and its approval.
        "ALTER TABLE instruments ADD COLUMN vetting_since TEXT",
        "ALTER TABLE instruments ADD COLUMN vetting_by TEXT",
        "ALTER TABLE instruments ADD COLUMN vetting_reason TEXT",
        "ALTER TABLE instruments ADD COLUMN vetting_ended_at TEXT",
        "ALTER TABLE samples ADD COLUMN vetting_hold INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE samples ADD COLUMN vetted_at TEXT",
        "ALTER TABLE samples ADD COLUMN vetted_by TEXT",
        "ALTER TABLE samples ADD COLUMN vetting_approval_id INTEGER",
        """CREATE TABLE vetting_approvals(
            id INTEGER PRIMARY KEY,
            instrument_id TEXT NOT NULL,
            approved_at TEXT NOT NULL,
            approved_by TEXT NOT NULL,
            comment TEXT NOT NULL,
            sample_ids TEXT NOT NULL,
            qc_sample_id INTEGER,
            qc_outcome TEXT,
            qc_overridden INTEGER NOT NULL DEFAULT 0)""",
    ),
    (  # v6 (v9.3, spec §26): alerts through Web Push. One row per device with alerts
       # on (``push_devices``), and each device's outcome for an alert (JSON).
        """CREATE TABLE push_subscriptions(
            id INTEGER PRIMARY KEY,
            endpoint TEXT NOT NULL,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            user_name TEXT NOT NULL,
            label TEXT NOT NULL,
            user_agent TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_try_at TEXT,
            last_ok_at TEXT,
            last_error TEXT,
            last_error_at TEXT,
            fails INTEGER NOT NULL DEFAULT 0,
            test_ok_at TEXT)""",
        "CREATE UNIQUE INDEX push_subscriptions_endpoint ON push_subscriptions(endpoint)",
        "CREATE INDEX push_subscriptions_user ON push_subscriptions(user_name)",
        "ALTER TABLE alert_outbox ADD COLUMN devices TEXT",
    ),
)
SCHEMA_VERSION = len(MIGRATIONS)
# Indexes ``migrate`` ensures on every start, outside the numbered steps (no
# ``user_version`` bump, no backup): additive, harmless to older code, and
# nothing another branch's migration step has to be ordered against.
ENSURED_INDEXES: tuple[str, ...] = (
    # sendable links (v4.0): /lab/<lab_id>'s case-insensitive fallback
    "CREATE INDEX IF NOT EXISTS samples_lab_nocase ON samples(lab_id COLLATE NOCASE)",
)
WEB_SESSION_METHODS: tuple[str, ...] = ("password", "card", "admin")
WEB_SESSION_IDLE_SECONDS = 12 * 3600      # web_auth's idle limit
WEB_SESSION_PRUNE_DAYS = 30               # Maintenance deletes sessions ended this long ago
USER_AGENT_MAX = 200

# Tables and columns this code reads or writes (equal to a fresh database).
# On a newer database these must exist; anything extra is ignored.
REQUIRED_COLUMNS: dict[str, frozenset[str]] = {
    "instruments": frozenset({
        "id", "name", "method", "enabled", "live_since", "calibration_cdf",
        "calibration_assignments", "calibration_sensitivity", "lem_machine_uid",
        "token_hash", "token_issued_at", "export_path", "method_map", "created_at",
        "updated_at",
        # + v5
        "cs_settings", "cs_control_enabled", "cs_trial_until", "cs_trial_by", "qc_only_since",
        "qc_only_by", "qc_only_reason", "qc_only_ended_at",
        "vetting_since", "vetting_by", "vetting_reason", "vetting_ended_at"}),
    "samples": frozenset({
        "id", "instrument_id", "lab_id", "injection_dt", "injection_dt_source",
        "method_name", "legacy_injection_dt", "time_corrected", "cdf_sha256", "cdf_path",
        "legacy_unverified", "source_name", "is_blank", "status", "backfill", "error",
        "current_revision", "released_at", "released_by", "qbench_revision",
        "qbench_uploaded_at", "received_at", "time_unverifiable", "review_note",
        # + v5 (lane W)
        "vetting_hold", "vetted_at", "vetted_by", "vetting_approval_id"}),
    "sample_results": frozenset({
        "sample_id", "revision", "results", "d86_uncorrected", "calibration_used",
        "blank_used", "corrections_used", "best_fit", "fit_score", "flags", "reason",
        "by", "processed_at", "notes", "cdf_sha256", "cdf_path", "blank_cdf_sha256",
        "blank_cdf_path"}),
    "conflicts": frozenset({
        "id", "instrument_id", "lab_id", "injection_dt", "existing_sample_id",
        "cdf_sha256", "cdf_path", "received_at", "resolved", "resolved_by", "resolved_at",
        "error"}),
    "export_rows": frozenset({
        "seq", "instrument_id", "sample_id", "revision", "row", "hub_appended_at"}),
    "jobs": frozenset({
        "id", "kind", "payload", "state", "attempts", "not_before", "last_error",
        "created_at", "sample_id", "finished_at"}),
    "agents": frozenset({
        "instrument_id", "version", "state", "queue_size", "rejected_count", "last_file",
        "last_error", "host", "agent_time", "last_seen", "results_seq", "pending_command",
        "package_sha256",
        # + v5
        "chemstation", "cs_seen"}),
    "instrument_corrections": frozenset({
        "instrument_id", "cut", "value", "updated_at", "updated_by"}),
    "corrections_audit": frozenset({
        "id", "instrument_id", "cut", "old_value", "new_value", "changed_at", "changed_by",
        "reason"}),
    "standards": frozenset({"id", "name", "instrument_id", "cdf_path", "added_at"}),
    "sample_cache": frozenset({
        "sample_id", "rules_fingerprint", "flags", "bestfit_fingerprint", "best_fit",
        "fit_score"}),
    "settings_kv": frozenset({"key", "value"}),
    "import_runs": frozenset({
        "id", "instrument_id", "started_at", "finished_at", "by", "sources", "counts",
        "stopped"}),
    # v2
    "comment_presets": frozenset({
        "id", "text", "sort", "active", "created_by", "created_at", "updated_at"}),
    "sample_comments": frozenset({
        "id", "sample_id", "revision", "text", "preset_id", "source", "t0", "t1",
        "author_initials", "author_ip", "created_at", "deleted_at", "deleted_by_initials",
        "deleted_by_ip", "author_name", "deleted_by_name"}),
    "report_log": frozenset({
        "id", "sample_id", "revision", "kind", "standard_name", "params_json", "ranges_json",
        "windows_json", "bullets_json", "bullets_text", "conclusion", "conclusion_edited",
        "comment_ids_json", "app_version", "pdf_sha256", "created_at", "author_initials",
        "author_ip", "user_name"}),
    # v3
    "web_sessions": frozenset({
        "id", "token_hash", "name", "method", "created_at", "last_seen", "expires_at", "ip",
        "user_agent", "revoked_at"}),
    # v4
    "instrument_events": frozenset({"id", "instrument_id", "kind", "by", "at", "detail"}),
    # v5 (v9.0, the ChemStation bridge; every read and write is cs_store.py)
    "cs_checklist": frozenset({"instrument_id", "item", "done_by", "done_at", "note"}),
    "cs_timeline": frozenset({
        "id", "instrument_id", "agent_seq", "at", "kind", "from_state", "to_state", "method",
        "data_file", "detail", "received_at"}),
    "cs_inventory": frozenset({"instrument_id", "name", "seen_at"}),
    "cs_requests": frozenset({
        "id", "instrument_id", "op", "args", "state", "issued_by", "issued_at", "expires_at",
        "delivered_at", "accepted_at", "finished_at", "detail", "error", "status_after"}),
    "sequences": frozenset({
        "id", "instrument_id", "state", "method", "created_by", "created_at", "updated_at",
        "started_at", "ended_at", "paused_at", "paused_by", "pause_reason", "qc_only_carrier",
        "first_ask_at", "lease_expires_at"}),
    "sequence_runs": frozenset({
        "id", "sequence_id", "position", "vial", "vial_pinned", "name", "kind", "method",
        "attempt", "data_file", "state", "state_detail", "batch_id", "added_in_qc_only",
        "started_at", "ended_at", "sample_id", "resolution", "resolved_by", "note", "leased_at",
        "offline", "updated_at"}),
    "qc_verdicts": frozenset({
        "id", "sample_id", "revision", "instrument_id", "run_id", "qc_name", "injection_dt", "at",
        "outcome", "reason", "cuts", "limits", "first", "updated_at"}),
    "alert_outbox": frozenset({
        "id", "at", "instrument_id", "event", "title", "body", "priority", "click", "dedupe_key",
        "state", "tries", "next_try_at", "sent_at", "error",
        # + v6
        "devices"}),
    # v5, lane W (every read and write is cs_store.vetting)
    "vetting_approvals": frozenset({
        "id", "instrument_id", "approved_at", "approved_by", "comment", "sample_ids",
        "qc_sample_id", "qc_outcome", "qc_overridden"}),
    # v6 (v9.3, Web Push devices; every read and write is push_devices.py)
    "push_subscriptions": frozenset({
        "id", "endpoint", "p256dh", "auth", "user_name", "label", "user_agent", "created_at",
        "updated_at", "last_try_at", "last_ok_at", "last_error", "last_error_at", "fails",
        "test_ok_at"}),
}


# ── time and encoding utilities ─────────────────────────────────────────────

def now_iso() -> str:
    """Current UTC time as the store's canonical timestamp string."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _ts(value: Union[None, str, datetime]) -> Optional[str]:
    """A tz-aware datetime or ISO string with an offset → canonical UTC string.

    Naive datetimes and offset-less strings raise ``ValueError``: a job time
    must never be guessed into UTC or local time.
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        value = datetime.fromisoformat(text)
    if not isinstance(value, datetime):
        raise ValueError(f"expected a tz-aware datetime, got {value!r}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"naive time {value!r}: store timestamps must be tz-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def local_dt(value: Union[str, datetime, date]) -> str:
    """Normalise to the instrument-clock form ``YYYY-MM-DD HH:MM:SS`` (naive local).

    Accepts a naive ``datetime``, a ``date`` (midnight), or an ISO string with
    ``T`` or a space, or a bare date. Aware datetimes and strings with an
    offset or ``Z`` raise ``ValueError``: callers send naive local times.
    """
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            raise ValueError(f"{value!r} has a UTC marker; send a naive local time")
        value = datetime.fromisoformat(text)
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime(value.year, value.month, value.day)
    if not isinstance(value, datetime):
        raise ValueError(f"not a date/time: {value!r}")
    if value.tzinfo is not None:
        raise ValueError(f"{value!r} is tz-aware; send a naive local time")
    return value.isoformat(sep=" ")


def is_backfill(live_since: Union[None, str, datetime], injection_dt: str) -> bool:
    """D11: an injection before ``live_since`` (or with ``live_since`` unset) is backfill."""
    if live_since is None or (isinstance(live_since, str) and not live_since.strip()):
        return True
    return local_dt(injection_dt) < local_dt(live_since)


def _enc(value: Any) -> Any:
    """JSON-encode dicts/lists (and other non-scalars); pass str/numbers/None through."""
    if value is None or isinstance(value, (str, int, float, bytes)):
        return value
    return json.dumps(value)


def _row(r: Optional[sqlite3.Row]) -> Optional[dict]:
    return None if r is None else dict(r)


def _rows(rs: Iterable[sqlite3.Row]) -> list[dict]:
    return [dict(r) for r in rs]


def _in(values: Sequence[Any]) -> str:
    return ", ".join("?" for _ in values)


def default_db_path() -> Path:
    """``paths.data_dir()/gc.db``. Raises ``RuntimeError`` without ``GC_DATA_DIR``."""
    d = paths.data_dir()
    if d is None:
        raise RuntimeError(f"{paths.DATA_ENV} is not set; the hub store needs a data folder")
    return d / DB_FILENAME


def _resolve(path: PathLike) -> Path:
    return default_db_path() if path is None else Path(path)


# ── connections and transactions ────────────────────────────────────────────

_local = threading.local()


def _txn_depth() -> int:
    return getattr(_local, "txn_depth", 0)


def open_db(path: PathLike = None, *, create: bool = False, readonly: bool = False) -> sqlite3.Connection:
    """Open a short-lived connection with the hub's pragmas.

    The file must already exist (``mode=rw``) unless ``create=True``
    (``migrate`` only); ``readonly=True`` opens ``mode=ro`` (backups).
    Autocommit mode: nothing is in a transaction unless ``write_txn`` (or a
    helper) begins one. The caller must close it; prefer ``with connection()``.
    Raises ``RuntimeError`` if this thread holds a write transaction.
    """
    if _txn_depth():
        raise RuntimeError("this thread holds a write transaction; "
                           "pass db=conn inside write_txn instead of opening a new connection")
    p = _resolve(path).resolve()
    if create:
        p.parent.mkdir(parents=True, exist_ok=True)
        mode = "rwc"
    else:
        mode = "ro" if readonly else "rw"
    conn = sqlite3.connect(f"{p.as_uri()}?mode={mode}", uri=True,
                           timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        if not readonly:
            mode_now = conn.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode_now).lower() != "wal":
                conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
    except BaseException:
        conn.close()
        raise
    return conn


@contextlib.contextmanager
def connection(db: Db = None) -> Iterator[sqlite3.Connection]:
    """Yield a connection: ``db`` itself if it is one, else a new one closed on exit."""
    if isinstance(db, sqlite3.Connection):
        yield db
        return
    conn = open_db(db)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def write_txn(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """``BEGIN IMMEDIATE`` ... ``COMMIT``.

    Any exception in the block, or a failed ``COMMIT`` (e.g. a deferred
    foreign key), rolls back and re-raises. Nested use (the connection is
    already in a transaction) opens a SAVEPOINT, rolled back on its own if
    the inner block raises. While the outer transaction is open, this thread
    may not open another connection (see ``open_db``).
    """
    if conn.in_transaction:
        _local.sp = getattr(_local, "sp", 0) + 1
        name = f"sp_{_local.sp}"
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute(f"ROLLBACK TO {name}")
                conn.execute(f"RELEASE {name}")
            raise
        conn.execute(f"RELEASE {name}")
        return
    conn.execute("BEGIN IMMEDIATE")
    _local.txn_depth = _txn_depth() + 1
    try:
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        try:
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        _local.txn_depth = _txn_depth() - 1


@contextlib.contextmanager
def _writing(db: Db) -> Iterator[sqlite3.Connection]:
    """A connection inside a write transaction (joining the caller's if any)."""
    with connection(db) as conn:
        with write_txn(conn):
            yield conn


def _require_txn(conn: sqlite3.Connection, what: str) -> None:
    if not isinstance(conn, sqlite3.Connection) or not conn.in_transaction:
        raise RuntimeError(f"{what} must be called inside write_txn(conn)")


# ── migrations ──────────────────────────────────────────────────────────────

def _backup_to(conn: sqlite3.Connection, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    out = sqlite3.connect(str(dest))
    try:
        conn.backup(out)
    finally:
        out.close()


def _pre_migrate_backup(conn: sqlite3.Connection, db_path: Path, from_version: int) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backups = db_path.parent / "backups"
    dest = backups / f"pre-migrate-{from_version}-{stamp}.db"
    i = 1
    while dest.exists():
        dest = backups / f"pre-migrate-{from_version}-{stamp}-{i}.db"
        i += 1
    _backup_to(conn, dest)
    log.info("store: pre-migrate backup written to %s", dest)
    return dest


def _check_columns(conn: sqlite3.Connection) -> None:
    missing = []
    for table, cols in REQUIRED_COLUMNS.items():
        have = {r["name"] for r in conn.execute(f'PRAGMA table_info("{table}")')}
        if not have:
            missing.append(table)
            continue
        missing += [f"{table}.{c}" for c in sorted(cols - have)]
    if missing:
        raise SchemaError("database is missing: " + ", ".join(missing))


def migrate(path: PathLike = None) -> int:
    """Create or upgrade the database to ``len(MIGRATIONS)``; return ``user_version``.

    Additive only. If the file existed and a step is pending, it is first
    copied to ``backups/pre-migrate-<v>-<ts>.db``. Each step runs in one
    ``BEGIN IMMEDIATE`` transaction with its ``user_version`` bump,
    re-reading the version under the lock so two processes can't apply a
    step twice. A newer ``user_version`` is logged and tolerated.
    """
    db_path = _resolve(path)
    target = len(MIGRATIONS)
    existed = db_path.exists() and db_path.stat().st_size > 0
    conn = open_db(db_path, create=True)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > target:
            log.warning("store: database user_version %s is newer than this code's %s; "
                        "carrying on (additive migrations)", version, target)
        elif version < target:
            if existed:
                _pre_migrate_backup(conn, db_path, version)
            while True:
                with write_txn(conn):
                    version = conn.execute("PRAGMA user_version").fetchone()[0]
                    if version >= target:
                        break
                    for stmt in MIGRATIONS[version]:
                        conn.execute(stmt)
                    conn.execute(f"PRAGMA user_version = {version + 1}")
                log.info("store: migrated to schema v%s", version + 1)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        _check_columns(conn)
        with write_txn(conn):
            for stmt in ENSURED_INDEXES:
                conn.execute(stmt)
        return version
    finally:
        conn.close()


# ── backups ─────────────────────────────────────────────────────────────────

_NIGHTLY_RE = re.compile(r"^gc-(\d{4}-\d{2}-\d{2})\.db$")


def backup_nightly(path: PathLike = None, keep: int = 14, *, settings_path: PathLike = None,
                   now: Optional[datetime] = None) -> Path:
    """``VACUUM INTO backups/gc-<date>.db`` plus a copy of ``settings.json``; prune to ``keep``.

    ``settings_path`` defaults to ``paths.settings_file()`` (the db's folder
    without ``GC_DATA_DIR``). ``now`` (local
    date) is injectable for tests. Returns the backup path.
    """
    if keep < 1:
        raise ValueError("keep must be at least 1")
    db_path = _resolve(path)
    day = (now or datetime.now()).strftime("%Y-%m-%d")
    backups = db_path.parent / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    dest = backups / f"gc-{day}.db"
    tmp = backups / f".gc-{day}.db.tmp"
    if tmp.exists():
        tmp.unlink()
    conn = open_db(db_path, readonly=True)
    try:
        conn.execute("VACUUM INTO ?", (str(tmp),))
    finally:
        conn.close()
    os.replace(tmp, dest)

    if settings_path is not None:
        settings = Path(settings_path)
    elif paths.data_dir() is not None:
        settings = paths.settings_file()
    else:                                  # a tool without GC_DATA_DIR: the db's own folder
        settings = db_path.parent / "settings.json"
    if settings.is_file():
        s_tmp = backups / f".settings-{day}.json.tmp"
        s_tmp.write_bytes(settings.read_bytes())
        os.replace(s_tmp, backups / f"settings-{day}.json")

    dated = sorted((m.group(1), p) for p in backups.iterdir()
                   if (m := _NIGHTLY_RE.match(p.name)))
    for old_day, old in dated[:max(0, len(dated) - keep)]:
        old.unlink()
        s = backups / f"settings-{old_day}.json"
        if s.exists():
            s.unlink()
    log.info("store: nightly backup written to %s", dest)
    return dest


# ── revisions ───────────────────────────────────────────────────────────────

_FROM_SAMPLE = object()     # add_revision: record the sample's current CDF

def add_revision(conn: sqlite3.Connection, sample_id: int, results: Any, *, reason: str,
                 by: Optional[str] = None, d86_uncorrected: Any = None,
                 calibration_used: Any = None, blank_used: Optional[int] = None,
                 corrections_used: Any = None, best_fit: Optional[str] = None,
                 fit_score: Optional[float] = None, flags: Any = None,
                 processed_at: Optional[str] = None, notes: Any = None,
                 cdf_sha256: Any = _FROM_SAMPLE, cdf_path: Any = _FROM_SAMPLE,
                 blank_cdf_sha256: Any = _FROM_SAMPLE, blank_cdf_path: Any = _FROM_SAMPLE) -> int:
    """Write the next ``sample_results`` revision and make it current.

    Must run inside ``write_txn(conn)``, so the revision, the export row and
    the status change commit together. Returns the new revision number
    (1 for the first). The spec's reasons are in ``REVISION_REASONS``.
    ``notes`` is structured JSON about how the revision was computed (e.g.
    ``{"blank_rejected": {"sample_id", "reason"}}``), ``None`` when there is
    nothing to say. ``cdf_sha256``/``cdf_path`` record the CDF that produced
    the revision; by default the sample's current file (both NULL for a
    result-only import). A caller that computed from another file (a conflict
    Replace) passes it. ``blank_cdf_sha256``/``blank_cdf_path`` record the
    blank *file* subtracted: by default the ``blank_used`` sample's current
    file (NULL without a blank); pass them (``None`` included) to record
    another, e.g. a kept blank's recorded file or a copied revision's.
    """
    _require_txn(conn, "add_revision")
    if blank_cdf_sha256 is _FROM_SAMPLE or blank_cdf_path is _FROM_SAMPLE:
        b = (conn.execute("SELECT cdf_sha256, cdf_path FROM samples WHERE id=?",
                          (blank_used,)).fetchone() if blank_used is not None else None)
        if blank_cdf_sha256 is _FROM_SAMPLE:
            blank_cdf_sha256 = b[0] if b is not None else None
        if blank_cdf_path is _FROM_SAMPLE:
            blank_cdf_path = b[1] if b is not None else None
    if cdf_sha256 is _FROM_SAMPLE or cdf_path is _FROM_SAMPLE:
        cur = conn.execute("SELECT cdf_sha256, cdf_path FROM samples WHERE id=?",
                           (sample_id,)).fetchone()
        if cdf_sha256 is _FROM_SAMPLE:
            cdf_sha256 = cur[0] if cur is not None else None
        if cdf_path is _FROM_SAMPLE:
            cdf_path = cur[1] if cur is not None else None
    rev = conn.execute("SELECT COALESCE(MAX(revision), 0) + 1 FROM sample_results WHERE sample_id=?",
                       (sample_id,)).fetchone()[0]
    conn.execute(
        'INSERT INTO sample_results(sample_id, revision, results, d86_uncorrected, '
        'calibration_used, blank_used, corrections_used, best_fit, fit_score, flags, '
        'reason, "by", processed_at, notes, cdf_sha256, cdf_path, blank_cdf_sha256, '
        'blank_cdf_path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (sample_id, rev, _enc(results), _enc(d86_uncorrected), _enc(calibration_used),
         blank_used, _enc(corrections_used), best_fit, fit_score, _enc(flags), reason, by,
         processed_at or now_iso(), _enc(notes), cdf_sha256, cdf_path, blank_cdf_sha256,
         blank_cdf_path))
    conn.execute("UPDATE samples SET current_revision=? WHERE id=?", (rev, sample_id))
    return rev


def get_revision(sample_id: int, revision: Optional[int] = None, *, db: Db = None) -> Optional[dict]:
    """One revision (``None`` = the sample's ``current_revision``), or ``None``."""
    with connection(db) as conn:
        if revision is None:
            r = conn.execute("SELECT current_revision FROM samples WHERE id=?", (sample_id,)).fetchone()
            if r is None or r[0] is None:
                return None
            revision = r[0]
        return _row(conn.execute("SELECT * FROM sample_results WHERE sample_id=? AND revision=?",
                                 (sample_id, revision)).fetchone())


def list_revisions(sample_id: int, *, db: Db = None) -> list[dict]:
    """Every revision of a sample, oldest first."""
    with connection(db) as conn:
        return _rows(conn.execute("SELECT * FROM sample_results WHERE sample_id=? ORDER BY revision",
                                  (sample_id,)))


# ── instruments ─────────────────────────────────────────────────────────────

class instruments:  # noqa: N801  (a namespace: store.instruments.get(...))
    """The ``instruments`` table."""

    COLUMNS = REQUIRED_COLUMNS["instruments"]

    @staticmethod
    def get(instrument_id: str, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM instruments WHERE id=?", (instrument_id,)).fetchone())

    @staticmethod
    def list(enabled_only: bool = False, *, db: Db = None) -> list[dict]:
        sql = "SELECT * FROM instruments" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY id"
        with connection(db) as conn:
            return _rows(conn.execute(sql))

    @staticmethod
    def upsert(fields: dict, *, db: Db = None) -> dict:
        """Insert or partially update one instrument; returns the stored row.

        ``fields['id']`` is required, and ``name`` is required on insert.
        Only the given columns change on update. ``created_at``/``updated_at``
        are maintained here; ``live_since`` is normalised with ``local_dt``.
        Unknown keys raise ``ValueError``.
        """
        fields = dict(fields)
        iid = fields.pop("id", None)
        if not iid:
            raise ValueError("instrument 'id' is required")
        unknown = set(fields) - (instruments.COLUMNS - {"id"})
        if unknown:
            raise ValueError(f"unknown instrument columns: {sorted(unknown)}")
        if fields.get("live_since") is not None:
            fields["live_since"] = local_dt(fields["live_since"])
        stamp = now_iso()
        fields.pop("created_at", None)
        fields["updated_at"] = stamp
        with _writing(db) as conn:
            exists = conn.execute("SELECT 1 FROM instruments WHERE id=?", (iid,)).fetchone()
            if exists:
                cols = sorted(fields)
                conn.execute(f"UPDATE instruments SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?",
                             [_enc(fields[c]) for c in cols] + [iid])
            else:
                fields["created_at"] = stamp
                cols = ["id"] + sorted(fields)
                conn.execute(f"INSERT INTO instruments({', '.join(cols)}) VALUES ({_in(cols)})",
                             [iid] + [_enc(fields[c]) for c in cols[1:]])
            return dict(conn.execute("SELECT * FROM instruments WHERE id=?", (iid,)).fetchone())


# ── corrections (D4b) ───────────────────────────────────────────────────────

class corrections:  # noqa: N801
    """Per-instrument D86 correction factors and their append-only audit."""

    @staticmethod
    def read(instrument_id: str, *, db: Db = None) -> Optional[dict]:
        """``{values: {cut: float}, updated_at, updated_by}`` or ``None`` if none are set.

        ``updated_at`` is the latest change; ``updated_by`` is who made it.
        This is ``corrections.StoreProvider``'s ``read_fn``.
        """
        with connection(db) as conn:
            rows = _rows(conn.execute(
                "SELECT cut, value, updated_at, updated_by FROM instrument_corrections "
                "WHERE instrument_id=?", (instrument_id,)))
        if not rows:
            return None
        latest = max(rows, key=lambda r: r["updated_at"])
        return {"values": {r["cut"]: r["value"] for r in rows},
                "updated_at": latest["updated_at"], "updated_by": latest["updated_by"]}

    @staticmethod
    def set_all(conn: sqlite3.Connection, instrument_id: str, values: dict, *, by: Optional[str],
                reason: str) -> int:
        """Write each **changed** cut in ``values`` (one timestamp) and audit it.

        Unchanged cuts are not touched (no ``updated_at``/``updated_by``
        bump, no audit row). Must run inside ``write_txn(conn)``. ``reason``
        is required. ``None``, non-numeric and non-finite values raise
        ``ValueError``. Returns how many cuts changed (a first-time cut
        counts, with ``old_value`` NULL in the audit).
        """
        _require_txn(conn, "corrections.set_all")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("a reason is required to change correction factors")
        if not values:
            raise ValueError("no correction values given")
        clean = {}
        for cut, v in values.items():
            if isinstance(v, bool) or not isinstance(v, (int, float, str)):
                raise ValueError(f"correction for {cut!r} is not a number: {v!r}")
            try:
                f = float(v)
            except ValueError:
                raise ValueError(f"correction for {cut!r} is not a number: {v!r}") from None
            if not math.isfinite(f):
                raise ValueError(f"correction for {cut!r} is not a finite number: {v!r}")
            clean[str(cut)] = f
        stamp = now_iso()
        old = {r["cut"]: r["value"] for r in conn.execute(
            "SELECT cut, value FROM instrument_corrections WHERE instrument_id=?", (instrument_id,))}
        changed = 0
        for cut, new in clean.items():
            prev = old.get(cut)
            if prev is not None and prev == new:
                continue  # unchanged: no updated_at/updated_by bump, no audit row
            conn.execute(
                "INSERT INTO instrument_corrections(instrument_id, cut, value, updated_at, updated_by) "
                "VALUES (?,?,?,?,?) ON CONFLICT(instrument_id, cut) DO UPDATE SET "
                "value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                (instrument_id, cut, new, stamp, by))
            conn.execute(
                "INSERT INTO corrections_audit(instrument_id, cut, old_value, new_value, "
                "changed_at, changed_by, reason) VALUES (?,?,?,?,?,?,?)",
                (instrument_id, cut, prev, new, stamp, by, reason.strip()))
            changed += 1
        return changed

    @staticmethod
    def audit(instrument_id: str, limit: int = 100, *, db: Db = None) -> list[dict]:
        """The audit trail, newest first."""
        with connection(db) as conn:
            return _rows(conn.execute(
                "SELECT * FROM corrections_audit WHERE instrument_id=? ORDER BY id DESC LIMIT ?",
                (instrument_id, int(limit))))


# ── samples ─────────────────────────────────────────────────────────────────

def _like_escape(q: str) -> str:
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _listify(v: Union[str, Sequence[Any]]) -> list:
    return [v] if isinstance(v, str) else list(v)


def _search_where(q, instrument, date_from, date_to, status, method_name, backfill,
                  time_unverifiable=None, ids=None, qbench_sent=None) -> tuple[str, list]:
    where, args = [], []
    if ids is not None:
        idl = [int(i) for i in ids]
        if idl:
            where.append(f"id IN ({_in(idl)})")
            args += idl
        else:
            where.append("0")               # an empty id list matches nothing
    if q:
        pat = f"%{_like_escape(str(q).strip())}%"
        where.append("(lab_id LIKE ? ESCAPE '\\' OR source_name LIKE ? ESCAPE '\\')")
        args += [pat, pat]
    if instrument:
        inst = _listify(instrument)
        where.append(f"instrument_id IN ({_in(inst)})")
        args += inst
    if date_from:
        where.append("injection_dt >= ?")
        args.append(local_dt(date_from))
    if date_to:
        if isinstance(date_to, str) and re.fullmatch(r"\s*\d{4}-\d{2}-\d{2}\s*", date_to):
            # a bare date is inclusive of that whole day
            where.append("injection_dt < ?")
            args.append(local_dt(date.fromisoformat(date_to.strip()) + timedelta(days=1)))
        elif isinstance(date_to, date) and not isinstance(date_to, datetime):
            where.append("injection_dt < ?")
            args.append(local_dt(date_to + timedelta(days=1)))
        else:
            where.append("injection_dt <= ?")
            args.append(local_dt(date_to))
    if status:
        st = _listify(status)
        where.append(f"status IN ({_in(st)})")
        args += st
    if method_name is not None:
        mn = _listify(method_name)
        where.append(f"method_name IN ({_in(mn)})")
        args += mn
    if backfill is not None:
        where.append("backfill = ?")
        args.append(1 if backfill else 0)
    if time_unverifiable is not None:
        where.append("time_unverifiable = ?")
        args.append(1 if time_unverifiable else 0)
    if qbench_sent is not None:
        # v5.0.0: "Not sent to QBench" = a final result never uploaded
        where.append("qbench_uploaded_at IS NOT NULL" if qbench_sent
                     else "(status = 'final' AND qbench_uploaded_at IS NULL)")
    return (" WHERE " + " AND ".join(where)) if where else "", args


def _check_status(status: str) -> None:
    if status not in STATUSES:
        raise ValueError(f"unknown sample status {status!r}")


def _check_dt_source(source: str) -> None:
    if source not in INJECTION_DT_SOURCES:
        raise ValueError(f"unknown injection_dt_source {source!r}")


class samples:  # noqa: N801
    """The ``samples`` table."""

    UPDATABLE = frozenset(REQUIRED_COLUMNS["samples"]
                          - {"id", "instrument_id", "received_at", "current_revision"})

    @staticmethod
    def insert_received(instrument_id: str, lab_id: str, injection_dt: str,
                        injection_dt_source: str, *, cdf_sha256: Optional[str],
                        cdf_path: Optional[str], method_name: Optional[str] = None,
                        source_name: Optional[str] = None, is_blank: int = 0,
                        backfill: int = 0, status: str = "received",
                        legacy_injection_dt: Optional[str] = None, time_corrected: int = 0,
                        legacy_unverified: int = 0, received_at: Optional[str] = None,
                        time_unverifiable: int = 0, db: Db = None) -> int:
        """Insert a new sample (status ``received`` by default); return its id.

        ``ValueError`` for a status outside ``STATUSES`` or a source outside
        ``INJECTION_DT_SOURCES``. ``sqlite3.IntegrityError`` on a duplicate
        sha256 (any instrument), a duplicate (instrument, lab ID, injection
        time) or an unknown instrument. A CDF-backed sample with
        ``method_name=None`` is stored with ``''``.
        """
        _check_status(status)
        _check_dt_source(injection_dt_source)
        if method_name is None and (cdf_sha256 is not None or cdf_path is not None):
            method_name = ""
        with _writing(db) as conn:
            cur = conn.execute(
                "INSERT INTO samples(instrument_id, lab_id, injection_dt, injection_dt_source, "
                "method_name, legacy_injection_dt, time_corrected, cdf_sha256, cdf_path, "
                "legacy_unverified, source_name, is_blank, status, backfill, received_at, "
                "time_unverifiable) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (instrument_id, lab_id, injection_dt, injection_dt_source, method_name,
                 legacy_injection_dt, int(time_corrected), cdf_sha256, cdf_path,
                 int(legacy_unverified), source_name, int(is_blank), status, int(backfill),
                 received_at or now_iso(), int(time_unverifiable)))
            return int(cur.lastrowid)

    @staticmethod
    def get(sample_id: int, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM samples WHERE id=?", (sample_id,)).fetchone())

    @staticmethod
    def find_by_sha(cdf_sha256: str, *, db: Db = None) -> Optional[dict]:
        """The sample holding this CDF, on any instrument."""
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM samples WHERE cdf_sha256=?", (cdf_sha256,)).fetchone())

    @staticmethod
    def find_by_key(instrument_id: str, lab_id: str, injection_dt: str, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute(
                "SELECT * FROM samples WHERE instrument_id=? AND lab_id=? AND injection_dt=?",
                (instrument_id, lab_id, injection_dt)).fetchone())

    @staticmethod
    def with_lab_id(lab_id: str, *, nocase: bool = False, db: Db = None) -> list[dict]:
        """Every sample whose lab ID is ``lab_id`` (``nocase``: ASCII
        case-insensitively; SQLite's NOCASE folds A–Z only), newest injection
        first (ties: newest id). Indexed (``samples_lab`` /
        ``samples_lab_nocase``), never a substring, no row limit."""
        where = "lab_id = ? COLLATE NOCASE" if nocase else "lab_id = ?"
        with connection(db) as conn:
            return _rows(conn.execute(
                f"SELECT * FROM samples WHERE {where} ORDER BY injection_dt DESC, id DESC",
                (lab_id,)))

    @staticmethod
    def find_by_legacy(instrument_id: str, lab_id: str, dt: str, *, db: Db = None) -> list[dict]:
        """Samples whose correct **or** v1 (legacy) injection time equals ``dt``.

        For matching v1 CSV rows (parity report, importer). Can return more
        than one sample (one's correct time may equal another's legacy
        string); legacy matches come first, then by id.
        """
        with connection(db) as conn:
            return _rows(conn.execute(
                "SELECT * FROM samples WHERE instrument_id=? AND lab_id=? "
                "AND (legacy_injection_dt=? OR injection_dt=?) "
                "ORDER BY (legacy_injection_dt IS ?) DESC, id",
                (instrument_id, lab_id, dt, dt, dt)))

    @staticmethod
    def mark_stopped(sample_id: int, why: str, *, db: Db = None) -> bool:
        """v9.5.1: ``sample_id`` is a stopped run (status ``stopped``, ``is_blank`` 0,
        ``error`` why). True when it changed."""
        with _writing(db) as conn:
            cur = conn.execute("UPDATE samples SET status='stopped', is_blank=0, error=? "
                               "WHERE id=? AND status<>'stopped'", (why, sample_id))
            return cur.rowcount > 0

    @staticmethod
    def latest_blank(instrument_id: str, at: str, method_names: Sequence[str], *,
                     exclude_sample_id: Optional[int] = None, exclude_ids: Sequence[int] = (),
                     db: Db = None) -> Optional[dict]:
        """The latest genuine blank (``is_blank=1``, with a stored CDF) on this
        instrument injected at or before ``at``, whose ``method_name`` is one of
        ``method_names`` (the names mapped to the sample's hub method). Blanks
        injected at the same time are ordered by ``cdf_sha256`` (the file's
        content), so the choice never depends on arrival order."""
        names = list(method_names)
        if not names:
            return None
        sql = (f"SELECT * FROM samples WHERE instrument_id=? AND is_blank=1 AND injection_dt<=? "
               f"AND cdf_path IS NOT NULL AND method_name IN ({_in(names)})")
        args: list = [instrument_id, local_dt(at)] + names
        if exclude_sample_id is not None:
            sql += " AND id<>?"
            args.append(exclude_sample_id)
        skip = [int(i) for i in (exclude_ids or ())]
        if skip:                          # v9.5.2: blanks a pick skipped (too short a run)
            sql += f" AND id NOT IN ({_in(skip)})"
            args.extend(skip)
        with connection(db) as conn:
            return _row(conn.execute(sql + " ORDER BY injection_dt DESC, cdf_sha256 DESC LIMIT 1", args).fetchone())

    @staticmethod
    def is_gated(sample_id: int, *, db: Db = None) -> bool:
        """True if the sample passes the export/QBench gate (``GATE_SQL``)."""
        with connection(db) as conn:
            return conn.execute(f"SELECT 1 FROM samples WHERE id=? AND {GATE_SQL}",
                                (sample_id,)).fetchone() is not None

    @staticmethod
    def methods_seen(instrument_id: str, *, db: Db = None) -> list[dict]:
        """``[{method_name, count, first_seen, last_seen}]`` by injection time, for
        the Instruments page. Result-only samples (NULL method) are left out."""
        with connection(db) as conn:
            return _rows(conn.execute(
                "SELECT method_name, COUNT(*) AS count, MIN(injection_dt) AS first_seen, "
                "MAX(injection_dt) AS last_seen FROM samples "
                "WHERE instrument_id=? AND method_name IS NOT NULL "
                "GROUP BY method_name ORDER BY method_name", (instrument_id,)))

    @staticmethod
    def set_status(sample_id: int, status: str, *, error: Optional[str] = None, db: Db = None) -> None:
        """Set ``status`` and ``error`` (cleared unless given). ``ValueError`` on an unknown status."""
        _check_status(status)
        with _writing(db) as conn:
            conn.execute("UPDATE samples SET status=?, error=? WHERE id=?", (status, error, sample_id))

    @staticmethod
    def update(sample_id: int, *, db: Db = None, **fields: Any) -> None:
        """Update whitelisted columns (e.g. ``cdf_path``, ``released_at``/``released_by``,
        ``qbench_revision``/``qbench_uploaded_at``, ``backfill``, ``is_blank``).
        ``id``, ``instrument_id``, ``received_at`` and ``current_revision``
        (only ``add_revision`` sets it) raise ``ValueError``."""
        if not fields:
            return
        bad = set(fields) - samples.UPDATABLE
        if bad:
            raise ValueError(f"cannot update sample columns: {sorted(bad)}")
        if "status" in fields:
            _check_status(fields["status"])
        if "injection_dt_source" in fields:
            _check_dt_source(fields["injection_dt_source"])
        cols = sorted(fields)
        with _writing(db) as conn:
            conn.execute(f"UPDATE samples SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?",
                         [_enc(fields[c]) for c in cols] + [sample_id])

    @staticmethod
    def search(q: Optional[str] = None, instrument: Union[None, str, Sequence[str]] = None,
               date_from: Union[None, str, datetime, date] = None,
               date_to: Union[None, str, datetime, date] = None,
               status: Union[None, str, Sequence[str]] = None, limit: int = 100,
               offset: int = 0, *, method_name: Union[None, str, Sequence[str]] = None,
               backfill: Optional[bool] = None, time_unverifiable: Optional[bool] = None,
               ids: Optional[Sequence[int]] = None, qbench_sent: Optional[bool] = None,
               db: Db = None) -> list[dict]:
        """Filter samples, newest injection first (ties: newest id first).

        ``q``: case-insensitive substring of ``lab_id`` or ``source_name``
        (LIKE wildcards are literal). ``instrument``/``status``/``method_name``:
        one value or a list. ``date_from``/``date_to`` are normalised with
        ``local_dt`` and compared with ``injection_dt``; a bare date
        ``date_to`` includes that whole day. ``backfill``: True/False/None.
        ``ids``: only these sample ids (an empty list matches nothing).
        ``qbench_sent``: True = uploaded to QBench; False = a final result
        not uploaded yet (the Samples page's "Not sent to QBench").
        """
        where, args = _search_where(q, instrument, date_from, date_to, status, method_name, backfill,
                                    time_unverifiable, ids, qbench_sent)
        with connection(db) as conn:
            return _rows(conn.execute(
                f"SELECT * FROM samples{where} ORDER BY injection_dt DESC, id DESC LIMIT ? OFFSET ?",
                args + [int(limit), int(offset)]))

    @staticmethod
    def search_ids(q: Optional[str] = None, instrument: Union[None, str, Sequence[str]] = None,
                   date_from: Union[None, str, datetime, date] = None,
                   date_to: Union[None, str, datetime, date] = None,
                   status: Union[None, str, Sequence[str]] = None, limit: int = 20000, *,
                   method_name: Union[None, str, Sequence[str]] = None,
                   backfill: Optional[bool] = None, qbench_sent: Optional[bool] = None,
                   db: Db = None) -> list[int]:
        """The ids ``search`` would match (same filters and order), at most
        ``limit``: the Samples page's "Select all N matching this filter"."""
        where, args = _search_where(q, instrument, date_from, date_to, status, method_name, backfill,
                                    None, None, qbench_sent)
        with connection(db) as conn:
            return [int(r[0]) for r in conn.execute(
                f"SELECT id FROM samples{where} ORDER BY injection_dt DESC, id DESC LIMIT ?",
                args + [int(limit)])]

    @staticmethod
    def count(q: Optional[str] = None, instrument: Union[None, str, Sequence[str]] = None,
              date_from: Union[None, str, datetime, date] = None,
              date_to: Union[None, str, datetime, date] = None,
              status: Union[None, str, Sequence[str]] = None, *,
              method_name: Union[None, str, Sequence[str]] = None,
              backfill: Optional[bool] = None, time_unverifiable: Optional[bool] = None,
              ids: Optional[Sequence[int]] = None, qbench_sent: Optional[bool] = None,
              db: Db = None) -> int:
        """How many samples ``search`` would match without paging."""
        where, args = _search_where(q, instrument, date_from, date_to, status, method_name, backfill,
                                    time_unverifiable, ids, qbench_sent)
        with connection(db) as conn:
            return int(conn.execute(f"SELECT COUNT(*) FROM samples{where}", args).fetchone()[0])


# ── export rows ─────────────────────────────────────────────────────────────

_EXPORT_COLS = 'seq, instrument_id, sample_id, revision, "row" AS line, hub_appended_at'


class export_rows:  # noqa: N801
    """The append-only export ledger. ``line`` is the frozen CSV line (column ``row``)."""

    @staticmethod
    def append_pending(conn: sqlite3.Connection, instrument_id: str, sample_id: int,
                       revision: int, line: str) -> int:
        """Record a newly final result's CSV line; return its ``seq``.

        Must run inside ``write_txn(conn)`` with the matching ``add_revision``.
        ``ValueError`` if the sample is missing or belongs to another instrument.
        """
        _require_txn(conn, "export_rows.append_pending")
        r = conn.execute("SELECT instrument_id FROM samples WHERE id=?", (sample_id,)).fetchone()
        if r is None:
            raise ValueError(f"sample {sample_id} does not exist")
        if r[0] != instrument_id:
            raise ValueError(f"sample {sample_id} belongs to {r[0]!r}, not {instrument_id!r}")
        cur = conn.execute('INSERT INTO export_rows(instrument_id, sample_id, revision, "row") '
                           "VALUES (?,?,?,?)", (instrument_id, sample_id, revision, line))
        return int(cur.lastrowid)

    @staticmethod
    def pending_hub_appends(instrument_id: str, *, db: Db = None) -> list[dict]:
        """Rows not yet appended to the hub-side CSV, ``seq`` ascending."""
        with connection(db) as conn:
            return _rows(conn.execute(
                f"SELECT {_EXPORT_COLS} FROM export_rows "
                "WHERE instrument_id=? AND hub_appended_at IS NULL ORDER BY seq", (instrument_id,)))

    @staticmethod
    def mark_hub_appended(seq: Union[int, Iterable[int]], *, at: Optional[str] = None,
                          db: Db = None) -> None:
        """Stamp one ``seq`` or several as appended; an existing stamp is kept."""
        seqs = [seq] if isinstance(seq, int) else list(seq)
        if not seqs:
            return
        stamp = at or now_iso()
        with _writing(db) as conn:
            conn.executemany("UPDATE export_rows SET hub_appended_at=? "
                             "WHERE seq=? AND hub_appended_at IS NULL",
                             [(stamp, s) for s in seqs])

    @staticmethod
    def rows_after(instrument_id: str, seq: int, limit: int = 500, *, db: Db = None) -> list[dict]:
        """This instrument's rows with ``seq`` greater than ``seq``, ascending (the agent pull)."""
        with connection(db) as conn:
            return _rows(conn.execute(
                f"SELECT {_EXPORT_COLS} FROM export_rows WHERE instrument_id=? AND seq>? "
                "ORDER BY seq LIMIT ?", (instrument_id, int(seq), int(limit))))


# ── jobs ────────────────────────────────────────────────────────────────────

def _job(r: Optional[sqlite3.Row]) -> Optional[dict]:
    if r is None:
        return None
    d = dict(r)
    if d.get("payload") is not None:
        try:
            d["payload"] = json.loads(d["payload"])
        except ValueError:
            pass  # a poison payload stays TEXT; claim_next fails such jobs
    return d


_EARLIER_NOT_BEFORE = ("CASE WHEN excluded.not_before IS NULL OR jobs.not_before IS NULL THEN NULL "
                       "WHEN excluded.not_before < jobs.not_before THEN excluded.not_before "
                       "ELSE jobs.not_before END")


def _is_replace(payload: Any) -> bool:
    """A conflict-Replace payload (``reason == 'replace'``): an admin's decision
    that a plain job for the same sample must never supersede or overwrite."""
    if isinstance(payload, (str, bytes)):
        try:
            payload = json.loads(payload)
        except ValueError:
            return False
    return isinstance(payload, dict) and payload.get("reason") == "replace"


def _carry_replace(conn: sqlite3.Connection, from_id: int, to_id: int) -> None:
    """``from_id`` is being superseded by ``to_id``: if it carries a Replace and
    the survivor doesn't, the survivor takes its payload."""
    a = conn.execute("SELECT payload FROM jobs WHERE id=?", (from_id,)).fetchone()
    b = conn.execute("SELECT payload FROM jobs WHERE id=?", (to_id,)).fetchone()
    if a is not None and b is not None and _is_replace(a["payload"]) and not _is_replace(b["payload"]):
        conn.execute("UPDATE jobs SET payload=? WHERE id=?", (a["payload"], to_id))


class jobs:  # noqa: N801
    """Durable job queue. States: ``queued`` → ``running`` → ``done`` | ``failed``
    (| ``superseded``, see the module docstring)."""

    @staticmethod
    def enqueue(kind: str, payload: Any, not_before: Union[None, str, datetime] = None, *,
                sample_id: Optional[int] = None, db: Db = None) -> int:
        """Queue a job; ``payload`` is JSON-encoded. Returns the job id.

        With ``sample_id``, at most one job per ``(kind, sample_id)`` is
        queued: a duplicate returns the queued job's id, **replaces its
        payload** (the last request's intent wins, e.g. a reprocess with
        ``by``/``use_current_blank``) and keeps the **earlier** ``not_before``
        of the two (NULL = now).
        """
        nb = _ts(not_before)
        body = json.dumps(payload)
        with _writing(db) as conn:
            if sample_id is not None and not _is_replace(payload):
                q = conn.execute("SELECT payload FROM jobs WHERE kind=? AND sample_id=? "
                                 "AND state='queued'", (kind, sample_id)).fetchone()
                if q is not None and _is_replace(q["payload"]):
                    body = q["payload"]         # a plain request never replaces a Replace
            if sample_id is None:
                cur = conn.execute(
                    "INSERT INTO jobs(kind, payload, state, attempts, not_before, created_at) "
                    "VALUES (?, ?, 'queued', 0, ?, ?)", (kind, body, nb, now_iso()))
                return int(cur.lastrowid)
            conn.execute(
                "INSERT INTO jobs(kind, payload, state, attempts, not_before, created_at, sample_id) "
                "VALUES (?, ?, 'queued', 0, ?, ?, ?) "
                "ON CONFLICT(kind, sample_id) WHERE state='queued' DO UPDATE SET "
                f"payload=excluded.payload, not_before={_EARLIER_NOT_BEFORE}",
                (kind, body, nb, now_iso(), sample_id))
            return int(conn.execute("SELECT id FROM jobs WHERE kind=? AND sample_id=? AND state='queued'",
                                    (kind, sample_id)).fetchone()[0])

    @staticmethod
    def enqueue_for_status(instrument_id: str, status: str, *, method_name: Optional[str] = None,
                           kind: str = "process", db: Db = None) -> int:
        """Queue ``kind`` (payload ``{"sample_id": id}``, due now) for every sample of
        this instrument in ``status`` (and ``method_name``, if given), in one
        statement. Samples that already have a queued job keep it (and its
        payload), brought forward to now. Returns the number of samples now
        queued."""
        _check_status(status)
        sql = ("INSERT INTO jobs(kind, payload, state, attempts, not_before, created_at, sample_id) "
               "SELECT ?, json_object('sample_id', id), 'queued', 0, NULL, ?, id FROM samples "
               "WHERE instrument_id=? AND status=?")
        args: list = [kind, now_iso(), instrument_id, status]
        if method_name is not None:
            sql += " AND method_name=?"
            args.append(method_name)
        sql += (" ORDER BY id ON CONFLICT(kind, sample_id) WHERE state='queued' "
                "DO UPDATE SET not_before=NULL")
        with _writing(db) as conn:
            return conn.execute(sql, args).rowcount

    @staticmethod
    def claim_next(now: Union[None, str, datetime] = None, *, kind: Optional[str] = None,
                   exclude_instruments: Sequence[str] = (), db: Db = None) -> Optional[dict]:
        """Atomically take the oldest due ``queued`` job (``not_before`` NULL or ≤ ``now``).

        Marks it ``running`` and increments ``attempts``; returns it with
        ``payload`` decoded, or ``None``. A job whose payload isn't JSON is
        marked ``failed`` and skipped. ``BEGIN IMMEDIATE`` makes the
        select-and-update exclusive, so two workers never claim one job.
        Jobs of samples on ``exclude_instruments`` (paused for a purge) are
        left queued, untouched.
        """
        stamp = _ts(now) or now_iso()
        excluded = [str(i) for i in exclude_instruments]
        sql = ("SELECT * FROM jobs WHERE state='queued' AND (not_before IS NULL OR not_before <= ?)"
               + (" AND kind=?" if kind else "")
               + (" AND NOT EXISTS (SELECT 1 FROM samples s WHERE s.id=jobs.sample_id "
                  f"AND s.instrument_id IN ({_in(excluded)}))" if excluded else "")
               + " ORDER BY id LIMIT 1")
        args = [stamp] + ([kind] if kind else []) + excluded
        with _writing(db) as conn:
            while True:
                r = conn.execute(sql, args).fetchone()
                if r is None:
                    return None
                try:
                    payload = json.loads(r["payload"]) if r["payload"] is not None else None
                except (ValueError, TypeError) as exc:
                    conn.execute("UPDATE jobs SET state='failed', last_error=?, finished_at=? WHERE id=?",
                                 (f"undecodable payload: {exc}", now_iso(), r["id"]))
                    log.error("store: job %s has an undecodable payload; marked failed", r["id"])
                    continue
                conn.execute("UPDATE jobs SET state='running', attempts=COALESCE(attempts, 0) + 1 "
                             "WHERE id=?", (r["id"],))
                job = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (r["id"],)).fetchone())
                job["payload"] = payload
                return job

    @staticmethod
    def complete(job_id: int, *, db: Db = None) -> None:
        with _writing(db) as conn:
            conn.execute("UPDATE jobs SET state='done', finished_at=? WHERE id=?", (now_iso(), job_id))

    @staticmethod
    def fail(job_id: int, error: Optional[str], retry_at: Union[None, str, datetime] = None, *,
             db: Db = None) -> None:
        """Record ``error``. With ``retry_at`` the job is queued again for then (or, if
        a twin is already queued for the same sample, it is ``superseded`` and the
        twin brought forward); without, it is ``failed``."""
        retry = _ts(retry_at)
        with _writing(db) as conn:
            if retry is None:
                conn.execute("UPDATE jobs SET state='failed', last_error=?, finished_at=? WHERE id=?",
                             (error, now_iso(), job_id))
                return
            me = conn.execute("SELECT kind, sample_id FROM jobs WHERE id=?", (job_id,)).fetchone()
            twin = None
            if me is not None and me["sample_id"] is not None:
                twin = conn.execute("SELECT id, not_before FROM jobs WHERE kind=? AND sample_id=? "
                                    "AND state='queued' AND id<>?",
                                    (me["kind"], me["sample_id"], job_id)).fetchone()
            if twin is None:
                conn.execute("UPDATE jobs SET state='queued', not_before=?, last_error=? WHERE id=?",
                             (retry, error, job_id))
                return
            if twin["not_before"] is not None and retry < twin["not_before"]:
                conn.execute("UPDATE jobs SET not_before=? WHERE id=?", (retry, twin["id"]))
            _carry_replace(conn, job_id, twin["id"])
            conn.execute("UPDATE jobs SET state='superseded', last_error=?, finished_at=? WHERE id=?",
                         (error, now_iso(), job_id))

    @staticmethod
    def requeue_stale_running(*, db: Db = None) -> int:
        """Put every ``running`` job back to ``queued`` (start-up only); return how many
        were running. A running job whose ``(kind, sample_id)`` already has a queued
        twin (or an older running twin) is ``superseded`` instead, and the queued
        twin becomes due now."""
        with _writing(db) as conn:
            n = conn.execute("SELECT COUNT(*) FROM jobs WHERE state='running'").fetchone()[0]
            conn.execute(
                "UPDATE jobs SET not_before=NULL WHERE state='queued' AND sample_id IS NOT NULL "
                "AND EXISTS (SELECT 1 FROM jobs r WHERE r.state='running' AND r.kind=jobs.kind "
                "AND r.sample_id=jobs.sample_id)")
            # a running Replace about to be superseded hands its payload to the survivor
            for r in conn.execute(
                    "SELECT r.id AS rid, o.id AS oid FROM jobs r JOIN jobs o ON o.kind=r.kind "
                    "AND o.sample_id=r.sample_id AND o.state='queued' WHERE r.state='running' "
                    "ORDER BY r.id").fetchall():
                _carry_replace(conn, r["rid"], r["oid"])
            conn.execute(
                "UPDATE jobs SET state='superseded', finished_at=? WHERE state='running' "
                "AND sample_id IS NOT NULL AND EXISTS (SELECT 1 FROM jobs o WHERE o.kind=jobs.kind "
                "AND o.sample_id=jobs.sample_id AND (o.state='queued' OR "
                "(o.state='running' AND o.id<jobs.id)))", (now_iso(),))
            conn.execute("UPDATE jobs SET state='queued' WHERE state='running'")
            return int(n)

    @staticmethod
    def prune_done(older_than: Union[str, datetime], *, db: Db = None) -> int:
        """Delete ``done``/``superseded`` jobs finished before ``older_than`` (tz-aware)."""
        cutoff = _ts(older_than)
        if cutoff is None:
            raise ValueError("older_than is required")
        with _writing(db) as conn:
            return conn.execute("DELETE FROM jobs WHERE state IN ('done', 'superseded') "
                                "AND finished_at IS NOT NULL AND finished_at < ?", (cutoff,)).rowcount

    @staticmethod
    def get(job_id: int, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _job(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    @staticmethod
    def list(state: Optional[str] = None, kind: Optional[str] = None, *, db: Db = None) -> list[dict]:
        """Jobs, oldest first, optionally filtered by state and kind."""
        where, args = [], []
        if state:
            where.append("state=?")
            args.append(state)
        if kind:
            where.append("kind=?")
            args.append(kind)
        sql = "SELECT * FROM jobs" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id"
        with connection(db) as conn:
            return [_job(r) for r in conn.execute(sql, args)]


# ── sample_cache, settings_kv, conflicts ────────────────────────────────────

class sample_cache:  # noqa: N801
    """Flags and best-fit cache, one row per sample (replaces the JSON caches)."""

    FIELDS = frozenset(REQUIRED_COLUMNS["sample_cache"] - {"sample_id"})

    @staticmethod
    def get(sample_id: int, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM sample_cache WHERE sample_id=?", (sample_id,)).fetchone())

    @staticmethod
    def put(sample_id: int, *, db: Db = None, **fields: Any) -> None:
        """Upsert; only the fields given change (``rules_fingerprint``, ``flags``,
        ``bestfit_fingerprint``, ``best_fit``, ``fit_score``)."""
        bad = set(fields) - sample_cache.FIELDS
        if bad:
            raise ValueError(f"unknown sample_cache fields: {sorted(bad)}")
        cols = sorted(fields)
        with _writing(db) as conn:
            conn.execute("INSERT OR IGNORE INTO sample_cache(sample_id) VALUES (?)", (sample_id,))
            if cols:
                conn.execute(f"UPDATE sample_cache SET {', '.join(f'{c}=?' for c in cols)} WHERE sample_id=?",
                             [_enc(fields[c]) for c in cols] + [sample_id])


class import_runs:  # noqa: N801
    """One row per real (not dry) history import run (plan 2D): who, when, the
    sources (``{processed_dir, results_csv, csv_sha256, aliases}``) and the
    summary counts; ``stopped`` says why a run ended early."""

    @staticmethod
    def start(instrument_id: str, *, by: Optional[str], sources: Any, db: Db = None) -> int:
        with _writing(db) as conn:
            cur = conn.execute(
                'INSERT INTO import_runs(instrument_id, started_at, "by", sources) VALUES (?,?,?,?)',
                (instrument_id, now_iso(), by, _enc(sources)))
            return int(cur.lastrowid)

    @staticmethod
    def progress(run_id: int, counts: Any, *, db: Db = None) -> None:
        """The counts so far of a run still going (after each committed batch),
        so a run the process died in can say how far it got."""
        with _writing(db) as conn:
            conn.execute("UPDATE import_runs SET counts=? WHERE id=? AND finished_at IS NULL",
                         (_enc(counts), run_id))

    @staticmethod
    def unfinished(*, db: Db = None) -> list:
        """Runs with no ``finished_at``: the process died while they ran."""
        with connection(db) as conn:
            return _rows(conn.execute("SELECT * FROM import_runs WHERE finished_at IS NULL "
                                      "ORDER BY id"))

    @staticmethod
    def finish(run_id: int, counts: Any, *, stopped: Optional[str] = None, db: Db = None) -> None:
        with _writing(db) as conn:
            conn.execute("UPDATE import_runs SET finished_at=?, counts=?, stopped=? WHERE id=?",
                         (now_iso(), _enc(counts), stopped, run_id))

    @staticmethod
    def list(instrument_id: Optional[str] = None, *, db: Db = None) -> list:
        sql, args = "SELECT * FROM import_runs", []
        if instrument_id is not None:
            sql, args = sql + " WHERE instrument_id=?", [instrument_id]
        with connection(db) as conn:
            return _rows(conn.execute(sql + " ORDER BY id DESC", args))


class settings_kv:  # noqa: N801
    """Hub-wide key/value settings (admin hash, etc.). Values are TEXT."""

    @staticmethod
    def get(key: str, default: Optional[str] = None, *, db: Db = None) -> Optional[str]:
        with connection(db) as conn:
            r = conn.execute("SELECT value FROM settings_kv WHERE key=?", (key,)).fetchone()
            return default if r is None else r[0]

    @staticmethod
    def set(key: str, value: Any, *, db: Db = None) -> None:
        with _writing(db) as conn:
            conn.execute("INSERT INTO settings_kv(key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, _enc(value)))

    @staticmethod
    def delete(key: str, *, db: Db = None) -> None:
        with _writing(db) as conn:
            conn.execute("DELETE FROM settings_kv WHERE key=?", (key,))


class conflicts:  # noqa: N801
    """Same (instrument, lab ID, injection time) received with a different CDF."""

    @staticmethod
    def add(instrument_id: str, lab_id: str, injection_dt: str, existing_sample_id: Optional[int],
            cdf_sha256: str, cdf_path: str, *, received_at: Optional[str] = None,
            db: Db = None) -> int:
        with _writing(db) as conn:
            cur = conn.execute(
                "INSERT INTO conflicts(instrument_id, lab_id, injection_dt, existing_sample_id, "
                "cdf_sha256, cdf_path, received_at) VALUES (?,?,?,?,?,?,?)",
                (instrument_id, lab_id, injection_dt, existing_sample_id, cdf_sha256, cdf_path,
                 received_at or now_iso()))
            return int(cur.lastrowid)

    @staticmethod
    def get(conflict_id: int, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM conflicts WHERE id=?", (conflict_id,)).fetchone())

    @staticmethod
    def set_error(conflict_id: int, error: Optional[str], *, db: Db = None) -> None:
        """Record (or clear, with ``None``) why the last Replace attempt failed.
        ``ValueError`` if the conflict is missing."""
        with _writing(db) as conn:
            if conn.execute("UPDATE conflicts SET error=? WHERE id=?",
                            (error, conflict_id)).rowcount != 1:
                raise ValueError(f"conflict {conflict_id} is missing")

    @staticmethod
    def list(instrument_id: Optional[str] = None, unresolved_only: bool = True, *,
             db: Db = None) -> list[dict]:
        """Conflicts, oldest first."""
        where, args = [], []
        if instrument_id:
            where.append("instrument_id=?")
            args.append(instrument_id)
        if unresolved_only:
            where.append("resolved IS NULL")
        sql = "SELECT * FROM conflicts" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id"
        with connection(db) as conn:
            return _rows(conn.execute(sql, args))

    @staticmethod
    def find_by_sha(cdf_sha256: str, unresolved_only: bool = True, *, db: Db = None) -> Optional[dict]:
        """The newest conflict holding this CDF (a re-sent conflicting file dedupes on it)."""
        sql = "SELECT * FROM conflicts WHERE cdf_sha256=?"
        if unresolved_only:
            sql += " AND resolved IS NULL"
        with connection(db) as conn:
            return _row(conn.execute(sql + " ORDER BY id DESC LIMIT 1", (cdf_sha256,)).fetchone())

    @staticmethod
    def resolve(conflict_id: int, resolution: str, *, by: str, db: Db = None) -> None:
        """Record the admin's choice. ``ValueError`` if the resolution is unknown or
        the conflict is missing or already resolved. (Replacing the sample's CDF
        is the caller's job, in the same ``write_txn`` if it passes ``db=conn``.)"""
        if resolution not in CONFLICT_RESOLUTIONS:
            raise ValueError(f"unknown conflict resolution {resolution!r}")
        with _writing(db) as conn:
            n = conn.execute("UPDATE conflicts SET resolved=?, resolved_by=?, resolved_at=?, error=NULL "
                             "WHERE id=? AND resolved IS NULL",
                             (resolution, by, now_iso(), conflict_id)).rowcount
            if n != 1:
                raise ValueError(f"conflict {conflict_id} is missing or already resolved")


# ── comments and the report log (schema v2) ─────────────────────────────────

class comment_presets:  # noqa: N801
    """The one-click comment texts (admin-managed). Deactivated, never deleted."""

    FIELDS = frozenset({"text", "active", "sort"})

    @staticmethod
    def list(include_inactive: bool = False, *, db: Db = None) -> list[dict]:
        sql = "SELECT * FROM comment_presets"
        if not include_inactive:
            sql += " WHERE active=1"
        with connection(db) as conn:
            return _rows(conn.execute(sql + " ORDER BY sort, id"))

    @staticmethod
    def get(preset_id: int, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM comment_presets WHERE id=?",
                                     (preset_id,)).fetchone())

    @staticmethod
    def count_active(*, db: Db = None) -> int:
        with connection(db) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM comment_presets WHERE active=1")
                       .fetchone()[0])

    @staticmethod
    def add(text: str, *, created_by: Optional[str] = None, db: Db = None) -> int:
        now = now_iso()
        with _writing(db) as conn:
            nxt = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM comment_presets").fetchone()[0]
            cur = conn.execute(
                "INSERT INTO comment_presets(text, sort, active, created_by, created_at, updated_at) "
                "VALUES (?,?,1,?,?,?)", (text, nxt, created_by, now, now))
            return int(cur.lastrowid)

    @staticmethod
    def update(preset_id: int, *, db: Db = None, **fields: Any) -> None:
        """Change ``text``/``active``/``sort``; ``ValueError`` on another field or a
        missing preset."""
        bad = set(fields) - comment_presets.FIELDS
        if bad:
            raise ValueError(f"unknown comment_presets fields: {sorted(bad)}")
        cols = sorted(fields)
        with _writing(db) as conn:
            n = conn.execute(
                f"UPDATE comment_presets SET {', '.join(f'{c}=?' for c in cols + ['updated_at'])} "
                "WHERE id=?", [fields[c] for c in cols] + [now_iso(), preset_id]).rowcount
            if n != 1:
                raise ValueError(f"comment preset {preset_id} is missing")

    @staticmethod
    def reorder(ids: Sequence[int], *, db: Db = None) -> None:
        """``sort`` = position in ``ids`` (1-based). Presets not named keep theirs."""
        now = now_iso()
        with _writing(db) as conn:
            for pos, pid in enumerate(ids, start=1):
                if conn.execute("UPDATE comment_presets SET sort=?, updated_at=? WHERE id=?",
                                (pos, now, pid)).rowcount != 1:
                    raise ValueError(f"comment preset {pid} is missing")


class sample_comments:  # noqa: N801
    """Comments on a sample (preset, free text or annotation span). Soft delete only."""

    @staticmethod
    def add(sample_id: int, *, text: str, source: str, author_initials: str,
            author_ip: Optional[str], revision: Optional[int], preset_id: Optional[int] = None,
            t0: Optional[float] = None, t1: Optional[float] = None,
            created_at: Optional[str] = None, author_name: Optional[str] = None,
            db: Db = None) -> int:
        if source not in COMMENT_SOURCES:
            raise ValueError(f"unknown comment source {source!r}")
        with _writing(db) as conn:
            cur = conn.execute(
                "INSERT INTO sample_comments(sample_id, revision, text, preset_id, source, t0, t1, "
                "author_initials, author_ip, created_at, author_name) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (sample_id, revision, text, preset_id, source, t0, t1, author_initials,
                 author_ip, created_at or now_iso(), author_name))
            return int(cur.lastrowid)

    @staticmethod
    def get(comment_id: int, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM sample_comments WHERE id=?",
                                     (comment_id,)).fetchone())

    @staticmethod
    def list(sample_id: int, include_deleted: bool = False, *, db: Db = None) -> list[dict]:
        """The sample's comments, oldest first (``created_at``, then ``id``)."""
        sql = "SELECT * FROM sample_comments WHERE sample_id=?"
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        with connection(db) as conn:
            return _rows(conn.execute(sql + " ORDER BY created_at, id", (sample_id,)))

    @staticmethod
    def count_active(sample_id: int, *, db: Db = None) -> int:
        with connection(db) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM sample_comments WHERE sample_id=? "
                                    "AND deleted_at IS NULL", (sample_id,)).fetchone()[0])

    @staticmethod
    def soft_delete(comment_id: int, *, deleted_by_initials: str, deleted_by_ip: Optional[str],
                    deleted_by_name: Optional[str] = None, db: Db = None) -> bool:
        """Mark deleted (who, from where, when). ``False`` if missing or already deleted."""
        with _writing(db) as conn:
            return conn.execute(
                "UPDATE sample_comments SET deleted_at=?, deleted_by_initials=?, deleted_by_ip=?, "
                "deleted_by_name=? WHERE id=? AND deleted_at IS NULL",
                (now_iso(), deleted_by_initials, deleted_by_ip, deleted_by_name,
                 comment_id)).rowcount == 1


class report_log:  # noqa: N801
    """One row per report PDF produced (download, ZIP entry, QBench upload): the
    record of what was reported. Append-only."""

    FIELDS = frozenset(REQUIRED_COLUMNS["report_log"] - {"id", "sample_id", "kind"})

    @staticmethod
    def add(sample_id: int, *, kind: str, db: Db = None, **fields: Any) -> int:
        if kind not in REPORT_KINDS:
            raise ValueError(f"unknown report kind {kind!r}")
        bad = set(fields) - report_log.FIELDS
        if bad:
            raise ValueError(f"unknown report_log fields: {sorted(bad)}")
        fields.setdefault("created_at", now_iso())
        cols = sorted(fields)
        with _writing(db) as conn:
            cur = conn.execute(
                f"INSERT INTO report_log(sample_id, kind, {', '.join(cols)}) "
                f"VALUES (?, ?, {_in(cols)})", [sample_id, kind] + [fields[c] for c in cols])
            return int(cur.lastrowid)

    @staticmethod
    def list(sample_id: int, *, db: Db = None) -> list[dict]:
        with connection(db) as conn:
            return _rows(conn.execute("SELECT * FROM report_log WHERE sample_id=? "
                                      "ORDER BY created_at, id", (sample_id,)))


class web_sessions:  # noqa: N801
    """Browser sessions (schema v3, sign-in). Only ``token_hash`` (the sha256
    of the cookie value) is stored; ``web_auth`` owns the rules (idle and
    absolute expiry, the cache, the throttle). Times are ``now_iso()`` strings,
    which sort as times."""

    @staticmethod
    def add(token_hash: str, *, name: str, method: str, ip: Optional[str],
            user_agent: Optional[str], expires_at: str, created_at: Optional[str] = None,
            db: Db = None) -> int:
        if method not in WEB_SESSION_METHODS:
            raise ValueError(f"unknown sign-in method {method!r}")
        at = created_at or now_iso()
        ua = user_agent[:USER_AGENT_MAX] if isinstance(user_agent, str) else None
        with _writing(db) as conn:
            cur = conn.execute(
                "INSERT INTO web_sessions(token_hash, name, method, created_at, last_seen, "
                "expires_at, ip, user_agent) VALUES (?,?,?,?,?,?,?,?)",
                (token_hash, name, method, at, at, _ts(expires_at), ip, ua))
            return int(cur.lastrowid)

    @staticmethod
    def get(session_id: int, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM web_sessions WHERE id=?",
                                     (session_id,)).fetchone())

    @staticmethod
    def get_by_hash(token_hash: str, *, db: Db = None) -> Optional[dict]:
        with connection(db) as conn:
            return _row(conn.execute("SELECT * FROM web_sessions WHERE token_hash=?",
                                     (token_hash,)).fetchone())

    @staticmethod
    def touch_many(last_seen: dict, *, db: Db = None) -> None:
        """``{id: now_iso string}``: record when each session was last used
        (never moves ``last_seen`` backwards)."""
        if not last_seen:
            return
        with _writing(db) as conn:
            conn.executemany("UPDATE web_sessions SET last_seen=? WHERE id=? AND last_seen < ?",
                             [(at, sid, at) for sid, at in last_seen.items()])

    @staticmethod
    def revoke(session_id: int, *, db: Db = None) -> bool:
        with _writing(db) as conn:
            return conn.execute("UPDATE web_sessions SET revoked_at=? WHERE id=? AND "
                                "revoked_at IS NULL", (now_iso(), session_id)).rowcount == 1

    @staticmethod
    def _revoke_where(where: str, args: tuple, db: Db) -> list:
        with _writing(db) as conn:
            ids = [r[0] for r in conn.execute(
                f"SELECT id FROM web_sessions WHERE revoked_at IS NULL AND {where}", args)]
            if ids:
                conn.execute(f"UPDATE web_sessions SET revoked_at=? WHERE id IN ({_in(ids)})",
                             (now_iso(), *ids))
            return ids

    @staticmethod
    def revoke_name(name: str, *, db: Db = None) -> list:
        """Revoke every session of this account name (case-insensitive); their ids."""
        return web_sessions._revoke_where("lower(name) = lower(?)", (name,), db)

    @staticmethod
    def revoke_method(method: str, *, db: Db = None) -> list:
        return web_sessions._revoke_where("method = ?", (method,), db)

    @staticmethod
    def revoke_name_prefix(prefix: str, *, db: Db = None) -> list:
        """v10.1: revoke every live session whose name starts with ``prefix`` (ASCII
        case-insensitive: a LabCore device key's "Device: …"); ``[(id, name)]``."""
        pat = prefix.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with _writing(db) as conn:
            rows = [(r[0], r[1]) for r in conn.execute(
                "SELECT id, name FROM web_sessions WHERE revoked_at IS NULL AND lower(name) LIKE ? ESCAPE '\\'",
                (pat,))]
            if rows:
                ids = [r[0] for r in rows]
                conn.execute(f"UPDATE web_sessions SET revoked_at=? WHERE id IN ({_in(ids)})", (now_iso(), *ids))
            return rows

    @staticmethod
    def list_active(*, idle_seconds: Optional[float] = None, db: Db = None) -> list[dict]:
        """Sessions not revoked, not past ``expires_at`` and (with
        ``idle_seconds``) used within that long; most recently used first."""
        now = datetime.now(timezone.utc)
        sql = "SELECT * FROM web_sessions WHERE revoked_at IS NULL AND expires_at > ?"
        args: list = [_ts(now)]
        if idle_seconds is not None:
            sql += " AND last_seen > ?"
            args.append(_ts(now - timedelta(seconds=idle_seconds)))
        with connection(db) as conn:
            return _rows(conn.execute(sql + " ORDER BY last_seen DESC, id DESC", args))

    @staticmethod
    def prune(*, older_than_days: float = 30, idle_seconds: float, db: Db = None) -> int:
        """Delete sessions that ended (revoked, past ``expires_at`` or idle
        out) more than ``older_than_days`` ago. Returns how many."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days)
        with _writing(db) as conn:
            return conn.execute(
                "DELETE FROM web_sessions WHERE (revoked_at IS NOT NULL AND revoked_at < ?) "
                "OR expires_at < ? OR last_seen < ?",
                (_ts(cutoff), _ts(cutoff), _ts(cutoff - timedelta(seconds=idle_seconds)))
            ).rowcount


class instrument_events:  # noqa: N801
    """Who did what to an instrument (schema v4): installer downloads, token
    revokes, calibration and corrections saved, methods mapped, the export
    path and ``live_since`` set. Append-only; ``detail`` is stored as JSON."""

    @staticmethod
    def add(db: Db, instrument_id: str, kind: str, *, by: Optional[str],
            detail: Any = None, at: Optional[str] = None) -> int:
        """Record one event; inside ``write_txn(conn)`` pass ``conn`` so it
        commits (or rolls back) with the change it records."""
        if kind not in EVENT_KINDS:
            raise ValueError(f"unknown instrument event kind {kind!r}")
        text = None if detail is None else json.dumps(detail, sort_keys=True)
        with _writing(db) as conn:
            cur = conn.execute(
                'INSERT INTO instrument_events(instrument_id, kind, "by", at, detail) '
                "VALUES (?, ?, ?, ?, ?)", (instrument_id, kind, by, at or now_iso(), text))
            return int(cur.lastrowid)

    @staticmethod
    def _decode(r: dict) -> dict:
        try:
            r["detail"] = json.loads(r["detail"]) if r.get("detail") else None
        except ValueError:
            r["detail"] = None
        return r

    @staticmethod
    def list(instrument_id: Optional[str] = None, limit: int = 100, *, db: Db = None) -> list[dict]:
        """Newest first (by ``at``, then id)."""
        limit = max(1, min(int(limit), 1000))
        with connection(db) as conn:
            if instrument_id is None:
                rows = conn.execute("SELECT * FROM instrument_events ORDER BY at DESC, id DESC "
                                    "LIMIT ?", (limit,))
            else:
                rows = conn.execute("SELECT * FROM instrument_events WHERE instrument_id=? "
                                    "ORDER BY at DESC, id DESC LIMIT ?", (instrument_id, limit))
            return [instrument_events._decode(r) for r in _rows(rows)]

    @staticmethod
    def latest_by_kind(instrument_id: str, *, db: Db = None) -> dict:
        """``{kind: newest event of that kind}`` for one instrument."""
        out: dict = {}
        with connection(db) as conn:
            for r in _rows(conn.execute(
                    "SELECT * FROM instrument_events WHERE instrument_id=? "
                    "ORDER BY at DESC, id DESC", (instrument_id,))):
                out.setdefault(r["kind"], instrument_events._decode(r))
        return out
