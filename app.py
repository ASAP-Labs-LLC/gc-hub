#!/usr/bin/env python3
"""
app.py -- Flask backend of the GC hub (phase 2: hub mode only).

It exposes the JSON REST API consumed by the single-page frontend and
delegates the heavy lifting to the backend modules (store, pipeline,
exports, distill, settings, qbench_pdf_uploader). Every piece of state lives
in GC_DATA_DIR; without it the app refuses to start (DEPLOY.md). hub.start()
(called from _init_app) owns the background work.
"""
from __future__ import annotations

import sys as _sys
# Force unbuffered stdout/stderr so all print() statements appear
# immediately in the terminal (Flask dev server buffers by default)
if hasattr(_sys.stdout, 'reconfigure'):
    _sys.stdout.reconfigure(line_buffering=True)
    _sys.stderr.reconfigure(line_buffering=True)

import base64
import csv
import hmac
import io
import json
import logging
import os
import platform
import queue
import re
import shutil
import subprocess
import tempfile
import zipfile
import threading
import time
import traceback
import urllib.parse
from datetime import datetime
from html import escape as _esc
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

import numpy as np
from flask import (
    Flask,
    Response,
    jsonify,
    redirect,
    request,
    send_file,
    stream_with_context,
)
from werkzeug.exceptions import HTTPException

# ---------------------------------------------------------------------------
# Backend modules (already in the webapp/ folder)
# ---------------------------------------------------------------------------
# ── Port ─────────────────────────────────────────────────────────────────
# Resolved before the rest is imported and published back to the
# environment, so every module and every subprocess we spawn agrees on it.
import instance
import netctx
import paths
import restart_policy
import restart_update
import rollback_request
import supervisor
import version

# ── Command line ──────────────────────────────────────────────────────────
# The ASAPSV1 updater launches ``app.py --no-tray`` (its health_args); --dev
# turns on the Flask debugger for local work only. --port is still resolved
# by instance.resolve_port() below; it is declared here so it isn't "unknown".
# Only a direct launch (``__main__``) parses the real argv: when app is
# imported, sys.argv belongs to someone else.
import argparse
import atexit

_ap = argparse.ArgumentParser(prog="app.py", description="GC Hub web app",
                              allow_abbrev=False)  # --d must not mean --dev
_ap.add_argument("--port", type=int, help="port (PORT env wins when deployed)")
_ap.add_argument("--dev", action="store_true",
                 help="Flask debug mode with the interactive debugger (never in production)")
_ap.add_argument("--no-tray", action="store_true",
                 help="accepted for updater compatibility; there is no tray")
ARGS, _unknown_args = _ap.parse_known_args(_sys.argv[1:] if __name__ == "__main__" else [])
_bad_flags = [a for a in _unknown_args if a.startswith("-")]
if _bad_flags:
    # A typo in the updater config must fail the health check loudly,
    # not boot with the flag silently ignored.
    _ap.error(f"unrecognized arguments: {' '.join(_bad_flags)}")

# ── Hub mode only (spec D14): no GC_DATA_DIR, no start ─────────────────────
# Checked before anything reads settings or writes a file: every path the
# app uses lives under that folder. (The share copies run v1.x.)
if paths.data_dir() is None:
    if __name__ == "__main__":
        print(f"ERROR: {paths.MISSING_TEXT}", file=_sys.stderr)
        _sys.exit(2)
    raise paths.DataDirMissing()

GC_PORT = instance.resolve_port()
os.environ["GC_PORT"] = str(GC_PORT)

import distill
import lem_machines
import sample_flags
import settings as settings_mod

try:
    import fuel_fit
except Exception:  # pragma: no cover - scipy.optimize missing
    fuel_fit = None
import live
import notifications as notifications_mod
import reprocess_query
import hub
import instruments
import pipeline
import standards
import store

# Phase 4's comments module (the seam frozen in the phase 3+4 spec): the
# report builder's comments (`for_report`) and its `report_log` rows.
import comments as comments_mod

try:
    import qbench_pdf_uploader
except ImportError:
    qbench_pdf_uploader = None  # type: ignore[assignment]
import qbench_secrets
try:  # needs jwt + requests; importing it no longer needs credentials
    import qbench_client
    import requests.exceptions as requests_exc
except ImportError:
    qbench_client = None  # type: ignore[assignment]
    requests_exc = None  # type: ignore[assignment]

# Optional -- used for analysis trend-line smoothing
try:
    from scipy.ndimage import gaussian_filter1d
except ImportError:
    gaussian_filter1d = None  # type: ignore[assignment]

# Optional -- PDF / chart generation
try:
    import plotly.graph_objects as go
    import plotly.io as pio
except ImportError:
    go = None  # type: ignore[assignment]
    pio = None  # type: ignore[assignment]

# Optional -- HTML-to-PDF rendering (replaces QPrinter from desktop app)
try:
    from xhtml2pdf import pisa as xhtml2pdf_pisa
except ImportError:
    xhtml2pdf_pisa = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
LOGGER = logging.getLogger("webapp")

# Also log to GC_DATA_DIR/app.log, rotating, so the updater-supervised
# process (which has no console anyone watches) leaves a trail.
import logging.handlers  # noqa: E402

