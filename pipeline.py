"""The hub's ingest pipeline (phase 2, 2A1): ``submit`` and the ``Worker``.

Every CDF enters through ``submit``. It is stored once (by sha256) under the
data folder, recorded as a ``received`` sample, and a durable ``process``
job is queued. One ``Worker`` thread per process claims those jobs and runs
the status machine (spec, "Status machine"):

1. the CDF's method name is missing → ``review_method``; not in the
   instrument's ``method_map``, or mapped to a hub method that isn't
   registered → ``other_method`` (stored, never processed);
2. the instrument's calibration is unusable → ``awaiting_calibration``
   (queued again by ``on_calibration_saved``);
3. the blank is the latest genuine blank on the same instrument injected at
   or before the sample, whose method maps to the same hub method. A sample
   whose name is a blank name (``is_blank_name``) is never blank-subtracted,
   genuine or not (v1);
4. corrections come from the provider; ``CorrectionsUnavailable`` →
   ``pending_corrections`` and the job is retried in 5 minutes; a
   ``sqlite3.Error`` or ``OSError`` reading them leaves the sample as it was
   and retries in 60 s (never ``error``); anything else is an ``error``;
5. otherwise the method computes the result (outside any transaction, with
   ``strict_blank``), then **one** ``write_txn`` writes the revision, the
   export row (only when the gate passes: ``backfill=0`` or released) and
   ``status='final'``, and completes the job. If the sample's file or
   current revision changed while it was computed, or (for a freshly chosen
   blank) ``latest_blank`` now gives a different answer, nothing is written
   and the job is requeued;
6. any other exception → ``error`` with the message.

**The blank recorded is the blank subtracted.** ``blank_used`` is set only
when ``compute`` reports ``blank_applied``. A blank that can't be read
(``BlankUnreadable``, or its stored file is missing) is an ``error``. A blank
``compute`` rejects at subtraction (``BlankRejected``: it carries too much
signal for this sample, or leaves no elution window) is dropped: the sample
is computed with **no** blank (never an earlier one), ``blank_used`` is NULL,
the revision's ``notes`` say ``{"blank_rejected": {"sample_id", "reason"}}``,
and a warning is logged.

**Late blanks.** When a genuine blank arrives whose injection time is before
samples already processed, those ``final`` samples (same instrument, same
hub method, injected from this blank up to the next genuine blank, whose
recorded blank is older or none) get ``samples.review_note`` and one
notification is raised. Nothing is reprocessed; a reprocess that picks the
current blank clears the note.

Public API
==========

::

    submit(instrument_id, cdf, mtime=None, source_name=None, *, conf=None,
           data_dir=None, db=None, notifier=None, force_backfill=False) -> SubmitResult
        # cdf: bytes, or a path (read only; mtime and source_name default to
        # the file's). Raises UnknownInstrument, InstrumentDisabled, SubmitRejected.
        # force_backfill: a created sample is backfill whatever live_since says
        # (the folder loader's "load as history" option).
        # The 2B1 ingest route maps InstrumentDisabled to 403 (the agent holds
        # and retries later) and every other SubmitRejected to 400 (the agent
        # marks the file rejected). InstrumentPaused (an admin purge of that
        # instrument is running) is a 503: the agent backs off and retries.
    pause_instrument(instrument_id, reason='purge in progress')   resume_instrument(id)
    paused_instruments() -> frozenset      instrument_paused(id) -> bool
        # per process, in memory: the Worker claims none of a paused
        # instrument's jobs and submit refuses its files (the v4.0 purge)
    SubmitResult(outcome, sha256, sample_id, status, conflict_id, instrument_id, message)
        # outcome: 'created' | 'duplicate' | 'cross_instrument' | 'conflict'
    is_blank_name(name) -> bool
    cdf_problem(path) -> str | None      # truncated / no intensity data (submit refuses)
    existing_result(sha, instrument_id, db) -> SubmitResult | None   # already held? (also 2D)
    genuine_blank(path, lab_id, conf) -> int     safe_stem(lab_id) -> str
    rel_path(path, data_dir) -> str              load_conf() -> dict
    v1_time_forms(raw_stamp, *known) -> list[str]         # every time v1 may have written
    match_result_only(conn, instrument_id, lab_id, forms, injection_dt) -> ResultOnlyMatch
    find_result_only(conn, instrument_id, lab_id, forms, injection_dt=None) -> dict | None
    unmapped_method_note(inst, method_name) -> str | None
    attach_cdf_to_result_only(conn, sample_id, *, cdf_sha256, cdf_path, method_name,
        injection_dt, injection_dt_source, source_name, is_blank=0,
        legacy_injection_dt=None, status=None) -> dict   # in write_txn; submit and the 2D importer
    export_to_lims(sample_id, *, by, db=None, data_dir=None, format_line=None,
                   notifier=None) -> {revision, seq}
    release_backfill(sample_id, *, by, db=None, data_dir=None, format_line=None,
                     notifier=None) -> seq
    lem_line_note(line) -> str | None   # v5.1.0: the review note for a line LEM misreads
    resolve_conflict_replace(conflict_id, *, by, conf=None, db=None, data_dir=None) -> job id
    revision_blank_path(sample_id, revision=None, *, db=None, data_dir=None) -> Path | None
    request_reprocess(sample_id, *, by=None, use_current_blank=False,
                      use_current_corrections=False, db=None) -> int (job id)
    on_calibration_saved(instrument_id, *, db=None) -> int      # queues awaiting_calibration
    on_method_mapped(instrument_id, method_name, *, db=None) -> int   # queues other_method
    requeue_on_start(*, db=None) -> dict
    sweep_incoming(data_dir, min_age_seconds=600) -> int       # start-up

    Worker(*, db=None, data_dir=None, conf_fn=None, corrections_provider=None,
           format_line=None, notifier=None, poll_seconds=2.0, now_fn=None,
           on_final=None)     # on_final(sample_id): after a final revision commits
        .start()            # one per process (another running → RuntimeError);
                            # sweeps .incoming, requeue_on_start, then the thread.
                            # After a stop() that timed out, waits for the old thread.
        .stop(timeout=10)   .wake()   .is_alive()
        .run_once() -> bool       # one due job, in the caller's thread
        .run_until_idle() -> int  # every due job; returns how many ran

``instruments.startup(app_conf, notifier, ...)`` does migrate → gc1
bootstrap → ``Worker.start()`` in one call, with ``format_line=exports.format_line``.

Injection points:

* ``corrections_provider``: an object with ``get(instrument_row) ->
  corrections.Corrections`` (e.g. ``corrections.StoreProvider(read_fn)`` in
  D4b), or a callable ``(global_conf) -> provider``. Default: the hub's
  own corrections, ``corrections.StoreProvider`` over this Worker's store
  (an instrument with no saved values is ``pending_corrections``), so hub
  edits can never be silently ignored. ``hub.start`` seeds gc1 once from
  the phase-1 file; tests that want the file pass
  ``lambda conf: corrections.FileProvider(conf['correction_factors_json'])``.
* ``format_line(results_json, source_file) -> str``: the frozen export line.
  ``results_json`` is the revision's ``results`` column (JSON text keyed by
  ``CSV_HEADER``), ``source_file`` the hub-relative ``cdf_path``. Default
  ``exports.format_line`` (the frozen v1 line).
* ``conf_fn() -> dict``: the global settings (default
  ``settings.load_settings``), overlaid per instrument by
  ``instruments.context``.
* ``notifier(level, message)``: e.g. ``notifications.get_store().add``.
  Raised once per instrument when a job has retried a transient failure
  ``STUCK_ATTEMPTS`` times (cleared by the next success on that
  instrument), by ``submit`` for a late blank, and for a Lab ID LEM will
  misread (v5.1.0). ``None`` = log only.

Decisions (where the spec left a choice):

* Files live at ``<data>/cdf/<inst>/<YYYY>/<MM>/<lab>_<sample id>.CDF``
  (``<lab>`` made filename-safe; year and month of the injection time);
  a conflicting file at ``<data>/cdf/<inst>/conflicts/<YYYY>/<MM>/<lab>_<sha12>.CDF``.
  ``cdf_path`` is stored relative to the data folder with ``/``. The stored
  file's mtime is set to the sender's (whole seconds).
* ``lab_id`` is the CDF's sample name with outer whitespace stripped (the
  import matcher's ``normalise_lab_id``); an empty name falls back to the
  sender's file stem (v1). The export row keeps the name as
  ``distill.compute`` reads it, except that an empty one is the ``lab_id``.
* **A line LEM will misread** (v5.1.0): every export row is written by
  ``_append_export_row``, exactly as built (CSV-quoted; never sanitised or
  refused). LEM splits the text at every ``str.splitlines`` boundary and
  each line at every comma, and keeps CSV quotes (``exports.lem_reading``).
  If that reading differs from a CSV reader's (a comma, a double quote or a
  line break in any field), the sample's ``review_note`` gets
  ``lem_line_note`` (the fields, what LEM will read the Lab ID as, the
  consequence, what to do, and that nothing more is needed in the hub
  afterwards) and one notification is raised after the commit, only when that
  note is new on the sample: a reprocess or Export to LIMS of a flagged
  sample adds a row but no second notification. Other review notes keep it
  (``_review_note``), and a fresh-blank reprocess clears only the rest.
  Imported v1 rows have no export rows and are never flagged.
* ``injection_dt`` without a CDF stamp is the sender's ``mtime``, truncated
  to whole seconds (hub-canonical); bytes with neither are refused (the hub's
  receive time is never used). The results' ``InjectionDateTime`` is always
  ``injection_dt``. ``legacy_injection_dt`` is exactly what v1 wrote: when
  v1 fell back to the file time it is the **unrounded** mtime
  (``datetime.fromtimestamp(st_mtime)``, microseconds included), which is
  also what ``import_match.read_cdf_meta`` computes. So for a stamp-less CDF
  the importer's ``injection_dt`` has microseconds and the hub's doesn't;
  every other identity field agrees (tests/pipeline/test_pipeline_integ.py).
* The lab ID rule is ``distill.cdf_lab_name`` (shared with the importer),
  compared with ``import_match.normalise_lab_id``.
* **The CDF of an imported result-only sample** (same instrument and lab ID;
  the sample's CSV time is the file's correct time or any v1 form,
  ``v1_time_forms``) is attached to it in place
  (``attach_cdf_to_result_only``): ``created`` for that sample id, its status
  and v1 revisions kept, **nothing queued** (the record stays v1's until an
  admin reprocesses it). **Never** to a candidate whose time is
  unverifiable (``time_unverifiable=1``) and differs from the file's correct
  time (``match_result_only``): the file becomes a normal sample, both get a
  ``review_note`` ("possible match ... time unverifiable") and one
  notification is raised. A live attach of a file whose method isn't mapped
  keeps v1's status and revisions and sets a ``review_note``
  (``UNMAPPED_METHOD_NOTE``). Two attachable candidates: nothing is
  attached. A conflict against a result-only sample carries
  ``RESULT_ONLY_CONFLICT_REASON`` in ``conflicts.error`` from creation, and
  its Replace is refused.
* Export lines the hub builds from a stored revision (``release_backfill``,
  ``export_to_lims``) carry the sample's ``injection_dt`` in
  ``InjectionDateTime`` (an imported revision keeps v1's string).
* A file that is shorter than its NetCDF-3 header says, or has no intensity
  data, is refused (``SubmitRejected``): netCDF4 would zero-fill it and the
  numbers would be wrong.
* Revision reasons: ``processed`` (first result), ``corrections-released``
  (first result of a sample that was held ``pending_corrections``),
  ``reprocess``, ``replace`` (``resolve_conflict_replace``), ``export-lims``
  (``export_to_lims``: the current values copied, not recomputed).
* The export gate is ``store.samples.is_gated`` (one definition, ``GATE_SQL``).
  Lane W (spec §23): a result held while LEM wasn't reading its GC
  (``vetting_hold``, set by ``vetting.hold_on_final`` inside the final
  write's transaction) waits for a person's approval (``vetting.approve``
  writes its row); ``release_backfill`` of such a sample keeps the release
  and writes no row.
* A re-sent file that was once held as a conflict (resolved or not) answers
  ``conflict`` with that conflict's id and creates nothing.
* **Conflict Replace** (``resolve_conflict_replace``) only queues a job; the
  conflict stays unresolved and the sample untouched until the Worker has
  computed the held file (its method name and blank decision, the current
  blank and corrections). Then one transaction re-checks that the conflict
  is unresolved and the sample's file unchanged (else requeue), swaps the
  sample's sha/path/method name/``is_blank``, adds the ``replace`` revision
  (and export row, if gated) and marks the conflict ``replaced``. A failure
  writes nothing to the sample: ``conflicts.error`` records it, the job
  fails (a transient one is retried), and the admin can ask again or Keep
  existing. Only one Replace per sample may be pending; a reprocess request
  meanwhile returns the Replace job. Every revision records the CDF that
  produced it (``sample_results.cdf_sha256``/``cdf_path``).
* **Blank provenance.** Each revision records the blank *file* it
  subtracted (``blank_cdf_sha256``/``blank_cdf_path``) as well as the blank
  sample. A reprocess that keeps the recorded blank (D5) subtracts that
  recorded file (old CDFs stay on disk, D7), never the blank sample's
  current one; a missing recorded file is ``BlankUnreadable``. A freshly
  chosen blank whose file changes during the compute makes the write stale.
  A Replace of a sample that final results used as their blank, or that
  makes it a genuine blank (late-blank rule), marks those results with a
  ``review_note`` (not reprocessed) and sends one notification.
* A re-sent file that produced an earlier revision of a sample (the file a
  Replace swapped out) answers ``duplicate`` for that sample (or
  ``cross_instrument``) and creates nothing: it is not a new conflict. This
  check runs before the conflict check, so a file that was once a conflict,
  became the sample's file and was itself replaced also answers
  ``duplicate``. A swapped-out file that never produced a revision (the
  sample had none yet) is not recognised and becomes a new conflict.
* A reprocess (``request_reprocess``) keeps the recorded blank and
  corrections (D5) unless asked for current ones, or the revision is
  legacy (``reason='import'`` or corrections ``source='legacy'``). A
  reprocess of a ``final`` sample that fails for any reason leaves it
  ``final`` at its revision, fails the job, and sets ``error`` to
  ``"last reprocess failed: ..."`` (cleared by the next success).
* The hold statuses keep their reason in ``samples.error`` for the UI;
  ``final`` clears it.
"""
from __future__ import annotations