_LOG_FILE = paths.log_file()
_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
_fh = logging.handlers.RotatingFileHandler(
    _LOG_FILE, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
logging.getLogger().addHandler(_fh)

# The health check runs against an empty data dir: create the report export
# folder up front so nothing downstream trips over its absence.
try:
    paths.default_export_dir().mkdir(parents=True, exist_ok=True)
except OSError:
    LOGGER.exception("Could not create %s", paths.default_export_dir())

# A diagnostics bundle a previous process was building or serving is garbage
# now (nothing can be using it): clear the temp folder at start-up.
import diagnostics  # noqa: E402

try:
    diagnostics.cleanup_tmp(paths.require_data_dir(), max_age=0)
except Exception:  # noqa: BLE001 - never stop the app starting
    LOGGER.exception("Could not clear the diagnostics temp folder")

# Report ZIPs are built in the background and fetched once (v3.0.1: building
# N PDFs in the request outlasted Cloudflare's 100 s). Leftovers of a previous
# process are garbage too.
import download_jobs  # noqa: E402
import tasks  # noqa: E402  (v4.0 lane E: the running-now feed in /api/live)

REPORT_ZIP_TMP = "report-zips-tmp"
REPORT_ZIPS = download_jobs.DownloadJobs(
    lambda: paths.require_data_dir() / REPORT_ZIP_TMP, tasks=tasks.REGISTRY,
    download_url=lambda jid: f"/api/export-analysis-reports-zip/{jid}/download")
try:
    REPORT_ZIPS.cleanup()
except Exception:  # noqa: BLE001 - never stop the app starting
    LOGGER.exception("Could not clear the report ZIP temp folder")

# ---------------------------------------------------------------------------
# Flask app
# ---------------------------------------------------------------------------
app = Flask(__name__, static_folder="static", template_folder="templates")
# Every request body is capped at 1 MiB (a JSON 413, admin_auth's handler): no
# route takes an upload any more (standards come from a sample_id, CDFs arrive
# over /api/ingest). /api/ingest raises its own request's cap to 25 MB
# (ingest_api.MAX_BODY) before reading; admin JSON is capped lower (64 KiB).
MAX_REQUEST_BODY = 1024 * 1024
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BODY
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0  # disable static file caching in dev

import admin_auth  # noqa: E402  (2B1: admin password + /admin/setup)
import ingest_api  # noqa: E402  (2B1: the agent API, contract §1)
import hub_admin  # noqa: E402  (2A1 T5: folder-loader job, export admin)
app.register_blueprint(admin_auth.bp)
app.register_blueprint(ingest_api.bp)
import instruments_api  # noqa: E402  (2A2: the Instruments page)
app.register_blueprint(instruments_api.bp)
app.register_blueprint(hub_admin.bp)
import comments_api  # noqa: E402  (phase 4: sample comments, presets)
app.register_blueprint(comments_api.bp)
import hub_control  # noqa: E402  (hub tray: status, pause/resume processing, stop)
app.register_blueprint(hub_control.bp)
import sample_links; app.register_blueprint(sample_links.bp)  # noqa: E402,E702 (v4.0 sendable links)
import results_pages; app.register_blueprint(results_pages.bp)  # noqa: E402,E702 (v5.0 lane R: /results, /settings, /help)
import chemstation_api; app.register_blueprint(chemstation_api.bp)  # noqa: E402,E702 (v9: the agents' ChemStation routes)
import sequences_api; app.register_blueprint(sequences_api.bp)  # noqa: E402,E702 (v9: run pages, reads, admin)
import cs_status  # noqa: E402  (v9: /api/live's chemstation summary)
import rollback_api; app.register_blueprint(rollback_api.bp)  # noqa: E402,E702 (v9.0 lane V: Roll back, spec D18)
import vetting_api; app.register_blueprint(vetting_api.bp)  # noqa: E402,E702 (v9.0 lane W: LEM-down vetting, spec D19)
import vetting  # noqa: E402  (v9 lane W: /api/live's vetting summary)
import push_api; app.register_blueprint(push_api.bp)  # noqa: E402,E702 (v9.3: alerts through Web Push, spec §26)
import web_auth  # noqa: E402  (sign-in: LabLink sessions, the session gate)
app.register_blueprint(web_auth.bp)
# Order matters (before_request runs in registration order): the https
# redirect for the tunnel first, then the cross-site guard (below), then the
# session gate, then activity tracking.
app.before_request(web_auth.require_https)
app.after_request(web_auth.add_security_headers)
app.context_processor(web_auth.template_context)
import api_errors  # noqa: E402  (v4.0.0: every /api/ failure answers JSON {error, status, ref})
api_errors.install(app)

# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------
_hub_runtime: Optional["hub.HubRuntime"] = None   # set by _init_app (hub.start)

# SSE queues -- one per connected client
_upload_subscribers: list[queue.Queue] = []
_upload_sub_lock = threading.Lock()

# Background-task handles
_upload_thread: Optional[threading.Thread] = None
_upload_stop = threading.Event()

# Shared upload queue — items can be appended while the thread is running.
_upload_items: list[dict] = []           # full queue (append-only while alive)
_upload_items_lock = threading.Lock()
_upload_item_status: list[dict] = []     # per-item last-known status (mirrors indices)
_upload_skipped: set[int] = set()        # indices the user asked to skip
_upload_credentials: dict = {}           # {username, password, client_id, client_secret}
_upload_new_items = threading.Event()    # pulsed when new items are appended
# v6.0.0: True while the thread will still pick up appended items. Cleared,
# under _upload_items_lock, the moment it decides to end (or is stopped), so a
# POST never appends to a thread on its way out (those items were never sent).
_upload_accepting = False
_upload_last_overall: Optional[dict] = None   # how the last run ended (snapshot/status)

# Credential re-prompt mechanism: when login fails twice, the upload thread
# pauses and waits for the user to supply new credentials via the frontend.
_creds_needed = threading.Event()   # set by upload thread when it needs creds
_creds_ready  = threading.Event()   # set by API when user submits new creds
_creds_lock   = threading.Lock()
_creds_new: dict = {}               # {"username": ..., "password": ...}

# ── v4.0 lane E: the upload as a task in tasks.REGISTRY (the running-now feed) ──
_upload_task_id: Optional[str] = None
_UPLOAD_ENDED = ("ok", "failed", "error", "skipped")


def _upload_counts() -> tuple:
    """``(finished, total, ok, failed)`` of the upload queue's items."""
    with _upload_items_lock:
        statuses = [s.get("status") for s in _upload_item_status]
    return (sum(1 for s in statuses if s in _UPLOAD_ENDED), len(statuses),
            statuses.count("ok"), sum(1 for s in statuses if s in ("failed", "error")))


def _upload_task_progress() -> None:
    if _upload_task_id is not None:
        done, total, ok, failed = _upload_counts()
        tasks.REGISTRY.update(_upload_task_id, done=done, total=total,
                              text=f"{ok} of {total} uploaded" + (f" · {failed} failed"
                                                                  if failed else ""))


def _upload_task_end() -> None:
    """The upload thread ended (done, cancelled or crashed): end its task."""
    if _upload_task_id is None:
        return
    done, total, ok, failed = _upload_counts()
    state = "stopped" if _upload_stop.is_set() else ("failed" if failed else "done")
    tasks.REGISTRY.finish(_upload_task_id, state, done=done, total=total,
                          text=f"{ok} of {total} uploaded" + (f" · {failed} failed"
                                                              if failed else ""),
                          counts={"ok": ok, "failed": failed})

# ── Activity tracking & auto-restart ─────────────────────────────────
_last_activity: float = time.time()
_last_activity_lock = threading.Lock()
_recent_clients: dict[str, float] = {}   # session token hash -> last-seen time (/healthz active_sessions)
_server_start_time: float = time.time()
_auto_restart_done_today: str = ""          # date string e.g. "2026-05-07"
AUTO_RESTART_HOUR = restart_policy.AUTO_RESTART_HOUR   # 3 AM local time
AUTO_RESTART_IDLE_SECONDS = 600  # 10 minutes with no requests


def _monotonic() -> float:
    """Indirection seam so tests can freeze time."""
    return time.monotonic()


# ── Flags and best-fit: the store's sample_cache ─────────────────────
# One row per sample (flags keyed on the rules fingerprint, best-fit on the
# best-fit config + standards fingerprint). The file list only reads it; stale
# or missing rows are filled by one background thread that reads the CDFs off
# the request path (_schedule_cache_refresh), so /api/files never reads a CDF.

def _bestfit_config(conf: dict) -> dict:
    """The classify() kwargs from settings (shared by route + refresher)."""
    return {
        "threshold": float(conf.get("bestfit_threshold", 0.93)),
        "shift_tolerance_min": float(conf.get("bestfit_shift_tolerance_min", 0.05)),
        "mix_min_frac": float(conf.get("bestfit_mix_min_frac", 0.10)),
        "x_max_min": float(conf.get("analysis_x_max_min", 7.0)),
    }


def _standards_dir(conf: dict) -> Path:
    return Path(conf.get("comparison_defaults_dir", str(paths.standards_dir())))


def _classify_cdf(cdf_path: str, conf: dict) -> dict | None:
    """Full best-fit classification of one CDF (None when unavailable)."""
    if fuel_fit is None:
        return None
    standards = fuel_fit.load_standards(_standards_dir(conf), distill.gc_xy_from_cdf)
    if not standards:
        return None
    p = Path(cdf_path)
    if not p.is_file():
        return None
    try:
        t, y = distill.gc_xy_from_cdf(p)
        return fuel_fit.classify(t, y, standards, **_bestfit_config(conf))
    except Exception as exc:
        LOGGER.debug("Best-fit failed for %s: %s", cdf_path, exc)
        return None


def _cache_fingerprints(conf: dict) -> dict:
    """``{rules, rules_fp, bestfit_fp}`` for sample_cache. The best-fit
    fingerprint covers the config and the standards folder's file names and
    mtimes (listed, never read); ``None`` when best-fit is off."""
    rules = sample_flags.load_rules(conf)
    bestfit_fp = None
    if fuel_fit is not None and str(conf.get("bestfit_enabled", "true")).lower() == "true":
        stds = []
        try:
            for entry in os.scandir(_standards_dir(conf)):
                if entry.is_file() and entry.name.lower().endswith(".cdf"):
                    stds.append([entry.name, entry.stat().st_mtime_ns])
        except OSError:
            pass
        if stds:
            bestfit_fp = sample_flags.rules_fingerprint(
                [_bestfit_config(conf), {"standards": sorted(stds)}])
    return {"rules": rules, "rules_fp": sample_flags.rules_fingerprint(rules),
            "bestfit_fp": bestfit_fp}


_cache_refresh_lock = threading.Lock()
_cache_refresh_pending: set[int] = set()
_cache_refresh_running = False
# sample id -> monotonic time its CDF last failed to read: not retried for
# CACHE_FAILURE_TTL seconds, so an unreadable file isn't re-read on every
# list request.
_cache_failures: dict[int, float] = {}
CACHE_FAILURE_TTL = 300.0
CACHE_REFRESH_PAUSE = 0.2      # seconds between batches: leave the store and disk to requests


def _schedule_cache_refresh(sample_ids) -> None:
    """Queue samples for the background sample_cache refresher (single flight).
    Samples whose CDF failed to read in the last ``CACHE_FAILURE_TTL`` seconds
    are skipped."""
    global _cache_refresh_running
    now = _monotonic()
    with _cache_refresh_lock:
        for sid in sample_ids:
            failed = _cache_failures.get(int(sid))
            if failed is not None and now - failed < CACHE_FAILURE_TTL:
                continue
            _cache_failures.pop(int(sid), None)
            _cache_refresh_pending.add(int(sid))
        if _cache_refresh_running or not _cache_refresh_pending:
            return
        _cache_refresh_running = True
    threading.Thread(target=_refresh_sample_cache, daemon=True, name="sample-cache").start()


def _refresh_sample_cache() -> None:
    """Fill sample_cache for the queued samples, 50 at a time, until none are left."""
    global _cache_refresh_running
    try:
        while True:
            with _cache_refresh_lock:
                batch = sorted(_cache_refresh_pending)[:50]
                _cache_refresh_pending.difference_update(batch)
                if not batch:
                    _cache_refresh_running = False
                    return
            try:
                data, db = _hub()
                conf = settings_mod.load_settings()
                fps = _cache_fingerprints(conf)
                standards = None
                if fps["bestfit_fp"] is not None:
                    standards = fuel_fit.load_standards(_standards_dir(conf), distill.gc_xy_from_cdf)
                for sid in batch:
                    _refresh_one(sid, data, db, conf, fps, standards)
            except Exception:
                LOGGER.exception("sample_cache refresh failed")
            time.sleep(CACHE_REFRESH_PAUSE)
    except BaseException:
        with _cache_refresh_lock:
            _cache_refresh_running = False
        raise


def _refresh_one(sid: int, data: Path, db: Path, conf: dict, fps: dict, standards) -> None:
    """Evaluate the flag rules (and best-fit) on one sample's current CDF and
    store them with their fingerprints."""
    s = store.samples.get(sid, db=db)
    if s is None:
        return
    flags: list = []
    best = None
    rel = s["cdf_path"]
    if rel:     # a result-only sample (no CDF) is cached as "no flags"
        try:
            t, y = distill.gc_xy_from_cdf(data / rel)
            flags = sample_flags.evaluate_rules(t, y, fps["rules"])
            if standards:
                best = fuel_fit.classify(t, y, standards, **_bestfit_config(conf))
        except Exception as exc:
            # Unreadable now (a share blip, a file being replaced): cache
            # nothing, and don't try again for CACHE_FAILURE_TTL seconds.
            LOGGER.warning("sample_cache: sample %s: %s", sid, exc)
            with _cache_refresh_lock:
                _cache_failures[sid] = _monotonic()
            return
    fields = {"rules_fingerprint": fps["rules_fp"], "flags": json.dumps(flags)}
    if fps["bestfit_fp"] is not None:
        fields.update(bestfit_fingerprint=fps["bestfit_fp"],
                      best_fit=best["label"] if best else None,
                      fit_score=float(best["score"]) if best else None)
    store.sample_cache.put(sid, db=db, **fields)


# ===================================================================== #
#  Helpers
# ===================================================================== #

def _publish(subscribers: list[queue.Queue], lock: threading.Lock, msg: str) -> None:
    """Push *msg* to every SSE subscriber queue."""
    with lock:
        dead: list[queue.Queue] = []
        for q in subscribers:
            try:
                q.put_nowait(msg)
            except queue.Full:
                dead.append(q)
        for q in dead:
            subscribers.remove(q)


def _sse_stream(
    subscribers: list[queue.Queue],
    lock: threading.Lock,
    timeout: float = 0.5,
    first: Optional[Any] = None,           # () -> Optional[str]
) -> Generator[str, None, None]:
    """Yield SSE-formatted lines from a per-client queue. ``first`` (called
    once the client is subscribed, so nothing falls in between) gives an
    opening message: the state so far. A client whose queue overflowed was
    dropped by ``_publish``: its stream ends, so the browser resyncs, instead
    of sending keep-alives forever with no more events."""
    q: queue.Queue = queue.Queue(maxsize=500)
    with lock:
        subscribers.append(q)
    try:
        if first is not None:
            msg = first()
            if msg:
                yield f"data: {msg}\n\n"
        while True:
            try:
                msg = q.get(timeout=timeout)
                yield f"data: {msg}\n\n"
            except queue.Empty:
                with lock:
                    dropped = q not in subscribers
                if dropped:
                    return
                # keep-alive comment so the connection isn't dropped
                yield ": keepalive\n\n"
    except GeneratorExit:
        pass
    finally:
        with lock:
            if q in subscribers:
                subscribers.remove(q)


def _publish_json(
    subscribers: list[queue.Queue], lock: threading.Lock, data: dict
) -> None:
    """Push a JSON-encoded message to all SSE subscribers."""
    _publish(subscribers, lock, json.dumps(data))


def _upload_log(msg: str) -> None:
    """Emit an upload progress message to all SSE subscribers."""
    LOGGER.info("[upload] %s", msg)
    _publish(_upload_subscribers, _upload_sub_lock, msg)


_STANDARD_NAME_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _standard_name_problem(name) -> Optional[str]:
    """Why ``name`` can't be a comparison-standard file name (it becomes
    ``<standards dir>/<name>.CDF``), or None. No path separators, no
    Windows-reserved characters, not ``.``/``..`` or hidden."""
    if not isinstance(name, str) or not name.strip():
        return "A standard name is required"
    if _STANDARD_NAME_BAD.search(name) or name.strip().startswith("."):
        return f"Invalid standard name {name!r}: no slashes, dots first or characters like :*?\"<>|"
    return None


_FILENAME_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def _safe_filename(text) -> str:
    """``text`` as one safe file-name component (lab IDs in export names)."""
    out = _FILENAME_UNSAFE.sub("_", str(text or "")).replace("..", "_").strip(" .")
    return out or "sample"


def _error(msg: str, status: int = 400) -> tuple:
    return jsonify({"error": msg}), status


def _route_failure(exc: Exception) -> tuple:
    """What a route's own ``except Exception`` answers: the error text as a
    500, except a busy store (SQLITE_BUSY), which is re-raised so api_errors
    answers its 503 "try again" with ``Retry-After``."""
    if api_errors.store_busy(exc):
        raise exc
    return _error(str(exc), 500)


# A JSON body that parses but is not an object ("str", 123, [1]) is the
# client's mistake: a 400, never the generic 500 from ``body.get``.
NOT_AN_OBJECT = "Expected a JSON object"


# ===================================================================== #
#  The hub store: samples are addressed by sample_id (phase 2, 2A1 T4)
# ===================================================================== #
# Routes read the store in GC_DATA_DIR/gc.db. They never create or migrate
# it: hub.start() does, once, at start-up (_init_app, on a background
# thread). Until it exists every store route answers 503.

class HubUnavailable(RuntimeError):
    """The hub store (or the gc1 instrument row) doesn't exist yet → 503."""


class SampleNotFound(LookupError):
    """No such sample (or it has no stored CDF where one is needed) → 404."""


@app.errorhandler(HubUnavailable)
def _hub_unavailable(exc):
    return _error(str(exc), 503)


@app.errorhandler(SampleNotFound)
def _sample_not_found(exc):
    return _error(str(exc), 404)


@app.errorhandler(404)
def _not_found(exc):
    """JSON 404 for the API (a removed route answers ``{"error": "Not found"}``)."""
    if request.path.startswith("/api/"):
        return _error("Not found", 404)
    return exc


def _hub() -> tuple[Path, Path]:
    """``(data_dir, db_path)`` of the hub store; ``HubUnavailable`` if absent."""
    data = paths.data_dir()
    if data is None:
        raise HubUnavailable("The hub store needs GC_DATA_DIR (hub mode)")
    db = Path(data) / store.DB_FILENAME
    if not db.is_file():
        raise HubUnavailable("The hub store has not been created yet")
    return Path(data), db


class BadSampleId(ValueError):
    """A sample_id that isn't an integer → 400."""


@app.errorhandler(BadSampleId)
def _bad_sample_id(exc):
    return _error(str(exc), 400)


MAX_SAMPLE_ID = 2 ** 63 - 1     # SQLite INTEGER; larger ids can't exist (and overflow the driver)


@app.errorhandler(OverflowError)
def _overflow(exc):
    """A number too large for SQLite reached a query: it can't name a row."""
    return _error("Not found", 404)


def _valid_id(value) -> Optional[int]:
    """``value`` as a sample id (1..2^63-1), or None."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        i = int(value)
    except (TypeError, ValueError):
        return None
    return i if 1 <= i <= MAX_SAMPLE_ID else None


def _sample_or_404(sample_id, db, *, from_path: bool = False) -> dict:
    """The ``samples`` row. An id that isn't an integer in 1..2^63-1 is a 400
    (``BadSampleId``) from a request body, a 404 from a URL path (which can
    only name existing samples)."""
    sid = _valid_id(sample_id)
    if sid is None:
        if from_path:
            raise SampleNotFound(f"Sample {sample_id} not found")
        raise BadSampleId(f"sample_id must be an integer from 1 to {MAX_SAMPLE_ID}, "
                          f"not {sample_id!r}")
    s = store.samples.get(sid, db=db)
    if s is None:
        raise SampleNotFound(f"Sample {sample_id} not found")
    return s


class NotAJsonObject(ValueError):
    """A JSON request body that parsed to something other than an object → 400."""


@app.errorhandler(NotAJsonObject)
def _not_a_json_object(exc):
    return _error(str(exc), 400)


def _json_object(force: bool = False) -> dict:
    """The request's JSON body as a dict (``{}`` when there is none);
    ``NotAJsonObject`` (400) for an array, string, number or boolean, which
    the routes reading ``body.get`` would otherwise turn into a 500.
    ``force`` parses any content type (an unparseable body is still
    werkzeug's 400); without it a non-JSON body is ``{}``, as before."""
    body = request.get_json(force=True) if force else request.get_json(silent=True)
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise NotAJsonObject(NOT_AN_OBJECT)
    return body


def _sample_ids(raw) -> list[int]:
    """A request's ``sample_ids`` as ints, in order, without repeats.
    ``ValueError`` if it isn't a list of integers in 1..2^63-1."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("sample_ids must be a list of integers")
    out: list[int] = []
    seen: set = set()
    for v in raw:
        i = _valid_id(v)
        if i is None:
            raise ValueError(f"sample_ids must be integers from 1 to {MAX_SAMPLE_ID}, not {v!r}")
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _json_col(value, default=None):
    """A store JSON column decoded (``default`` for NULL or bad JSON)."""
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _revision_cdf(sample: dict, rev: Optional[dict], data: Path) -> Path:
    """The CDF a revision was computed from (``sample_results.cdf_path``),
    else the sample's current file. ``SampleNotFound`` if there is none."""
    rel = (rev or {}).get("cdf_path") or sample.get("cdf_path")
    if not rel:
        raise SampleNotFound(f"Sample {sample['id']} has no stored CDF (result-only import)")
    p = data / rel
    if not p.is_file():
        raise SampleNotFound(f"Sample {sample['id']}'s CDF is missing: {rel}")
    return p


def _revision_blank_path(data: Path, db: Path, rev: dict) -> Optional[Path]:
    """The blank CDF a revision subtracted, or None: the blank file recorded
    on the revision (``pipeline.revision_blank_path``), never the blank
    sample's current file, which a later conflict Replace may have swapped.
    A revision written before that record existed falls back to the blank
    sample's file. ``FileNotFoundError`` if the file is gone (the curve would
    no longer match the revision's numbers)."""
    if rev.get("blank_used") is None:
        return None
    p = pipeline.revision_blank_path(rev["sample_id"], rev["revision"], db=db, data_dir=data)
    if p is None and not rev.get("blank_cdf_path"):
        blank = store.samples.get(rev["blank_used"], db=db)
        p = data / blank["cdf_path"] if blank is not None and blank.get("cdf_path") else None
    if p is None or not p.is_file():
        raise FileNotFoundError(f"The blank CDF revision {rev['revision']} subtracted is missing: {p}")
    return p


def _gc1(db) -> dict:
    row = store.instruments.get(instruments.GC1, db=db)
    if row is None:
        raise HubUnavailable("Instrument gc1 has not been set up yet")
    return row


def _instrument_ctx(instrument_id: str, conf: dict, db, data: Path) -> dict:
    """``instruments.context`` for a sample's instrument (every calibration
    consumer gets this merged conf; GC_CAL_CDF plays no part)."""
    row = store.instruments.get(instrument_id, db=db) or _gc1(db)
    return instruments.context(row, conf, data_dir=data)


_CURRENT = object()


def _revision_ladder(sample: dict, conf: dict, db, data: Path,
                     rev: Any = _CURRENT) -> tuple[list, list]:
    """``(times, carbons)`` for labelling a sample's carbon ranges: the anchor
    pairs its revision (the current one, or ``rev``) was computed with
    (``calibration_used``), else its own instrument's calibration ladder."""
    if rev is _CURRENT:
        rev = store.get_revision(sample["id"], db=db) if sample.get("current_revision") else None
    cal = _json_col(rev.get("calibration_used"), {}) if rev else {}
    anchors = cal.get("anchors") if isinstance(cal, dict) else None
    if anchors and len(anchors) >= 2:
        return [float(a[0]) for a in anchors], [int(a[1]) for a in anchors]
    return distill.calibration_ladder(_instrument_ctx(sample["instrument_id"], conf, db, data))


def _who() -> str:
    """Who did this, for logs and every stored ``by``: ``'<session name>
    (<client address>)'`` (``web_auth.actor``; the address alone when nobody
    is signed in, e.g. the hub tray's local restart)."""
    return web_auth.actor()


def _gate_reason(s: dict) -> str:
    """Why a sample fails the export/QBench gate (``store.GATE_SQL``)."""
    if s["status"] != "final":
        return f"not final (status {s['status']}" + (f": {s['error']})" if s["error"] else ")")
    if s["backfill"] and not s["released_at"]:
        return "backfill sample that has not been released"
    if pipeline.waiting_for_approval(s):            # lane W (spec §23)
        return "Waiting for approval: LEM wasn't reading this GC (Vetting page)"
    return "not exportable"


def _record_qbench_upload(sample_id, revision: Optional[int], db) -> None:
    """After a successful QBench upload: which revision the PDF was built from."""
    if sample_id is None or revision is None:
        return
    try:
        store.samples.update(int(sample_id), qbench_revision=revision,
                             qbench_uploaded_at=store.now_iso(), db=db)
        live.publish("sample", {"sample_id": sample_id})
    except Exception:
        LOGGER.exception("Could not record the QBench upload of sample %s", sample_id)


def _check_admin(body) -> bool:
    """True when the request body carries the admin password. Every gated
    route goes through here. ``admin_auth`` (D13) checks the salted PBKDF2
    hash with hmac.compare_digest and a per-client backoff; until a password
    is set at /admin/setup, every admin action is refused with that message."""
    return admin_auth.check_admin_body(body)


# ===================================================================== #
#  Cross-site write guard
# ===================================================================== #
# The app listens on the lab LAN and at https://gc.asaplabs.net (a Cloudflare
# tunnel), so any page open in a browser could otherwise POST here:
# get_json(force=True) parses a text/plain body, which is a CORS "simple"
# request (no preflight), and the session cookie is SameSite=Lax, not Strict.
# Browsers mark every fetch with Origin (on non-GET) and Sec-Fetch-Site; the
# app's own pages send a matching Origin and "same-origin". The rule is
# ``netctx.is_cross_site`` (one origin rule, shared with admin_auth): "my
# origin" is https when the request came through the tunnel
# (``netctx.is_https``), else the request's own scheme, plus its Host.
# Requests with neither header (curl, the updater, agents, tests) are not
# from a browser page and pass. DNS rebinding is not covered here (setup's
# Host check is, and every other route needs a session cookie).

_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@app.before_request
def _refuse_cross_site_writes():
    """Refuse state-changing /api/ requests that a browser marks as coming
    from another site. Registered before the session gate and activity
    tracking, so a refused request does not count as use."""
    if request.method not in _STATE_CHANGING_METHODS or not request.path.startswith("/api/"):
        return None
    refusal = netctx.cross_site_refusal()
    if refusal:
        LOGGER.warning("Refused cross-site %s %s from %s (Origin %r, Sec-Fetch-Site %r): %s",
                       request.method, request.path, netctx.client_ip(),
                       request.headers.get("Origin"), request.headers.get("Sec-Fetch-Site"),
                       refusal)
        return jsonify({"error": refusal}), 403
    return None


# The session gate (web_auth.gate): every route needs a signed-in session
# except the open, local (hub tray) and pre-setup paths web_auth lists.
app.before_request(web_auth.gate)


def _admin_json_body():
    """The JSON body of an admin-gated route, or an error response. These
    routes require ``Content-Type: application/json`` on top of the
    cross-site guard, so no form or text/plain post can reach them."""
    admin_auth.limit_json_body()     # 64 KiB, before anything reads the body (2B1 review I4)
    if not request.is_json:
        return None, _error("Expected Content-Type: application/json", 415)
    try:
        raw = request.get_data(cache=True)
    except admin_auth.RequestEntityTooLarge:
        return None, _error("The request body is too large.", 413)
    if len(raw) >= admin_auth.MAX_JSON_BODY:   # a chunked body stops at the cap instead of
        return None, _error("The request body is too large.", 413)  # raising (werkzeug 2.3+)
    try:
        body = request.get_json(silent=True)
    except RecursionError:                       # nested too deep (2B1 re-review G2)
        return None, _error("The request body is nested too deeply", 400)
    except admin_auth.RequestEntityTooLarge:
        return None, _error("The request body is too large.", 413)
    if body is not None and admin_auth.json_too_deep(body):   # 3.14 parses it
        return None, _error("The request body is nested too deeply", 400)
    return body or {}, None


# ===================================================================== #
#  Activity tracking & server restart
# ===================================================================== #

# Paths that are machines checking on the app, not a person using it. Counting
# them as activity would keep the idle timer from ever advancing: the updater
# polls /healthz continuously, static assets load on every page view, and
# these are the endpoints the pages hit on their own timers for the life of
# an open tab (not from a click): /api/live every 3 s (30 s hidden; live.js,
# v4.0), /api/notifications when the live count changes; /healthz while
# waiting for a restart (/api/server-status, which older pages polled, stays
# excluded); /api/qbench-upload-status once on load to reconnect to an
# in-progress upload. Excluding /static/ covers page assets;
# excluding paths ending in /stream covers the SSE routes' *reconnects* —
# before_request fires once per connection attempt, not per keep-alive byte
# sent over an already-open one, so a stream that free-runs for hours without
# reconnecting doesn't need (and can't get) re-exclusion after the first hit.
_NON_ACTIVITY_PATHS = {
    "/healthz",
    "/api/notifications",
    "/api/server-status",
    "/api/qbench-upload-status",
    # v4.0 live updates: every open tab polls it every 3 s (30 s hidden)
    "/api/live",
    # 2B1: GC-PC agents are machines, never users (ingest_api)
    "/api/ingest", "/api/agent/heartbeat", "/api/agent/results",
    "/api/agent/package", "/api/agent/package.zip",
    # the hub tray polls it every 5 s for as long as it runs (hub_control)
    hub_control.STATUS_PATH,
}
# v9: prefixes that are never activity (the agents' ChemStation routes carry ids)
_NON_ACTIVITY_PREFIXES = ("/static/", web_auth.AGENT_CS_PREFIX)


@app.before_request
def _track_activity():
    """Record a signed-in person's request for idle detection (runs after the
    session gate). Unauthenticated requests (scanners, the tray, agents)
    never count, so they can't block the updater's idle deploy or the 3 AM
    restart. ``/healthz``'s ``active_sessions`` counts the distinct sessions
    seen in the last 5 minutes; ``web_auth.note_seen`` keeps ``last_seen``."""
    global _last_activity
    path = request.path
    if (path in _NON_ACTIVITY_PATHS or path.startswith(_NON_ACTIVITY_PREFIXES)
            or path.endswith("/stream")):
        return
    if web_auth.is_background_request():
        # v4.0 live: a GET/HEAD an open tab made on its own (X-GC-Background: 1,
        # GCLive.bgFetch). Never a POST or other write: those stay activity.
        return
    session = web_auth.current_user()
    if session is None:
        return
    with _last_activity_lock:
        _last_activity = time.time()
        _recent_clients[session["token_hash"]] = _last_activity
    web_auth.note_seen(session)


def _is_server_idle() -> bool:
    """Return True if no one is actively using the server.

    "Idle" means:
      - No HTTP requests in the last AUTO_RESTART_IDLE_SECONDS
      - No user-initiated QBench upload thread running
      - No admin job running (``hub_admin.JOBS``: folder load, history import)
      - No diagnostics bundle being built, waiting or downloading
      - No report ZIP being built, waiting or downloading (``REPORT_ZIPS``)
      - No Worker job running or due now (``hub.background_busy``; a retry
        scheduled for later, e.g. pending corrections, doesn't count)

    SSE keep-alive pings and machine polling don't count; the idle timer
    only advances on real requests.
    """
    with _last_activity_lock:
        idle_seconds = time.time() - _last_activity
    if idle_seconds < AUTO_RESTART_IDLE_SECONDS:
        return False
    # Block if user-initiated upload is running
    if _upload_thread and _upload_thread.is_alive():
        return False
    # Block while an admin job (folder load, history import) runs
    job = hub_admin.JOBS.current()
    if job is not None and job.get("state") == "running":
        return False
    # Block while a diagnostics bundle is built, waits to be fetched or streams
    if diagnostics.busy():
        return False
    # Block while a report ZIP is built, waits to be fetched or streams
    if REPORT_ZIPS.busy():
        return False
    # Block while background work runs: the one list the restart button, the
    # tray's Stop and /healthz's idle signal use too (hub_control.busy_reasons:
    # a QBench upload, a report ZIP, an admin job, a diagnostics bundle,
    # running Worker jobs)
    if hub_control.busy_reasons(export_pass=False):
        return False
    # Block while the Worker has due jobs (a retry scheduled later doesn't count)
    data = paths.data_dir()
    if data is not None and hub.background_busy(data / store.DB_FILENAME):
        return False
    return True


APP_DIR = Path(__file__).resolve().parent

# ── Restart: plain, or by installing a staged release ─────────────────────
# One restart per process (button, second click or 3 AM): _restart_claimed is
# the single-flight flag. Under the updater a restart only ever EXITS — the
# updater's supervise() relaunches within ~20 s, and a replacement we spawned
# would race it for the port. Only while the updater is paused do we spawn a
# replacement, never while a switch is under way (restart_policy.should_respawn).
_restart_lock = threading.RLock()
_restart_claimed = False
_restart_decision: tuple = ("restart", None)   # what the pending restart is doing


def _claim_restart() -> bool:
    """Take the single restart this process gets. False if one is under way."""
    global _restart_claimed
    with _restart_lock:
        if _restart_claimed:
            return False
        _restart_claimed = True
        return True


def _do_restart(reason: str = "restart") -> None:
    """Exit so a fresh process takes over: the updater relaunches us, or,
    while it is paused, we spawn our own replacement first (never while a
    switch is under way: restart_policy.should_respawn). The hub (Worker,
    exporter, maintenance) is stopped right before the exit, so a job or an
    export append finishes first; if the replacement can't be spawned the
    hub is started again and this process stays up."""
    global _restart_claimed
    LOGGER.info("=== SERVER RESTART INITIATED (%s) ===", reason)
    # Give a moment for any in-flight response to finish
    time.sleep(1.0)

    def _exit() -> None:
        for h in logging.root.handlers:   # os._exit skips logging's atexit flush
            try:
                h.flush()
            except Exception:
                pass
        os._exit(0)

    try:
        spawn = restart_policy.should_respawn(paths.require_data_dir())
    except Exception:
        LOGGER.exception("could not decide whether to respawn — not respawning")
        spawn = False

    if not spawn:
        LOGGER.info("Exiting without a respawn; the updater restarts the app")
        _stop_hub()
        _exit()
    _stop_hub()
    try:
        # Spawn a new process *then* exit.  On Windows os.execv can be
        # unreliable, so use subprocess + os._exit instead.
        args, cwd, flags = restart_policy.respawn_command(
            _sys.executable, _sys.argv, cwd=os.getcwd(),
            windows=platform.system() == "Windows")
        subprocess.Popen(args, cwd=cwd, close_fds=True, creationflags=flags)
    except Exception:
        LOGGER.exception("Failed to spawn new server process — staying up")
        _restart_hub()
        with _restart_lock:   # stay up; a later request may try again
            _restart_claimed = False
        return  # don't exit if we couldn't start the replacement
    LOGGER.info("New process spawned — shutting down old process")
    _exit()


def _await_switch_then_restart(data_dir: Path, tag: str, at: float) -> None:
    """Watch for the updater's answer, then restart. Once the updater has
    taken the request (``on_taken``), the hub is stopped: the Worker finishes
    its job and the exporter its append before the updater's taskkill can
    land. Then this only exits (should_respawn: the switch files are gone by
    now, so only a paused updater makes us start our own replacement)."""
    action = restart_policy.await_switch(data_dir, tag, at, on_taken=_stop_hub)
    _do_restart(f"switch to {tag}: {action}")


def request_restart(by: str) -> tuple:
    """Restart because someone clicked. Returns ``(mode, tag)``: ``("switch",
    tag)`` when a newer healthy release is staged and the updater was asked to
    install it, else ``("restart", None)``. The work happens on a thread so
    the caller answers first. Single-flight: a second click while one is
    pending changes nothing and reports the same answer."""
    global _restart_decision
    with _restart_lock:
        if not _claim_restart():
            LOGGER.info("Restart by %s ignored: one is already under way %s", by,
                        _restart_decision)
            return _restart_decision
        data_dir = paths.data_dir()
        try:
            mode, tag = restart_policy.decide(data_dir, version.APP_VERSION)
            if mode == "switch":
                at = time.time()
                if restart_update.write_switch_request(data_dir, tag, by=by, now=at):
                    LOGGER.info("Asked the updater to install %s; waiting for its answer", tag)
                    threading.Thread(target=_await_switch_then_restart,
                                     args=(data_dir, tag, at), daemon=True,
                                     name="await-switch").start()
                    _restart_decision = (mode, tag)
                    return _restart_decision
                LOGGER.warning("Could not ask the updater to install %s — restarting "
                               "normally", tag)
                restart_update.clear_switch_files(data_dir)
            else:
                LOGGER.info("Manual restart by %s: no newer release staged — plain restart", by)
        except Exception:
            LOGGER.exception("Could not prepare the restart — restarting normally")
            try:
                if data_dir is not None:
                    restart_update.clear_switch_files(data_dir)
            except Exception:
                LOGGER.exception("could not clear switch files")
        _restart_decision = ("restart", None)
        threading.Thread(target=_do_restart, args=("manual restart",), daemon=True,
                         name="restart").start()
        return _restart_decision


def _tidy_switch_files() -> None:
    """A new serving process means whatever the switch files describe
    already happened, one way or another. Called from ``__main__`` only
    after the port guard, so a duplicate launch (which exits there) never
    deletes the live process's pending request."""
    data_dir = paths.data_dir()
    if data_dir is None:
        return
    try:
        removed = (restart_update.clear_switch_files(data_dir)
                   + rollback_request.clear_rollback_files(data_dir))
        if removed:
            LOGGER.warning("Removed %d leftover switch/rollback file(s) — a new process "
                           "means the restart already happened", removed)
    except Exception:
        LOGGER.exception("Could not tidy switch files (non-fatal)")


def _auto_restart_loop() -> None:
    """Background thread: once per day, restart the server if idle at the
    configured hour.  Checks every 60 seconds."""
    global _auto_restart_done_today
    while True:
        time.sleep(60)
        try:
            now = datetime.now()
            today_str = now.strftime("%Y-%m-%d")
            if not restart_policy.should_auto_restart(
                    hour=now.hour, today=today_str, done_today=_auto_restart_done_today,
                    uptime_seconds=time.time() - _server_start_time,
                    idle=now.hour == AUTO_RESTART_HOUR and _is_server_idle()):
                continue
            _auto_restart_done_today = today_str
            if not _claim_restart():
                LOGGER.info("Auto-restart: a restart is already under way")
                continue
            LOGGER.info("Auto-restart: server idle at %02d:00 — restarting", AUTO_RESTART_HOUR)
            _do_restart("auto-restart")
        except Exception:
            LOGGER.exception("Auto-restart check failed (non-fatal)")


# ===================================================================== #
#  Analysis helpers (trend, deviation, conclusion)
# ===================================================================== #

import analysis_core  # noqa: E402  (analysis numerics live there)
import report_layout  # noqa: E402  (v6.0: the one-page report layout)
from analysis_core import (  # noqa: E402
    analyze_pair,
    compute_trend_line,
    detect_deviation_segments,
    detect_spike_segments,
    merge_overlapping_segments,
    carbon_to_time,
    segment_carbon_range,
)


# ===================================================================== #
#  PDF / report helpers
# ===================================================================== #

def _comment_line(c: dict, ladder) -> str:
    """One comment as printed in a report (plain text; the HTML escapes it):
    ``text (initials, date)``, or for an annotation ``text (Cx–Cy, a–b min;
    initials, date)`` with the report's ladder (``Cx`` when both ends round
    to one carbon, as the default annotation label). Initials only, never
    the IP."""
    who = f"{c.get('initials') or '?'}, {str(c.get('created_at') or '')[:10]}"
    t0, t1 = c.get("t0"), c.get("t1")
    if t0 is None or t1 is None:
        return f"{c.get('text', '')} ({who})"
    span = f"{float(t0):.2f}–{float(t1):.2f} min"
    if analysis_core._has_ladder(ladder):
        try:
            c0 = round(analysis_core.ladder_time_to_carbon(float(t0), ladder))
            c1 = round(analysis_core.ladder_time_to_carbon(float(t1), ladder))
            carbons = f"C{c0}" if c0 == c1 else f"C{c0}–C{c1}"
            span = f"{carbons}, {span}"
        except ValueError:
            pass
    return f"{c.get('text', '')} ({span}; {who})"


def _report_footer_lines(content: dict) -> list[str]:
    """The parameters, ranges and app version a report was computed with."""
    p = content["params_used"]
    params_line = (
        f"Parameters: baseline quantile {p['quantile']:g} · window {p['window']} pts "
        f"· smoothing {p['sigma']:g} pts · thresholds marginal ≥{p['thresh_marginal']:g}, "
        f"moderate ≥{p['thresh_moderate']:g}, significant ≥{p['thresh_significant']:g} "
        f"· x-max {p['x_max_min']:g} min · min width {p['min_width_min']:g} min "
        f"· merge gap {p['merge_gap_min']:g} min · spike min width "
        f"{p['spike_min_width_min']:g} min · spike report ≥{p['spike_report_threshold']:g} "
        f"· spike max FWHM {p['spike_max_fwhm_min']:g} min · spike dominance "
        f"≥{p['spike_min_dominance']:g}")
    ranges = content.get("ranges") or []
    # every range, always (v7): a range whose band carries only its number
    # on the charts is listed with it, "(6) Name C20–C22"
    tags = {int(w.get("index", -1)): text for w, text, _x, _row in _report_band_labels(content)
            if report_layout.is_tag(text)}
    ranges_line = "Ranges: " + (", ".join(
        (f"({tags[i]}) " if i in tags else "")
        + f"{r.get('label', 'Range')} C{min(int(r['c_start']), int(r['c_end']))}–"
        f"C{max(int(r['c_start']), int(r['c_end']))}" for i, r in enumerate(ranges)) or "none")
    return [params_line, ranges_line]


def _report_band_labels(content: dict) -> list:
    """The charts' range labels (``report_layout.band_labels``): one decision
    for the trend, the difference and the footer."""
    t = (content.get("series") or {}).get("t")
    if t is None or len(t) == 0:
        return []
    m = _REPORT_MARGIN_PT
    return report_layout.band_labels(content.get("windows") or [], float(t[0]),
                                     float(content["params_used"]["x_max_min"]),
                                     report_layout.BODY_W - m["l"] - m["r"])


def _report_ranges_on_charts(content: dict) -> bool:
    """Every range carries its full label ("<label> Cx–Cy") on both charts."""
    ranges = content.get("ranges") or []
    windows = content.get("windows") or []
    if not ranges or len(windows) != len(ranges) or not all(w["evaluable"] for w in windows):
        return False
    full = {int(w.get("index", -1)) for w, text, _x, _row in _report_band_labels(content)
            if str(w.get("label") or "").strip() and text.startswith(str(w["label"]).strip() + " ")}
    return full == set(range(len(ranges)))


def _report_comment_lines(comments: list[dict], ladder) -> tuple[list[str], list[str]]:
    """The report's comments as printed (``_comment_line``), split v6's way:
    ``(marked regions, notes)``. Annotation comments are the marked regions
    (their own section); every other comment is an earlier note, printed
    under the conclusion text."""
    regions, notes = report_layout.split_comments(comments or [])
    return ([_comment_line(c, ladder) for c in regions],
            [_comment_line(c, ladder) for c in notes])


def _report_html(*, doc_name: str, lab_id: str, std_name: str, date_display: str,
                 datetime_str: str, img1_b64: str, img2_b64: str, logo_b64: str,
                 bullets_text: str, conclusion: str, comments: list[dict], ladder,
                 footer_lines: list[str], plan=None, spikes_marked: bool = False) -> str:
    """The analysis report page (v6.0: one Letter page in the app's look,
    ``report_layout``). Every interpolated string is escaped: bullets,
    conclusion, lab ID, standard and document names, range labels,
    comments. There is no Comments section: annotation comments print under
    "Marked regions" (between the findings and the conclusion) and any other
    comment (an earlier note) under the conclusion text, headed "Notes".
    *plan* is ``report_layout.plan`` for this content (computed here when
    not given)."""
    region_lines, note_lines = _report_comment_lines(comments, ladder)
    if plan is None:
        plan = report_layout.plan(
            doc_name=doc_name, lab_id=lab_id, std_name=std_name, bullets_text=bullets_text,
            conclusion=conclusion, region_lines=region_lines, note_lines=note_lines,
            footer_lines=footer_lines, has_logo=bool(logo_b64))
    return report_layout.render_html(
        doc_name=doc_name, lab_id=lab_id, std_name=std_name, date_display=date_display,
        datetime_str=datetime_str, img1_b64=img1_b64, img2_b64=img2_b64, logo_b64=logo_b64,
        bullets_text=bullets_text, conclusion=conclusion, region_lines=region_lines,
        note_lines=note_lines, footer_lines=footer_lines, app_version=version.APP_VERSION,
        plan_=plan,
        sample_label=lab_id, spikes_marked=spikes_marked,
        no_deviation=analysis_core.NO_DEVIATION)


# The report charts in the app's chart style (tokens.css, light: compare_view.js),
# with v7's print rule: every mark told apart by colour AND by something that
# survives a black-and-white printer (report_layout's chart marks).
_RL = report_layout
_RC = dict(ink="#0f172a", sample=_RL.SAMPLE, ref=_RL.CHART_REF, ref_edge=_RL.STD_EDGE,
           ref_fill=_RL.rgba(_RL.STD_FILL), grid="#eef0f3", axis="#64748b", tick="#cbd2da",
           band=_RL.rgba(_RL.BAND_FILL), band_edge=_RL.rgba(_RL.BAND_EDGE), band_text="#5b6678",
           above=_RL.DEV_ABOVE, above_fill=_RL.DEV_ABOVE_FILL,
           below=_RL.DEV_BELOW, below_fill=_RL.DEV_BELOW_FILL, card="#ffffff")
_REPORT_PX_PER_PT = 2          # figure px per printed point (fonts and lines below are in px)
_REPORT_MARGIN_PT = dict(l=34, r=6, b=24)
_REPORT_TOP_PT = (14, 6, 4)    # trend with carbon axis, trend without, difference


def _carbon_ticks(times, carbons) -> tuple[list, list]:
    """The trend's top axis (``compare_logic.carbonTicks``): the ladder,
    thinned to even carbons over 14 ticks and every fourth over 15."""
    pairs = [(float(t), int(c)) for t, c in zip(times or [], carbons or [])]
    if len(pairs) > 14:
        pairs = [p for p in pairs if p[1] % 2 == 0]
    if len(pairs) > 15:
        pairs = [p for p in pairs if p[1] % 4 == 0]
    return [p[0] for p in pairs], [f"C{p[1]}" for p in pairs]


def _lane_top(lo: float, hi: float, plot_h_pt: float, lane_pt: float) -> float:
    """The axis top that leaves *lane_pt* above *hi* (the data's top) free."""
    usable = max(plot_h_pt - lane_pt, plot_h_pt * 0.5)
    return lo + (hi - lo) * plot_h_pt / usable


def _report_axis() -> dict:
    """The report charts' axis style (hairline grid, short outside ticks)."""
    c, k = _RC, _REPORT_PX_PER_PT
    return dict(gridcolor=c["grid"], gridwidth=0.5 * k, linecolor=c["tick"], linewidth=0.75 * k,
                tickcolor=c["tick"], tickwidth=0.75 * k, ticklen=2.5 * k, ticks="outside",
                showline=True, zeroline=False, tickfont=dict(color=c["axis"], size=6.5 * k))


def _add_carbon_axis(fig, layout: dict, tick_vals: list, tick_text: list, x_range: list) -> None:
    """The carbon numbers on a chart's top axis (``xaxis2``), when there are any."""
    if not tick_vals:
        return
    c, k = _RC, _REPORT_PX_PER_PT
    fig.add_trace(go.Scatter(x=[tick_vals[0]], y=[None], xaxis="x2", mode="lines",
                             hoverinfo="skip", showlegend=False))
    layout["xaxis2"] = dict(
        overlaying="x", side="top", matches="x", range=x_range, tickvals=tick_vals,
        ticktext=tick_text, tickfont=dict(size=6 * k, color=c["axis"]), ticks="outside",
        ticklen=2.5 * k, tickcolor=c["tick"], tickwidth=0.75 * k, showgrid=False,
        showline=False, zeroline=False)


def _report_figures(content: dict, sample_name: str, overlay_standards: list,
                    conf: dict, heights_pt: tuple | None = None) -> tuple:
    """The report's two charts (trend, difference) from the report content,
    drawn like the Compare view and readable in black and white: the
    standard a light grey area with a mid-grey edge, the sample the one
    coloured line (the accent, dark in greyscale); the difference filled red
    above with a diagonal hatch and blue below with dots, ±threshold lines
    told apart by dash, the counted spikes as triangles pointing their way.
    Range bands (the very windows the bullets used) are a neutral tint with
    hairline edges on BOTH charts, labelled on both with one decision
    (``report_layout.band_labels``) in a strip above the data that the
    data never enters. Carbon numbers on the trend's top axis from the
    report's ladder. Sized by the caller (``to_image(width, height)``) at
    ``_REPORT_PX_PER_PT`` px per printed point; *heights_pt* (trend,
    difference) are the printed heights the label strip is reserved for."""
    s = content["series"]
    p = content["params_used"]
    c = _RC
    rl = report_layout
    k = _REPORT_PX_PER_PT
    trend_h_pt, diff_h_pt = heights_pt or rl.CHART_MAX
    m = _REPORT_MARGIN_PT
    t_common = np.asarray(s["t"], dtype=float)
    std_raw, smp_raw = np.asarray(s["standard"], dtype=float), np.asarray(s["sample"], dtype=float)
    diff = np.asarray(s["diff"], dtype=float)
    std_name = content["standard_name"]
    x_max_min = float(p["x_max_min"])
    cal_times, cal_carbons = content["ladder"]
    x_range = [float(t_common[0]), x_max_min]
    shown = t_common <= x_max_min
    font = report_layout.chart_font_family()

    # Range bands and their labels: the same bands, edges and labels on both charts.
    plot_w_pt = rl.BODY_W - m["l"] - m["r"]
    labelled = _report_band_labels(content)
    lane_pt = rl.band_lane_pt(1 + max((row for *_r, row in labelled), default=-1))
    bands = [dict(type="rect", x0=w["t0"], x1=w["t1"], y0=0, y1=1, xref="x", yref="paper",
                  fillcolor=c["band"], layer="below",
                  line=dict(color=c["band_edge"], width=0.5 * k))
             for w in content["windows"] if w["evaluable"]]
    band_labels = [dict(x=x, xref="x", xanchor="center" if rl.is_tag(text) else "left",
                        xshift=0 if rl.is_tag(text) else rl.BAND_LABEL_PAD * k, y=1,
                        yref="paper", yanchor="top",
                        yshift=-(rl.BAND_LANE_PAD + row * rl.BAND_ROW_PT) * k, showarrow=False,
                        text=_esc(text), borderpad=0,
                        # v8.1.1: a name running past its band is backed, so the
                        # band edges' hairlines never cross its letters
                        bgcolor=("#ffffff" if rl.label_overflows(w, text, x, x_range[0], x_max_min,
                                                                 plot_w_pt) else None),
                        font=dict(size=rl.BAND_LABEL_FS * k, color=c["band_text"]))
                   for w, text, x, row in labelled]

    axis = _report_axis()
    xaxis = dict(axis, range=x_range,
                 title=dict(text="Retention time (min)", standoff=2 * k,
                            font=dict(size=6.5 * k, color=c["axis"])))

    def layout(**extra):
        base = dict(template="none", paper_bgcolor="#ffffff", plot_bgcolor="#ffffff",
                    font=dict(family=font, color=c["axis"], size=6.5 * k), showlegend=False,
                    xaxis=xaxis, yaxis=dict(axis, tickformat="~s"))
        base.update(extra)
        return base

    # Trend: the standard a light area with an edge, the sample the coloured line on top.
    fig1 = go.Figure()
    fig1.add_trace(go.Scatter(x=t_common.tolist(), y=std_raw.tolist(), mode="lines",
                              name=f"Standard: {_esc(std_name)}", fill="tozeroy",
                              fillcolor=c["ref_fill"],
                              line=dict(color=c["ref_edge"], width=0.6 * k)))
    fig1.add_trace(go.Scatter(x=t_common.tolist(), y=smp_raw.tolist(), mode="lines",
                              name=f"Sample: {_esc(sample_name)}",
                              line=dict(color=c["sample"], width=1.0 * k)))
    y_series = [std_raw, smp_raw]
    comp_dir = Path(conf.get("comparison_defaults_dir", str(paths.standards_dir())))
    for oi, ov_name in enumerate(overlay_standards or []):
        try:
            ov_path = comp_dir / f"{ov_name}.CDF"
            if not ov_path.is_file():
                ov_path = comp_dir / f"{ov_name}.cdf"
            if not ov_path.is_file():
                ov_path = Path(ov_name)
            if not ov_path.is_file():
                continue
            try:
                ox, oy = distill.gc_xy_from_cdf(ov_path)
            except Exception:
                _tr = distill.gc_trace_from_cdf(ov_path)
                ox, oy = _tr.x, _tr.y
            oy_i = np.interp(t_common, np.array(ox, dtype=float), np.array(oy, dtype=float))
            y_series.append(oy_i)
            # neutral grey, told apart by dash (as on Results): never the sample's colour
            fig1.add_trace(go.Scatter(
                x=t_common.tolist(), y=oy_i.tolist(), name=_esc(ov_path.stem), mode="lines",
                line=dict(color=c["axis"], width=0.75 * k,
                          dash=("dot", "dash", "dashdot", "longdash")[oi % 4])))
        except Exception:
            LOGGER.warning("Could not load overlay standard %s", ov_name)
    tick_vals, tick_text = _carbon_ticks(cal_times, cal_carbons)
    top_pt = _REPORT_TOP_PT[0] if tick_vals else _REPORT_TOP_PT[1]
    trend_layout = layout(shapes=bands, annotations=band_labels,
                          margin=dict(l=m["l"] * k, r=m["r"] * k, t=top_pt * k, b=m["b"] * k))
    vis = [v[shown] for v in y_series if v.size == t_common.size and shown.any()]
    vis = [v[np.isfinite(v)] for v in vis]
    vis = [v for v in vis if v.size]
    if vis:
        lo = min(0.0, min(float(v.min()) for v in vis))
        hi = max(float(v.max()) for v in vis)
        hi = hi + (hi - lo) * 0.03 if hi > lo else lo + 1.0
        trend_layout["yaxis"] = dict(trend_layout["yaxis"], range=[
            lo, _lane_top(lo, hi, trend_h_pt - top_pt - m["b"], lane_pt)])
    _add_carbon_axis(fig1, trend_layout, tick_vals, tick_text, x_range)
    fig1.update_layout(**trend_layout)

    # Difference: hatched red above, dotted blue below, the ink line, ±thresholds, spikes.
    spikes = content.get("spikes") or []
    span = max([float(np.max(np.abs(diff[shown]))) if shown.any() else 0.0,
                float(p["thresh_marginal"])] + [abs(float(x["value"])) for x in spikes])
    y_data = span * 1.12 or 1.0
    diff_plot_pt = diff_h_pt - _REPORT_TOP_PT[2] - m["b"]
    y_top = _lane_top(-y_data, y_data, diff_plot_pt, lane_pt)
    cell = rl.PATTERN_PT * k

    def pattern(shape, fg, bg):
        return dict(shape=shape, fgcolor=fg, bgcolor=bg, size=cell,
                    solidity=rl.PATTERN_SOLIDITY[shape], fillmode="replace")
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=t_common.tolist(), y=np.where(diff > 0, diff, 0.0).tolist(),
                              fill="tozeroy", fillcolor=c["above_fill"], mode="lines",
                              name="Higher than the standard",
                              fillpattern=pattern(rl.ABOVE_PATTERN, c["above"], c["above_fill"]),
                              line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig2.add_trace(go.Scatter(x=t_common.tolist(), y=np.where(diff < 0, diff, 0.0).tolist(),
                              fill="tozeroy", fillcolor=c["below_fill"], mode="lines",
                              name="Lower than the standard",
                              fillpattern=pattern(rl.BELOW_PATTERN, c["below"], c["below_fill"]),
                              line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig2.add_trace(go.Scatter(x=t_common.tolist(), y=diff.tolist(), mode="lines",
                              name="Difference (sample − std)",
                              line=dict(color=c["ink"], width=0.8 * k)))
    if spikes:
        fig2.add_trace(go.Scatter(
            x=[x["t"] for x in spikes], y=[x["value"] for x in spikes], mode="markers",
            name="Counted spikes (raw difference)",
            marker=dict(symbol=["triangle-up" if x["sign"] > 0 else "triangle-down" for x in spikes],
                        size=5 * k,
                        color=[c["above"] if x["sign"] > 0 else c["below"] for x in spikes],
                        line=dict(color="#ffffff", width=0.6 * k))))
    thr_shapes, thr_ann = [], []
    taken: list[tuple[float, float, float, float]] = []      # placed labels (pt): x0, x1, y0, y1
    y_span = max(y_top + y_data, 1e-9)
    thr_fs, thr_h = 6, 6 * 1.3
    for level, name in ((p["thresh_marginal"], "marginal"), (p["thresh_moderate"], "moderate"),
                        (p["thresh_significant"], "significant")):
        level = float(level)
        if level > y_data:            # off the data area: never through the label strip
            continue
        for sgn in (1, -1):
            thr_shapes.append(dict(type="line", xref="paper", x0=0, x1=1, yref="y",
                                   y0=sgn * level, y1=sgn * level, layer="below", opacity=0.7,
                                   line=dict(color=c["axis"], width=0.6 * k,
                                             dash=rl.THRESHOLD_DASH[name])))
        # its name by the + line, right-aligned: above it, else under it, else
        # beside the label in the way; never into the range-label strip or
        # over another threshold's name (left out if there is no room at all)
        text = f"{name} ±{level:g}"
        tw = rl.line_width(text, thr_fs) + 2
        y_pt = (level + y_data) / y_span * diff_plot_pt
        ceiling = (y_data + y_data) / y_span * diff_plot_pt if lane_pt else diff_plot_pt
        zero_pt = y_data / y_span * diff_plot_pt
        spot = None
        for right in [plot_w_pt] + [r[0] - 6 for r in taken]:
            for up in (True, False):
                y0, y1 = (y_pt + 0.5, y_pt + 0.5 + thr_h) if up else (y_pt - 0.5 - thr_h, y_pt - 0.5)
                box = (right - tw, right, y0, y1)
                if (box[0] >= 0 and y1 <= ceiling and y0 >= zero_pt
                        and not any(box[0] < t[1] and t[0] < box[1] and y0 < t[3] and t[2] < y1
                                    for t in taken)):
                    spot = (box, up)
                    break
            if spot:
                break
        if spot is None:
            continue
        (bx0, bx1, _y0, _y1), up = spot
        taken.append(spot[0])
        thr_ann.append(dict(xref="paper", x=bx1 / plot_w_pt, xanchor="right", y=level, yref="y",
                            yanchor="bottom" if up else "top", showarrow=False, text=text,
                            font=dict(size=thr_fs * k, color=c["axis"])))
    diff_layout = layout(shapes=bands + thr_shapes, annotations=band_labels + thr_ann,
                         margin=dict(l=m["l"] * k, r=m["r"] * k, t=_REPORT_TOP_PT[2] * k,
                                     b=m["b"] * k))
    diff_layout["yaxis"] = dict(axis, range=[-y_data, y_top], tickformat="+~s", zeroline=True,
                                zerolinecolor=c["tick"], zerolinewidth=0.75 * k)
    fig2.update_layout(**diff_layout)
    return fig1, fig2


def _render_report_charts(content: dict, sample_name: str, overlay_standards: list,
                          conf: dict, plan) -> tuple[bytes, bytes]:
    """The two chart PNGs at the plan's printed size (2x for print)."""
    fig1, fig2 = _report_figures(content, sample_name, overlay_standards, conf,
                                 heights_pt=(plan.trend_h, plan.diff_h))
    k = _REPORT_PX_PER_PT
    w = round(plan.width * k)
    try:
        return (fig1.to_image(format="png", width=w, height=round(plan.trend_h * k), scale=2),
                fig2.to_image(format="png", width=w, height=round(plan.diff_h * k), scale=2))
    except Exception as exc:
        LOGGER.error("Chart render failed: %s", exc)
        raise RuntimeError(f"Could not render Plotly charts: {exc}") from exc


def _generate_analysis_report_pdf(params: dict, content: dict, comments: list[dict]) -> bytes:
    """The analysis report PDF from ``_report_content`` output (its only
    analysis input: bullets, windows, parameters, conclusion) plus the
    request's presentation fields (``doc_name``, ``lab_id`` — set by the
    server from the sample —, ``overlay_standards`` and an operator-edited
    ``conclusion``) and *comments* (``[{text, initials, created_at, t0,
    t1}]``, rendered and escaped). Always one Letter page
    (``report_layout.plan`` sizes the charts and shortens what cannot fit):
    two Plotly charts rendered as PNG in the page, converted with
    xhtml2pdf. v8.1: content with ``no_comparison`` is
    ``_generate_chromatogram_report_pdf``."""
    if content.get("no_comparison"):
        return _generate_chromatogram_report_pdf(params, content, comments)
    doc_name = str(params.get("doc_name") or "GC Analysis")
    lab_id = str(params.get("lab_id") or "")
    conclusion = str(params.get("conclusion") or "").strip() or content["conclusion_generated"]
    conf = settings_mod.load_settings()
    logo_b64 = _report_logo_b64(conf)

    footer_lines = _report_footer_lines(content)
    region_lines, note_lines = _report_comment_lines(comments, content["ladder"])
    plan = report_layout.plan(
        doc_name=doc_name, lab_id=lab_id, std_name=content["standard_name"],
        bullets_text=content["text"], conclusion=conclusion, region_lines=region_lines,
        note_lines=note_lines, footer_lines=footer_lines, has_logo=bool(logo_b64),
        ranges_on_charts=_report_ranges_on_charts(content))
    if plan.shortened:
        LOGGER.info("Report for %s shortened to fit one page: %s", lab_id or "a sample",
                    "; ".join(plan.shortened))
    png1_bytes, png2_bytes = _render_report_charts(
        content, lab_id or "Sample", params.get("overlay_standards") or [], conf, plan)
    now = datetime.now()
    page = _report_html(
        doc_name=doc_name, lab_id=lab_id, std_name=content["standard_name"],
        date_display=now.strftime("%B %d, %Y").replace(" 0", " "),
        datetime_str=now.strftime("%Y-%m-%d %H:%M"),
        img1_b64=base64.b64encode(png1_bytes).decode("ascii"),
        img2_b64=base64.b64encode(png2_bytes).decode("ascii"),
        logo_b64=logo_b64, bullets_text=content["text"], conclusion=conclusion,
        comments=comments or [], ladder=content["ladder"], footer_lines=footer_lines,
        plan=plan, spikes_marked=bool(content.get("spikes")))
    return _report_page_pdf(page, lab_id, lambda: _report_figures(
        content, lab_id or "Sample", params.get("overlay_standards") or [], conf)[0])


def _report_logo_b64(conf: dict) -> str:
    """The report logo (``analysis_report_logo``) as base64, '' when unset or unreadable."""
    logo_path = conf.get("analysis_report_logo", "").strip()
    if logo_path:
        try:
            return base64.b64encode(Path(logo_path).read_bytes()).decode("ascii")
        except Exception:
            pass
    return ""


def _report_page_pdf(page: str, lab_id: str, fallback_fig) -> bytes:
    """A report page's HTML as the PDF: xhtml2pdf (replaces QPrinter from the
    desktop app), US Letter, one page; without it (or on its errors) the
    chart *fallback_fig()* draws, as a kaleido PDF."""
    if xhtml2pdf_pisa is not None:
        report_layout.fonts()
        pdf_buffer = io.BytesIO()
        status = xhtml2pdf_pisa.CreatePDF(page, dest=pdf_buffer)
        if not status.err:
            pdf = pdf_buffer.getvalue()
            try:
                pages = report_layout.page_count(pdf)
            except Exception:
                pages = 1
            if pages != 1:
                LOGGER.warning("The report for %s came out %d pages; it should be one",
                               lab_id or "a sample", pages)
            return pdf
        LOGGER.warning("xhtml2pdf conversion had errors, falling back to PNG")

    LOGGER.warning("xhtml2pdf not available, falling back to kaleido single-chart PDF")
    try:
        return pio.to_image(fallback_fig(), format="pdf", width=1920, height=1080, scale=2)
    except Exception:
        return page.encode("utf-8")


def _chromatogram_footer_lines(content: dict) -> list[str]:
    """What a report with no comparison was drawn with (the version is added
    by the page)."""
    return [f"Graph: retention time to {content['params_used']['x_max_min']:g} min",
            "Comparison: none"]


def _chromatogram_figure(content: dict):
    """The one chart of a report with no comparison (v8.1): the sample's
    chromatogram as the coloured line, up to the graph limit, the carbon
    numbers of the report's ladder on the top axis; the comparison charts'
    axes, type and margins. Sized by the caller (``to_image``) at
    ``_REPORT_PX_PER_PT`` px per printed point."""
    s = content["series"]
    c = _RC
    k = _REPORT_PX_PER_PT
    m = _REPORT_MARGIN_PT
    t = np.asarray(s["t"], dtype=float)
    y = np.asarray(s["sample"], dtype=float)
    x_range = [float(t[0]), float(content["params_used"]["x_max_min"])]
    axis = _report_axis()
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=t.tolist(), y=y.tolist(), mode="lines", name="Sample",
                             line=dict(color=c["sample"], width=1.0 * k)))
    tick_vals, tick_text = _carbon_ticks(*content["ladder"])
    top_pt = _REPORT_TOP_PT[0] if tick_vals else _REPORT_TOP_PT[1]
    lay = dict(template="none", paper_bgcolor="#ffffff", plot_bgcolor="#ffffff",
               font=dict(family=report_layout.chart_font_family(), color=c["axis"], size=6.5 * k),
               showlegend=False,
               xaxis=dict(axis, range=x_range,
                          title=dict(text="Retention time (min)", standoff=2 * k,
                                     font=dict(size=6.5 * k, color=c["axis"]))),
               yaxis=dict(axis, tickformat="~s"),
               margin=dict(l=m["l"] * k, r=m["r"] * k, t=top_pt * k, b=m["b"] * k))
    shown = y[(t <= x_range[1]) & np.isfinite(y)]
    if shown.size:
        lo, hi = min(0.0, float(shown.min())), float(shown.max())
        lay["yaxis"]["range"] = [lo, hi + (hi - lo) * 0.03 if hi > lo else lo + 1.0]
    _add_carbon_axis(fig, lay, tick_vals, tick_text, x_range)
    fig.update_layout(**lay)
    return fig


def _generate_chromatogram_report_pdf(params: dict, content: dict, comments: list[dict]) -> bytes:
    """The report PDF with no comparison (v8.1): one Letter page
    (``report_layout.graph_plan`` sizes the chart and lists what fits) with
    the sample's chromatogram, its marked regions and notes, and a footer;
    the presentation fields as ``_generate_analysis_report_pdf``'s."""
    doc_name = str(params.get("doc_name") or "GC Analysis")
    lab_id = str(params.get("lab_id") or "")
    conf = settings_mod.load_settings()
    logo_b64 = _report_logo_b64(conf)
    footer_lines = _chromatogram_footer_lines(content)
    region_lines, note_lines = _report_comment_lines(comments, content["ladder"])
    plan = report_layout.graph_plan(doc_name=doc_name, lab_id=lab_id, region_lines=region_lines,
                                    note_lines=note_lines, footer_lines=footer_lines,
                                    has_logo=bool(logo_b64))
    if plan.shortened:
        LOGGER.info("Report for %s shortened to fit one page: %s", lab_id or "a sample",
                    "; ".join(plan.shortened))
    fig = _chromatogram_figure(content)
    k = _REPORT_PX_PER_PT
    try:
        png = fig.to_image(format="png", width=round(plan.width * k),
                           height=round(plan.trend_h * k), scale=2)
    except Exception as exc:
        LOGGER.error("Chart render failed: %s", exc)
        raise RuntimeError(f"Could not render Plotly charts: {exc}") from exc
    now = datetime.now()
    page = report_layout.render_graph_html(
        doc_name=doc_name, lab_id=lab_id, date_display=now.strftime("%B %d, %Y").replace(" 0", " "),
        datetime_str=now.strftime("%Y-%m-%d %H:%M"),
        img_b64=base64.b64encode(png).decode("ascii"), logo_b64=logo_b64,
        footer_lines=footer_lines, app_version=version.APP_VERSION, plan_=plan,
        region_lines=region_lines, note_lines=note_lines, sample_label=lab_id)
    return _report_page_pdf(page, lab_id, lambda: fig)


# ===================================================================== #
#  API: Settings
# ===================================================================== #

def _gc1_calibration_cdf() -> Optional[str]:
    """The gc1 row's calibration CDF (None when there is no store yet)."""
    try:
        _data, db = _hub()
        row = store.instruments.get(instruments.GC1, db=db)
    except HubUnavailable:
        return None
    return None if row is None else (row.get("calibration_cdf") or "")


@app.route("/api/settings", methods=["GET"])
def api_get_settings():
    try:
        conf = settings_mod.load_settings()
        cal = _gc1_calibration_cdf()
        if cal is not None:
            conf = dict(conf, calibration_cdf=cal)
        return jsonify(conf)
    except Exception as exc:
        return _route_failure(exc)


@app.route("/api/settings", methods=["POST"])
def api_save_settings():
    """Save global settings: only ``settings.OPERATOR_KEYS`` (anyone) and
    ``settings.ADMIN_KEYS`` (with the admin ``password`` in the body) can
    change. A body may echo any other key back unchanged (the page posts what
    it read); a body that changes one is refused (400, naming the keys) and
    nothing is saved. JSON only (415 otherwise: a text/plain post is a CORS
    "simple" request). Only the changed keys are written; paths and
    computed values never are."""
    if not request.is_json:
        return _error("Expected Content-Type: application/json", 415)
    try:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return _error("Expected JSON object")
        current = settings_mod.load_settings()
        gc1_cal = _gc1_calibration_cdf()
        if gc1_cal is not None:
            current = dict(current, calibration_cdf=gc1_cal)
        changed = {k: v for k, v in body.items()
                   if k != "password" and (k not in current
                                           or str(v if v is not None else "")
                                           != str(current.get(k) if current.get(k) is not None
                                                  else ""))}
        allowed = set(settings_mod.OPERATOR_KEYS) | set(settings_mod.ADMIN_KEYS)
        refused = sorted(k for k in changed if k not in allowed)
        if refused:
            return _error(f"{', '.join(refused)} cannot be changed here: paths, calibration, "
                          f"corrections and the blank limit are set on the server (settings.json, "
                          f"DEPLOY.md) or per instrument (Calibration and Instruments pages).", 400)
        if any(k in settings_mod.ADMIN_KEYS for k in changed) and not _check_admin(body):
            return _error("Best-fit, analysis defaults and the LEM address need the admin password", 403)
        bad = analysis_core.invalid_analysis_settings(changed)
        if bad:
            return _error(f"{', '.join(bad)} must be a number \u2265 0", 400)
        if "lem_url" in changed and not lem_machines.valid_setting_url(changed["lem_url"]):
            return _error("lem_url must be http(s)://host or http(s)://host:port "
                          "(no path), and not this machine or a link-local address", 400)
        if "labvision_url" in changed and not lem_machines.valid_setting_url(changed["labvision_url"]):
            return _error("labvision_url must be http(s)://host or http(s)://host:port "
                          "(no path), and not this machine or a link-local address", 400)
        if changed:
            # Flag rules and best-fit settings need no cache clearing:
            # sample_cache rows carry the fingerprint they were computed with.
            settings_mod.update_settings(changed)
            LOGGER.info("Settings changed by %s: %s", _who(), ", ".join(sorted(changed)))

        conf = settings_mod.load_settings()
        cal = _gc1_calibration_cdf()
        if cal is not None:
            conf = dict(conf, calibration_cdf=cal)
        return jsonify(conf)
    except HTTPException:
        raise
    except Exception as exc:
        return _route_failure(exc)


@app.route("/api/save-analysis-defaults", methods=["POST"])
def api_save_analysis_defaults():
    """Save current analysis parameters as persistent defaults (password-protected)."""
    try:
        body, err = _admin_json_body()
        if err:
            return err
        if not _check_admin(body):
            return _error("Incorrect password", 403)
        params = body.get("params") or {}
        changes = {}
        # Trend line + thresholds + the deviation-bullet settings
        for key in ("quantile", "window", "sigma", "thresh_marginal",
                     "thresh_moderate", "thresh_significant", "x_max_min",
                     "min_width_min", "merge_gap_min", "spike_min_width_min",
                     "spike_report_threshold", "spike_max_fwhm_min", "spike_min_dominance"):
            if key in params:
                changes[f"analysis_{key}"] = "" if params[key] is None else str(params[key])
        bad = analysis_core.invalid_analysis_settings(changes)
        if bad:
            return _error(f"{', '.join(bad)} must be a number \u2265 0", 400)
        # The range overlays only when the request carries them ([] = none).
        if "range_overlays" in body:
            overlays = body.get("range_overlays")
            if not isinstance(overlays, list):
                return _error("range_overlays must be a list", 400)
            changes["analysis_range_overlays"] = json.dumps(overlays)
        if changes:
            settings_mod.update_settings(changes)
            LOGGER.info("Analysis defaults saved by %s: %s", _who(), ", ".join(sorted(changes)))
        return jsonify({"ok": True})
    except Exception as exc:
        return _route_failure(exc)


# ===================================================================== #
#  API: Files
# ===================================================================== #

@app.route("/api/files", methods=["GET"])
def api_files():
    """The sample list: a store query, newest injection first, with paging and
    filters (``instrument``, ``status`` and ``method`` take comma lists; ``q``,
    ``date_from``, ``date_to``, ``backfill``, ``limit``, ``offset``; ``ids``, a
    comma list of at most ``FILES_MAX_IDS`` sample ids, for the live client's
    changed rows). Flags and
    best-fit come from ``sample_cache`` (and the current revision's recorded
    best-fit); this route never reads a CDF. Stale cache rows are refreshed
    in the background and counted in ``cache_pending``."""
    _data, db = _hub()
    args = request.args
    try:
        limit = min(max(int(args.get("limit", FILES_DEFAULT_LIMIT)), 1), FILES_MAX_LIMIT)
        offset = max(int(args.get("offset", 0)), 0)
    except ValueError:
        return _error("limit and offset must be integers")
    ids = None
    if args.get("ids") is not None:
        raw_ids = _list_arg(args.get("ids")) or []
        if len(raw_ids) > FILES_MAX_IDS or not all(i.isascii() and i.isdigit() and len(i) <= 18 for i in raw_ids):
            return _error(f"ids must be a comma list of at most {FILES_MAX_IDS} sample ids")
        ids = [int(i) for i in raw_ids]
    filters = dict(_files_filters(args), ids=ids)
    fps = _cache_fingerprints(settings_mod.load_settings())
    try:
        with store.connection(db) as conn:
            rows = store.samples.search(limit=limit, offset=offset, db=conn, **filters)
            total = store.samples.count(db=conn, **filters)
            insts = [i["id"] for i in store.instruments.list(db=conn)]
            ids = [r["id"] for r in rows]
            marks = ",".join("?" * len(ids))
            cache = {c["sample_id"]: dict(c) for c in conn.execute(
                f"SELECT * FROM sample_cache WHERE sample_id IN ({marks})", ids)} if ids else {}
            recorded = {r[0]: (r[1], r[2]) for r in conn.execute(
                "SELECT r.sample_id, r.best_fit, r.fit_score FROM sample_results r "
                "JOIN samples s ON s.id = r.sample_id AND r.revision = s.current_revision "
                f"WHERE s.id IN ({marks})", ids)} if ids else {}
            run_no = _run_numbers(conn, rows)
    except ValueError as exc:            # a malformed date bound
        return _error(str(exc))
    samples, stale = [], []
    for s in rows:
        entry, is_stale = _sample_entry(s, cache.get(s["id"]), recorded.get(s["id"]), fps,
                                        run_no.get(s["id"], 1))
        samples.append(entry)
        if is_stale:
            stale.append(s["id"])
    if stale:
        _schedule_cache_refresh(stale)
    return jsonify({"samples": samples, "total": total, "limit": limit, "offset": offset,
                    "instruments": insts, "cache_pending": len(stale)})


FILES_DEFAULT_LIMIT = 500
FILES_MAX_LIMIT = 5000
FILES_MAX_IDS = 1000
FILES_IDS_CAP = 20000


def _flag_arg(raw: Optional[str]) -> Optional[bool]:
    return None if raw in (None, "") else raw.lower() in ("1", "true", "yes")


def _files_filters(args) -> dict:
    """The list filters ``/api/files`` and ``/api/files/ids`` share (``ids``
    aside). v5.0.0: ``notsent=1`` = final results not uploaded to QBench."""
    return {
        "q": (args.get("q") or "").strip() or None,
        "instrument": _list_arg(args.get("instrument")),
        "date_from": args.get("date_from") or None,
        "date_to": args.get("date_to") or None,
        "status": _list_arg(args.get("status")),
        "method_name": _list_arg(args.get("method")),
        "backfill": _flag_arg(args.get("backfill")),
        "qbench_sent": False if _flag_arg(args.get("notsent")) else None,
    }


@app.route("/api/files/ids", methods=["GET"])
def api_files_ids():
    """v5.0.0 (read-only): the ids of every sample matching ``/api/files``'s
    filters (same query, same order), at most ``FILES_IDS_CAP`` (20,000):
    the Samples page's "Select all N matching this filter", whose bulk
    actions then go through the existing endpoints in chunks. ``{ids, total,
    capped}``; ``capped`` when more match than are returned."""
    _data, db = _hub()
    filters = _files_filters(request.args)
    try:
        with store.connection(db) as conn:
            ids = store.samples.search_ids(limit=FILES_IDS_CAP, db=conn, **filters)
            total = store.samples.count(db=conn, **filters)
    except ValueError as exc:            # a malformed date bound
        return _error(str(exc))
    return jsonify({"ids": ids, "total": total, "capped": total > len(ids)})


def _list_arg(raw: Optional[str]) -> Optional[list]:
    items = [x.strip() for x in (raw or "").split(",") if x.strip()]
    return items or None


def _run_numbers(conn, rows: list[dict]) -> dict:
    """``{sample id: run number}``: the order of each injection among its
    instrument's injections of the same lab ID (oldest = 1), for the
    ``AF25 (2)`` labels."""
    labs = sorted({r["lab_id"] for r in rows})
    if not labs:
        return {}
    marks = ",".join("?" * len(labs))
    return {r[0]: r[1] for r in conn.execute(
        "SELECT id, ROW_NUMBER() OVER (PARTITION BY instrument_id, lab_id "
        f"ORDER BY injection_dt, id) FROM samples WHERE lab_id IN ({marks})", labs)}


def _sample_entry(s: dict, cache: Optional[dict], recorded, fps: dict, run_no: int):
    """One /api/files entry and whether its sample_cache row is stale."""
    flags = None
    if cache and cache.get("rules_fingerprint") == fps["rules_fp"]:
        flags = _json_col(cache.get("flags"), [])
    best = None
    bestfit_fresh = fps["bestfit_fp"] is None or (
        cache is not None and cache.get("bestfit_fingerprint") == fps["bestfit_fp"])
    if fps["bestfit_fp"] is not None and bestfit_fresh and cache.get("best_fit"):
        best = {"label": cache["best_fit"], "score": cache.get("fit_score")}
    elif recorded and recorded[0]:
        best = {"label": recorded[0], "score": recorded[1]}
    stale = flags is None or not bestfit_fresh
    flags = flags or []
    name = s["lab_id"]
    return {
        "sample_id": s["id"],
        "uid": str(s["id"]),
        "instrument": s["instrument_id"],
        "lab_id": name,
        "name": name,
        "display_name": name if run_no <= 1 else f"{name} ({run_no})",
        "injection_dt": s["injection_dt"],
        # v4.0 lane E: 'mtime' = the CDF had no injection time (the list's
        # "No injection time" group)
        "injection_dt_source": s.get("injection_dt_source"),
        "status": s["status"],
        "error": s["error"],
        "review_note": s.get("review_note"),
        "flags": flags,
        "early_signal": bool(flags),
        "best_fit": best,
        "backfill": s["backfill"],
        "released": s["released_at"] is not None,
        # lane W (spec §23): held while LEM wasn't reading the GC, and approved yet
        "vetting": {"held": bool(s.get("vetting_hold")), "approved": bool(s.get("vetted_at"))},
        "time_corrected": s["time_corrected"],
        "method_name": s["method_name"],
        "current_revision": s["current_revision"],
        # v5.0.0: the Samples page's "Not sent to QBench" and "New" marks
        "qbench_uploaded_at": s.get("qbench_uploaded_at"),
        "received_at": s.get("received_at"),
    }, stale


@app.route("/api/samples/<int:sample_id>/metadata", methods=["GET"])
def api_sample_metadata(sample_id: int):
    _data, db = _hub()
    s = _sample_or_404(sample_id, db, from_path=True)
    revisions = [{"revision": r["revision"], "reason": r["reason"], "by": r["by"],
                  "processed_at": r["processed_at"]}
                 for r in store.list_revisions(sample_id, db=db)]
    return jsonify({
        "sample_id": s["id"],
        "instrument": s["instrument_id"],
        "lab_id": s["lab_id"],
        "sample_name": s["lab_id"],
        "injection_datetime": s["injection_dt"],
        "injection_dt_source": s["injection_dt_source"],
        "legacy_injection_dt": s["legacy_injection_dt"],
        "time_corrected": s["time_corrected"],
        "method_name": s["method_name"],
        "source_name": s["source_name"],
        "status": s["status"],
        "error": s["error"],
        "review_note": s.get("review_note"),
        "backfill": s["backfill"],
        "released_at": s["released_at"],
        # lane W (spec §23): held for approval, and approved yet (the approval: …/vetting)
        "vetting": {"held": bool(s.get("vetting_hold")), "approved": bool(s.get("vetted_at"))},
        "current_revision": s["current_revision"],
        "qbench_revision": s["qbench_revision"],
        "qbench_uploaded_at": s["qbench_uploaded_at"],
        "revisions": revisions,
    })


def _requested_revision(sample: dict, db) -> Optional[dict]:
    """The revision named by ``?revision=`` (404 if it doesn't exist), else the
    current one (None if the sample has none)."""
    raw = request.args.get("revision")
    if raw in (None, ""):
        return store.get_revision(sample["id"], db=db) if sample["current_revision"] else None
    try:
        rev = store.get_revision(sample["id"], int(raw), db=db)
    except ValueError:
        rev = None
    if rev is None:
        raise SampleNotFound(f"Sample {sample['id']} has no revision {raw}")
    return rev


# ===================================================================== #
#  API: Chromatogram trace
# ===================================================================== #

def _trace_ladder(sample: dict, rev: Optional[dict], db, data: Path) -> tuple[list, list]:
    """The carbon markers for a trace: that revision's ladder (its own
    instrument's, never gc1's), ``([], [])`` when there is none."""
    try:
        times, carbons = _revision_ladder(sample, settings_mod.load_settings(), db, data, rev=rev)
        n = min(len(times), len(carbons))
        return [float(x) for x in times[:n]], [int(c) for c in carbons[:n]]
    except Exception:  # noqa: BLE001 - labels are optional; the trace is not
        LOGGER.exception("No carbon ladder for sample %s", sample.get("id"))
        return [], []


@app.route("/api/samples/<int:sample_id>/trace", methods=["GET"])
def api_sample_trace(sample_id: int):
    """The chromatogram of the CDF the (current or ``?revision=``) revision was
    computed from; the sample's stored file when it has no revision. With
    ``cal_times``/``cal_carbons``: that revision's ladder, which the page's
    carbon markers use (a gc2 sample is labelled with gc2's anchors)."""
    data, db = _hub()
    s = _sample_or_404(sample_id, db, from_path=True)
    rev = _requested_revision(s, db)
    p = _revision_cdf(s, rev, data)
    try:
        t, y = distill.gc_xy_from_cdf(p)
        cal_times, cal_carbons = _trace_ladder(s, rev, db, data)
        return jsonify({"sample_id": s["id"], "x": t.tolist(), "y": y.tolist(), "name": s["lab_id"],
                        "cal_times": cal_times, "cal_carbons": cal_carbons})
    except Exception as exc:
        return _route_failure(exc)


@app.route("/api/samples/<int:sample_id>/cdf", methods=["GET"])
def api_sample_cdf(sample_id: int):
    """v5.0.0 (read-only): the stored CDF of the sample's current revision
    (else its file), as a download: the Samples page's "Download CDF". 404
    for an unknown id or a result-only import (no CDF)."""
    data, db = _hub()
    s = _sample_or_404(sample_id, db, from_path=True)
    rev = store.get_revision(s["id"], db=db) if s["current_revision"] else None
    p = _revision_cdf(s, rev, data)
    name = f"{_safe_filename(s['lab_id'])}{p.suffix or '.CDF'}"
    return send_file(p, mimetype="application/octet-stream", as_attachment=True, download_name=name)


# ===================================================================== #
#  API: Distillation curve
# ===================================================================== #

_D2887_COLS = distill.CSV_HEADER[2:15]
_D86_COLS = distill.CSV_HEADER[15:28]
_D86_COL_FOR_CUT = {
    "IBP": "D86 IBP", "5%": "D86 T5", "10%": "D86 T10", "20%": "D86 T20",
    "30%": "D86 T30", "40%": "D86 T40", "50%": "D86 T50", "60%": "D86 T60",
    "70%": "D86 T70", "80%": "D86 T80", "90%": "D86 T90", "95%": "D86 T95",
    "FBP": "D86 FBP",
}


def _numbers(src: dict, keys) -> dict:
    out = {}
    for k in keys:
        v = src.get(k)
        if v in (None, ""):
            continue
        try:
            out[k] = float(v)
        except (TypeError, ValueError):
            pass
    return out


def _revision_curve(cdf: Path, anchors: list, blank_path: Optional[Path]):
    """(percent, temperature) exactly as ``distill.compute`` built them for the
    revision: its blank subtracted (or none), then its anchor pairs."""
    t, y = distill.gc_xy_from_cdf(cdf)
    blank = distill.gc_xy_from_cdf(blank_path) if blank_path is not None else None
    t, y = distill._apply_blank_and_clip(t, y, blank)
    cbp = distill.carbon_bp_map()
    rt = np.array([float(a[0]) for a in anchors], float)
    bp = np.array([cbp[int(a[1])] for a in anchors], float)
    cal = distill.build_calibration_from_anchors(rt, bp)
    return distill._cumulative_percent(t, y), cal(t)


@app.route("/api/samples/<int:sample_id>/distillation-curve", methods=["GET"])
def api_sample_distillation_curve(sample_id: int):
    """The distillation curve and numbers of one revision (current, or
    ``?revision=``). The numbers are the revision's stored results, never
    recomputed; the curve is rebuilt from the revision's CDF, its recorded
    ``blank_used`` and its ``calibration_used`` anchors. 409 while the sample
    has no revision (the hold reason is in the message)."""
    data, db = _hub()
    s = _sample_or_404(sample_id, db, from_path=True)
    rev = _requested_revision(s, db)
    if rev is None:
        why = s["status"] + (f": {s['error']}" if s["error"] else "")
        return _error(f"Sample {sample_id} has no result yet ({why})", 409)
    cdf = _revision_cdf(s, rev, data)
    try:
        cal = _json_col(rev["calibration_used"], {}) or {}
        anchors = cal.get("anchors") or []
        blank_path = _revision_blank_path(data, db, rev)
        if len(anchors) >= 2:
            pct, temp = _revision_curve(cdf, anchors, blank_path)
            calibration = {"cdf": cal.get("cdf"), "anchors": anchors, "source": "revision"}
        else:   # a legacy (imported) revision records no anchors
            ctx = _instrument_ctx(s["instrument_id"], settings_mod.load_settings(), db, data)
            pct, temp = distill.distillation_curve_from_cdf(cdf, blank_path=blank_path, conf=ctx)
            calibration = {"cdf": ctx.get("calibration_cdf"), "anchors": [], "source": "instrument"}
        results = _json_col(rev["results"], {}) or {}
        unc = _json_col(rev["d86_uncorrected"], {}) or {}
        d86_unc = {}
        for cut, v in unc.items():
            col = _D86_COL_FOR_CUT.get(cut)
            if col and v not in (None, ""):
                try:
                    d86_unc[col] = float(v)
                except (TypeError, ValueError):
                    pass
        # The factors the revision was computed with ({cut: value}; none for a
        # v1 import): the Data table shows them, and which reported cells
        # v7.0.0's rule held at an earlier value (distill.monotonic_d86).
        used = _json_col(rev["corrections_used"], {}) or {}
        factors = {}
        for cut, v in ((used.get("values") or {}) if isinstance(used, dict) else {}).items():
            try:
                factors[str(cut)] = float(v)
            except (TypeError, ValueError):
                pass
        return jsonify({
            "sample_id": s["id"],
            "revision": rev["revision"],
            "percent": pct.tolist(),
            "temperature": temp.tolist(),
            "d2887": _numbers(results, _D2887_COLS),
            "d86": _numbers(results, _D86_COLS),       # corrected: the revision's reported values
            "d86_uncorrected": d86_unc,                # before the correction factors
            "corrections": factors or None,            # the factors used, {cut: value}
            "blank_used": rev["blank_used"],
            "calibration": calibration,
        })
    except Exception as exc:
        return _route_failure(exc)


# ===================================================================== #
#  API: Table data (current revisions)
# ===================================================================== #

def _csv_cell(v) -> str:
    return "" if v is None else str(v)


@app.route("/api/table", methods=["GET"])
def api_table():
    """Every sample's current revision in the results-CSV columns (cells as
    the CSV writes them), oldest injection first; ``sample_ids`` runs
    parallel to ``rows``. ``InjectionDateTime`` is the sample's corrected
    ``injection_dt``, never the revision's stored cell: an imported v1
    revision keeps v1's (possibly misparsed) time verbatim as the record.
    Other cells are shown as stored (numbers from the Worker, v1's exact
    strings from an import)."""
    _data, db = _hub()
    header = list(distill.CSV_HEADER)
    inj_col = header.index("InjectionDateTime")
    rows, ids = [], []
    with store.connection(db) as conn:
        for sid, injection_dt, results in conn.execute(
                "SELECT s.id, s.injection_dt, r.results FROM samples s JOIN sample_results r "
                "ON r.sample_id = s.id AND r.revision = s.current_revision "
                "ORDER BY s.injection_dt, s.id"):
            vals = _json_col(results, {}) or {}
            row = [_csv_cell(vals.get(c)) for c in header]
            row[inj_col] = _csv_cell(injection_dt)
            rows.append(row)
            ids.append(sid)
    return jsonify({"columns": header, "rows": rows, "sample_ids": ids})


# ===================================================================== #
#  API: Calibration (the gc1 instrument row)
# ===================================================================== #

@app.route("/api/calibration", methods=["GET"])
def api_calibration():
    """Return detected peaks, compound choices, and any saved assignments.

    Powers the manual calibration page. The calibration is the gc1
    instrument row's (``instruments.context``); ``peak_times``/
    ``carbon_numbers``/``boiling_points`` are retained for backward
    compatibility.
    """
    data, db = _hub()
    row = _gc1(db)
    try:
        ctx = instruments.context(row, settings_mod.load_settings(), data_dir=data)
        cal_path = distill.active_calibration_path(ctx, honour_env=False)
        if cal_path is None:
            return _error("No calibration CDF configured", 404)
        if not cal_path.is_file():
            return _error(f"Calibration file not found: {cal_path}", 404)

        # Sensitivity: query param overrides the saved one (default 50).
        try:
            sensitivity = float(
                request.args.get("sensitivity")
                or ctx.get("calibration_sensitivity", "50")
            )
        except (TypeError, ValueError):
            sensitivity = 50.0

        t, y = distill.gc_xy_from_cdf(cal_path)
        peak_times = distill.calibration_peak_times(cal_path, sensitivity)
        peak_intensity = (
            np.interp(peak_times, t, y).tolist() if peak_times else []
        )
        peaks = [
            {"index": i, "rt": round(float(rt), 4),
             "intensity": round(float(inten), 1)}
            for i, (rt, inten) in enumerate(zip(peak_times, peak_intensity))
        ]
        compounds = [
            {"carbon": c, "bp": bp}
            for c, bp in zip(distill.N_ALKANE_CARBON, distill.N_ALKANE_BP)
        ]
        amap = distill.parse_assignment_map(ctx.get("calibration_assignments", ""))
        saved = amap.get(distill._cal_key(cal_path), [])

        # Overlay arrays (peak_times/carbon_numbers/boiling_points) drive the
        # dashboard chromatogram markers: the saved manual assignments (the
        # same distill._assignment_pairs source calibration_ladder/anchors_for
        # use), else sequential auto-detection when nothing is assigned.
        cbp = distill.carbon_bp_map()
        assigned = distill._assignment_pairs(amap, cal_path)
        if assigned:
            overlay_times = [rt for rt, _ in assigned]
            overlay_carbons = [c for _, c in assigned]
            overlay_bp = [cbp.get(c) for c in overlay_carbons]
        else:
            n = min(len(peak_times), len(distill.N_ALKANE_CARBON))
            overlay_times = peak_times[:n]
            overlay_carbons = distill.N_ALKANE_CARBON[:n]
            overlay_bp = distill.N_ALKANE_BP[:n]

        # Downsample the trace for plotting (keep payload small).
        step = max(1, len(t) // 3000)
        return jsonify({
            "instrument": row["id"],
            "cdf_name": cal_path.name,
            "cdf_path": str(cal_path),
            "sensitivity": sensitivity,
            "trace": {"x": t[::step].tolist(), "y": y[::step].tolist()},
            "peaks": peaks,
            "compounds": compounds,
            "assignments": saved,
            # overlay keys — reflect manual assignments when present
            "peak_times": overlay_times,
            "carbon_numbers": overlay_carbons,
            "boiling_points": overlay_bp,
        })
    except Exception as exc:
        return _route_failure(exc)


@app.route("/api/calibration", methods=["POST"])
def api_calibration_save():
    """Persist manual peak→carbon assignments (and the sensitivity) on the gc1
    instrument row, then queue gc1's ``awaiting_calibration`` samples (only
    those: nothing final is reprocessed). Admin-gated (JSON body with the
    admin ``password``): the calibration decides every result."""
    body, err = _admin_json_body()
    if err:
        return err
    if not _check_admin(body):
        return _error("Incorrect password", 403)
    data, db = _hub()
    row = _gc1(db)
    try:
        ctx = instruments.context(row, settings_mod.load_settings(), data_dir=data)
        cal_path = distill.active_calibration_path(ctx, honour_env=False)
        if cal_path is None:
            return _error("No calibration CDF configured", 404)

        assignments = body.get("assignments")
        if not isinstance(assignments, list):
            return _error("Body must contain an 'assignments' list")

        valid_carbons = set(distill.N_ALKANE_CARBON)
        clean: list = []
        for entry in assignments:
            if not isinstance(entry, dict) or "rt" not in entry:
                return _error("Each assignment needs an 'rt'")
            rt = float(entry["rt"])
            if entry.get("ignore"):
                clean.append({"rt": rt, "ignore": True})
            elif "carbon" in entry and entry["carbon"] is not None:
                carbon = int(entry["carbon"])
                if carbon not in valid_carbons:
                    return _error(f"Unknown carbon number: {carbon}")
                clean.append({"rt": rt, "carbon": carbon})
            # peaks left unassigned (no carbon, not ignored) are simply omitted

        errors = distill.validate_assignments(clean)
        if errors:
            return _error(
                "Assigned carbons must increase with retention time: "
                + "; ".join(errors),
                400,
            )

        fields = {"id": row["id"], "calibration_assignments": json.dumps(clean) if clean else None}
        # Remember the sensitivity so reopening re-detects the same peaks.
        if body.get("sensitivity") is not None:
            try:
                fields["calibration_sensitivity"] = float(body["sensitivity"])
            except (TypeError, ValueError):
                pass
        # One transaction: the assignments, the queued samples and (v9 lane W)
        # the calibration_saved event the admin route writes too, so every
        # calibration save is in the GC's history (the Vetting page's QC rule).
        with store.connection(db) as conn:
            with store.write_txn(conn):
                store.instruments.upsert(fields, db=conn)
                # Drop any cached calibration so the next build uses the new mapping.
                with distill._CAL_LOCK:
                    distill._CAL_CACHE.clear()
                queued = pipeline.on_calibration_saved(row["id"], db=conn)
                store.instrument_events.add(conn, row["id"], "calibration_saved", by=_who(), detail={
                    "file": cal_path.name, "assigned": sum(1 for e in clean if "carbon" in e),
                    "queued": queued})
        LOGGER.info("Calibration of %s saved by %s (%d peaks; queued: %s)",
                    row["id"], _who(), len(clean), queued)

        anchors = distill.anchors_for(
            distill.parse_assignment_map(distill.upsert_assignments("", cal_path, clean)),
            cal_path,
        )
        return jsonify({
            "ok": True,
            "saved": len(clean),
            "anchors": 0 if anchors is None else int(anchors[0].size),
            "queued": queued,
        })
    except Exception as exc:
        return _route_failure(exc)


@app.route("/api/calibration/active", methods=["GET"])
def api_calibration_active():
    """Diagnostic: the calibration gc1 processes with (read-only). ``mode`` is
    ``manual`` when it is usable (a CDF and at least two assignment pairs) and
    ``unusable`` otherwise, with the reason in ``problem``; the hub never
    falls back to auto-detection."""
    data, db = _hub()
    row = _gc1(db)
    try:
        ctx = instruments.context(row, settings_mod.load_settings(), data_dir=data)
        resolved = distill.active_calibration_path(ctx, honour_env=False)
        cal_path = resolved if resolved is not None else Path("")
        amap = distill.parse_assignment_map(ctx.get("calibration_assignments", ""))
        key = distill._cal_key(cal_path)
        saved = amap.get(key, [])
        carbon_count = sum(
            1 for e in saved
            if isinstance(e, dict) and e.get("carbon") is not None
        )
        problem = instruments.calibration_problem(ctx)
        anchors = distill.anchors_for(amap, cal_path)
        out = {
            "instrument": row["id"],
            "calibration_cdf": str(resolved) if resolved is not None else "",
            "cal_key": key,
            "assignment_map_keys": list(amap.keys()),
            "key_present_in_map": key in amap,
            "saved_carbon_assignments": carbon_count,
            "mode": "manual" if problem is None else "unusable",
            "problem": problem,
        }
        if anchors is not None:
            rt, bp = anchors
            out["anchor_count"] = int(rt.size)
            out["anchors_preview"] = [
                [round(float(r), 4), round(float(b), 1)]
                for r, b in zip(rt[:8], bp[:8])
            ]
        return jsonify(out)
    except Exception as exc:
        return _route_failure(exc)


# ===================================================================== #
#  API: Reprocess (pipeline jobs, by sample_id)
# ===================================================================== #

def _resolve_lab_query(query: str, instrument_id: Optional[str], db) -> dict:
    """Expand a Re-process query (IDs, lists, integer ranges) against one
    instrument's lab IDs. ``{matched, missing, sample_ids, instrument}``:
    ``sample_ids`` holds the latest injection of each matched lab ID.
    ``ValueError`` (400) without an instrument or for a bad query;
    ``SampleNotFound`` (404) for an unknown instrument."""
    inst = instrument_id.strip() if isinstance(instrument_id, str) else ""
    if not inst:
        raise ValueError("A lab-ID selection needs an instrument")
    if store.instruments.get(inst, db=db) is None:
        raise SampleNotFound(f"Unknown instrument {inst!r}")
    tokens = reprocess_query.parse_reprocess_query(query)
    latest: dict[str, int] = {}
    with store.connection(db) as conn:
        for sid, lab in conn.execute(
                "SELECT id, lab_id FROM samples WHERE instrument_id=? ORDER BY injection_dt, id",
                (inst,)):
            latest[lab] = sid           # later injections win
    result = reprocess_query.resolve_query(tokens, list(latest))
    result["sample_ids"] = [latest[name] for name in result["matched"]]
    result["instrument"] = inst
    return result


@app.route("/api/reprocess", methods=["POST"])
def api_reprocess():
    """Queue reprocess jobs (``pipeline.request_reprocess``) by ``sample_ids``,
    or by ``{query, instrument}`` (a lab-ID selection must name its
    instrument). The recorded blank and corrections are kept (D5) unless
    ``use_current_blank``/``use_current_corrections``. Result-only samples
    are refused; an unknown id fails the whole request (404)."""
    _data, db = _hub()
    body = _json_object()
    # ``missing`` = Lab IDs the user asked for (e.g. inside a typed range) that
    # had no matching sample. Surface them in the persistent notification tray.
    raw_missing = body.get("missing") or []
    if not isinstance(raw_missing, list):
        return _error("missing must be a list of lab IDs")
    missing = [str(m) for m in raw_missing if str(m).strip()]
    try:
        if body.get("query") is not None:
            resolved = _resolve_lab_query(str(body.get("query") or ""), body.get("instrument"), db)
            ids = resolved["sample_ids"]
            missing += [m for m in resolved["missing"] if m not in missing]
        else:
            ids = _sample_ids(body.get("sample_ids"))
    except ValueError as exc:
        return _error(str(exc))
    if missing:
        preview = ", ".join(missing[:50]) + ("…" if len(missing) > 50 else "")
        notifications_mod.get_store().add(
            "warning",
            f"Re-process: {len(missing)} Lab ID(s) not found and skipped: {preview}",
        )
    if not ids:
        if missing:
            return jsonify({"status": "no-match", "missing": missing})
        return _error("No samples provided (sample_ids)")
    samples = [_sample_or_404(sid, db) for sid in ids]

    queued, job_ids, refused = [], [], []
    for s in samples:
        if not s["cdf_path"]:
            refused.append({"sample_id": s["id"], "error": "a result-only sample has no CDF to reprocess"})
            continue
        job_ids.append(pipeline.request_reprocess(
            s["id"], by=_who(), use_current_blank=bool(body.get("use_current_blank")),
            use_current_corrections=bool(body.get("use_current_corrections")),
            allow_short=body.get("allow_short") is True,
            use_current_full_run=body.get("use_current_full_run") is True, db=db))
        queued.append(s["id"])
    if queued:
        LOGGER.info("Reprocess of %d sample(s) requested by %s: %s", len(queued), _who(),
                    ", ".join(str(i) for i in queued[:50]))
        # v4.0 lane E: the batch is a task; its jobs are counted off the request path
        tid = tasks.REGISTRY.begin("reprocess", by=web_auth.current_name(), total=len(job_ids))
        tasks.REGISTRY.watch(tid, tasks.jobs_probe(job_ids, db))
    return jsonify({"status": "queued", "count": len(queued), "sample_ids": queued,
                    "job_ids": job_ids, "refused": refused})


# ── Live updates (v4.0; live.py, static/js/live.js) ──────────────────
@app.route("/api/live", methods=["GET"])
def api_live():
    """What changed since ``?since=<boot_id>:<seq>``: ``{cursor, reset,
    samples, instruments, agents, notifications_unread, hub}``. Answered from
    memory only (the event ring, ``hub_control``'s refresher cache, the
    in-memory notification store): never SQLite, and not activity
    (``_NON_ACTIVITY_PATHS``), so an open tab neither blocks the idle
    restart/deploy nor keeps its session alive."""
    resp = jsonify(live.poll(request.args.get("since"), agents=hub_control.live_agents,
                             hub=hub_control.live_hub, unread=live.notifications_unread,
                             tasks=_live_tasks, chemstation=cs_status.live_summary,
                             vetting=vetting.live_summary))
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _live_tasks() -> list:
    """v4.0 lane E: the running-now feed for the signed-in viewer (memory
    only; a download link only for its owner), titled with the GCs' names."""
    names = {a["instrument_id"]: a.get("name") for a in hub_control.live_agents()}
    return tasks.REGISTRY.snapshot(web_auth.current_name(), names=names)


# ── Persistent system-notification tray ──────────────────────────────
@app.route("/api/notifications", methods=["GET"])
def api_notifications():
    return jsonify(notifications_mod.get_store().list_all())


@app.route("/api/notifications/<notif_id>/dismiss", methods=["POST"])
def api_notifications_dismiss(notif_id: str):
    removed = notifications_mod.get_store().dismiss(notif_id)
    return jsonify({"status": "ok", "removed": removed})


@app.route("/api/notifications/dismiss-all", methods=["POST"])
def api_notifications_dismiss_all():
    count = notifications_mod.get_store().dismiss_all()
    return jsonify({"status": "ok", "removed": count})


# ===================================================================== #
#  API: Server restart
# ===================================================================== #

@app.route("/api/restart", methods=["POST"])
def api_restart():
    """Restart the server — installing the staged release when the updater
    has a newer healthy one. ``{"dry_run": true}`` only reports what a
    restart would do (the UI labels its button with it).

    Returns ``{"mode": "switch"|"restart", "tag": <tag or null>, "pid",
    "busy": [...], "blocked": [...]}``; the browser polls /healthz until
    ``pid`` changes. While background work runs (``hub_control.busy_reasons``:
    an admin job, a diagnostics build, a report ZIP, a QBench upload, running
    Worker jobs, an export append) it answers 409 ``{error, busy, blocked}``
    unless ``force: true``; a purge (``blocked``) is refused even with it.
    While a rollback request holds the restart (v9.0 lane V) it answers 409
    ``{error, reason: "rollback"}``, even with ``force``."""
    body = _json_object()
    if not body.get("dry_run"):
        refused = _rollback_holds_restart()     # v9.0 lane V: a rollback is waiting
        if refused is not None:
            return refused
    blocked = hub_control.blocking_reasons()
    busy = hub_control.busy_reasons(export_pass=False)
    if not body.get("dry_run"):
        if blocked:
            return jsonify({"error": "Restart is not possible now: " + "; ".join(blocked) + ".",
                            "busy": busy, "blocked": blocked}), 409
        if busy and body.get("force") is not True:
            return jsonify({"error": "The hub is busy: " + "; ".join(busy) + ". Restart anyway "
                                     "(force), or wait.", "busy": busy, "blocked": []}), 409
        if busy:
            LOGGER.warning("Restart forced by %s while: %s", _who(), "; ".join(busy))
    if body.get("dry_run"):
        with _restart_lock:
            if _restart_claimed:
                mode, tag = _restart_decision
            else:
                mode, tag = restart_policy.decide(paths.data_dir(), version.APP_VERSION)
    else:
        wait = restart_policy.manual_restart_wait(restart_policy.restart_mode(),
                                                  time.time() - _server_start_time)
        if wait is not None:
            # Each exit under the updater spends one of its few starts per
            # 15 minutes; a process that just came up doesn't need another.
            return jsonify({"error": f"The server just restarted, try again in {wait} s"}), 409
        with _restart_lock:     # a rollback may have claimed it since the check above
            refused = _rollback_holds_restart()
            if refused is not None:
                return refused
            mode, tag = request_restart(_who())
    return jsonify({"mode": mode, "tag": tag, "pid": os.getpid(), "busy": busy,
                    "blocked": blocked})


_update_check_lock = threading.Lock()
_update_check_last: dict = {"at": 0.0, "result": None}
_UPDATE_CHECK_COOLDOWN_S = 10.0


@app.route("/api/updates/check", methods=["POST"])
def api_updates_check():
    """v10.3: check whether a newer release is staged on ASAPSV1 or published on
    GitHub, and write a ``check-requested`` marker for the updater. Cooldown of
    10 s protects GitHub's unauthenticated rate limit while still re-reading
    local ``staged.json`` on every click."""
    now = time.time()
    data_dir = paths.data_dir()
    with _update_check_lock:
        cached = _update_check_last["result"]
        fresh = cached is not None and (now - _update_check_last["at"]) < _UPDATE_CHECK_COOLDOWN_S
    if fresh:
        out = dict(cached)
        out["staged"] = restart_update.staged_update(data_dir, version.APP_VERSION) if data_dir is not None else None
        out["update_available"] = bool(out["staged"] or (
            out.get("latest") and restart_update.is_upgrade(out["latest"], version.APP_VERSION)))
        return jsonify(out)
    out = restart_update.check_for_updates(
        data_dir, version.APP_VERSION, by=_who(), now=now,
        fetch_fn=lambda: restart_update.fetch_latest_release(
            user_agent=f"gc-hub/{version.APP_VERSION}"))
    with _update_check_lock:
        _update_check_last["at"] = now
        _update_check_last["result"] = dict(out)
    return jsonify(out)


@app.route("/api/server-status", methods=["GET"])
def api_server_status():
    """Return server uptime and idle info for the UI."""
    now = time.time()
    with _last_activity_lock:
        idle = now - _last_activity
    return jsonify({
        "uptime_seconds": round(now - _server_start_time),
        "idle_seconds": round(idle),
        "auto_restart_hour": AUTO_RESTART_HOUR,
        "auto_restart_idle_threshold": AUTO_RESTART_IDLE_SECONDS,
    })


# ===================================================================== #
#  API: Comparison Standards
# ===================================================================== #

@app.route("/api/comparison-standards", methods=["GET"])
def api_comparison_standards():
    try:
        conf = settings_mod.load_settings()
        comp_dir = Path(conf.get("comparison_defaults_dir", str(paths.standards_dir())))
        if not comp_dir.is_dir():
            return jsonify([])
        files = []
        for fp in sorted(comp_dir.iterdir()):
            if fp.suffix.lower() == ".cdf" and fp.is_file():
                files.append({
                    "name": fp.stem,
                    "path": str(fp),
                })
        return jsonify(files)
    except Exception as exc:
        return _route_failure(exc)


def _fixed_standards_dir() -> Path:
    """The one standards folder, fixed under the data folder."""
    return paths.standards_dir()


def _standard_file(name: str) -> Optional[Path]:
    """``<name>.CDF``/``.cdf`` in the standards folder, or None. Never outside it."""
    comp_dir = _fixed_standards_dir()
    for suffix in (".CDF", ".cdf"):
        p = comp_dir / f"{name}{suffix}"
        if p.is_file() and p.resolve().parent == comp_dir.resolve():
            return p
    return None


@app.route("/api/comparison-standards/<name>/trace", methods=["GET"])
def api_comparison_standard_trace(name: str):
    """v6.0.0 (read-only): a comparison standard's chromatogram, shaped like
    ``/api/samples/<id>/trace`` (``sample_id`` None, ``standard`` True and an
    empty ladder: the Samples page stacks it under the open sample, whose
    ladder labels the carbons). 400 for a name that can't be a standard's,
    404 for one that isn't in the standards folder."""
    problem = _standard_name_problem(name)
    if problem:
        return _error(problem)
    p = _standard_file(name)
    if p is None:
        return _error(f"Standard not found: {name}", 404)
    try:
        t, y = distill.gc_xy_from_cdf(p)
        return jsonify({"sample_id": None, "standard": True, "name": name, "x": t.tolist(), "y": y.tolist(),
                        "cal_times": [], "cal_carbons": []})
    except Exception as exc:
        return _route_failure(exc)


@app.route("/api/comparison-standard", methods=["POST"])
def api_add_comparison_standard():
    """Admin: make a stored sample's CDF (``sample_id``, its current
    revision's file) a comparison standard ``name``. Server paths are never
    accepted (``source_path`` is refused). v8.1: tagged with an instrument as
    it is added (``standards.register``): no ``instrument_id`` = the sample's
    own GC, an id = that GC (404 if unknown, nothing copied), ``null`` =
    untagged. ``{status, path, standard}`` (``standard`` as ``/api/standards``
    lists it); the same name again replaces the file and re-tags it."""
    body, err = _admin_json_body()
    if err:
        return err
    if not _check_admin(body):
        return _error("Incorrect password", 403)
    if body.get("source_path") is not None:
        return _error("source_path is not accepted: add a standard from a sample (sample_id)")
    name = str(body.get("name") or "").strip()
    problem = _standard_name_problem(name)
    if problem:
        return _error(problem)
    if body.get("sample_id") is None:
        return _error("sample_id and name are required")
    inst = body.get("instrument_id")
    if inst is not None and not isinstance(inst, str):
        return _error("instrument_id must be an instrument id or null")
    data, db = _hub()
    s = _sample_or_404(body["sample_id"], db)
    inst = s["instrument_id"] if "instrument_id" not in body else (inst or None)
    if inst is not None and store.instruments.get(inst, db=db) is None:
        return _error(f"Unknown instrument {inst!r}", 404)
    src = _revision_cdf(s, store.get_revision(s["id"], db=db) if s["current_revision"] else None,
                        data)
    try:
        comp_dir = _fixed_standards_dir()
        comp_dir.mkdir(parents=True, exist_ok=True)
        dest = comp_dir / f"{name}.CDF"
        shutil.copy2(str(src), str(dest))
        row = standards.register(comp_dir, dest, inst, db=db)
        LOGGER.info("Comparison standard %s added from sample %s (tagged %s) by %s", name, s["id"],
                    inst, _who())
        return jsonify({"status": "ok", "path": str(dest), "standard": row})
    except Exception as exc:
        return _route_failure(exc)


@app.route("/api/comparison-standard/<name>", methods=["DELETE"])
def api_delete_comparison_standard(name: str):
    """Admin (JSON body with the password): delete a standard from the
    standards folder, and its row from the standards list (v8.1.1;
    ``standards.forget``). A listed standard whose file is already gone
    (left behind by a delete or rename before v8.1.1) is taken off the list."""
    body, err = _admin_json_body()
    if err:
        return err
    if not _check_admin(body):
        return _error("Incorrect password", 403)
    problem = _standard_name_problem(name)
    if problem:
        return _error(problem)
    try:
        _data, db = _hub()
        comp_dir = _fixed_standards_dir()
        target = _standard_file(name)
        if target is None:
            gone = sum(standards.forget(comp_dir, comp_dir / f"{name}{sfx}", db=db)
                       for sfx in (".CDF", ".cdf"))
            if not gone:
                return _error(f"Standard not found: {name}", 404)
            LOGGER.info("Comparison standard %s (file already gone) removed by %s", name, _who())
            return jsonify({"status": "ok"})
        target.unlink()
        standards.forget(comp_dir, target, db=db)
        LOGGER.info("Comparison standard %s deleted by %s", name, _who())
        return jsonify({"status": "ok"})
    except Exception as exc:
        return _route_failure(exc)


@app.route("/api/comparison-standard/rename", methods=["POST"])
def api_rename_comparison_standard():
    """Admin: rename a standard within the standards folder."""
    body, err = _admin_json_body()
    if err:
        return err
    if not _check_admin(body):
        return _error("Incorrect password", 403)
    try:
        old_name = str(body.get("old_name") or "").strip()
        new_name = str(body.get("new_name") or "").strip()
        problem = _standard_name_problem(old_name) or _standard_name_problem(new_name)
        if problem:
            return _error(problem)
        old_path = _standard_file(old_name)
        if old_path is None:
            return _error(f"Standard not found: {old_name}", 404)
        new_path = old_path.parent / f"{new_name}{old_path.suffix}"
        if new_path.exists():
            return _error(f"A standard named {new_name} already exists", 409)
        _data, db = _hub()
        old_path.rename(new_path)
        # v8.1.1: its row (and GC tag) follows; never a "missing" old name
        standards.moved(old_path.parent, old_path, new_path, db=db)
        LOGGER.info("Comparison standard %s renamed to %s by %s", old_name, new_name, _who())
        return jsonify({"status": "ok", "path": str(new_path)})
    except Exception as exc:
        return _route_failure(exc)


# ===================================================================== #
#  API: Analysis
# ===================================================================== #

@app.route("/api/analysis", methods=["POST"])
def api_analysis():
    """Sample-vs-standard trend analysis for one sample (``sample_id``): the
    CDF of its current revision, labelled with that revision's calibration
    anchors. The same ``_report_content`` pass as every report export:
    returns the bullets (``items`` and their ``text``), the range ``windows``
    the UI draws, the counted ``spikes``, ``params_used`` and the generated
    ``conclusion``."""
    body = _json_object(force=True)
    standard_name = str(body.get("standard_name") or "").strip()
    if body.get("sample_id") is None:
        return _error("sample_id is required")
    if not standard_name:
        return _error("standard_name is required")
    _data, db = _hub()
    s = _sample_or_404(body["sample_id"], db)
    try:
        conf = settings_mod.load_settings()
        try:
            # Compare always has a standard: no_comparison is a report option only
            content = _report_content(s, dict(_report_request(body), no_comparison=False),
                                      conf, db)
        except ValueError as exc:
            return _error(str(exc), 404 if "not found" in str(exc) else 400)
        series = content["series"]
        t_list = series["t"].tolist()
        x_range = [float(series["t"][0]), content["params_used"]["x_max_min"]]
        cal_times, cal_carbons = content["ladder"]
        return jsonify({
            "sample_id": s["id"],
            "trend": {
                "sample_x": t_list,
                "sample_y": series["sample"].tolist(),
                "standard_x": t_list,
                "standard_y": series["standard"].tolist(),
                "x_range": x_range,
            },
            "diff": {"x": t_list, "y": series["diff"].tolist(), "x_range": x_range},
            "items": content["items"],
            "text": content["text"],
            "windows": content["windows"],
            "spikes": content["spikes"],
            "ranges": content["ranges"],
            "params_used": content["params_used"],
            "conclusion": content["conclusion_generated"],
            "standard_name": content["standard_name"],
            "cal_times": cal_times,
            "cal_carbons": cal_carbons,
        })
    except SampleNotFound:
        raise
    except Exception as exc:
        LOGGER.exception("Analysis failed")
        return _route_failure(exc)


def _standard_path(conf: dict, standard_name: str) -> Optional[Path]:
    if _standard_name_problem(standard_name):
        return None
    comp_dir = _standards_dir(conf)
    for cand in (comp_dir / f"{standard_name}.CDF", comp_dir / f"{standard_name}.cdf"):
        if cand.is_file():
            return cand
    return None


def _load_pair(sample_p: Path, std_path: Path):
    """``(t, y_sample, y_standard)`` with the standard on the sample's time axis."""
    t_sample, y_sample = distill.gc_xy_from_cdf(sample_p)
    t_std, y_std = distill.gc_xy_from_cdf(std_path)
    if len(t_sample) != len(t_std) or not np.allclose(t_sample, t_std, atol=1e-6):
        y_std = np.interp(t_sample, t_std, y_std)
    return t_sample, y_sample, y_std


@app.route("/api/best-fit", methods=["POST"])
def api_best_fit():
    """Full fuel-type best-fit classification for one sample (``sample_id``):
    label, score, per-standard ranking and mix breakdown (the Analysis tab),
    plus ``recorded``: the best fit its current revision reported."""
    body = _json_object(force=True)
    if body.get("sample_id") is None:
        return _error("sample_id is required")
    data, db = _hub()
    s = _sample_or_404(body["sample_id"], db)
    rev = store.get_revision(s["id"], db=db) if s["current_revision"] else None
    p = _revision_cdf(s, rev, data)
    recorded = {"best_fit": rev["best_fit"] if rev else None,
                "fit_score": rev["fit_score"] if rev else None,
                "revision": rev["revision"] if rev else None}
    try:
        if fuel_fit is None:
            return _error("fuel_fit module not available", 500)
        conf = settings_mod.load_settings()
        res = _classify_cdf(str(p), conf)
        if res is None:
            return jsonify({"label": "", "best_standard": "", "score": 0.0,
                            "ranking": [], "mix": None, "recorded": recorded})
        fp = _cache_fingerprints(conf)["bestfit_fp"]
        if fp is not None:
            store.sample_cache.put(s["id"], bestfit_fingerprint=fp, best_fit=res["label"],
                                   fit_score=float(res["score"]), db=db)
        return jsonify(dict(res, recorded=recorded))
    except Exception as exc:
        LOGGER.exception("Best-fit classification failed")
        return _route_failure(exc)


# ===================================================================== #
#  API: Export
# ===================================================================== #

@app.route("/api/export-lims", methods=["POST"])
def api_export_lims():
    """Export to LIMS by ``sample_ids``: for each sample that passes the gate
    (final, and not backfill unless released) ``pipeline.export_to_lims``
    writes a new revision (``export-lims``, the current values copied, never
    recomputed) and its export row in one transaction. Samples that fail the
    gate are refused and listed; 409 if none was exported. Any unknown id
    fails the whole request (404) before anything is written."""
    data, db = _hub()
    body = _json_object()
    try:
        ids = _sample_ids(body.get("sample_ids"))
    except ValueError as exc:
        return _error(str(exc))
    if not ids:
        return _error("No samples provided (sample_ids)")
    for sid in ids:
        _sample_or_404(sid, db)
    exported, refused = [], []
    for sid in ids:
        try:
            r = pipeline.export_to_lims(sid, by=_who(), db=db, data_dir=data,
                                        notifier=notifications_mod.get_store().add)
            exported.append({"sample_id": sid, "revision": r["revision"], "seq": r["seq"]})
        except pipeline.NotExportable as exc:
            refused.append({"sample_id": sid, "error": str(exc)})
    if exported:
        _wake_exports()
        LOGGER.info("Export to LIMS of %d sample(s) by %s: %s", len(exported), _who(),
                    ", ".join(str(e["sample_id"]) for e in exported[:50]))
    if refused:
        notifications_mod.get_store().add(
            "warning", f"Export to LIMS: {len(refused)} of {len(ids)} sample(s) refused — "
                       f"{refused[0]['error']}")
    return jsonify({"exported": exported, "refused": refused}), (200 if exported else 409)


#: The request fields a report is built from. ``bullets`` is deliberately not
#: one of them: bullets are always computed on the server.
_REPORT_PARAM_KEYS = ("quantile", "window", "sigma", "thresh_marginal", "thresh_moderate",
                      "thresh_significant", "x_max_min")


class ReportRequestError(ValueError):
    """A report request the hub refuses (v6: a conclusion over
    ``comments.CONCLUSION_MAX``); the routes answer 400 with its text."""


def _report_request(src: dict) -> dict:
    """The report fields of a request body, a ZIP item or a QBench queue item:
    the standard, the operator's trend parameters, thresholds and graph
    limit (top-level, or under ``params`` as a queue item captured them),
    the ranges (``None`` when absent: saved defaults; ``[]``: no ranges),
    the document name, overlay standards and an operator-edited conclusion.
    v8.1: ``no_comparison: true`` (exactly ``true``) asks for the sample's
    chromatogram alone; the standard, ranges, overlays and conclusion are
    then dropped. Anything else, a client ``bullets`` string included, is
    dropped. A conclusion longer than ``comments.CONCLUSION_MAX`` raises
    ``ReportRequestError`` (every report path comes through here)."""
    src = src or {}
    problem = comments_mod.conclusion_problem(src.get("conclusion"))
    if problem:
        raise ReportRequestError(problem)
    captured = src.get("params") if isinstance(src.get("params"), dict) else {}
    out = {
        "standard_name": str(src.get("standard_name") or "").strip(),
        "doc_name": str(src.get("doc_name") or src.get("sample_name") or "GC Analysis"),
        "conclusion": str(src.get("conclusion") or ""),
        "overlay_standards": list(src.get("overlay_standards") or []),
        "ranges": src.get("ranges") if isinstance(src.get("ranges"), list) else None,
        "no_comparison": src.get("no_comparison") is True,
    }
    if out["no_comparison"]:
        out.update(standard_name="", conclusion="", overlay_standards=[], ranges=[])
    for key in _REPORT_PARAM_KEYS:
        value = src.get(key, captured.get(key))
        if value is not None and value != "":
            out[key] = value
    return out


def _comments_for_report(sample_id: int, db) -> list[dict]:
    """The sample's report comments (``[{id, text, initials, created_at, t0,
    t1}]``, non-deleted, time order) — phase 4's ``comments.for_report``."""
    return [dict(c) for c in comments_mod.for_report(sample_id, db)]


def _reporter() -> tuple:
    """``(signed-in name, client address)`` of this request, for report_log
    (captured at enqueue time for QBench uploads, which run on a thread)."""
    return web_auth.current_name(), netctx.client_ip()


def _log_report(sample: dict, content: dict, params: dict, kind: str, pdf: bytes,
                who: tuple, db) -> None:
    """One ``report_log`` row (phase 4's ``comments.log_report``) for a report
    PDF: what was reported, with which parameters, ranges and comments. A
    failure is logged, never raised (the PDF has already been delivered or
    uploaded)."""
    import hashlib
    edited = bool(params.get("conclusion")) and \
        params["conclusion"].strip() != content["conclusion_generated"]
    try:
        # comments.log_report(sample_id, *, kind, revision, standard_name,
        # params, ranges, windows, bullets, bullets_text, conclusion,
        # conclusion_edited, comment_ids, pdf_sha256, author_initials,
        # author_ip, app_version, created_at, user_name, db) — phase 4
        # serialises; the initials are derived from the signed-in name.
        comments_mod.log_report(
            sample["id"],
            kind=kind,
            revision=sample.get("current_revision"),
            standard_name=content["standard_name"],
            params=content["params_used"],
            ranges=content["ranges"],
            windows=content["windows"],
            bullets=content["items"],
            bullets_text=content["text"],
            conclusion=(params.get("conclusion") or "").strip() or content["conclusion_generated"],
            conclusion_edited=edited,
            comment_ids=[c["id"] for c in content["comments"]],
            pdf_sha256=hashlib.sha256(pdf).hexdigest(),
            user_name=who[0],
            author_ip=who[1],
            app_version=version.APP_VERSION,
            db=db,
        )
    except TypeError:
        # A seam mismatch with comments.log_report: a bug, loudly.
        LOGGER.error("report_log seam mismatch: comments.log_report rejected the call "
                     "for sample %s (%s)", sample.get("id"), kind, exc_info=True)
    except Exception:
        LOGGER.exception("Could not write the report_log row for sample %s (%s)",
                         sample.get("id"), kind)


def _report_content(sample: dict, params: dict, conf: dict, db) -> dict:
    """The one analysis pass behind ``/api/analysis`` and every report export
    (direct, queue/ZIP, QBench): the sample's current-revision CDF against
    the standard, both detection channels, the ranges from
    ``resolve_report_ranges`` (an explicit ``[]`` is no ranges), the
    revision's calibration ladder, and the range-driven bullets.

    Returns ``{items, text, conclusion_generated, windows, params_used,
    comments, ranges, standard_name, ladder, spikes, series}`` (``series``:
    the arrays the charts draw). ``ValueError`` with a user-facing message on
    a missing standard or a bad parameter, ``SampleNotFound`` on a missing
    CDF. A request with ``no_comparison`` is ``_chromatogram_content``."""
    if params.get("no_comparison"):
        return _chromatogram_content(sample, params, conf, db)
    data = paths.data_dir()
    standard_name = str(params.get("standard_name") or "").strip()
    if not standard_name:
        raise ValueError("standard_name is required")
    std_path = _standard_path(conf, standard_name)
    if std_path is None:
        raise ValueError(f"Standard not found: {standard_name}")
    sample_p = _revision_cdf(sample, store.get_revision(sample["id"], db=db)
                             if sample["current_revision"] else None, data)
    params_used = analysis_core.report_params(params, conf)
    ranges = analysis_core.resolve_report_ranges(params.get("ranges"), conf)
    cal_times, cal_carbons = _revision_ladder(sample, conf, db, data)
    ladder = ([float(x) for x in cal_times], [int(x) for x in cal_carbons])

    t, y_sample, y_std = _load_pair(sample_p, std_path)
    out = analysis_core.analyze_report(t, y_sample, y_std, ranges=ranges, ladder=ladder,
                                       params=params_used, standard_name=standard_name)
    return {
        "items": out["items"],
        "text": out["text"],
        "conclusion_generated": out["conclusion"],
        "windows": out["windows"],
        "params_used": params_used,
        "comments": _comments_for_report(sample["id"], db),
        "ranges": ranges,
        "standard_name": standard_name,
        "ladder": ladder,
        "spikes": out["spikes"],
        "series": {"t": np.asarray(t, dtype=float), "sample": np.asarray(y_sample),
                   "standard": np.asarray(y_std), "diff": out["diff"],
                   "spike_diff": out["spike_diff"]},
    }


def _chromatogram_content(sample: dict, params: dict, conf: dict, db) -> dict:
    """``_report_content`` for a report with no comparison (v8.1): the
    chromatogram of the sample's current-revision CDF as Overview draws it
    (``/api/samples/<id>/trace``), the revision's ladder, the graph limit
    (``params_used``) and the comments; no standard, ranges, findings or
    conclusion. ``no_comparison`` marks it for the PDF."""
    data = paths.data_dir()
    sample_p = _revision_cdf(sample, store.get_revision(sample["id"], db=db)
                             if sample["current_revision"] else None, data)
    params_used = analysis_core.report_params(params, conf)
    cal_times, cal_carbons = _revision_ladder(sample, conf, db, data)
    t, y = distill.gc_xy_from_cdf(sample_p)
    return {
        "items": [],
        "text": "",
        "conclusion_generated": "",
        "windows": [],
        "params_used": params_used,
        "comments": _comments_for_report(sample["id"], db),
        "ranges": [],
        "standard_name": None,
        "ladder": ([float(x) for x in cal_times], [int(x) for x in cal_carbons]),
        "spikes": [],
        "series": {"t": np.asarray(t, dtype=float), "sample": np.asarray(y, dtype=float)},
        "no_comparison": True,
    }


def _build_report_pdf(sample: dict, params: dict, conf: dict, db) -> tuple[bytes, dict]:
    """``(pdf_bytes, content)`` for one sample: ``_report_content`` is the
    PDF's only analysis input; *params* supplies the presentation fields
    (``lab_id`` is always the sample's own)."""
    params = dict(params, lab_id=sample["lab_id"])
    content = _report_content(sample, params, conf, db)
    return _generate_analysis_report_pdf(params, content, content["comments"]), content


@app.route("/api/export-analysis-report", methods=["POST"])
def api_export_analysis_report():
    body = _json_object(force=True)
    if body.get("sample_id") is None:
        return _error("sample_id is required")
    _data, db = _hub()
    s = _sample_or_404(body["sample_id"], db)
    try:
        if go is None or pio is None:
            return _error("Plotly/kaleido not installed", 500)

        conf = settings_mod.load_settings()
        try:
            params = _report_request(body)
            report_bytes, content = _build_report_pdf(s, params, conf, db)
        except ValueError as exc:
            return _error(str(exc), 404 if "not found" in str(exc) else 400)
        _log_report(s, content, params, "download", report_bytes, _reporter(), db)
        LOGGER.info("Analysis report of sample %s downloaded by %s", s["id"], _who())

        doc_name = str(body.get("doc_name") or "analysis_report")
        filename = f"{_safe_filename(s['lab_id'])}_{_safe_filename(doc_name)}.pdf"

        return send_file(
            io.BytesIO(report_bytes),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=filename,
        )
    except SampleNotFound:
        raise
    except Exception as exc:
        LOGGER.exception("Analysis report generation failed")
        return _route_failure(exc)


@app.route("/api/export-analysis-reports-zip", methods=["POST"])
def api_export_analysis_reports_zip():
    """Start building analysis report PDFs (items by ``sample_id``) into one
    ZIP in the background: 202 ``{job}`` at once (one PDF takes seconds, and
    Cloudflare ends a request after 100 s). The page polls
    ``GET /api/export-analysis-reports-zip/<job_id>`` and then fetches
    ``.../<job_id>/download`` once. Unknown samples and missing standards are
    skipped; when every item is, the job fails saying so."""
    body = _json_object(force=True)
    items = body.get("items", [])
    if not items:
        return _error("items list is required")
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        return _error("items must be a list of objects")
    for n, item in enumerate(items, 1):
        try:
            _report_request(item)
        except ReportRequestError as exc:
            return _error(f"Item {n}: {exc}")
    _data, db = _hub()
    if go is None or pio is None:
        return _error("Plotly/kaleido not installed", 500)
    conf = settings_mod.load_settings()
    who = _reporter()           # captured here: the build runs outside the request

    def build(progress, out_path):
        written = skipped = 0
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for n, item in enumerate(items, 1):
                try:
                    s = _sample_or_404(item.get("sample_id"), db)
                    params = _report_request(item)
                    report_bytes, content = _build_report_pdf(s, params, conf, db)
                except (ValueError, TypeError, SampleNotFound) as exc:
                    LOGGER.warning("Skipping ZIP item: %s", exc)
                    skipped += 1
                    progress(done=n)
                    continue
                _log_report(s, content, params, "zip", report_bytes, who, db)
                doc_name = str(item.get("doc_name") or "analysis_report")
                filename = f"{_safe_filename(s['lab_id'])}_{_safe_filename(doc_name)}.pdf"
                zf.writestr(filename, report_bytes)
                written += 1
                progress(done=n)
        if not written:
            raise download_jobs.NothingToDownload(
                f"All {len(items)} report(s) were skipped (unknown sample, no CDF or "
                "standard not found); see the log")
        LOGGER.info("Analysis report ZIP (%d PDFs, %d skipped) built for %s", written, skipped,
                    who[0])
        return {"written": written, "skipped": skipped}

    try:
        job = REPORT_ZIPS.start("reports-zip", build, name="analysis_reports.zip",
                                owner=_zip_owner(), total=len(items))
    except download_jobs.Busy as exc:
        return _error(str(exc), 409)
    LOGGER.info("Analysis report ZIP of %d item(s) started by %s", len(items), _who())
    return _no_store(jsonify({"job": _zip_job(job)})), 202


def _zip_owner() -> str:
    """Who may see and fetch a report ZIP job: the signed-in name that started it."""
    return web_auth.current_name() or netctx.client_ip() or "unknown"


def _zip_job(job: dict) -> dict:
    """A report ZIP job as the page sees it, with its download link once done."""
    out = dict(job)
    out["download"] = (f"/api/export-analysis-reports-zip/{job['id']}/download"
                       if job["state"] == "done" else None)
    return out


def _no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/export-analysis-reports-zip/<job_id>", methods=["GET"])
def api_export_analysis_reports_zip_status(job_id):
    """The report ZIP job (``{job}``): state, ``done``/``total``, ``result``
    (``{written, skipped}``), ``error``, and ``download`` once it is done.
    404 for an unknown or expired job, or one somebody else started."""
    job = REPORT_ZIPS.status(job_id, _zip_owner())
    if job is None:
        return _error("Unknown or expired report ZIP; export it again", 404)
    return _no_store(jsonify({"job": _zip_job(job)}))


@app.route("/api/export-analysis-reports-zip/<job_id>/download", methods=["GET"])
def api_export_analysis_reports_zip_download(job_id):
    """Stream a finished report ZIP once, then delete it."""
    d = REPORT_ZIPS.claim(job_id, _zip_owner())
    if d is None:
        return _error("Unknown, unfinished or already downloaded report ZIP", 404)
    try:
        fh = open(d["path"], "rb")
    except OSError:
        REPORT_ZIPS.finished_streaming(d)
        return _error("The report ZIP is gone; export it again", 404)
    closed = []

    def done():
        if not closed:
            closed.append(True)
            fh.close()
            REPORT_ZIPS.finished_streaming(d)

    def stream():
        try:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                yield chunk
        finally:
            done()

    resp = Response(stream(), mimetype="application/zip", direct_passthrough=True, headers={
        "Content-Disposition": f'attachment; filename="{d["name"]}"',
        "Content-Length": str(d["size"])})
    resp.call_on_close(done)
    return _no_store(resp)


# ===================================================================== #
#  API: QBench Upload
# ===================================================================== #

_QBENCH_CREDS_FILE = r"\\ASAPServer\Labsharedrive\ASAP Lab Results\qbenchlogin.txt"


def _qbench_login_file() -> str:
    """The saved QBench web sign-in (username on line 1, password on line 2):
    ``QBENCH_LOGIN_FILE`` when set (e.g. a local copy when the account the
    hub runs as can't reach the share), else the share's file."""
    return os.environ.get("QBENCH_LOGIN_FILE") or _QBENCH_CREDS_FILE


def _read_qbench_credentials(log: bool = True) -> tuple[str, str, Optional[str]]:
    """``(username, password, problem)``: *problem* is None when the saved
    sign-in file was read, else one plain sentence saying why not
    (can't be read and the OS's reason, empty, a line missing)."""
    path = _qbench_login_file()
    reader = getattr(qbench_pdf_uploader, "read_credentials_file", None)
    if reader is None:
        return "", "", "The QBench uploader is not available on the hub."
    try:
        u, p = reader(path)
        return u, p, None
    except Exception as exc:    # CredentialsFileError: the message is the sentence
        if log:
            LOGGER.warning("QBench sign-in file: %s", exc)
        return "", "", _one_line(str(exc)) or f"Can't read the saved QBench sign-in file {path}."


def _load_qbench_credentials() -> tuple[str, str]:
    """Load QBench username/password from the shared credentials file."""
    u, p, _problem = _read_qbench_credentials()
    return u, p


def _save_qbench_credentials(username: str, password: str) -> bool:
    """Persist credentials back to the shared file (called on first successful
    upload). True when written (v8.4.0: a failed write is tried again after
    the next success, never counted as saved)."""
    path = _qbench_login_file()
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"{username}\n{password}\n")
        LOGGER.info("QBench credentials saved to %s", path)
        return True
    except Exception as exc:
        LOGGER.warning("Could not save QBench credentials to %s: %s", path, exc)
        return False


def _one_line(text, limit: int = 240) -> str:
    """One plain line for the report queue: the first non-empty line,
    spaces collapsed, at most *limit* characters (never a stack trace)."""
    for raw in str(text or "").splitlines():
        line = " ".join(raw.split())
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


def _uploader_failure() -> str:
    """Why the uploader's last attach on this thread returned False."""
    fn = getattr(qbench_pdf_uploader, "last_failure", None)
    try:
        reason = fn() if fn else ""
    except Exception:  # noqa: BLE001 - a reason is a nicety, never a crash
        reason = ""
    return _one_line(reason) or "The uploader gave no reason (see app.log)."


def _str_field(body: dict, key: str) -> str:
    v = body.get(key)
    return v.strip() if isinstance(v, str) else ""


@app.route("/api/qbench-credentials", methods=["GET"])
def api_qbench_credentials():
    """Return saved QBench credentials (auto-fill the upload modal), and
    ``problem``: why the saved sign-in can't be used (None when it can)."""
    u, p, problem = _read_qbench_credentials(log=False)
    return jsonify({"username": u, "has_password": bool(p), "problem": problem})


#: How long a new upload waits for the previous thread to end (stopping or
#: finishing) before saying it is still stopping.
_UPLOAD_STOPPING_WAIT_S = 20
_UPLOAD_FINISHED = ("done", "partial", "allfailed", "cancelled")


@app.route("/api/qbench-upload", methods=["POST"])
def api_qbench_upload():
    """Queue analysis-report uploads to QBench by ``sample_id``. The server
    resolves each sample's lab ID and CDF and builds the PDF itself (a
    client ``pdf_path``/``sample_path`` is ignored). Every sample must pass
    the export gate (final; backfill only once released), checked here and
    again just before its upload: any refusal refuses the whole request (409)
    and nothing is queued. A successful upload records ``qbench_revision``
    (the revision the PDF was built from) and ``qbench_uploaded_at``."""
    body = _json_object(force=True)
    data, db = _hub()
    new_queue, refused = [], []
    if not isinstance(body.get("queue") or [], list):
        return _error("queue must be a list of {sample_id, standard_name, ...}")
    for item in body.get("queue") or []:
        if not isinstance(item, dict):
            return _error("queue items must be objects {sample_id, standard_name, ...}")
        try:
            _report_request(item)
        except ReportRequestError as exc:
            return _error(f"{item.get('lab_id') or item.get('sample_id')}: {exc}")
        s = _sample_or_404(item.get("sample_id"), db)
        sid = s["id"]
        if not s["cdf_path"]:
            refused.append({"sample_id": sid, "lab_id": s["lab_id"],
                            "error": "a result-only sample has no CDF to build the report from"})
        elif not store.samples.is_gated(sid, db=db):
            refused.append({"sample_id": sid, "lab_id": s["lab_id"], "error": _gate_reason(s)})
        clean = {k: v for k, v in item.items()
                 if k not in ("pdf_path", "sample_path", "lab_id", "bullets")}
        name, ip = _reporter()
        new_queue.append(dict(clean, sample_id=sid, lab_id=s["lab_id"], _author_ip=ip,
                              _user_name=name))
    if not new_queue:
        return _error("queue is required (list of {sample_id, standard_name})")
    LOGGER.info("QBench upload of %d sample(s) requested by %s", len(new_queue), _who())
    if refused:
        return jsonify({"error": f"{len(refused)} sample(s) can't be uploaded to QBench",
                        "refused": refused}), 409
    if qbench_pdf_uploader is None:
        return _error("qbench_pdf_uploader module not available", 500)

    username = _str_field(body, "username")
    password = _str_field(body, "password")
    typed = bool(password)       # v8.4.0: only a typed sign-in is saved back to the share
    client_id = _str_field(body, "client_id") or None
    client_secret = _str_field(body, "client_secret") or None

    global _upload_thread, _upload_task_id, _upload_accepting, _upload_last_overall

    # ── If the upload thread is running and still taking items, APPEND ─
    # (checked and extended under the lock the thread decides to end under)
    appended_at = None
    with _upload_items_lock:
        if (_upload_thread is not None and _upload_thread.is_alive()
                and _upload_accepting and not _upload_stop.is_set()):
            appended_at = base_idx = len(_upload_items)
            _upload_items.extend(new_queue)
            for i, item in enumerate(new_queue):
                _upload_item_status.append({
                    "t": "item", "idx": base_idx + i,
                    "lab_id": item.get("lab_id", "?"), "sample_id": item["sample_id"],
                    "status": "waiting", "step": 0, "steps": 1, "msg": "Waiting",
                })
    if appended_at is not None:
        LOGGER.info("QBench upload: %d sample(s) added to the running upload", len(new_queue))
        _upload_new_items.set()  # wake the thread
        _upload_task_progress()  # v4.0 lane E: the task's total grows
        # Tell all SSE clients about the new items
        with _upload_items_lock:
            total = len(_upload_items)
        _publish_json(_upload_subscribers, _upload_sub_lock, {
            "t": "items_added", "base_idx": base_idx, "count": len(new_queue),
            "total": total,
            "items": [{"idx": base_idx + i, "lab_id": it.get("lab_id", "?"),
                       "sample_id": it["sample_id"]}
                      for i, it in enumerate(new_queue)],
        })
        return jsonify({"status": "appended", "count": len(new_queue),
                        "base_idx": base_idx, "total": total})

    # ── Fresh upload ──────────────────────────────────────────────────
    # A thread on its way out (finishing, or stopped) takes nothing new: let
    # it end, then start afresh (a retry right after Stop used to vanish).
    prev = _upload_thread
    if prev is not None and prev.is_alive():
        prev.join(timeout=_UPLOAD_STOPPING_WAIT_S)
        if prev.is_alive():
            return jsonify({"error": "The last QBench upload is still stopping. "
                                     "Try again in a few seconds.", "busy": True}), 409

    # The sign-in: typed, else the saved file, else the one this hub last
    # used (a retry after typing it once). Missing → say why, ask for it.
    if not username or not password:
        auto_u, auto_p, problem = _read_qbench_credentials()
        if not username:
            username = auto_u
        if not password and (not auto_u or auto_u == username):
            password = auto_p
        last_u, last_p = _upload_credentials.get("username"), _upload_credentials.get("password")
        if not password and last_p and (not username or username == last_u):
            username, password = last_u, last_p
        if not username or not password:
            why = problem or "The saved QBench sign-in has no password."
            if not why.endswith((".", "!", "?")):
                why += "."
            LOGGER.warning("QBench upload refused for %s: no sign-in (%s)", _who(), why)
            return jsonify({"error": f"{why} Enter the QBench password to upload.",
                            "need_password": True}), 400

    # The API key the uploader looks samples up with (the account's own store).
    if not (client_id and client_secret):
        try:
            qbench_secrets.get_client_id()
            qbench_secrets.get_client_secret()
        except Exception as exc:  # QBenchSecretMissing, or an unreadable store
            LOGGER.warning("QBench upload refused for %s: no QBench API key (%s)", _who(), exc)
            return jsonify({"error": "QBench API key not set: " + _one_line(str(exc), 400),
                            "api_key_missing": True}), 400

    # Another request may have started one meanwhile (two clicks at once).
    if _upload_thread is not None and _upload_thread is not prev and _upload_thread.is_alive():
        return jsonify({"error": "Another QBench upload just started. Add these again "
                                 "to join it.", "busy": True}), 409

    _upload_stop.clear()
    _creds_needed.clear()
    _creds_ready.clear()
    _upload_new_items.clear()
    with _creds_lock:
        _creds_new.clear()
    with _upload_items_lock:
        _upload_items.clear()
        _upload_item_status.clear()
        _upload_skipped.clear()
        _upload_items.extend(new_queue)
        for i, item in enumerate(new_queue):
            _upload_item_status.append({
                "t": "item", "idx": i,
                "lab_id": item.get("lab_id", "?"), "sample_id": item["sample_id"],
                "status": "waiting", "step": 0, "steps": 1, "msg": "Waiting",
            })
        _upload_accepting = True
        _upload_last_overall = None
    _upload_credentials.update({
        "username": username, "password": password,
        "client_id": client_id, "client_secret": client_secret,
        "typed": typed,
    })

    hub_data, hub_db = data, db
    item_revs: dict[int, Optional[int]] = {}   # queue index -> revision its PDF was built from
    item_reports: dict[int, tuple] = {}        # queue index -> what its PDF reported (report_log)

    def _uploaded(idx: int, item: dict) -> None:
        _record_qbench_upload(item.get("sample_id"), item_revs.get(idx), hub_db)
        if idx in item_reports:
            row, content, rparams, pdf = item_reports[idx]
            _log_report(row, content, rparams, "qbench", pdf,
                        (item.get("_user_name"), item.get("_author_ip")), hub_db)

    def _do_upload():
      global _upload_accepting, _upload_last_overall
      login_fail_count = 0
      # v8.4.0: one Chrome (so one QBench sign-in) for every report of the run
      session_cls = getattr(qbench_pdf_uploader, "Session", None)
      upload_session = session_cls(headless=True) if session_cls else None

      try:
        steps_per = getattr(qbench_pdf_uploader, "STEPS_PER_SAMPLE", 10)
        ok_count = 0
        fail_count = 0
        skip_count = 0
        # v8.4.0: only a typed sign-in is written back to qbenchlogin.txt (on the
        # ASAPServer share); one read from it is never rewritten unchanged
        _creds_saved = not _upload_credentials.get("typed")

        def _get_total():
            with _upload_items_lock:
                return len(_upload_items)

        def _emit_item(idx, lab_id, status, step=0, msg=""):
            msg = _one_line(msg)        # the sheet shows one plain line; app.log has the rest
            with _upload_items_lock:
                total = len(_upload_items)
                # the row's sample_id rides along: the queue matches rows by it
                sid = (_upload_item_status[idx].get("sample_id")
                       if idx < len(_upload_item_status) else None)
                evt = {
                    "t": "item", "idx": idx, "total": total, "sample_id": sid,
                    "lab_id": lab_id, "status": status,
                    "step": step, "steps": steps_per + 2, "msg": msg,
                }
                if idx < len(_upload_item_status):
                    _upload_item_status[idx] = evt
            _upload_task_progress()     # v4.0 lane E
            if status in ("failed", "error", "login_failed"):
                LOGGER.warning("QBench upload [%d/%d] %s (sample %s): %s: %s",
                               idx + 1, total, lab_id, sid, status, msg)
            elif status in ("ok", "skipped", "generating"):
                LOGGER.info("QBench upload [%d/%d] %s (sample %s): %s: %s",
                            idx + 1, total, lab_id, sid, status, msg)
            try:
                _publish_json(_upload_subscribers, _upload_sub_lock, evt)
            except Exception:
                LOGGER.exception("QBench upload: SSE publish failed")

        def _emit_overall(status, msg=""):
            global _upload_last_overall
            total = _get_total()
            evt = {"t": "overall", "status": status, "msg": _one_line(msg),
                   "ok": ok_count, "fail": fail_count, "total": total}
            if status in _UPLOAD_FINISHED:
                _upload_last_overall = evt
            LOGGER.info("QBench upload %s: %s (ok=%d fail=%d skip=%d)",
                        status, msg, ok_count, fail_count, skip_count)
            try:
                _publish_json(_upload_subscribers, _upload_sub_lock, evt)
            except Exception:
                LOGGER.exception("QBench upload: SSE publish failed")

        def _stopped_early(reason):
            """Every row not finished yet: failed with *reason* (never left
            'waiting', so the sheet can offer Retry)."""
            with _upload_items_lock:
                open_rows = [(i, r.get("lab_id", "?")) for i, r in enumerate(_upload_item_status)
                             if r.get("status") not in _UPLOAD_ENDED]
            for i, lid in open_rows:
                _emit_item(i, lid, "failed", msg=reason)
            return len(open_rows)

        with _upload_items_lock:
            total = len(_upload_items)
        LOGGER.info("QBench upload thread started: %d item(s)", total)

        _emit_overall("started", f"Uploading {total} item(s)")

        conf = settings_mod.load_settings()
        export_dir = Path(conf.get("export_folder", str(paths.default_export_dir())))
        export_dir.mkdir(parents=True, exist_ok=True)

        # Prime ChromeDriver once
        try:
            qbench_pdf_uploader.prime_chromedriver()
            _emit_overall("primed", "ChromeDriver ready")
        except Exception as exc:
            LOGGER.exception("QBench upload: ChromeDriver could not be prepared")
            _emit_overall("error", f"ChromeDriver failed: {exc}")

        processed_up_to = 0
        while True:
            with _upload_items_lock:
                total = len(_upload_items)

            if processed_up_to >= total:
                # Wait briefly for new items to be appended
                _upload_new_items.clear()
                _upload_new_items.wait(timeout=3)
                with _upload_items_lock:
                    total = len(_upload_items)
                    ending = processed_up_to >= total or _upload_stop.is_set()
                    if ending:
                        # decided under the lock POST appends under: from
                        # here on a POST starts a fresh run instead
                        _upload_accepting = False
                if ending:
                    break  # No new items arrived — done

            for idx in range(processed_up_to, total):
                if _upload_stop.is_set():
                    with _upload_items_lock:
                        _upload_accepting = False
                    _stopped_early("Not uploaded: the upload was stopped.")
                    _emit_overall("cancelled", "Upload cancelled")
                    return  # exit thread

                # ── Skip check ────────────────────────────────────────
                if idx in _upload_skipped:
                    with _upload_items_lock:
                        item = _upload_items[idx]
                    lab_id = item.get("lab_id", "?")
                    skip_count += 1
                    _emit_item(idx, lab_id, "skipped", msg="Skipped by user")
                    continue

                with _upload_items_lock:
                    item = _upload_items[idx]
                lab_id = str(item.get("lab_id") or "").strip()
                if not lab_id:
                    fail_count += 1
                    _emit_item(idx, "?", "error",
                               msg="This sample has no lab ID, so QBench can't be searched for it.")
                    continue

                pdf_path = ""
                sid = item.get("sample_id")

                # ── Step 0: Generate the report from the stored sample ─
                _emit_item(idx, lab_id, "generating", step=0, msg="Generating report...")
                # The gate again: the sample may have changed since it was queued.
                sample_row = store.samples.get(sid, db=hub_db)
                if sample_row is None or not store.samples.is_gated(sid, db=hub_db):
                    fail_count += 1
                    _emit_item(idx, lab_id, "error", msg="Not exportable: " + (
                        _gate_reason(sample_row) if sample_row else "sample no longer exists"))
                    continue
                rev_no = sample_row["current_revision"]
                item_revs[idx] = rev_no
                standard_name = str(item.get("standard_name") or "").strip()
                if not standard_name and item.get("no_comparison") is not True:
                    fail_count += 1
                    _emit_item(idx, lab_id, "error", msg="No comparison standard was chosen.")
                    continue
                try:
                    # The same report as the direct and ZIP exports: the
                    # item's captured trend parameters, thresholds, x-max
                    # and ranges (_report_request), one _report_content pass.
                    report_params = _report_request(item)
                    try:
                        report_bytes, content = _build_report_pdf(sample_row, report_params,
                                                                  conf, hub_db)
                    except ValueError as exc:
                        fail_count += 1
                        _emit_item(idx, lab_id, "error", msg=f"Report failed: {exc}")
                        continue
                    item_reports[idx] = (sample_row, content, report_params, report_bytes)
                    safe_id = _safe_filename(lab_id)
                    out_file = export_dir / f"{safe_id}_analysis.pdf"
                    out_file.write_bytes(report_bytes)
                    pdf_path = str(out_file)
                except Exception as exc:
                    fail_count += 1
                    LOGGER.exception("QBench upload: the report for %s (sample %s) failed",
                                     lab_id, sid)
                    reason = f"Report failed: {type(exc).__name__}: {_one_line(str(exc))}"
                    _emit_item(idx, lab_id, "error", msg=reason)
                    # Soft precheck: on very first item error, emit globally
                    if idx == 0:
                        _emit_overall("precheck_failed", f"First report failed ({lab_id}): {reason}")
                    continue

                _emit_item(idx, lab_id, "report_ok", step=1, msg="Report ready")

                # ── Steps 2+: Upload to QBench ────────────────────────
                _emit_item(idx, lab_id, "uploading", step=2, msg="Uploading to QBench...")
                _current_step = [2]
                username = _upload_credentials.get("username", "")
                password = _upload_credentials.get("password", "")
                client_id = _upload_credentials.get("client_id")
                client_secret = _upload_credentials.get("client_secret")

                def _step_cb(step_num, _idx=idx, _lid=lab_id):
                    _current_step[0] = 2 + step_num
                    _emit_item(_idx, _lid, "uploading", step=_current_step[0],
                               msg=f"Step {step_num + 1}/{steps_per}")

                def _progress_cb(msg, _idx=idx, _lid=lab_id):
                    _emit_item(_idx, _lid, "uploading", step=_current_step[0], msg=msg)

                def _attach_failed(exc, _lid=lab_id, _sid=sid):
                    """One line for an exception out of the uploader; the
                    traceback goes to app.log."""
                    LOGGER.error("QBench upload of %s (sample %s) raised", _lid, _sid,
                                 exc_info=exc)
                    return f"{type(exc).__name__}: {_one_line(str(exc)) or 'no detail'}"

                if _upload_stop.is_set():          # v8.4.0: Stop while its PDF was built
                    with _upload_items_lock:
                        _upload_accepting = False
                    _stopped_early("Not uploaded: the upload was stopped.")
                    _emit_overall("cancelled", "Upload cancelled")
                    return

                try:
                    result = qbench_pdf_uploader.attach_pdf_to_sample(
                        lab_id, pdf_path,
                        headless=True,
                        username=username or None,
                        password=password or None,
                        client_id=client_id,
                        client_secret=client_secret,
                        progress_callback=_progress_cb,
                        step_callback=_step_cb,
                        session=upload_session,
                    )
                    if result:
                        ok_count += 1
                        login_fail_count = 0
                        _uploaded(idx, item)
                        _emit_item(idx, lab_id, "ok", step=steps_per + 2, msg="Uploaded")
                        if not _creds_saved and username and password:
                            _creds_saved = _save_qbench_credentials(username, password)
                    else:
                        fail_count += 1
                        reason = _uploader_failure()
                        _emit_item(idx, lab_id, "failed", msg=reason)
                        # Soft precheck: first item failure
                        if idx == 0 and ok_count == 0:
                            _emit_overall("precheck_failed",
                                          f"First report failed ({lab_id}): {reason}")
                except qbench_pdf_uploader.LoginFailedError as login_exc:
                    # v8.4.0 (Ryan: three reports locked the QBench account): the
                    # first refused sign-in, on any report, waits for the password,
                    # and this report is tried once per password typed; a refused
                    # one is never tried again on the next report
                    while True:
                        login_fail_count += 1
                        LOGGER.warning("QBench upload: sign-in refused (#%d) for %s: %s",
                                       login_fail_count, lab_id, login_exc)
                        _emit_item(idx, lab_id, "login_failed",
                                   msg=f"Login failed: {login_exc}")
                        if idx == 0 and login_fail_count == 1:
                            _emit_overall("precheck_failed",
                                          f"Login failed on first sample: {login_exc}")
                        _emit_overall("credentials_needed",
                                      "Login failed — please re-enter your QBench credentials")
                        _creds_ready.clear()
                        _creds_needed.set()

                        LOGGER.info("QBench upload: waiting for new credentials from the operator")
                        got_creds = _creds_ready.wait(timeout=300)
                        _creds_needed.clear()

                        if _upload_stop.is_set():
                            with _upload_items_lock:
                                _upload_accepting = False
                            _stopped_early("Not uploaded: the upload was stopped.")
                            _emit_overall("cancelled", "Upload cancelled")
                            return

                        if not got_creds:
                            fail_count += 1
                            _emit_item(idx, lab_id, "failed",
                                       msg="Not uploaded: no QBench password was entered within 5 minutes.")
                            with _upload_items_lock:
                                _upload_accepting = False
                            fail_count += _stopped_early(
                                "Not uploaded: the upload ended waiting for the QBench password.")
                            _emit_overall("allfailed" if not ok_count else "partial",
                                          "Upload aborted: no credentials within 5 min")
                            return

                        with _creds_lock:
                            _upload_credentials["username"] = _creds_new.get("username", username)
                            _upload_credentials["password"] = _creds_new.get("password", password)
                        _creds_saved = False
                        _emit_overall("credentials_updated",
                                      "Credentials updated — retrying...")

                        _current_step[0] = 2
                        username = _upload_credentials["username"]
                        password = _upload_credentials["password"]
                        _emit_item(idx, lab_id, "uploading", step=2,
                                   msg="Retrying with new credentials...")
                        try:
                            result = qbench_pdf_uploader.attach_pdf_to_sample(
                                lab_id, pdf_path,
                                headless=True,
                                username=username or None,
                                password=password or None,
                                client_id=client_id,
                                client_secret=client_secret,
                                progress_callback=_progress_cb,
                                step_callback=_step_cb,
                                session=upload_session,
                            )
                        except qbench_pdf_uploader.LoginFailedError as retry_login:
                            login_exc = retry_login          # refused again: ask again
                            continue
                        except Exception as retry_exc:
                            fail_count += 1
                            _emit_item(idx, lab_id, "failed", msg=_attach_failed(retry_exc))
                            break
                        login_fail_count = 0
                        if result:
                            ok_count += 1
                            _uploaded(idx, item)
                            _emit_item(idx, lab_id, "ok",
                                       step=steps_per + 2, msg="Uploaded")
                            if not _creds_saved and username and password:
                                _creds_saved = _save_qbench_credentials(username, password)
                        else:
                            fail_count += 1
                            _emit_item(idx, lab_id, "failed",
                                       msg=_uploader_failure())
                        break
                except Exception as exc:
                    fail_count += 1
                    reason = _attach_failed(exc)
                    _emit_item(idx, lab_id, "failed", msg=reason)
                    # Soft precheck: first item error
                    if idx == 0 and ok_count == 0:
                        _emit_overall("precheck_failed",
                                      f"First report failed ({lab_id}): {reason}")

            processed_up_to = total

        # Final summary
        total = _get_total()
        done_count = ok_count + fail_count + skip_count
        if _upload_stop.is_set():
            fail_count += _stopped_early("Not uploaded: the upload was stopped.")
            _emit_overall("cancelled", "Upload cancelled")
        elif ok_count == done_count - skip_count and fail_count == 0:
            _emit_overall("done", f"All {ok_count} uploaded successfully"
                          + (f" ({skip_count} skipped)" if skip_count else ""))
        elif ok_count == 0 and fail_count > 0:
            _emit_overall("allfailed", f"All {fail_count} failed"
                          + (f" ({skip_count} skipped)" if skip_count else ""))
        else:
            _emit_overall("partial", f"{ok_count} OK, {fail_count} failed"
                          + (f", {skip_count} skipped" if skip_count else ""))

      except Exception as fatal:
        LOGGER.exception("QBench upload thread failed")
        reason = f"The upload stopped: {type(fatal).__name__}: {_one_line(str(fatal))}"
        with _upload_items_lock:
            _upload_accepting = False
        try:
            failed = _stopped_early(reason) if "_stopped_early" in locals() else 0
            ok_n = sum(1 for r in _upload_item_status if r.get("status") == "ok")
            evt = {"t": "overall", "status": "allfailed" if not ok_n else "partial",
                   "msg": _one_line(reason), "ok": ok_n, "fail": failed,
                   "total": _get_upload_total()}
            _upload_last_overall = evt
            _publish_json(_upload_subscribers, _upload_sub_lock, evt)
        except Exception:
            LOGGER.exception("QBench upload: could not report the failure")
      finally:
        if upload_session is not None:
            upload_session.close()          # the run's one browser goes with it

    def _run_upload():
        global _upload_accepting
        try:
            _do_upload()
        finally:
            with _upload_items_lock:
                _upload_accepting = False
            _upload_task_end()          # v4.0 lane E

    _upload_thread = threading.Thread(target=_run_upload, daemon=True)
    # v4.0 lane E: the upload is a task (alive: not started yet, or running)
    _upload_task_id = tasks.REGISTRY.begin(
        "qbench-upload", by=web_auth.current_name(), total=len(new_queue),
        alive=lambda t=_upload_thread: t.ident is None or t.is_alive())
    _upload_thread.start()
    return jsonify({"status": "started", "count": len(new_queue)})


@app.route("/api/qbench-upload/stream", methods=["GET"])
def api_qbench_upload_stream():
    # v6.0.0: the stream opens with a snapshot (the rows so far and, once the
    # run has ended, how it ended), so a client that connects late, or after
    # a short run already finished, never waits for events that were sent.
    return Response(
        stream_with_context(_sse_stream(_upload_subscribers, _upload_sub_lock,
                                        first=lambda: json.dumps(_upload_snapshot("snapshot")))),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.route("/api/qbench-upload-status", methods=["GET"])
def api_qbench_upload_status():
    """Return the current state of the upload queue (for modal re-open):
    ``active``, the rows (each with its ``sample_id`` and last ``msg``),
    ``skipped`` and, once the run has ended, ``overall`` (how it ended)."""
    return jsonify(_upload_snapshot())


def _upload_snapshot(t: Optional[str] = None) -> dict:
    with _upload_items_lock:
        # once the run has said how it ended it is over, even while the
        # thread is still tidying up (else a late client would wait forever)
        active = (_upload_thread is not None and _upload_thread.is_alive()
                  and _upload_last_overall is None)
        snap = {
            "active": active,
            "items": [dict(r) for r in _upload_item_status],
            "skipped": sorted(_upload_skipped),
            "overall": None if active else _upload_last_overall,
            # v8.4.0: the sign-in box shows only when the sign-in fails, so a
            # page opened while the run waits for the password must learn it
            "creds_needed": active and _creds_needed.is_set(),
        }
    if t:
        snap["t"] = t
    return snap


@app.route("/api/qbench-skip-item", methods=["POST"])
def api_qbench_skip_item():
    """Mark a specific queue item to be skipped."""
    body = _json_object(force=True)
    idx = body.get("idx")
    if idx is None:
        return _error("idx is required")
    # a queue position: a non-negative integer (a negative one would wrap
    # around the status list and mark the wrong item)
    if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < 10 ** 9:
        return _error("idx must be a queue position (a non-negative integer)")
    _upload_skipped.add(idx)
    # Update the item status immediately so the UI reflects it
    with _upload_items_lock:
        if idx < len(_upload_item_status):
            lab_id = _upload_item_status[idx].get("lab_id", "?")
            cur = _upload_item_status[idx].get("status", "waiting")
        else:
            lab_id = "?"
            cur = "waiting"
    # Only mark as skipped if not already done/failed
    if cur not in ("ok", "failed", "error"):
        evt = {
            "t": "item", "idx": idx, "total": _get_upload_total(),
            "lab_id": lab_id, "status": "skipped",
            "step": 0, "steps": 1, "msg": "Skipped by user",
        }
        with _upload_items_lock:
            if idx < len(_upload_item_status):
                evt["sample_id"] = _upload_item_status[idx].get("sample_id")
                _upload_item_status[idx] = evt
        _upload_task_progress()         # v4.0 lane E
        _publish_json(_upload_subscribers, _upload_sub_lock, evt)
    return jsonify({"status": "ok"})


def _get_upload_total() -> int:
    with _upload_items_lock:
        return len(_upload_items)


@app.route("/api/qbench-cancel", methods=["POST"])
def api_qbench_cancel():
    global _upload_accepting
    LOGGER.info("QBench upload stop requested by %s", _who())
    _upload_stop.set()
    with _upload_items_lock:
        _upload_accepting = False   # a stopping thread takes nothing new
    _creds_ready.set()  # unblock credential wait so the thread can exit
    _upload_new_items.set()  # unblock the "wait for new items" sleep
    if qbench_pdf_uploader is not None:
        try:
            qbench_pdf_uploader.cancel_upload()
        except Exception:
            LOGGER.exception("QBench upload: cancel_upload failed")
    if _upload_thread is not None and _upload_thread.is_alive():
        # the thread says how it ended (which reports were uploaded first)
        _publish_json(_upload_subscribers, _upload_sub_lock,
                      {"t": "overall", "status": "stopping", "msg": "Stopping the upload…",
                       "ok": 0, "fail": 0, "total": _get_upload_total()})
    else:
        _publish_json(_upload_subscribers, _upload_sub_lock,
                      {"t": "overall", "status": "cancelled", "msg": "Upload cancelled",
                       "ok": 0, "fail": 0, "total": 0})
    return jsonify({"status": "cancel_requested"})


@app.route("/api/qbench-update-credentials", methods=["POST"])
def api_qbench_update_credentials():
    """Receive new credentials from the user after a login failure pause."""
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return _error("Expected a JSON object with username and password")
    u, p = body.get("username"), body.get("password")
    if not isinstance(u, str) or not isinstance(p, str) or not u.strip() or not p.strip():
        return _error("Username and password are required")
    u, p = u.strip(), p.strip()
    with _creds_lock:
        _creds_new["username"] = u
        _creds_new["password"] = p
    _creds_ready.set()   # unblock the upload thread
    return jsonify({"status": "ok"})


# QBench *API* (OAuth client) credentials, entered from Settings. Distinct
# from the Selenium web login above (/api/qbench-credentials, qbenchlogin.txt).
# The secret is never returned, logged, or echoed: describe() carries only the
# last four characters of the client id.

def _token_failure_message(exc: Exception) -> str:
    """A reason for a failed token request that cannot contain the secret or
    the signed assertion: only the exception class and the HTTP status."""
    resp = getattr(exc, "response", None)
    status = getattr(resp, "status_code", None)
    if status is not None and 400 <= status < 500:
        return f"QBench rejected these credentials (HTTP {status})"
    if status is not None:
        return f"QBench could not check these credentials right now (HTTP {status})"
    if requests_exc is not None and isinstance(exc, requests_exc.Timeout):
        return "Could not reach QBench to check these credentials (timed out)"
    if requests_exc is not None and isinstance(exc, requests_exc.ConnectionError):
        return "Could not reach QBench to check these credentials (connection failed)"
    return f"QBench did not accept these credentials ({type(exc).__name__})"


@app.route("/api/qbench-api-credentials", methods=["GET"])
def api_qbench_api_credentials_get():
    return jsonify(qbench_secrets.describe())


@app.route("/api/qbench-api-credentials", methods=["POST"])
def api_qbench_api_credentials_post():
    """Test the submitted pair by requesting a token; save it only if QBench
    accepts it. Admin-gated."""
    body, err = _admin_json_body()
    if err:
        return err
    if not _check_admin(body):
        return _error("Incorrect password", 403)
    cid = body.get("client_id")
    sec = body.get("client_secret")
    cid = cid.strip() if isinstance(cid, str) else ""
    sec = sec.strip() if isinstance(sec, str) else ""
    if not cid or not sec:
        return _error("Client ID and Client Secret are both required", 400)
    if qbench_client is None:
        return _error("QBench client unavailable (jwt/requests not installed)", 500)
    try:
        # Bounded so a request thread is not held for a minute: short
        # (connect, read) timeout, its own rate limiter (never queued behind
        # an upload), and one token request (no clock-skew retry).
        probe = qbench_client.QBenchAPIClient(client_id=cid, client_secret=sec,
                                              timeout=(5, 10),  # (connect, read) s
                                              private_rate_limiter=True)
        probe.get_access_token(force=True, retry_skew=False)
    except Exception as exc:
        msg = _token_failure_message(exc)
        LOGGER.warning("QBench credential test failed: %s", msg)
        return _error(msg, 400)
    try:
        qbench_secrets.save_default(cid, sec)
    except Exception as exc:
        LOGGER.error("Could not save QBench API credentials: %s", type(exc).__name__)
        return _error(f"QBench accepted the credentials but saving them failed "
                      f"({type(exc).__name__}) at {qbench_secrets.describe()['store_path']}", 500)
    LOGGER.info("QBench API credentials updated by %s (client id ...%s)",
                _who(), cid[-4:])
    # QBenchAPIClient resolves the pair on construction and nothing holds a
    # long-lived client, so the next QBench call uses the new pair.
    return jsonify(qbench_secrets.describe())


# ===================================================================== #
#  API: Utility
# ===================================================================== #

# ===================================================================== #
#  Serve the SPA index
# ===================================================================== #

@app.route("/healthz")
def healthz():
    """Updater health contract (see coa-reviewer/RELEASING.md): 200 + status
    ok + version == tag. No auth, no outbound calls, not activity. Through
    the Cloudflare tunnel only ``{status, version, pid}``."""
    now = time.time()
    with _last_activity_lock:
        idle = now - _last_activity
        # Prune clients not seen in 5 minutes so _recent_clients doesn't grow
        # without bound over an uptime of weeks (scanners, monitors, anyone
        # who has since gone away).
        stale = [addr for addr, t in _recent_clients.items() if now - t >= 300]
        for addr in stale:
            del _recent_clients[addr]
        active = len(_recent_clients)
    if netctx.is_proxied():
        # Through Cloudflare (gc.asaplabs.net): no session count, idle time or
        # hub internals for the internet. The updater polls localhost.
        return jsonify({"status": "ok", "version": version.APP_VERSION, "pid": os.getpid()})
    try:
        # The updater's auto-switch waits for idle_seconds >= its minimum: any
        # background work (an import, a purge, a diagnostics build, a report
        # ZIP, a QBench upload, running jobs) is "not idle" (the cache: no SQLite).
        if hub_control.busy_reasons(cached=True, export_pass=False):
            idle = 0.0
    except Exception:
        LOGGER.exception("healthz: busy check failed (non-fatal)")
    body = {"status": "ok", "version": version.APP_VERSION, "pid": os.getpid(),
            "active_sessions": active, "idle_seconds": round(idle, 1)}
    try:   # extra, never part of the contract: the hub tray's numbers
        body["hub"] = hub_control.status_snapshot()
    except Exception:
        LOGGER.exception("healthz: hub status unavailable (non-fatal)")
    return jsonify(body)


def samples_page():
    """v5.0.0: the Samples page (``templates/samples.html``, lane S) at ``/``,
    ``/samples`` and ``/samples/<id>[/compare|/data]`` (``sample_links``);
    ``static/js/samples_router.js`` reads the view from the URL."""
    from flask import render_template
    return render_template("samples.html", app_version=version.APP_VERSION, nav="samples")


@app.route("/")
def index():
    """The Samples page (v5.0.0). The old user-menu links ``/?open=settings|help``
    go to the Settings and Help pages."""
    what = request.args.get("open")
    if what in ("settings", "help"):
        return redirect(f"/{what}")
    return samples_page()


@app.route("/samples")
def samples_list_page():
    return samples_page()


@app.route("/classic")
def classic_page():
    """v6.0.0: the classic main page is gone; an old bookmark lands on the
    Samples page (``/``) with its query (``?q=``, ``?sample=``) kept."""
    qs = request.query_string.decode("latin-1")
    return redirect("/" + (f"?{qs}" if qs else ""), code=302)


@app.route("/calibration")
def calibration_page():
    from flask import render_template
    try:
        return render_template("calibration.html", app_version=version.APP_VERSION, nav="instruments")
    except Exception:
        return (
            "<h1>Calibration</h1>"
            "<p>Place <code>calibration.html</code> in <code>templates/</code>.</p>"
        )


# ===================================================================== #
#  Startup
# ===================================================================== #

def _init_app() -> None:
    """Start the hub on a background thread (``_start_hub``) and the 3 AM
    auto-restart loop, so the server answers /healthz at once: the start-up
    may read the phase-1 corrections file on the share (seeding gc1), which
    can stall on an unreachable UNC path. Store routes answer 503 until the
    store exists."""
    threading.Thread(target=_start_hub, daemon=True, name="hub-start").start()
    threading.Thread(target=_auto_restart_loop, daemon=True, name="auto-restart").start()
    hub_control.start_refresher()   # /healthz's `hub` and /api/hub/status never read SQLite


def _start_hub() -> None:
    """``hub.start`` (store migrate, gc1 bootstrap, the pipeline Worker, the
    export flusher, the gc1 corrections seed, nightly backup and job prune),
    retried with backoff (``hub.start_with_retry``: 5 s doubling to 5 min,
    notified after repeated failures) so a locked or briefly unreachable
    store doesn't leave the hub down until someone restarts it. Meanwhile the
    app serves: /healthz answers, and ingest keeps accepting (samples queue).
    Then primes ``sample_cache``."""
    global _hub_runtime
    rt = hub.start_with_retry(
        lambda: hub.start(settings_mod.load_settings(), on_final=_on_sample_final),
        notifier=hub.default_notifier())
    if rt is None:
        return
    _hub_runtime = rt
    try:   # a pause that landed during the start-up; the paused notice
        hub_control.reconcile(rt)
    except Exception:
        LOGGER.exception("Could not apply the persisted processing pause")
    if not _stop_hub_registered.is_set():
        _stop_hub_registered.set()
        atexit.register(_stop_hub)
    _prime_sample_cache()


_stop_hub_registered = threading.Event()


def _stop_hub() -> None:
    """Stop the Worker, exporter and maintenance threads (best effort,
    idempotent: the switch watcher and the restart may both call it)."""
    global _hub_runtime
    rt = _hub_runtime
    if rt is not None:
        _hub_runtime = None
        try:
            rt.stop(timeout=5.0)
        except Exception:
            LOGGER.exception("Could not stop the hub cleanly")
    # v8.4.0: a QBench upload keeps one Chrome open for its whole run; a stop
    # or restart exits without the upload thread's own cleanup
    try:
        close_all = getattr(qbench_pdf_uploader, "close_all_sessions", None)
        if close_all is not None:
            close_all()
    except Exception:
        LOGGER.exception("Could not close the QBench upload's browser")


def _restart_hub() -> None:
    """Start the hub again after a restart that didn't happen (the respawn
    failed), on a background thread like at start-up."""
    if _hub_runtime is None and hub.running() is None:
        threading.Thread(target=_start_hub, daemon=True, name="hub-restart").start()


def _shutdown_for_stop() -> None:
    """hub_control's Stop: the updater's ``paused`` marker is written and
    ``restart_policy.request_stop()`` recorded, so stop the hub's threads
    and exit for good (a restart already under way cannot respawn either:
    ``should_respawn`` refuses after a stop)."""
    _claim_restart()
    LOGGER.warning("=== HUB STOPPED (hub tray / POST /api/admin/hub/stop): exiting without a "
                   "respawn; start it again with the updater's resume ===")
    _stop_hub()
    for h in logging.root.handlers:   # os._exit skips logging's atexit flush
        try:
            h.flush()
        except Exception:
            pass
    os._exit(0)


def _stop_busy() -> list:
    """The app's own reasons not to Stop now (hub_control adds the rest)."""
    with _upload_items_lock:
        pending = sum(1 for i, _ in enumerate(_upload_items) if i not in _upload_skipped)
    if _upload_thread is not None and _upload_thread.is_alive():
        return [f"a QBench upload is running ({pending} item(s) queued)"]
    if REPORT_ZIPS.running():
        return ["a report ZIP is being built"]
    if REPORT_ZIPS.busy():
        return ["a report ZIP is waiting to be downloaded"]
    return []


hub_control.configure(runtime=lambda: _hub_runtime, shutdown=_shutdown_for_stop,
                      started_at=_server_start_time, busy_extra=_stop_busy)
# No admin job starts once this process has claimed its restart (Restart &
# install waiting for the updater's answer, the 3 AM restart about to exit).
hub_admin.set_restart_claimed(lambda: _restart_claimed)


_restart_for_rollback = False   # the claim is held by a rollback request (rollback_api)


def _claim_restart_for_rollback() -> bool:
    """rollback_api's claim: the same single restart, remembered as a
    rollback's so Restart can say why it is refused (``api_restart``)."""
    global _restart_for_rollback
    with _restart_lock:
        if not _claim_restart():
            return False
        _restart_for_rollback = True
        return True


def _release_restart() -> None:
    """Give back a claimed restart that is not happening after all: a
    rollback the updater refused, or never answered (rollback_api)."""
    global _restart_claimed, _restart_for_rollback
    with _restart_lock:
        _restart_claimed = False
        _restart_for_rollback = False


def _rollback_holds_restart():
    """Restart's 409 while a rollback request holds the restart claim, else None."""
    with _restart_lock:
        if not (_restart_claimed and _restart_for_rollback):
            return None
    return jsonify({"error": "A rollback is waiting for the updater. Restart is possible again "
                             "once it has answered (Admin · Server, Roll back).",
                    "reason": "rollback"}), 409


# v9.0 lane V (spec D18): Admin · Server > Roll back. A request holds this
# process's one restart while the updater decides; when the updater takes it
# the hub's threads stop (as for Restart & install) and the updater kills us.
rollback_api.configure(claim_restart=_claim_restart_for_rollback, release_restart=_release_restart,
                       on_taken=_stop_hub, restart=_do_restart,
                       busy=lambda: hub_control.busy_reasons(export_pass=False),
                       blocked=hub_control.blocking_reasons)


def _wake_exports() -> None:
    """A ledger row was written outside the Worker: flush it now."""
    rt = _hub_runtime
    if rt is not None:
        rt.wake_exports()


def _on_sample_final(sample_id: int) -> None:
    """Worker hook: a sample became final; compute its flags/best-fit off
    the request path."""
    _schedule_cache_refresh([sample_id])


CACHE_PRIME_LIMIT = 2000


def _prime_sample_cache() -> None:
    """At start, queue the newest samples with no ``sample_cache`` row (or
    one from other rules) so the first list after a start is warm."""
    try:
        _data, db = _hub()
        fps = _cache_fingerprints(settings_mod.load_settings())
        with store.connection(db) as conn:
            ids = [r[0] for r in conn.execute(
                "SELECT s.id FROM samples s LEFT JOIN sample_cache c ON c.sample_id = s.id "
                "WHERE c.sample_id IS NULL OR c.rules_fingerprint IS NOT ? "
                "ORDER BY s.injection_dt DESC LIMIT ?", (fps["rules_fp"], CACHE_PRIME_LIMIT))]
        if ids:
            _schedule_cache_refresh(ids)
    except HubUnavailable:
        pass
    except Exception:
        LOGGER.exception("Could not prime sample_cache (non-fatal)")


if __name__ != "__main__":
    # Imported (in-process tests): start the background work as before.
    _init_app()


if __name__ == "__main__":
    # Port guard first, before any background work: Werkzeug sets
    # allow_reuse_address, so on Windows a second bind to a served port
    # succeeds silently and the duplicate runs forever serving nothing
    # (the 2026-07-31 incident) — while its watcher processes files alongside
    # the live instance. The wait also covers a just-respawned replacement
    # racing the old process's exit.
    if not supervisor.wait_until_free(GC_PORT, timeout=15.0):
        LOGGER.error("Port %d is still in use after 15s — cannot start. Exiting.", GC_PORT)
        _sys.exit(1)
    # Only now are we the serving process.
    _tidy_switch_files()
    _init_app()
    # debug=True would expose the Werkzeug interactive debugger — remote code
    # execution — on 0.0.0.0. Only an explicit --dev turns it on.
    app.run(host="0.0.0.0", port=GC_PORT, debug=ARGS.dev, threaded=True,
            use_reloader=False)  # reloader kills background threads on file changes