import csv
import hashlib
import io
import functools
import json
import logging
import os
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Union

import corrections as corrections_mod
import distill
import exports
import instruments
import live
import methods
import paths
import store
from import_match import normalise_lab_id

log = logging.getLogger("pipeline")

PROCESS = "process"
PENDING_CORRECTIONS_RETRY = timedelta(minutes=5)
TRANSIENT_RETRY = timedelta(seconds=60)
STUCK_ATTEMPTS = 10
INCOMING_DIR = ".incoming"
LATE_BLANK_NOTE = "earlier-injected blank arrived after processing (blank sample {blank_id})"
BLANK_REPLACED_NOTE = ("the CDF of blank sample {blank_id} was replaced after this result used it "
                       "(conflict {conflict_id}); the result still subtracts the previous file")

LEM_NOTE_FIX = "Rename the sample in QBench/LEM by hand."
LEM_NOTE_CHECK = "Check this reading in LEM by hand."
LEM_NOTE_END = ("Once LEM is right there is nothing more to do in the hub; this note "
                "stays as a record.")
LEM_NOTE_NAME_MAX = 80
_COUNT_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}

# A genuine blank's name: "Blank", "blank2", "Blank - 1", "(Blank)", "[b] Blank2".
_BLANK_NAME = re.compile(
    r"^(?:\[b\]\s*)?(?:blank[\s_\-]*\d*|\(\s*blank[\s_\-]*\d*\s*\))$", re.IGNORECASE)
_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

Notifier = Callable[[str, str], Any]


class UnknownInstrument(LookupError):
    """``submit`` to an instrument the store doesn't have."""


class SubmitRejected(ValueError):
    """The hub won't take this file: the body is not a CDF it can identify
    (unreadable, or no injection time). The ingest route answers 400."""


class InstrumentDisabled(SubmitRejected):
    """The instrument is disabled. The ingest route answers 403, so the agent
    holds its queue instead of rejecting the file."""


class NotExportable(ValueError):
    """The sample doesn't pass the export gate (or isn't in a state the action needs)."""


class InstrumentPaused(RuntimeError):
    """The instrument's processing is paused while an admin purge runs
    (``pause_instrument``). Not a verdict on the file: the ingest route answers
    503 "purge in progress; retry", and the agent backs off and sends it again."""


# ── pausing one instrument (a purge, v4.0) ──────────────────────────────────
# In memory, per process: a purge runs on an admin-job thread of this process
# and ends (resume_instrument, in a finally) before its job does, and a hub that
# dies mid-purge starts with nothing paused.

_paused_lock = threading.Lock()
_paused: dict = {}        # instrument id -> reason


def pause_instrument(instrument_id: str, reason: str = "purge in progress") -> None:
    """Stop the Worker claiming this instrument's jobs and make ``submit``
    refuse its files (``InstrumentPaused``) until ``resume_instrument``."""
    with _paused_lock:
        _paused[str(instrument_id)] = reason


def resume_instrument(instrument_id: str) -> None:
    with _paused_lock:
        _paused.pop(str(instrument_id), None)


def paused_instruments() -> frozenset:
    with _paused_lock:
        return frozenset(_paused)


def instrument_paused(instrument_id: str) -> bool:
    with _paused_lock:
        return str(instrument_id) in _paused


def _refuse_if_paused(inst: dict) -> None:
    with _paused_lock:
        reason = _paused.get(str(inst["id"]))
    if reason is not None:
        raise InstrumentPaused(f"{inst.get('name') or inst['id']}: {reason}; retry in a minute")


@dataclass(frozen=True)
class SubmitResult:
    """What ``submit`` did.

    * ``created``: a new sample (``sample_id``, ``status='received'``).
    * ``duplicate``: this instrument already holds the file (``sample_id``,
      its ``status``).
    * ``cross_instrument``: another instrument holds it (``sample_id`` and
      ``instrument_id`` are that sample's; ``sample_id`` is None when it is
      held there as a conflict).
    * ``conflict``: same (lab ID, injection time) as ``sample_id`` with a
      different file; held in ``conflicts`` (``conflict_id``) for review.
    """
    outcome: str
    sha256: str
    sample_id: Optional[int] = None
    status: Optional[str] = None
    conflict_id: Optional[int] = None
    instrument_id: Optional[str] = None
    message: str = ""


# ── small helpers ───────────────────────────────────────────────────────────

def is_blank_name(name: Optional[str]) -> bool:
    """True for the exact blank names (case-insensitive): ``blank``, ``blank2``,
    ``blank_3``, ``(blank)``, ``[b] blank``... never a substring match."""
    return bool(_BLANK_NAME.match((name or "").strip()))


def _data_dir(data_dir) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    d = paths.data_dir()
    if d is None:
        raise RuntimeError(f"{paths.DATA_ENV} is not set; the hub pipeline needs a data folder")
    return d


def _db(db, data_dir: Path):
    return db if db is not None else data_dir / store.DB_FILENAME


def load_conf() -> dict:
    import settings
    return settings.load_settings()


def _naive_local(value) -> Optional[datetime]:
    """The sender's file time as a naive local datetime, unrounded (None stays None)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        value = datetime.fromtimestamp(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        value = datetime.fromisoformat(text)
    if not isinstance(value, datetime):
        raise TypeError(f"mtime must be a datetime, ISO string or epoch seconds, not {value!r}")
    if value.tzinfo is not None:
        value = value.astimezone().replace(tzinfo=None)
    return value


MTIME_YEARS = (1971, 2100)


def _plausible_mtime(mtime) -> tuple:
    """``(naive local datetime, epoch seconds)`` of the sender's file time, or
    ``(None, None)`` when it is outside ``MTIME_YEARS`` or can't be converted
    (year 1, or pre-1970 on Windows, raise in ``fromtimestamp``/``timestamp``).
    Such a time is treated as not sent: a stamped CDF is received as usual,
    a stampless one is refused for having no injection time."""
    try:
        raw = _naive_local(mtime)
        if raw is None:
            return None, None
        if not MTIME_YEARS[0] <= raw.year <= MTIME_YEARS[1]:
            raise ValueError(f"year {raw.year} is outside {MTIME_YEARS}")
        ts = float(mtime) if isinstance(mtime, (int, float)) else raw.timestamp()
    except (ValueError, OverflowError, OSError) as exc:
        log.warning("pipeline: ignoring the sender's file time %r: %s", mtime, exc)
        return None, None
    return raw, ts


def safe_stem(lab_id: str) -> str:
    stem = _UNSAFE_FILENAME.sub("_", lab_id).strip().rstrip(". ")
    return (stem or "Sample")[:80]


def rel_path(p: Path, data_dir: Path) -> str:
    return p.relative_to(data_dir).as_posix()


def _notify(notifier: Optional[Notifier], level: str, message: str) -> None:
    (log.error if level == "error" else log.warning)("pipeline: %s", message)
    if notifier is None:
        return
    try:
        notifier(level, message)
    except Exception:  # noqa: BLE001 - a notification must never break processing
        log.exception("pipeline: notifier failed")


NOTIFY_LAB_IDS_MAX = 10


def _lab_id_list(conn, sample_ids: list, limit: int = NOTIFY_LAB_IDS_MAX) -> str:
    """"40301, 40302, ... and N more": the lab IDs of ``sample_ids`` (in that
    order) for a notification, capped at ``limit``."""
    ids = list(sample_ids)
    shown = ids[:limit]
    labs = {}
    if shown:
        marks = ",".join("?" * len(shown))
        labs = {r[0]: r[1] for r in conn.execute(
            f"SELECT id, lab_id FROM samples WHERE id IN ({marks})", shown)}
    text = ", ".join(str(labs.get(i, f"#{i}")) for i in shown)
    if len(ids) > limit:
        text += f" and {len(ids) - limit} more"
    return text


# ── lines LEM will misread (v5.1.0) ─────────────────────────────────────────
# The export row is written exactly as before; this only warns. Every export
# row goes through _append_export_row (the Worker's final write, Export to
# LIMS, backfill release), which compares LEM's reading of the line it wrote
# (exports.lem_reading) with a CSV reader's (exports.csv_fields).

def _lem_shown(value: Any) -> str:
    """``value`` for a note: one line (line breaks escaped), at most
    ``LEM_NOTE_NAME_MAX`` characters before the escaping."""
    text = str(value)
    if len(text) > LEM_NOTE_NAME_MAX:
        text = text[:LEM_NOTE_NAME_MAX] + "…"
    return "".join(exports.LEM_LINE_BREAKS.get(c, c) for c in text)


def _lem_field_problems(value: str) -> list:
    """What in one CSV field LEM reads differently: commas, double quotes
    (``csv.writer`` quotes the field and LEM keeps the quotes), line breaks."""
    out = []
    commas = value.count(exports.LEM_DELIMITER)
    if commas:
        out.append("a comma" if commas == 1 else f"{commas} commas")
    quotes = value.count('"')
    if quotes:
        out.append("a double quote" if quotes == 1 else f"{quotes} double quotes")
    chars = [c for c in dict.fromkeys(value) if c in exports.LEM_LINE_BREAKS]
    if chars:
        n = len(f"x{value}x".splitlines()) - 1
        out.append(("a line break" if n == 1 else f"{n} line breaks")
                   + f" ({', '.join(exports.LEM_LINE_BREAKS[c] for c in chars)})")
    return out


def lem_line_note(line: Any) -> Optional[str]:
    """The review note for a results-CSV line LEM will read differently from
    a CSV reader (``None`` when it reads the same, or the line isn't one of
    ours): which fields, what LEM will read, and what to do. One line."""
    fields = exports.csv_fields(line)
    if fields is None:
        return None
    prints = exports.lem_reading(line)
    if [c for p in prints for c in p] == fields:
        return None
    header = exports.CSV_HEADER
    bad = [(i, _lem_field_problems(f)) for i, f in enumerate(fields)]
    bad = [(i, what) for i, what in bad if what]
    if not bad:                      # can't happen for a csv.writer line; stay quiet
        return None
    parts = []
    for n, (i, what) in enumerate(bad):
        shown = f" '{_lem_shown(fields[i])}'" if n == 0 else ""
        parts.append(f"{header[i]}{shown} contains {' and '.join(what)}")
    lab_csv = fields[0].strip()
    lab_lem = prints[0][0].strip() if prints and prints[0] else ""
    lab_wrong = lab_lem != lab_csv
    reads = []
    if lab_wrong:
        reads.append(f"read the Lab ID as '{_lem_shown(lab_lem)}'")
    if len(prints) > 1:
        second = prints[1][0].strip() if prints[1] else ""
        reads.append(f"see this line as {len(prints)} rows; the second starts "
                     f"'{_lem_shown(second)}', which it may record as a fake row with that Lab ID")
    else:
        shifted = [i for i, f in enumerate(fields[:-1]) if exports.LEM_DELIMITER in f]
        if shifted:
            i = shifted[0]
            n = fields[i].count(exports.LEM_DELIMITER)
            cols = "column" if n == 1 else "columns"
            after = "the Lab ID" if i == 0 else header[i]
            verb = "" if reads else "read "          # "read the Lab ID as … and every value …"
            reads.append(f"{verb}every value after {after} {_COUNT_WORDS.get(n, str(n))} {cols} off")
    if not reads:
        reads.append("read " + " and ".join(header[i] for i, _ in bad) + " with the CSV quotes left in")
    note = (f"{'; '.join(parts)}. LEM splits each line at every comma and line break and keeps "
            f"CSV quotes, so it will {' and '.join(reads)}.")
    if lab_wrong:
        note += (" If that ID (after any Lab ID cleanup set up in LEM) matches no LabCore sample, "
                 "LEM holds the reading; if it matches another sample's ID, the reading is "
                 "filed there.")
    lab_involved = lab_wrong or bad[0][0] == 0
    note += f" {LEM_NOTE_FIX if lab_involved else LEM_NOTE_CHECK} {LEM_NOTE_END}"
    return note


def _lem_note_of_rows(conn, sample_id: int) -> Optional[str]:
    """The LEM warning for the newest export row of this sample that LEM
    misreads, or ``None``."""
    for (line,) in conn.execute('SELECT "row" FROM export_rows WHERE sample_id=? ORDER BY seq DESC',
                                (sample_id,)):
        note = lem_line_note(line)
        if note:
            return note
    return None


def _review_note(conn, sample_id: int, note: Optional[str]) -> Optional[str]:
    """``note`` (a late blank, an unverifiable match, ... or ``None`` to clear
    it) with the sample's LEM warning kept after it: setting or clearing
    another review note never drops that warning while its rows exist."""
    lem = _lem_note_of_rows(conn, sample_id)
    if note and lem and lem in note:
        return note
    return "; ".join(p for p in (note, lem) if p) or None


def _append_export_row(conn, instrument_id: str, sample_id: int, revision: int,
                       line: str) -> tuple:
    """``store.export_rows.append_pending`` (the line exactly as built), then
    the LEM check: a line LEM will read differently from a CSV reader
    (``lem_line_note``) adds its warning to the sample's ``review_note``. Returns ``(seq, message)``, where ``message`` is the
    notification to raise after the commit: only when the warning is new on
    the sample (once per sample, however often it is exported), else ``None``."""
    seq = store.export_rows.append_pending(conn, instrument_id, sample_id, revision, line)
    note = lem_line_note(line)
    if note is None:
        return seq, None
    cur = (store.samples.get(sample_id, db=conn) or {}).get("review_note")
    if cur and note in cur:
        return seq, None
    store.samples.update(sample_id, review_note=f"{cur}; {note}" if cur else note, db=conn)
    inst = store.instruments.get(instrument_id, db=conn) or {}
    return seq, f"Sample {sample_id} on {inst.get('name') or instrument_id}: {note}"


_NC_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
_INTENSITY_VARS = ("total_intensity", "intensity_values", "intensity", "ordinate_values")
# One value per byte of the largest upload (ingest_api.MAX_BODY): a NetCDF-3
# file can't hold more, but a compressed/unwritten netCDF-4 variable can
# declare any size and reading it would allocate it all.
MAX_CDF_VALUES = 25 * 1024 * 1024


class _Header:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise ValueError("the header runs past the end of the file")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def int32(self) -> int:
        return int.from_bytes(self.take(4), "big", signed=False)

    def int64(self) -> int:
        return int.from_bytes(self.take(8), "big", signed=False)

    def name(self) -> str:
        n = self.int32()
        raw = self.take(n)
        self.take((4 - n % 4) % 4)
        return raw.decode("utf-8", "replace")

    def attrs(self) -> None:
        tag, n = self.int32(), self.int32()
        if tag not in (0, 0x0C) or (tag == 0 and n):
            raise ValueError("bad attribute list")
        for _ in range(n):
            self.name()
            nc_type, nelems = self.int32(), self.int32()
            size = _NC_TYPE_SIZE.get(nc_type)
            if size is None:
                raise ValueError(f"unknown attribute type {nc_type}")
            self.take(-(-nelems * size // 4) * 4)


def _netcdf3_required_size(path: Path) -> Optional[int]:
    """The file size a NetCDF-3 (classic or 64-bit offset) header implies:
    the end of the last variable's data. ``None`` for other formats
    (netCDF-4/HDF5, CDF-5), which the netCDF library checks itself.
    ``ValueError`` if the header itself is cut short or malformed."""
    with open(path, "rb") as fh:
        head = fh.read(4)
        if len(head) < 4 or head[:3] != b"CDF" or head[3] not in (1, 2):
            return None
        fh.seek(0)
        data = fh.read(1 << 20)          # headers are small; 1 MiB is plenty
    h = _Header(data)
    h.take(4)
    numrecs = h.int32()
    if numrecs == 0xFFFFFFFF:            # streaming: record count unknown
        numrecs = 0
    tag, ndims = h.int32(), h.int32()
    dims = []
    for _ in range(ndims if tag == 0x0A else 0):
        h.name()
        dims.append(h.int32())
    h.attrs()
    tag, nvars = h.int32(), h.int32()
    if tag not in (0, 0x0B):
        raise ValueError("bad variable list")
    records, required = [], h.pos
    for _ in range(nvars):
        h.name()
        dimids = [h.int32() for _ in range(h.int32())]
        h.attrs()
        nc_type, vsize = h.int32(), h.int32()
        begin = h.int64() if data[3] == 2 else h.int32()
        size = _NC_TYPE_SIZE.get(nc_type)
        if size is None or any(d >= len(dims) for d in dimids):
            raise ValueError("bad variable definition")
        shape = [dims[d] for d in dimids]
        if shape and shape[0] == 0:      # the record dimension
            n = size
            for d in shape[1:]:
                n *= d
            records.append((begin, vsize, n, nc_type))
        else:
            n = size
            for d in shape:
                n *= d
            required = max(required, begin + n)
    if records and numrecs:
        if len(records) > 1:
            recsize = sum(r[1] for r in records)
        elif records[0][3] in (1, 2, 3):
            # the spec's special case: a lone byte/char/short record variable's
            # records are not padded to 4 bytes (its vsize is)
            recsize = records[0][2]
        else:
            recsize = records[0][1]
        for begin, _vsize, n, _type in records:
            required = max(required, begin + (numrecs - 1) * recsize + n)
    return required


def cdf_problem(path) -> Optional[str]:
    """Why this CDF can't be trusted, or ``None``: the file is shorter than its
    NetCDF-3 header says (an interrupted copy, which netCDF4 would silently
    zero-fill), or it has no intensity data."""
    p = Path(path)
    try:
        need = _netcdf3_required_size(p)
    except ValueError as exc:
        return f"truncated or corrupt NetCDF file: {exc}"
    if need is not None:
        have = p.stat().st_size
        if have < need:
            return f"truncated NetCDF file: {have} bytes, its header needs {need}"
    from netCDF4 import Dataset
    try:
        with distill._NETCDF_LOCK:
            with Dataset(p) as ds:
                vars_lc = {n.lower(): n for n in ds.variables}
                for name, var in ds.variables.items():
                    if var.size > MAX_CDF_VALUES:     # read from the header, not the data
                        return (f"the CDF declares {var.size} values in {name}, more than a "
                                f"chromatogram can have ({MAX_CDF_VALUES})")
                for key in _INTENSITY_VARS:
                    if key in vars_lc:
                        if ds.variables[vars_lc[key]].size == 0:
                            return "the CDF's intensity data is empty"
                        return None
    except Exception as exc:  # noqa: BLE001
        return f"not a readable CDF: {exc}"
    return "the CDF has no intensity data (ordinate_values)"


def sweep_incoming(data_dir, min_age_seconds: float = 600) -> int:
    """Delete files left in ``<data>/cdf/.incoming`` by a crash mid-submit:
    only those older than ``min_age_seconds`` (10 minutes), so a submit in
    flight is never touched. Returns how many were removed."""
    import time
    incoming = Path(data_dir) / "cdf" / INCOMING_DIR
    cutoff = time.time() - min_age_seconds
    n = 0
    if incoming.is_dir():
        for p in incoming.iterdir():
            try:
                if p.is_file() and p.stat().st_mtime < cutoff:
                    p.unlink()
                    n += 1
            except OSError:
                log.warning("pipeline: could not remove %s", p)
    if n:
        log.info("pipeline: removed %d leftover incoming file(s)", n)
    return n


# ── submit ──────────────────────────────────────────────────────────────────

def full_run_ref(inst: Optional[dict], method: Optional[str] = None, data_dir=None,
                 db=None) -> tuple:
    """A full run on this instrument for ``method``, and where it came from (the re-review
    of b9162fb: a fixed reference, never the GC's recent runs): ``(minutes, source)`` from
    the GC's own setting for the method (cs_settings ``run_minutes``), else the calibration
    run's length, else ``distill.D2887_FULL_RUN_MIN``."""
    import cs_settings
    i = inst or {}
    try:
        runs = cs_settings.from_row(i.get("cs_settings")).get("run_minutes") or {}
    except Exception:  # noqa: BLE001 - an unreadable settings row: the calibration decides
        runs = {}
    m = cs_settings.method_key(method)
    runs = {cs_settings.method_key(k): v for k, v in runs.items()}   # (stored before v10.0.1)
    if m and isinstance(runs.get(m), (int, float)):
        return float(runs[m]), "%s's run length for %s" % (i.get("name") or i.get("id") or "the GC", m)
    cal = distill.calibration_run_min(instruments._calibration_path(i.get("calibration_cdf"), data_dir))
    if cal is not None:
        return cal, "the calibration run"
    return distill.D2887_FULL_RUN_MIN, "the D2887 default"


def full_run_for(inst: Optional[dict], data_dir=None, db=None, method: Optional[str] = None) -> float:
    """``full_run_ref``'s minutes."""
    return full_run_ref(inst, method, data_dir, db)[0]


SHORT_RUN = ("Short run: not computed (its run ends at {end:.2f} min and a full run at {full:.1f} "
             "min, from {source})")
ON_PURPOSE = "Computed on purpose though its run ends at {end:.2f} of {full:.1f} min (by {by}, {day})"


def genuine_blank(path: Path, lab_id: str, conf: dict, full_min: Optional[float] = None) -> int:
    """``is_blank`` for a CDF: a blank name, a full run (v9.5.1: a stopped run is never a
    blank; ``full_min`` a full run's length, default ``distill.D2887_FULL_RUN_MIN``) and a
    plausible blank signal."""
    if not is_blank_name(lab_id):
        return 0
    why = distill.short_run_why(path, distill.D2887_FULL_RUN_MIN if full_min is None else full_min)
    if why:
        log.warning("pipeline: %s (%s) is not a blank: %s", Path(path).name, lab_id, why)
        return 0
    try:
        limit = float(conf.get("blank_max_intensity_pa", distill.BLANK_MAX_INTENSITY_PA))
    except (TypeError, ValueError):
        limit = distill.BLANK_MAX_INTENSITY_PA
    return int(distill.is_plausible_blank(path, limit))


def existing_result(sha: str, instrument_id: str, db) -> Optional[SubmitResult]:
    s = store.samples.find_by_sha(sha, db=db)
    if s is not None:
        if s["instrument_id"] == instrument_id:
            return SubmitResult("duplicate", sha, s["id"], s["status"], instrument_id=instrument_id,
                                message="already received")
        return SubmitResult("cross_instrument", sha, s["id"], s["status"],
                            instrument_id=s["instrument_id"],
                            message=f"this file is already held by instrument {s['instrument_id']}")
    with store.connection(db) as conn:
        past = conn.execute(
            "SELECT s.id, s.instrument_id, s.status FROM sample_results r JOIN samples s "
            "ON s.id=r.sample_id WHERE r.cdf_sha256=? ORDER BY r.sample_id DESC LIMIT 1",
            (sha,)).fetchone()
    if past is not None:        # the file a conflict Replace swapped out
        if past["instrument_id"] == instrument_id:
            return SubmitResult("duplicate", sha, past["id"], past["status"],
                                instrument_id=instrument_id,
                                message=f"already received; replaced on sample {past['id']} "
                                        f"by a conflict Replace")
        return SubmitResult("cross_instrument", sha, past["id"], past["status"],
                            instrument_id=past["instrument_id"],
                            message=f"this file was held by instrument {past['instrument_id']} "
                                    f"(since replaced)")
    c = store.conflicts.find_by_sha(sha, unresolved_only=False, db=db)
    if c is not None:
        if c["instrument_id"] == instrument_id:
            return SubmitResult("conflict", sha, c["existing_sample_id"], None, c["id"],
                                instrument_id, "held for review (conflict)")
        return SubmitResult("cross_instrument", sha, None, None, c["id"], c["instrument_id"],
                            f"this file is held for review on instrument {c['instrument_id']}")
    return None


# Earlier private names (kept for compatibility).
_existing_result = existing_result
_genuine_blank = genuine_blank
_safe_stem = safe_stem
_rel = rel_path
_load_conf = load_conf


def v1_time_forms(raw_stamp: Optional[str], *known: Optional[str]) -> list:
    """Every ``InjectionDateTime`` string v1 could have written for a CDF with
    this raw stamp: the ``known`` forms given (the correct time, v1's legacy
    string), then both emulated v1 families (``import_match.V1_FAMILIES``).
    Ordered, without duplicates or blanks."""
    import import_match
    out: list = []
    for s in known:
        if s and s not in out:
            out.append(s)
    for fam in import_match.V1_FAMILIES:
        dt = import_match._v1_parse(raw_stamp or "", fam)
        if dt is not None and dt.isoformat(sep=" ") not in out:
            out.append(dt.isoformat(sep=" "))
    return out


UNVERIFIABLE_MATCH_NOTE = "possible match with result-only sample {other} — time unverifiable"
UNVERIFIABLE_MATCH_NOTE_RO = ("possible match with sample {other} (a CDF received later) — "
                              "time unverifiable")
UNMAPPED_METHOD_NOTE = "CDF method {name} not mapped for this instrument"
RESULT_ONLY_CONFLICT_REASON = ("Replace not possible: existing sample has no CDF (imported "
                               "result) — Keep existing or map manually")


@dataclass(frozen=True)
class ResultOnlyMatch:
    """What ``match_result_only`` found for one CDF."""
    sample: Optional[dict]          # the result-only sample to attach to, or None
    suspects: tuple = ()            # candidates not attached: unverifiable time != the CDF's
    ambiguous: bool = False         # several attachable candidates (nothing attached)


def match_result_only(conn, instrument_id: str, lab_id: str, forms,
                      injection_dt: Optional[str]) -> ResultOnlyMatch:
    """The imported **result-only** samples (no CDF, ``legacy_unverified=1``)
    on this instrument with this lab ID whose (CSV) injection time is one of
    ``forms`` (``v1_time_forms``), sorted into: the one to attach to, the
    **suspects**, and whether it is ambiguous.

    **Rule (shared by ``submit`` and the importer):** a candidate whose time
    is unverifiable (``time_unverifiable=1``: v1 could have misparsed it from
    another stamp) and differs from the CDF's correct ``injection_dt`` is
    never attached; it is a suspect (it may be another injection whose own
    CDF is lost). Exactly one remaining candidate is attached; several are
    ambiguous (nothing attached)."""
    forms = [f for f in dict.fromkeys(forms) if f]
    if not forms:
        return ResultOnlyMatch(None)
    marks = ", ".join("?" for _ in forms)
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM samples WHERE instrument_id=? AND lab_id=? AND cdf_sha256 IS NULL "
        f"AND legacy_unverified=1 AND injection_dt IN ({marks}) ORDER BY id",
        [instrument_id, lab_id, *forms])]
    suspects = tuple(r for r in rows
                     if r["time_unverifiable"] and r["injection_dt"] != injection_dt)
    ok = [r for r in rows if r not in suspects]
    if len(ok) == 1:
        return ResultOnlyMatch(ok[0], suspects)
    return ResultOnlyMatch(None, suspects, ambiguous=len(ok) > 1)


def find_result_only(conn, instrument_id: str, lab_id: str, forms,
                     injection_dt: Optional[str] = None) -> Optional[dict]:
    """``match_result_only(...).sample``."""
    return match_result_only(conn, instrument_id, lab_id, forms, injection_dt).sample


def unmapped_method_note(inst: dict, method_name: Optional[str]) -> Optional[str]:
    """``UNMAPPED_METHOD_NOTE`` when ``method_name`` has no hub method on this
    instrument (``None`` when it is mapped)."""
    name = methods.normalise_method_name(method_name)
    if name and instruments.method_map(inst).get(name) is not None:
        return None
    return UNMAPPED_METHOD_NOTE.format(name=name or "(none)")


def attach_cdf_to_result_only(conn, sample_id: int, *, cdf_sha256: str, cdf_path: str,
                              method_name: Optional[str], injection_dt: str,
                              injection_dt_source: str, source_name: Optional[str],
                              is_blank: int = 0, legacy_injection_dt: Optional[str] = None,
                              status: Optional[str] = None) -> dict:
    """Upgrade an imported result-only sample **in place** now that its CDF has
    arrived (the importer on a re-run, or a live ``submit``). Runs inside
    ``write_txn(conn)``; the caller places the file at ``cdf_path``.

    Sets the CDF (sha, path, method name, ``source_name``, ``is_blank``), the
    correct ``injection_dt`` and its source, ``legacy_injection_dt`` (default:
    the sample's CSV time, i.e. what v1 actually wrote), ``time_corrected``,
    and clears ``legacy_unverified``/``time_unverifiable``. ``status`` is set
    only when given (the importer passes the method rule's status); the
    revisions are untouched and **nothing is recomputed or queued**: the
    record stays v1's until an admin reprocesses it. ``ValueError`` if the
    sample is not result-only. Returns the updated row."""
    cur = store.samples.get(sample_id, db=conn)
    if cur is None or cur["cdf_sha256"] is not None or not cur["legacy_unverified"]:
        raise ValueError(f"sample {sample_id} is not an imported result-only sample")
    legacy = legacy_injection_dt or cur["injection_dt"]
    fields = dict(cdf_sha256=cdf_sha256, cdf_path=cdf_path,
                  method_name=methods.normalise_method_name(method_name),
                  source_name=source_name, is_blank=int(is_blank), injection_dt=injection_dt,
                  injection_dt_source=injection_dt_source, legacy_injection_dt=legacy,
                  time_corrected=int(legacy != injection_dt), legacy_unverified=0,
                  time_unverifiable=0)
    if status is not None:
        fields["status"] = status
    store.samples.update(sample_id, db=conn, **fields)
    log.info("pipeline: result-only sample %s (%s) now has its CDF %s", sample_id,
             cur["lab_id"], cdf_path)
    return store.samples.get(sample_id, db=conn)


def _flag_late_blank(conn, inst: dict, blank_id: int, blank_dt: str, method_name: str) -> list:
    """Mark the final samples a new genuine blank would have served
    (see the module docstring); return their ids. Runs inside ``write_txn``."""
    mm = instruments.method_map(inst)
    hub_method = mm.get(method_name)
    if hub_method is None:
        return []
    names = methods.names_mapped_to(mm, hub_method)
    marks = ", ".join("?" for _ in names)
    nxt = conn.execute(
        f"SELECT MIN(injection_dt) FROM samples WHERE instrument_id=? AND is_blank=1 "
        f"AND cdf_path IS NOT NULL AND method_name IN ({marks}) AND injection_dt>? AND id<>?",
        [inst["id"], *names, blank_dt, blank_id]).fetchone()[0]
    sql = (f"SELECT s.id, s.lab_id FROM samples s JOIN sample_results r "
           f"ON r.sample_id=s.id AND r.revision=s.current_revision "
           f"LEFT JOIN samples b ON b.id=r.blank_used "
           f"WHERE s.instrument_id=? AND s.status='final' AND s.is_blank=0 "
           f"AND s.method_name IN ({marks}) AND s.injection_dt>=? "
           f"AND (r.blank_used IS NULL OR b.injection_dt<?)")
    args: list = [inst["id"], *names, blank_dt, blank_dt]
    if nxt is not None:
        sql += " AND s.injection_dt<?"
        args.append(nxt)
    flagged = [r["id"] for r in conn.execute(sql + " ORDER BY s.injection_dt", args)
               if not is_blank_name(r["lab_id"])]
    note = LATE_BLANK_NOTE.format(blank_id=blank_id)
    for sid in flagged:
        store.samples.update(sid, review_note=_review_note(conn, sid, note), db=conn)
    return flagged


def _flag_blank_replaced(conn, cur: dict, src: dict) -> list:
    """A conflict Replace is swapping sample ``cur``'s CDF for ``src``'s (inside
    ``write_txn``): mark the final samples whose current result used it as
    their blank, and, if it has just become a genuine blank, the ones it
    would have served (``_flag_late_blank``). Returns their ids."""
    sid = cur["id"]
    users = [r["id"] for r in conn.execute(
        "SELECT s.id FROM samples s JOIN sample_results r ON r.sample_id=s.id "
        "AND r.revision=s.current_revision WHERE s.status='final' AND r.blank_used=? "
        "AND s.id<>? ORDER BY s.injection_dt", (sid, sid))]
    note = BLANK_REPLACED_NOTE.format(blank_id=sid, conflict_id=src["conflict_id"])
    for uid in users:
        store.samples.update(uid, review_note=_review_note(conn, uid, note), db=conn)
    late: list = []
    if src["is_blank"] and not cur["is_blank"]:
        inst = store.instruments.get(cur["instrument_id"], db=conn)
        late = _flag_late_blank(conn, inst, sid, cur["injection_dt"], src["method_name"])
    return users + [x for x in late if x not in users]


def _link_run(conn, instrument_id: str, sample_id: int, run_id: Optional[int], lab_id: str,
              injection_dt: str, source_name: Optional[str], run_folder: Optional[str]) -> None:
    """v9 (spec §8): link the new sample to the sequence run that made it, in
    submit's transaction. A savepoint: a failed link is logged and never loses
    the sample."""
    try:
        import cs_status
        with store.write_txn(conn):
            cs_status.link_sample(conn, instrument_id, sample_id, run_id=run_id, lab_id=lab_id,
                                  injection_dt=injection_dt, source_name=source_name,
                                  run_folder=run_folder)
    except Exception:  # noqa: BLE001
        log.exception("pipeline: linking sample %s to a sequence run failed", sample_id)


def submit(instrument_id: str, cdf: Union[bytes, bytearray, memoryview, str, os.PathLike],
           mtime: Union[None, datetime, str, float] = None, source_name: Optional[str] = None, *,
           conf: Optional[dict] = None, data_dir=None, db: store.Db = None,
           notifier: Optional[Notifier] = None, force_backfill: bool = False,
           run_id: Optional[int] = None, run_folder: Optional[str] = None) -> SubmitResult:
    """Receive one CDF for ``instrument_id`` (``_submit``), then publish the
    live update after the transaction committed: a created (or attached)
    sample as ``sample``, a conflict as ``instrument``."""
    res = _submit(instrument_id, cdf, mtime, source_name, conf=conf, data_dir=data_dir, db=db,
                  notifier=notifier, force_backfill=force_backfill, run_id=run_id,
                  run_folder=run_folder)
    if res.outcome == "created":
        live.publish("sample", {"sample_id": res.sample_id})
    elif res.outcome == "conflict":
        live.publish("instrument", {"instrument_id": res.instrument_id or instrument_id})
    return res


def _submit(instrument_id: str, cdf: Union[bytes, bytearray, memoryview, str, os.PathLike],
            mtime: Union[None, datetime, str, float] = None, source_name: Optional[str] = None, *,
            conf: Optional[dict] = None, data_dir=None, db: store.Db = None,
            notifier: Optional[Notifier] = None, force_backfill: bool = False,
            run_id: Optional[int] = None, run_folder: Optional[str] = None) -> SubmitResult:
    """Receive one CDF for ``instrument_id``.

    ``cdf`` is the file's bytes or a path (read only, never moved or
    modified; ``mtime`` and ``source_name`` then default to the file's).
    ``mtime`` is the sender's file time (naive local ``datetime``, the
    ``X-GC-Mtime`` ISO string, or epoch seconds), used only when the CDF has
    no injection stamp. ``conf`` is the global settings (default
    ``settings.load_settings()``; only ``blank_max_intensity_pa`` is read).
    ``notifier`` hears about a late blank (see the module docstring).
    ``force_backfill`` makes a created sample backfill even when it was
    injected after the instrument's ``live_since`` (loading history into a
    live instrument); otherwise ``store.is_backfill`` decides.
    """
    data_dir = _data_dir(data_dir)
    db = _db(db, data_dir)
    inst = store.instruments.get(instrument_id, db=db)
    if inst is None:
        raise UnknownInstrument(f"unknown instrument {instrument_id!r}")
    if not inst.get("enabled", 1):
        raise InstrumentDisabled(f"instrument {instrument_id} is disabled")
    _refuse_if_paused(inst)
    if isinstance(cdf, (bytes, bytearray, memoryview)):
        body = bytes(cdf)
    else:
        p = Path(cdf)
        body = p.read_bytes()
        if source_name is None:
            source_name = p.name
        if mtime is None:
            mtime = p.stat().st_mtime
    raw_mtime, mtime_ts = _plausible_mtime(mtime)    # exactly as sent (v1's legacy string)
    sender_mtime = raw_mtime.replace(microsecond=0) if raw_mtime is not None else None
    sha = hashlib.sha256(body).hexdigest()

    known = existing_result(sha, instrument_id, db)
    if known is not None:
        return known

    incoming = data_dir / "cdf" / INCOMING_DIR
    incoming.mkdir(parents=True, exist_ok=True)
    tmp = incoming / f"{uuid.uuid4().hex}.CDF"
    tmp.write_bytes(body)
    final: Optional[Path] = None
    flagged: list = []
    flagged_labs = ""
    suspects: tuple = ()
    try:
        problem = cdf_problem(tmp)
        if problem is not None:
            raise SubmitRejected(problem)
        fallback = Path(source_name).stem if source_name else None
        try:
            sample, inj, dt_source, method_name, raw_stamp = distill.cdf_identity(
                tmp, mtime=sender_mtime, fallback_name=fallback)
        except Exception as exc:  # noqa: BLE001 - netCDF raises many kinds
            raise SubmitRejected(f"not a readable CDF: {exc}") from exc
        if dt_source == "mtime" and sender_mtime is None:
            if mtime is not None and not (isinstance(mtime, str) and not mtime.strip()):
                raise SubmitRejected(f"the CDF has no injection time and the file time sent "
                                     f"({mtime}) is implausible (outside "
                                     f"{MTIME_YEARS[0]}-{MTIME_YEARS[1]})")
            raise SubmitRejected("the CDF has no injection time and no file time was sent")
        lab_id = normalise_lab_id(sample)
        injection_dt = inj.isoformat(sep=" ")
        v1 = distill.v1_parse_injection_datetime(raw_stamp)
        if v1 is not None:
            legacy = v1.isoformat(sep=" ")
        else:   # v1 fell back to the file time
            legacy = raw_mtime.isoformat(sep=" ") if raw_mtime is not None else injection_dt
        conf = conf if conf is not None else load_conf()
        full_min = full_run_for(inst, data_dir, db, method_name)
        is_blank = genuine_blank(tmp, lab_id, conf, full_min)
        # v9.5.1: a blank-named stopped run says why it is not a blank
        stopped_why = distill.short_run_why(tmp, full_min) if is_blank_name(lab_id) else None
        backfill = int(force_backfill or store.is_backfill(inst.get("live_since"), injection_dt))
        month_dir = data_dir / "cdf" / instrument_id / f"{inj.year:04d}" / f"{inj.month:02d}"

        with store.connection(db) as conn:
            with store.write_txn(conn):
                # again under the write lock: a purge pauses before its own
                # transaction, so a sample is either in its snapshot or refused
                _refuse_if_paused(inst)
                known = existing_result(sha, instrument_id, conn)
                if known is not None:
                    return known
                ro_match = match_result_only(conn, instrument_id, lab_id,
                                             v1_time_forms(raw_stamp, injection_dt, legacy),
                                             injection_dt)
                ro = ro_match.sample
                if ro is not None:
                    # the CDF of an imported result-only sample: attach it in
                    # place; v1's revisions stay current, nothing is queued
                    month_dir.mkdir(parents=True, exist_ok=True)
                    final = month_dir / f"{safe_stem(lab_id)}_{ro['id']}.CDF"
                    attach_cdf_to_result_only(
                        conn, ro["id"], cdf_sha256=sha, cdf_path=rel_path(final, data_dir),
                        method_name=method_name, injection_dt=injection_dt,
                        injection_dt_source=dt_source, source_name=source_name,
                        is_blank=is_blank)
                    note = unmapped_method_note(inst, method_name)
                    if note:        # v1's revisions and status stay; say why it looks odd
                        store.samples.update(ro["id"], review_note=_review_note(conn, ro["id"], note),
                                             db=conn)
                    os.replace(tmp, final)
                    if mtime_ts is not None:
                        os.utime(final, (mtime_ts, mtime_ts))
                    return SubmitResult(
                        "created", sha, ro["id"], ro["status"], instrument_id=instrument_id,
                        message=f"attached to the imported result-only sample {ro['id']}; its v1 "
                                f"results are kept (not recomputed)")
                existing = store.samples.find_by_key(instrument_id, lab_id, injection_dt, db=conn)
                if existing is not None:
                    cdir = (data_dir / "cdf" / instrument_id / "conflicts"
                            / f"{inj.year:04d}" / f"{inj.month:02d}")
                    cdir.mkdir(parents=True, exist_ok=True)
                    final = cdir / f"{safe_stem(lab_id)}_{sha[:12]}.CDF"
                    cid = store.conflicts.add(instrument_id, lab_id, injection_dt, existing["id"],
                                              sha, rel_path(final, data_dir), db=conn)
                    if existing["cdf_sha256"] is None:      # an imported result: no Replace
                        store.conflicts.set_error(cid, RESULT_ONLY_CONFLICT_REASON, db=conn)
                    os.replace(tmp, final)
                    if mtime_ts is not None:
                        os.utime(final, (mtime_ts, mtime_ts))
                    log.warning("pipeline: %s %s at %s conflicts with sample %s; held as conflict %s",
                                instrument_id, lab_id, injection_dt, existing["id"], cid)
                    return SubmitResult("conflict", sha, existing["id"], None, cid, instrument_id,
                                        "same lab ID and injection time as an existing sample "
                                        "with a different file; held for review")
                sid = store.samples.insert_received(
                    instrument_id, lab_id, injection_dt, dt_source, cdf_sha256=sha, cdf_path=None,
                    method_name=method_name, source_name=source_name, is_blank=is_blank,
                    backfill=backfill, legacy_injection_dt=legacy,
                    time_corrected=int(legacy != injection_dt), db=conn)
                month_dir.mkdir(parents=True, exist_ok=True)
                final = month_dir / f"{safe_stem(lab_id)}_{sid}.CDF"
                store.samples.update(sid, cdf_path=rel_path(final, data_dir), db=conn)
                if stopped_why:
                    store.samples.update(sid, review_note="Not a blank: " + stopped_why + ".", db=conn)
                store.jobs.enqueue(PROCESS, {"sample_id": sid}, sample_id=sid, db=conn)
                _link_run(conn, instrument_id, sid, run_id, lab_id, injection_dt, source_name,
                          run_folder)
                suspects = ro_match.suspects
                if suspects:        # never attached (unverifiable time): flag both sides
                    store.samples.update(sid, review_note="; ".join(
                        UNVERIFIABLE_MATCH_NOTE.format(other=x["id"]) for x in suspects), db=conn)
                    for x in suspects:
                        store.samples.update(x["id"], db=conn, review_note=_review_note(
                            conn, x["id"], UNVERIFIABLE_MATCH_NOTE_RO.format(other=sid)))
                if is_blank:
                    flagged = _flag_late_blank(conn, inst, sid, injection_dt, method_name)
                    flagged_labs = _lab_id_list(conn, flagged)
                os.replace(tmp, final)
                if mtime_ts is not None:
                    os.utime(final, (mtime_ts, mtime_ts))
        log.info("pipeline: received %s %s at %s as sample %s", instrument_id, lab_id,
                 injection_dt, sid)
        live.publish_samples([x["id"] for x in suspects] + list(flagged))   # review notes
        if suspects:
            _notify(notifier, "warning",
                    f"{inst.get('name') or instrument_id}: sample {sid} ({lab_id}, injected "
                    f"{injection_dt}) may be the CDF of imported result-only sample(s) "
                    f"{', '.join(str(x['id']) for x in suspects)} (v1 time "
                    f"{', '.join(x['injection_dt'] for x in suspects)}, unverifiable). It was not "
                    f"attached; both are marked for review.")
        if flagged:
            _notify(notifier, "warning",
                    f"{len(flagged)} final sample(s) on {inst.get('name') or instrument_id} were "
                    f"processed before an earlier-injected blank arrived (blank sample {sid}, "
                    f"{lab_id}, injected {injection_dt}): {flagged_labs}. They are marked for "
                    f"review and were not reprocessed.")
        return SubmitResult("created", sha, sid, "received", instrument_id=instrument_id)
    except BaseException:
        # The transaction rolled back (or never started): drop a file it placed.
        if final is not None and final.exists() and not tmp.exists():
            try:
                with store.connection(db) as conn:
                    held = conn.execute(
                        "SELECT 1 FROM samples WHERE cdf_sha256=? UNION ALL "
                        "SELECT 1 FROM conflicts WHERE cdf_sha256=?", (sha, sha)).fetchone()
                if held is None:
                    final.unlink()
            except Exception:  # noqa: BLE001
                log.exception("pipeline: could not tidy %s", final)
        raise
    finally:
        if tmp.exists():
            tmp.unlink()


# ── hooks ───────────────────────────────────────────────────────────────────

def request_reprocess(sample_id: int, *, by: Optional[str] = None, use_current_blank: bool = False,
                      use_current_corrections: bool = False, allow_short: bool = False,
                      use_current_full_run: bool = False, db: store.Db = None) -> int:
    """Queue a reprocess of one sample (last request wins while it is queued).
    A conflict Replace queued or running for the sample already recomputes it
    with the current blank and corrections: its job id is returned and it is
    left as it is."""
    with store.connection(db) as conn:
        with store.write_txn(conn):
            rj = _replace_job(conn, sample_id)
            if rj is not None:
                return rj["id"]
            job = store.jobs.enqueue(PROCESS, {
                "sample_id": sample_id, "reason": "reprocess", "by": by,
                "use_current_blank": bool(use_current_blank),
                "use_current_corrections": bool(use_current_corrections),
                # v9.5.2 review: a short run computed on a person's word
                "allow_short": bool(allow_short),
                "use_current_full_run": bool(use_current_full_run),
            }, sample_id=sample_id, db=conn)
    live.publish("sample", {"sample_id": sample_id})
    return job


def _replace_job(conn, sample_id: int) -> Optional[dict]:
    """The queued or running conflict-Replace job for a sample, with its payload."""
    for r in conn.execute("SELECT id, payload FROM jobs WHERE kind=? AND sample_id=? "
                          "AND state IN ('queued', 'running') ORDER BY id", (PROCESS, sample_id)):
        try:
            payload = json.loads(r["payload"] or "null")
        except ValueError:
            continue
        if isinstance(payload, dict) and payload.get("reason") == "replace":
            return {"id": r["id"], "payload": payload}
    return None


def on_calibration_saved(instrument_id: str, *, db: store.Db = None) -> int:
    """After a calibration save: queue that instrument's ``awaiting_calibration`` samples."""
    return store.jobs.enqueue_for_status(instrument_id, "awaiting_calibration", db=db)


def on_method_mapped(instrument_id: str, method_name: str, *, db: store.Db = None) -> int:
    """After mapping a method name: queue that instrument's ``other_method`` samples with it."""
    return store.jobs.enqueue_for_status(instrument_id, "other_method",
                                         method_name=methods.normalise_method_name(method_name), db=db)


def requeue_on_start(*, db: store.Db = None) -> dict:
    """Start-up: stale ``running`` jobs back to ``queued``, and every ``received``
    and ``pending_corrections`` sample queued (due now)."""
    counts = {"stale_running": store.jobs.requeue_stale_running(db=db), "received": 0,
              "pending_corrections": 0}
    for inst in store.instruments.list(db=db):
        for status in ("received", "pending_corrections"):
            counts[status] += store.jobs.enqueue_for_status(inst["id"], status, db=db)
    return counts


# ── the worker ──────────────────────────────────────────────────────────────

class _Hold(Exception):
    """End the job with the sample in a hold status."""

    def __init__(self, status: str, message: Optional[str] = None, retry: Optional[timedelta] = None):
        super().__init__(message or status)
        self.status = status
        self.message = message
        self.retry = retry


class _Transient(Exception):
    """Leave the sample as it is and retry the job later."""


class _Stale(Exception):
    """The sample changed while it was computed: write nothing, requeue now."""


def _legacy_revision(rev: Optional[dict]) -> bool:
    if rev is None:
        return True
    if rev.get("reason") == "import":
        return True
    try:
        used = json.loads(rev.get("corrections_used") or "null")
    except ValueError:
        return True
    return not isinstance(used, dict) or used.get("source") == "legacy"


class Worker:
    """The one processing thread per process. See the module docstring."""

    _active_lock = threading.Lock()
    _active: Optional["Worker"] = None

    def __init__(self, *, db: store.Db = None, data_dir=None,
                 conf_fn: Optional[Callable[[], dict]] = None,
                 corrections_provider: Any = None,
                 format_line: Optional[Callable[[str, str], str]] = None,
                 notifier: Optional[Notifier] = None,
                 poll_seconds: float = 2.0,
                 now_fn: Optional[Callable[[], datetime]] = None,
                 on_final: Optional[Callable[[int], Any]] = None) -> None:
        self.data_dir = _data_dir(data_dir)
        self.on_final = on_final
        self.db = _db(db, self.data_dir)
        self.conf_fn = conf_fn or load_conf
        self.corrections_provider = corrections_provider
        self.format_line = format_line or exports.format_line
        self.notifier = notifier
        self.poll_seconds = poll_seconds
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._stuck: set = set()      # instruments already notified about stuck retries

    # lifecycle
    def start(self, join_timeout: float = 60.0) -> None:
        """Sweep ``.incoming``, requeue, and start the thread. Raises
        ``RuntimeError`` if another Worker is running in this process, or if
        this one's previous thread (a ``stop`` that timed out) doesn't finish
        within ``join_timeout``."""
        with Worker._active_lock:
            other = Worker._active
            if other is not None and other is not self and other.is_alive():
                raise RuntimeError("a pipeline Worker is already running in this process")
            if self._thread is not None and self._thread.is_alive():
                if not self._stop.is_set():
                    return
                self._thread.join(join_timeout)
                if self._thread.is_alive():
                    raise RuntimeError("the previous worker thread has not stopped")
            Worker._active = self
            sweep_incoming(self.data_dir)
            counts = requeue_on_start(db=self.db)
            log.info("pipeline: worker starting (requeued %s)", counts)
            self._stop.clear()
            self._wake.clear()
            self._thread = threading.Thread(target=self._loop, name="gc-pipeline-worker", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
        with Worker._active_lock:
            if Worker._active is self and not self.is_alive():
                Worker._active = None

    def wake(self) -> None:
        self._wake.set()

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                ran = self.run_once()
            except Exception:  # noqa: BLE001 - the thread must survive a bad moment
                log.exception("pipeline: worker loop error")
                ran = False
            if not ran and not self._stop.is_set():
                self._wake.wait(self.poll_seconds)
                self._wake.clear()

    def run_until_idle(self, max_jobs: int = 100000) -> int:
        n = 0
        while n < max_jobs and self.run_once():
            n += 1
        return n

    def run_once(self) -> bool:
        """Claim and handle one due ``process`` job; False if none was due."""
        job = store.jobs.claim_next(self.now_fn(), kind=PROCESS, db=self.db,
                                    exclude_instruments=tuple(paused_instruments()))
        if job is None:
            return False
        try:
            self._handle(job)
        except Exception:  # noqa: BLE001
            log.exception("pipeline: job %s crashed", job["id"])
            try:
                store.jobs.fail(job["id"], "worker crash", self.now_fn() + TRANSIENT_RETRY, db=self.db)
            except Exception:  # noqa: BLE001
                log.exception("pipeline: could not reschedule job %s", job["id"])
        finally:
            # live update: whatever the job did to its sample is committed now
            payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
            live.publish("sample", {"sample_id": payload.get("sample_id", job.get("sample_id"))})
        return True

    # one job
    def _provider(self, conf: dict):
        p = self.corrections_provider
        if p is None:     # hub-owned (D4b): never the phase-1 file by default
            return corrections_mod.StoreProvider(functools.partial(store.corrections.read,
                                                                   db=self.db))
        if hasattr(p, "get"):
            return p
        return p(conf)

    def _retry(self, job: dict, sample: dict, message: str) -> None:
        log.warning("pipeline: sample %s: %s; retrying", sample["id"], message)
        store.jobs.fail(job["id"], message, self.now_fn() + TRANSIENT_RETRY, db=self.db)
        inst_id = sample["instrument_id"]
        if (job.get("attempts") or 0) >= STUCK_ATTEMPTS and inst_id not in self._stuck:
            self._stuck.add(inst_id)
            try:
                inst = store.instruments.get(inst_id, db=self.db) or {}
            except sqlite3.Error:
                inst = {}
            _notify(self.notifier, "error",
                    f"Processing on {inst.get('name') or inst_id} keeps failing and is being "
                    f"retried (sample {sample['id']}, {job.get('attempts')} attempts): {message}")

    def _handle(self, job: dict) -> None:
        payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
        sid = payload.get("sample_id", job.get("sample_id"))
        try:
            sample = store.samples.get(sid, db=self.db) if sid is not None else None
        except sqlite3.Error as exc:
            store.jobs.fail(job["id"], f"store read failed: {exc}", self.now_fn() + TRANSIENT_RETRY,
                            db=self.db)
            return
        if sample is None:
            store.jobs.fail(job["id"], f"sample {sid} does not exist", db=self.db)
            return
        if sample["status"] == "stopped":
            store.jobs.complete(job["id"], db=self.db)      # v9.5.1: a stopped run: no result
            return
        if payload.get("reason") == "replace":
            self._handle_replace(job, sample, payload)
            return
        reprocess = payload.get("reason") == "reprocess"
        was_final = sample["status"] == "final"
        if was_final and not reprocess:
            store.jobs.complete(job["id"], db=self.db)
            return
        try:
            self._process(job, sample, payload, reprocess)
        except _Stale as exc:
            log.info("pipeline: sample %s %s; requeued", sid, exc)
            store.jobs.fail(job["id"], str(exc), self.now_fn(), db=self.db)
        except _Transient as exc:
            self._retry(job, sample, str(exc))
        except _Hold as hold:
            if was_final:
                self._fail_reprocess(job, sample, hold.message or hold.status)
                return
            store.samples.set_status(sid, hold.status, error=hold.message, db=self.db)
            if hold.retry is not None:
                store.jobs.fail(job["id"], hold.message, self.now_fn() + hold.retry, db=self.db)
            else:
                store.jobs.complete(job["id"], db=self.db)
            log.info("pipeline: sample %s -> %s (%s)", sid, hold.status, hold.message or "")
        except Exception as exc:  # noqa: BLE001
            message = f"{type(exc).__name__}: {exc}"
            if was_final:
                self._fail_reprocess(job, sample, message)
                return
            log.exception("pipeline: sample %s failed", sid)
            store.samples.set_status(sid, "error", error=message, db=self.db)
            store.jobs.fail(job["id"], message, db=self.db)

    def _handle_replace(self, job: dict, sample: dict, payload: dict) -> None:
        """A conflict Replace: compute from the held file; on success
        ``_write_final`` swaps the sample's CDF, adds the ``replace`` revision
        and resolves the conflict in one transaction. On failure nothing is
        written to the sample: the error goes on the conflict and the job
        fails (a transient failure is retried)."""
        cid = payload.get("conflict_id")
        try:
            c = store.conflicts.get(cid, db=self.db) if cid is not None else None
        except sqlite3.Error as exc:
            self._retry(job, sample, f"store read failed: {exc}")
            return
        if c is None or c["resolved"] is not None or c["existing_sample_id"] != sample["id"]:
            log.info("pipeline: replace job %s: conflict %s is gone or resolved; nothing to do",
                     job["id"], cid)
            store.jobs.complete(job["id"], db=self.db)
            self._requeue_own(sample)
            return
        try:
            held = self.data_dir / c["cdf_path"]
            if not held.is_file():
                raise FileNotFoundError(f"the held CDF is missing: {held}")
            _name, _dt, _src, method_name, _raw = distill.cdf_identity(held)
            src = {"conflict_id": c["id"], "cdf_sha256": c["cdf_sha256"],
                   "cdf_path": c["cdf_path"], "method_name": method_name,
                   "is_blank": genuine_blank(
                       held, sample["lab_id"], self.conf_fn(),
                       full_run_for(store.instruments.get(sample["instrument_id"], db=self.db),
                                    self.data_dir, self.db, method_name))}
            self._process(job, sample, dict(payload, use_current_blank=True,
                                            use_current_corrections=True), True, src=src)
            return
        except _Stale as exc:
            log.info("pipeline: replace for sample %s %s; requeued", sample["id"], exc)
            store.jobs.fail(job["id"], str(exc), self.now_fn(), db=self.db)
            return
        except _Transient as exc:
            message = str(exc)
            self._note_conflict(cid, message)
            self._retry(job, sample, message)
            return
        except _Hold as hold:
            message = f"{hold.status}: {hold.message}" if hold.message else hold.status
        except Exception as exc:  # noqa: BLE001
            message = f"{type(exc).__name__}: {exc}"
        log.warning("pipeline: replace of sample %s from conflict %s failed; sample left as it "
                    "was: %s", sample["id"], cid, message)
        self._note_conflict(cid, message)
        store.jobs.fail(job["id"], message, db=self.db)
        self._requeue_own(sample)

    def _note_conflict(self, cid: int, message: str) -> None:
        try:
            store.conflicts.set_error(cid, f"replace failed: {message}", db=self.db)
        except (sqlite3.Error, ValueError):
            log.exception("pipeline: could not record the error on conflict %s", cid)

    def _requeue_own(self, sample: dict) -> None:
        """A Replace job took the place of the sample's own queued job (one per
        sample, and a plain enqueue — e.g. ``on_calibration_saved`` or
        ``on_method_mapped`` — keeps a queued Replace's payload): when it ends
        without a result, give any sample that isn't final its job back."""
        if sample["status"] != "final":
            store.jobs.enqueue(PROCESS, {"sample_id": sample["id"]}, sample_id=sample["id"],
                               db=self.db)

    def _fail_reprocess(self, job: dict, sample: dict, message: str) -> None:
        log.warning("pipeline: reprocess of sample %s failed, left final at revision %s: %s",
                    sample["id"], sample["current_revision"], message)
        store.samples.update(sample["id"], error=f"last reprocess failed: {message}", db=self.db)
        store.jobs.fail(job["id"], message, db=self.db)

    PICK_TRIES = 20      # stopped blanks set aside in one pick, at most

    def _pick_blank(self, sample: dict, names, sid: int, inst: Optional[dict]) -> tuple:
        """``latest_blank``, each blank checked against a full run of its method (v9.5.2):
        one that fails (a stopped run stored as a blank before the rule: GC-2's 15420) is
        skipped for this pick only, never demoted (the re-review of b9162fb: the only
        lasting decision is at arrival); ``(blank, skipped)``, skipped = [{sample_id,
        reason}] for the revision's notes."""
        skipped: list = []
        for _ in range(self.PICK_TRIES):
            blank = store.samples.latest_blank(sample["instrument_id"], sample["injection_dt"],
                                               names, exclude_sample_id=sid,
                                               exclude_ids=[s["sample_id"] for s in skipped],
                                               db=self.db)
            if blank is None:
                return None, skipped
            path = self.data_dir / blank["cdf_path"]
            full = full_run_for(inst, self.data_dir, self.db, blank.get("method_name"))
            why = distill.short_run_why(path, full) if path.is_file() else None
            if why is None:
                return blank, skipped                  # (a missing file: BlankUnreadable below)
            log.warning("pipeline: sample %s: blank sample %s skipped: %s", sid, blank["id"], why)
            skipped.append({"sample_id": blank["id"], "reason": why})
        return None, skipped

    def _process(self, job: dict, sample: dict, payload: dict, reprocess: bool,
                 src: Optional[dict] = None) -> None:
        """Compute and write one sample. ``src`` (a conflict Replace) is the held
        file to compute from instead of the sample's: ``conflict_id``,
        ``cdf_sha256``, ``cdf_path``, ``method_name`` and ``is_blank``."""
        sid = sample["id"]
        rel = src["cdf_path"] if src is not None else sample["cdf_path"]
        try:
            inst = store.instruments.get(sample["instrument_id"], db=self.db)
            prev = store.get_revision(sid, db=self.db) if reprocess else None
        except sqlite3.Error as exc:
            raise _Transient(f"store read failed: {exc}") from exc

        # 1 method
        name = methods.normalise_method_name(src["method_name"] if src is not None
                                             else sample.get("method_name"))
        if not name:
            raise _Hold("review_method")
        mm = instruments.method_map(inst)
        hub_method = mm.get(name)
        if hub_method is None:
            raise _Hold("other_method")
        try:
            method = methods.get(hub_method)
        except methods.UnknownMethod:
            raise _Hold("other_method", f"{name} is mapped to {hub_method}, which is not a hub "
                                        f"method this release can process") from None

        # 2 calibration
        conf = self.conf_fn()
        ctx = instruments.context(inst, conf, data_dir=self.data_dir)
        problem = instruments.calibration_problem(ctx)
        if problem:
            raise _Hold("awaiting_calibration", problem)

        # 3 blank (never for a blank-named sample, genuine or not: v1)
        legacy = _legacy_revision(prev)
        blank_named = (bool(src["is_blank"] if src is not None else sample["is_blank"])
                       or is_blank_name(sample["lab_id"]))
        keep_blank = (not blank_named and reprocess and prev is not None and not legacy
                      and not payload.get("use_current_blank"))
        fresh_blank = not blank_named and not keep_blank
        skipped: list = []
        try:
            if blank_named:
                blank = None
            elif keep_blank:
                blank = None
                if prev["blank_used"] is not None:
                    if prev.get("blank_cdf_path"):     # the file it subtracted, not the current one
                        blank = {"id": prev["blank_used"], "cdf_sha256": prev["blank_cdf_sha256"],
                                 "cdf_path": prev["blank_cdf_path"]}
                    else:                              # recorded before blank files were
                        blank = store.samples.get(prev["blank_used"], db=self.db)
            else:
                blank, skipped = self._pick_blank(sample, methods.names_mapped_to(mm, hub_method),
                                                  sid, inst)
        except sqlite3.Error as exc:
            raise _Transient(f"store read failed: {exc}") from exc
        blank_check = None
        if fresh_blank:
            blank_check = (methods.names_mapped_to(mm, hub_method),
                           blank["id"] if blank is not None else None,
                           blank["cdf_sha256"] if blank is not None else None,
                           [s["sample_id"] for s in skipped])
        blank_path = self.data_dir / blank["cdf_path"] if blank is not None else None
        if blank_path is not None and not blank_path.is_file():
            raise distill.BlankUnreadable(f"blank sample {blank['id']}'s CDF is missing: {blank_path}")

        # 4 corrections (read before any transaction)
        corr = None
        if reprocess and prev is not None and not legacy and not payload.get("use_current_corrections"):
            used = json.loads(prev["corrections_used"])
            corr = corrections_mod.Corrections(
                source=used.get("source", ""), updated_at=used.get("updated_at", ""),
                values=dict(used.get("values") or {}), updated_by=used.get("updated_by", "") or "")
        if corr is None:
            try:
                corr = self._provider(conf).get(inst)
            except corrections_mod.CorrectionsUnavailable as exc:
                raise _Hold("pending_corrections", exc.reason, PENDING_CORRECTIONS_RETRY) from exc
            except (sqlite3.Error, OSError) as exc:   # a read failure is not "not set"
                raise _Transient(f"corrections read failed: {exc}") from exc

        # v9.5.2 review: a run far shorter than a full run is never a result (a stopped run
        # whose report came after its CDF); a person may compute it on purpose (allow_short).
        # A full run: the one a reprocess's revision recorded (unless the current one is
        # asked for), else the reference for the sample's method now (full_run_ref)
        ref = on_purpose = None
        if not blank_named:
            rec = None
            if reprocess and prev is not None and not payload.get("use_current_full_run"):
                try:
                    rec = (json.loads(prev.get("notes") or "null") or {}).get("full_run")
                except (ValueError, AttributeError):
                    rec = None
            if isinstance(rec, dict) and isinstance(rec.get("min"), (int, float)):
                ref = (float(rec["min"]), str(rec.get("source") or "the recorded reference"))
            else:
                ref = full_run_ref(inst, sample.get("method_name"), self.data_dir, self.db)
            short = distill.run_short(self.data_dir / rel, ref[0])
            if short is not None and short[0] is not None:
                if not payload.get("allow_short"):
                    raise _Hold("short_run", SHORT_RUN.format(end=short[0], full=ref[0], source=ref[1]))
                who = re.sub(r"\s*\(.*\)\s*$", "", str(payload.get("by") or "the hub")) or "the hub"
                on_purpose = ON_PURPOSE.format(end=short[0], full=ref[0], by=who,
                                               day=datetime.now().strftime("%Y-%m-%d"))

        # 5 compute (outside the transaction)
        cdf_path = self.data_dir / rel
        notes: dict = {}
        if ref is not None:
            notes["full_run"] = {"min": round(ref[0], 3), "source": ref[1]}     # v9.5.2 review
        if skipped:
            notes["blank_skipped"] = skipped
        if on_purpose:
            notes["computed_on_purpose"] = on_purpose
        try:
            try:
                result = method.compute(cdf_path, ctx, blank_path=blank_path,
                                        corrections=dict(corr.values))
            except distill.BlankRejected as exc:
                if blank is None:
                    raise
                log.warning("pipeline: sample %s: blank sample %s rejected (%s); computed with no "
                            "blank", sid, blank["id"], exc)
                notes["blank_rejected"] = {"sample_id": blank["id"], "reason": str(exc)}
                blank = None
                result = method.compute(cdf_path, ctx, blank_path=None,
                                        corrections=dict(corr.values))
        except distill.AutoCalibrationRefused as exc:
            raise _Hold("awaiting_calibration", str(exc)) from exc
        row = dict(result["row"])
        if not distill._cdf_names(cdf_path)[0].strip():
            row["Lab ID"] = sample["lab_id"]           # v1 used the sender's file name
        row["InjectionDateTime"] = sample["injection_dt"]
        row["Source File"] = rel
        results_json = json.dumps(row)
        line = self.format_line(results_json, rel)
        score = row.get("Fit Score")
        cal = result["calibration"]
        applied = blank is not None and bool(result.get("blank_applied"))
        extra = {
            "d86_uncorrected": result["d86_uncorrected"],
            "calibration_used": {"cdf": cal["cdf"], "sensitivity": float(ctx["calibration_sensitivity"]),
                                 "anchors_source": cal["anchors_source"], "anchors": cal["anchors"]},
            "blank_used": blank["id"] if applied else None,
            "blank_cdf_sha256": blank["cdf_sha256"] if applied else None,
            "blank_cdf_path": blank["cdf_path"] if applied else None,
            "corrections_used": {"source": corr.source, "updated_at": corr.updated_at,
                                 "updated_by": corr.updated_by, "values": dict(corr.values)},
            "best_fit": row.get("Best Fit") or None,
            "fit_score": float(score) if score not in (None, "") else None,
        }
        if src is not None:
            reason = "replace"
        elif sample["current_revision"] is not None and reprocess:
            reason = "reprocess"
        elif sample["current_revision"] is None and sample["status"] == "pending_corrections":
            reason = "corrections-released"
        else:
            reason = "processed"
        self._write_final(sample, job, results_json=results_json, line=line, reason=reason,
                          by=payload.get("by"), extra=extra, notes=notes or None,
                          clear_review=fresh_blank, blank_check=blank_check, src=src)
        if on_purpose:                     # a lasting note wherever the result shows
            old = (store.samples.get(sid, db=self.db) or {}).get("review_note") or ""
            if on_purpose not in old:
                store.samples.update(sid, review_note=(on_purpose + ("\n" + old if old else "")),
                                     db=self.db)

    def _write_final(self, sample: dict, job: dict, *, results_json: str, line: str, reason: str,
                     by: Optional[str], extra: dict, notes: Any = None,
                     clear_review: bool = False, blank_check: Optional[tuple] = None,
                     src: Optional[dict] = None) -> int:
        """One transaction: revision, export row (if gated), status final, job done.
        Raises ``_Stale`` (writing nothing) if the sample's file or current
        revision changed since ``sample`` was read, or, with ``blank_check``
        ``(method_names, chosen blank id or None)`` for a freshly chosen blank,
        if ``latest_blank`` now answers differently (a blank arrived meanwhile).
        With ``src`` (a conflict Replace) the same transaction first swaps the
        sample's sha, path, method name and ``is_blank`` to the held file's and
        afterwards marks the conflict ``replaced``; ``_Stale`` if the conflict
        was resolved meanwhile."""
        sid = sample["id"]
        flagged: list = []
        flagged_labs = ""
        lem_msg = None
        with store.connection(self.db) as conn:
            with store.write_txn(conn):
                cur = store.samples.get(sid, db=conn)
                if (cur is None or cur["cdf_sha256"] != sample["cdf_sha256"]
                        or cur["current_revision"] != sample["current_revision"]):
                    raise _Stale("changed while it was being computed")
                if blank_check is not None:
                    names, chosen, chosen_sha, skipped_ids = blank_check
                    now = store.samples.latest_blank(cur["instrument_id"], cur["injection_dt"], names,
                                                     exclude_sample_id=sid, exclude_ids=skipped_ids,
                                                     db=conn)
                    if ((now["id"] if now is not None else None) != chosen
                            or (now["cdf_sha256"] if now is not None else None) != chosen_sha):
                        raise _Stale("changed while it was being computed (the blank changed)")
                if src is not None:
                    c = store.conflicts.get(src["conflict_id"], db=conn)
                    if c is None or c["resolved"] is not None or c["cdf_sha256"] != src["cdf_sha256"]:
                        raise _Stale("changed while it was being computed (the conflict was resolved)")
                    store.samples.update(sid, cdf_sha256=src["cdf_sha256"], cdf_path=src["cdf_path"],
                                         method_name=src["method_name"], is_blank=src["is_blank"],
                                         db=conn)
                    flagged = _flag_blank_replaced(conn, cur, src)
                    flagged_labs = _lab_id_list(conn, flagged)
                rev = store.add_revision(conn, sid, results_json, reason=reason, by=by,
                                         notes=notes, **extra)
                store.samples.set_status(sid, "final", db=conn)
                if clear_review and cur.get("review_note"):
                    store.samples.update(sid, review_note=_review_note(conn, sid, None), db=conn)
                # Lane W (spec §23): while LEM isn't reading this GC the result is held,
                # here, before the export decision below (never a moment it could go out).
                import vetting
                vetting.hold_on_final(conn, store.samples.get(sid, db=conn))
                if store.samples.is_gated(sid, db=conn):
                    _seq, lem_msg = _append_export_row(conn, cur["instrument_id"], sid, rev, line)
                if src is not None:
                    store.conflicts.resolve(src["conflict_id"], "replaced", by=by or "", db=conn)
                store.jobs.complete(job["id"], db=conn)
        self._stuck.discard(sample["instrument_id"])
        log.info("pipeline: sample %s final at revision %s", sid, rev)
        live.publish_samples([sid] + list(flagged))
        if src is not None:          # the conflict is resolved
            live.publish("instrument", {"instrument_id": cur["instrument_id"]})
        if self.on_final is not None:
            try:
                self.on_final(sid)
            except Exception:  # noqa: BLE001 - a hook never undoes a committed result
                log.exception("pipeline: on_final hook failed for sample %s", sid)
        if flagged:
            _notify(self.notifier, "warning",
                    f"The CDF of sample {sid} ({cur['lab_id']}, injected {cur['injection_dt']}) "
                    f"was replaced and changed the blank for {len(flagged)} final sample(s) "
                    f"on {cur['instrument_id']}: {flagged_labs}. They are marked for review "
                    f"and were not reprocessed.")
        if lem_msg:
            _notify(self.notifier, "warning", lem_msg)
        return rev


# ── admin actions (one transaction each) ────────────────────────────────────

_COPIED = ("d86_uncorrected", "calibration_used", "blank_used", "blank_cdf_sha256",
           "blank_cdf_path", "corrections_used", "best_fit", "fit_score", "flags", "notes")


def revision_blank_path(sample_id: int, revision: Optional[int] = None, *, db: store.Db = None,
                        data_dir=None) -> Optional[Path]:
    """The blank file a revision subtracted (``None`` = the current revision):
    the recorded ``blank_cdf_path`` under the data folder, never the blank
    sample's current file (it may have been replaced since). ``None`` if the
    revision doesn't exist, subtracted no blank, or predates the record."""
    data_dir = _data_dir(data_dir)
    rev = store.get_revision(sample_id, revision, db=_db(db, data_dir))
    if rev is None or rev.get("blank_used") is None or not rev.get("blank_cdf_path"):
        return None
    return data_dir / rev["blank_cdf_path"]


def _line_for(sample: dict, rev: dict, format_line) -> str:
    """The export line of a revision: its stored results, with ``Source File``
    the sample's ``cdf_path`` and ``InjectionDateTime`` the sample's
    ``injection_dt`` (an imported revision keeps v1's possibly misparsed time
    verbatim; the hub always writes the corrected one)."""
    return (format_line or exports.format_line)(
        exports.with_injection_dt(rev["results"], sample["injection_dt"]), sample["cdf_path"])


def export_to_lims(sample_id: int, *, by: Optional[str], db: store.Db = None, data_dir=None,
                   format_line: Optional[Callable[[str, str], str]] = None,
                   notifier: Optional[Notifier] = None) -> dict:
    """Export to LIMS: a new revision (reason ``export-lims``) copying the current
    revision's values (no recompute) and its export row, in one transaction.
    ``NotExportable`` unless the sample passes the gate. Returns
    ``{"revision", "seq"}``."""
    db = _db(db, _data_dir(data_dir)) if db is None else db
    with store.connection(db) as conn:
        with store.write_txn(conn):
            s = store.samples.get(sample_id, db=conn)
            if s is None:
                raise NotExportable(f"sample {sample_id} does not exist")
            if not store.samples.is_gated(sample_id, db=conn):
                if waiting_for_approval(s):
                    raise NotExportable(f"sample {sample_id} ({s['lab_id']}) is {VETTING_WAIT}")
                raise NotExportable(f"sample {sample_id} ({s['lab_id']}) is not exportable: "
                                    f"status {s['status']}, backfill {s['backfill']}, "
                                    f"released {s['released_at'] or 'no'}")
            cur = store.get_revision(sample_id, db=conn)
            if cur is None:
                raise NotExportable(f"sample {sample_id} has no result")
            line = _line_for(s, cur, format_line)
            rev = store.add_revision(conn, sample_id, cur["results"], reason="export-lims", by=by,
                                     **{k: cur[k] for k in _COPIED})
            seq, lem_msg = _append_export_row(conn, s["instrument_id"], sample_id, rev, line)
    log.info("pipeline: sample %s exported to LIMS by %s (revision %s)", sample_id, by, rev)
    live.publish("sample", {"sample_id": sample_id})
    if lem_msg:
        _notify(notifier, "warning", lem_msg)
    return {"revision": rev, "seq": seq}


VETTING_WAIT = "waiting for approval: LEM wasn't reading this GC (Vetting page)"


def waiting_for_approval(sample: Optional[dict]) -> bool:
    """Lane W (spec §23): held while LEM wasn't reading its GC and not yet
    approved (the gate's vetting clause fails)."""
    return bool(sample) and bool(sample.get("vetting_hold")) and not sample.get("vetted_at")


def release_backfill(sample_id: int, *, by: Optional[str], db: store.Db = None, data_dir=None,
                     format_line: Optional[Callable[[str, str], str]] = None,
                     notifier: Optional[Notifier] = None) -> Optional[int]:
    """Release a ``final`` backfill sample (D11): set ``released_at``/``by`` and
    write the export row for its current revision, in one transaction. Returns
    the row's ``seq``. ``NotExportable`` if it isn't final, isn't backfill, or
    was already released. A sample that is also held for approval (lane W,
    spec §23) keeps the release and writes no row (``None``): its approval
    writes it."""
    db = _db(db, _data_dir(data_dir)) if db is None else db
    with store.connection(db) as conn:
        with store.write_txn(conn):
            s = store.samples.get(sample_id, db=conn)
            if s is None:
                raise NotExportable(f"sample {sample_id} does not exist")
            if s["status"] != "final" or s["current_revision"] is None:
                raise NotExportable(f"sample {sample_id} is {s['status']}, not final")
            if not s["backfill"]:
                raise NotExportable(f"sample {sample_id} is not backfill; it exports on its own")
            if s["released_at"] is not None:
                raise NotExportable(f"sample {sample_id} was already released")
            store.samples.update(sample_id, released_at=store.now_iso(), released_by=by, db=conn)
            seq, lem_msg = None, None
            if store.samples.is_gated(sample_id, db=conn):
                cur = store.get_revision(sample_id, db=conn)
                seq, lem_msg = _append_export_row(conn, s["instrument_id"], sample_id,
                                                  cur["revision"], _line_for(s, cur, format_line))
            elif not waiting_for_approval(s):
                raise NotExportable(f"sample {sample_id} still fails the gate")
    log.info("pipeline: backfill sample %s released by %s%s", sample_id, by,
             " (waiting for approval)" if seq is None else "")
    live.publish("sample", {"sample_id": sample_id})
    if lem_msg:
        _notify(notifier, "warning", lem_msg)
    return seq


def resolve_conflict_replace(conflict_id: int, *, by: Optional[str], conf: Optional[dict] = None,
                             db: store.Db = None, data_dir=None) -> int:
    """Ask for a conflict to be resolved by replacing the existing sample's CDF
    with the held one. This only queues a ``process`` job (payload ``reason``
    ``replace``, ``conflict_id``, ``by``); the conflict stays unresolved and
    the sample untouched until the Worker has computed the held file (current
    blank and corrections) and, in one transaction, swapped the sample's file,
    added the ``replace`` revision and marked the conflict ``replaced``. If
    that fails the error is recorded on the conflict (``conflicts.error``) and
    the admin can ask again or keep the existing file. The old file stays on
    disk (D7). Returns the job id (the same job if this conflict's Replace is
    already queued). ``ValueError`` if the conflict is missing or resolved, or
    another conflict's Replace for the same sample is queued or running.
    ``conf`` is unused (the Worker reads the settings)."""
    data_dir = _data_dir(data_dir)
    db = _db(db, data_dir)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            c = store.conflicts.get(conflict_id, db=conn)
            if c is None or c["resolved"] is not None:
                raise ValueError(f"conflict {conflict_id} is missing or already resolved")
            sid = c["existing_sample_id"]
            existing = store.samples.get(sid, db=conn) if sid is not None else None
            if existing is None:
                raise ValueError(f"conflict {conflict_id} has no existing sample to replace")
            if existing["cdf_sha256"] is None:
                raise ValueError(f"sample {sid} is an imported result-only sample (no CDF); "
                                 f"Replace can't recompute it. Keep the existing record, or "
                                 f"re-run the history import with the file in place")
            rj = _replace_job(conn, sid)
            if rj is not None:
                if rj["payload"].get("conflict_id") == conflict_id:
                    return rj["id"]
                raise ValueError(f"sample {sid} already has a Replace pending (conflict "
                                 f"{rj['payload'].get('conflict_id')})")
            job = store.jobs.enqueue(PROCESS, {
                "sample_id": sid, "reason": "replace", "conflict_id": conflict_id, "by": by,
            }, sample_id=sid, db=conn)
    log.info("pipeline: replace of sample %s from conflict %s requested by %s (job %s)", sid,
             conflict_id, by, job)
    live.publish("sample", {"sample_id": sid})
    live.publish("instrument", {"instrument_id": c["instrument_id"]})
    return job
