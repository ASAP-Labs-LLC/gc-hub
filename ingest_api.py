"""The hub side of the agent HTTP contract (phase 2, 2B1; contracts §1).

Tokens
======

``mint_token(instrument_id)`` returns ``secrets.token_urlsafe(32)`` and
stores only its sha256 (``instruments.token_hash``) and
``token_issued_at``. One token per instrument: minting another revokes the
previous one. ``verify_token(token)`` looks the hash up and compares it
with ``hmac.compare_digest``; it returns the instrument row or ``None``.
"""
from __future__ import annotations

import hashlib
import hmac
import importlib.machinery
import importlib.util
import json
import logging
import re
import secrets
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from flask import Blueprint, Response, jsonify, request

import admin_auth
import distill
import live
import netctx
import paths
import pipeline
import store

log = logging.getLogger("ingest_api")


def _db(db):
    return db if db is not None else admin_auth.hub_db()


# ── tokens ──────────────────────────────────────────────────────────────────

def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class TokenExists(RuntimeError):
    """``mint_token(require_no_token=True)`` on an instrument that has a token."""


def new_token() -> str:
    return secrets.token_urlsafe(32)


def mint_token(instrument_id: str, *, db=None, token: Optional[str] = None,
               require_no_token: bool = False, by: Optional[str] = None) -> str:
    """Store ``token`` (default: a new one) as ``instrument_id``'s token,
    revoking any previous one. With ``require_no_token``, raise
    ``TokenExists`` instead if the instrument already has one (checked in the
    same transaction as the write)."""
    db = _db(db)
    token = token or new_token()
    with store.connection(db) as conn:
        with store.write_txn(conn):
            row = store.instruments.get(instrument_id, db=conn)
            if row is None:
                raise LookupError(f"unknown instrument {instrument_id!r}")
            if require_no_token and row.get("token_hash"):
                raise TokenExists(row.get("token_issued_at") or "")
            store.instruments.upsert({"id": instrument_id, "token_hash": token_hash(token),
                                      "token_issued_at": store.now_iso()}, db=conn)
            store.instrument_events.add(conn, instrument_id, "installer", by=by,
                                        detail={"replaced": bool(row.get("token_hash"))})
    log.warning("agent token minted for %s (any previous token is revoked)", instrument_id)
    live.publish("instrument", {"instrument_id": instrument_id})
    return token


def revoke_token(instrument_id: str, *, db=None, by: Optional[str] = None) -> None:
    """Remove the instrument's token: its agent is refused (401) until a new
    installer is downloaded."""
    with store.connection(_db(db)) as conn:
        with store.write_txn(conn):
            if store.instruments.get(instrument_id, db=conn) is None:
                raise LookupError(f"unknown instrument {instrument_id!r}")
            store.instruments.upsert({"id": instrument_id, "token_hash": None,
                                      "token_issued_at": None}, db=conn)
            store.instrument_events.add(conn, instrument_id, "token_revoked", by=by)
    log.warning("agent token revoked for %s", instrument_id)
    live.publish("instrument", {"instrument_id": instrument_id})


def verify_token(token: Any, *, db=None) -> Optional[dict]:
    """The instrument this token belongs to, or ``None``."""
    if not isinstance(token, str) or not token or len(token) > 512:
        return None
    digest = token_hash(token)
    with store.connection(_db(db)) as conn:
        row = conn.execute("SELECT * FROM instruments WHERE token_hash=?", (digest,)).fetchone()
    if row is None or not hmac.compare_digest(str(row["token_hash"]), digest):
        return None
    return dict(row)


def bearer_token(header: Optional[str]) -> Optional[str]:
    """The token from an ``Authorization: Bearer <token>`` header, or ``None``."""
    if not isinstance(header, str):
        return None
    parts = header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    tok = parts[1].strip()
    return tok or None


# ── the agent package ───────────────────────────────────────────────────────

AGENT_DIR = Path(__file__).resolve().parent / "agent"
_pkg_lock = threading.Lock()
_pkg_cache: dict = {}          # version -> (zip bytes, sha256)


def hub_version() -> str:
    import version
    return version.APP_VERSION


def _builder():
    src = AGENT_DIR / "build_package.py"
    loader = importlib.machinery.SourceFileLoader("gc_hub_agent_build_package", str(src))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def agent_package(version: Optional[str] = None) -> tuple:
    """``(zip bytes, sha256)`` of the agent package for ``version`` (default the
    hub's), built from ``agent/`` with ``agent/build_package.py`` once per
    version and process (the build is deterministic)."""
    version = version or hub_version()
    with _pkg_lock:
        hit = _pkg_cache.get(version)
        if hit is None:
            with tempfile.TemporaryDirectory(prefix="gc-agent-pkg-") as tmp:
                out = Path(tmp) / "agent-package.zip"
                sha = _builder().build(AGENT_DIR, version, out)
                data = out.read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:   # pragma: no cover - build is atomic
                raise RuntimeError("agent package sha mismatch after build")
            hit = _pkg_cache[version] = (data, sha)
            log.info("agent package %s built (%d bytes, sha256 %s)", version, len(data), sha)
        return hit


# ── the agents table ────────────────────────────────────────────────────────

AGENT_COMMANDS = ("restart", "pause", "resume", "retry-rejected", "adopt-mirror")
_AGENT_TIME = "%Y-%m-%dT%H:%M:%S"
SKEW_WARN_SECONDS = 120
_skew_warned: set = set()

# field -> accepted type; every field is optional and None is always allowed
_HEARTBEAT_FIELDS = {
    "version": str, "package_sha256": str, "state": str, "queue_size": int,
    "rejected_count": int, "last_file": str, "last_error": str, "host": str,
    "agent_time": str, "results_seq": int,
}
_MAX_TEXT = 2000
MAX_INT = 2 ** 63          # SQLite INTEGER range; counts and seqs are >= 0
# Contract §1's heartbeat states. Any other string is stored as "unknown"
# (not refused): a newer agent with a new state must keep heartbeating.
AGENT_STATES = ("sending", "idle", "paused", "hub-unreachable", "auth-error", "config-error")
UNKNOWN_STATE = "unknown"


def _heartbeat_values(body: Any) -> dict:
    """The heartbeat's fields, type-checked (``ValueError`` on bad input)."""
    if not isinstance(body, dict):
        raise ValueError("the heartbeat body must be a JSON object")
    out = {}
    for name, typ in _HEARTBEAT_FIELDS.items():
        v = body.get(name)
        if v is None:
            out[name] = None
            continue
        if typ is int and (isinstance(v, bool) or not isinstance(v, int)):
            raise ValueError(f"{name} must be an integer")
        if typ is int and not 0 <= v < MAX_INT:
            raise ValueError(f"{name} must be between 0 and 2**63 - 1")
        if typ is str and not isinstance(v, str):
            raise ValueError(f"{name} must be a string")
        out[name] = v[:_MAX_TEXT] if isinstance(v, str) else v
    if out["state"] is not None and out["state"] not in AGENT_STATES:
        out["state"] = UNKNOWN_STATE
    if out["agent_time"] is not None:
        try:
            datetime.strptime(out["agent_time"], _AGENT_TIME)
        except ValueError:
            raise ValueError("agent_time must be YYYY-MM-DDTHH:MM:SS") from None
    return out


def record_heartbeat(instrument_id: str, values: dict, *, db=None,
                     take_command: bool = True, publish: bool = True) -> Optional[str]:
    """Upsert the instrument's ``agents`` row from a heartbeat and take its
    pending command (delivered once: cleared in the same transaction). With
    ``take_command=False`` (a disabled instrument) the command stays queued.
    Then (unless ``publish=False``) the live agent snapshot is updated and an
    ``agent`` event published (``hub_control.note_agent``)."""
    cols = ["version", "package_sha256", "state", "queue_size", "rejected_count", "last_file",
            "last_error", "host", "agent_time", "results_seq"]
    seen = store.now_iso()
    with store.connection(_db(db)) as conn:
        with store.write_txn(conn):
            conn.execute(
                f"INSERT INTO agents(instrument_id, {', '.join(cols)}, last_seen) "
                f"VALUES (?, {', '.join('?' for _ in cols)}, ?) "
                f"ON CONFLICT(instrument_id) DO UPDATE SET "
                + ", ".join(f"{c}=excluded.{c}" for c in cols + ["last_seen"]),
                [instrument_id, *(values.get(c) for c in cols), seen])
            row = conn.execute("SELECT pending_command FROM agents WHERE instrument_id=?",
                               (instrument_id,)).fetchone()
            command = row["pending_command"] if row and take_command else None
            # the display name, so /api/live names a first check-in at once (lane E2 review)
            inst = conn.execute("SELECT name, enabled FROM instruments WHERE id=?",
                                (instrument_id,)).fetchone()
            if command is not None:
                conn.execute("UPDATE agents SET pending_command=NULL WHERE instrument_id=?",
                             (instrument_id,))
    if publish:
        _note_live_agent(instrument_id, values, seen,
                         name=inst["name"] if inst else None,
                         enabled=bool(inst["enabled"]) if inst and inst["enabled"] is not None else None)
    if command is not None and command not in AGENT_COMMANDS:
        log.warning("dropping unknown pending command %r for %s", command, instrument_id)
        return None
    return command


def _note_live_agent(instrument_id: str, values: dict, seen: str, *, name=None,
                     enabled=None) -> None:
    """The live agent snapshot and ``agent`` event (never breaks a heartbeat)."""
    try:
        import hub_control
        hub_control.note_agent(instrument_id, values, seen, name=name, enabled=enabled)
    except Exception:  # noqa: BLE001
        log.exception("heartbeat: live update failed")
        live.publish("agent", {"instrument_id": instrument_id})


def set_agent_command(instrument_id: str, command: str, *, db=None) -> None:
    """Queue ``command`` for the instrument's agent (the next heartbeat takes it)."""
    if command not in AGENT_COMMANDS:
        raise ValueError(f"unknown agent command {command!r}")
    with store.connection(_db(db)) as conn:
        with store.write_txn(conn):
            if store.instruments.get(instrument_id, db=conn) is None:
                raise LookupError(f"unknown instrument {instrument_id!r}")
            conn.execute("INSERT INTO agents(instrument_id, pending_command) VALUES (?, ?) "
                         "ON CONFLICT(instrument_id) DO UPDATE SET "
                         "pending_command=excluded.pending_command", (instrument_id, command))
    live.publish("agent", {"instrument_id": instrument_id})


def clock_skew_seconds(agent_time: Optional[str], last_seen: Optional[str]) -> Optional[float]:
    """The agent's clock minus the hub's LOCAL clock at that heartbeat (M4):
    ``agent_time`` is naive local, ``last_seen`` UTC, so ``last_seen`` is
    converted to hub local time first."""
    if not agent_time or not last_seen:
        return None
    try:
        agent = datetime.strptime(agent_time, _AGENT_TIME)
        seen = datetime.fromisoformat(last_seen)
    except ValueError:
        return None
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    hub_local = seen.astimezone().replace(tzinfo=None, microsecond=0)
    return (agent - hub_local).total_seconds()


def agents_status(*, db=None, now: Optional[float] = None) -> list:
    """Every instrument with its agent row (``None`` fields if it never
    reported), ``clock_skew_seconds``, the token's issue date, and ``live`` /
    ``last_seen_age_s`` by the one liveness rule (``live.agent_liveness``, on
    the hub's clock; v4.0 lane E)."""
    t = time.time() if now is None else now
    with store.connection(_db(db)) as conn:
        rows = conn.execute(
            "SELECT i.id AS instrument_id, i.name AS instrument_name, i.enabled, "
            "i.token_issued_at, a.version, a.package_sha256, a.state, a.queue_size, "
            "a.rejected_count, a.last_file, a.last_error, a.host, a.agent_time, a.last_seen, "
            "a.results_seq, a.pending_command "
            "FROM instruments i LEFT JOIN agents a ON a.instrument_id=i.id ORDER BY i.id").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["clock_skew_seconds"] = clock_skew_seconds(d["agent_time"], d["last_seen"])
        d["live"], d["last_seen_age_s"] = live.agent_liveness(d["last_seen"], t)
        out.append(d)
    return out


# ── the agent routes ────────────────────────────────────────────────────────

MAX_BODY = 25 * 1024 * 1024
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_CDF_MAGIC = (b"CDF\x01", b"CDF\x02", b"CDF\x05", b"\x89HDF\r\n\x1a\n")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_READ_CHUNK = 1024 * 1024

bp = Blueprint("ingest_api", __name__)


def _err(message: str, status: int):
    return jsonify({"error": message}), status


def _authenticate(*, enabled_only: bool = False):
    """``(instrument row, None)`` or ``(None, error response)``. With
    ``enabled_only``, a disabled instrument's token gets 403 (the agent holds)."""
    token = bearer_token(request.headers.get("Authorization"))
    if token is None:
        return None, _err("missing agent token (Authorization: Bearer)", 401)
    try:
        inst = verify_token(token)
    except admin_auth.NoStore:
        return None, _err("the hub has no data folder configured", 503)
    if inst is None:
        log.warning("refused agent request %s %s from %s: bad token", request.method,
                    request.path, netctx.client_ip())
        return None, _err("invalid agent token", 401)
    if enabled_only and not inst.get("enabled", 1):
        return None, _err(f"instrument {inst['id']} is disabled", 403)
    return inst, None


def _filename(raw: Optional[str]) -> Optional[str]:
    """``X-GC-Filename`` percent-decoded, reduced to a base name without
    control characters (the lab-ID fallback and ``source_name``)."""
    if not raw:
        return None
    name = urllib.parse.unquote(raw, errors="replace")
    name = re.split(r"[\\/]", name)[-1]
    name = _CONTROL.sub("", name).strip()[:255]
    return name or None


def _mtime(raw: Optional[str]):
    if raw is None or not raw.strip():
        return None
    return datetime.strptime(raw.strip(), _AGENT_TIME)     # ValueError -> 400


_PATH_RE = re.compile(r"""(?:[A-Za-z]:)?[\\/](?:[^\\/'"\s]+[\\/])*([^\\/'"\s]*)""")


def public_message(message: str) -> str:
    """``message`` with any server path reduced to its base name (M4)."""
    return _PATH_RE.sub(lambda m: m.group(1) or "", message)


def _read_body(limit: int) -> Optional[bytes]:
    """The request body, or ``None`` when it is larger than ``limit``."""
    chunks, size = [], 0
    stream = request.stream
    while True:
        chunk = stream.read(min(_READ_CHUNK, limit + 1 - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            return None
    return b"".join(chunks)


def _notifier():
    try:
        import notifications
        return notifications.get_store().add
    except Exception:  # noqa: BLE001 - a notification must never break ingest
        log.exception("ingest: notifications unavailable")
        return None


_notified_conflicts: set = set()


def _instrument_name(instrument_id: Optional[str]) -> str:
    if not instrument_id:
        return "another instrument"
    try:
        row = store.instruments.get(instrument_id, db=_db(None))
    except Exception:  # noqa: BLE001
        row = None
    return (row or {}).get("name") or instrument_id


def _run_header(raw: Optional[str]) -> Optional[int]:
    """``X-GC-Run`` (v9, contract §5): a decimal run id, else None. A garbled
    header is ignored, never a 400 (the file still matters)."""
    if not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw or len(raw) > 18 or not raw.isascii() or not raw.isdigit():
        return None
    return int(raw)


def _run_folder_header(raw: Optional[str]) -> Optional[str]:
    """``X-GC-Run-Folder`` (v9, lane A): the CDF's parent ``<data file>.D``
    folder, URL-quoted; its last path part without control characters, or None."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    name = urllib.parse.unquote(raw.strip(), errors="replace")
    name = _CONTROL.sub("", re.split(r"[\\/]", name)[-1]).strip()
    return name[:64] or None


@bp.route("/api/ingest", methods=["POST"])
def api_ingest():
    inst, err = _authenticate()
    if err:
        return err
    try:
        request.max_content_length = MAX_BODY       # Flask >= 3.1; the checks below also hold
    except Exception:  # noqa: BLE001
        pass
    length = request.content_length
    if length is not None and length > MAX_BODY:
        return _err(f"the file is larger than {MAX_BODY // (1024 * 1024)} MB", 413)
    sha = (request.headers.get("X-GC-SHA256") or "").strip().lower()
    if not _SHA_RE.match(sha):
        return _err("X-GC-SHA256 must be the body's sha256 as 64 hex digits", 400)
    try:
        mtime = _mtime(request.headers.get("X-GC-Mtime"))
    except ValueError:
        return _err("X-GC-Mtime must be local time as YYYY-MM-DDTHH:MM:SS", 400)
    filename = _filename(request.headers.get("X-GC-Filename"))
    body = _read_body(MAX_BODY)
    if body is None:
        return _err(f"the file is larger than {MAX_BODY // (1024 * 1024)} MB", 413)
    actual = hashlib.sha256(body).hexdigest()
    if not hmac.compare_digest(actual, sha):
        return _err(f"sha256 mismatch: the body is {actual}, the header says {sha}", 400)
    if not body.startswith(_CDF_MAGIC):
        return _err("not a CDF (NetCDF) file", 415)
    try:
        res = pipeline.submit(inst["id"], body, mtime=mtime, source_name=filename,
                              data_dir=paths.data_dir(), db=_db(None), notifier=_notifier(),
                              run_id=_run_header(request.headers.get("X-GC-Run")),
                              run_folder=_run_folder_header(request.headers.get("X-GC-Run-Folder")))
    except pipeline.UnknownInstrument as exc:
        return _err(str(exc), 401)
    except pipeline.InstrumentPaused as exc:       # an admin purge of it is running (v4.0)
        resp, code = _err(str(exc), 503)
        resp.headers["Retry-After"] = "60"           # the agent backs off 5 s doubling to 300 s
        return resp, code
    except pipeline.InstrumentDisabled as exc:     # before SubmitRejected (its base class)
        return _err(str(exc), 403)
    except pipeline.SubmitRejected as exc:
        log.warning("ingest: %s rejected %s: %s", inst["id"], filename, exc)
        return _err(public_message(str(exc)), 400)
    if res.outcome == "created":
        return jsonify({"sample_id": res.sample_id, "sha256": res.sha256,
                        "status": res.status}), 201
    if res.outcome == "duplicate":
        return jsonify({"sample_id": res.sample_id, "sha256": res.sha256, "duplicate": True}), 200
    if res.outcome == "conflict":
        _notify_conflict(inst, res, filename)
        return jsonify({"sha256": actual, "conflict_id": res.conflict_id}), 202
    if res.outcome == "cross_instrument":
        return _err(f"already received from {_instrument_name(res.instrument_id)}", 409)
    log.error("ingest: unexpected submit outcome %r", res.outcome)   # pragma: no cover
    return _err("unexpected ingest outcome", 500)


def _notify_conflict(inst: dict, res, filename: Optional[str]) -> None:
    """One notification per conflict id per process (a re-sent file doesn't repeat it)."""
    if res.conflict_id in _notified_conflicts:
        return
    _notified_conflicts.add(res.conflict_id)
    notify = _notifier()
    if notify is None:
        return
    try:
        notify("warning", f"{inst.get('name') or inst['id']}: {filename or 'a file'} has the same "
                          f"lab ID and injection time as sample {res.sample_id} but different "
                          f"content. It is held for review (conflict {res.conflict_id}).")
    except Exception:  # noqa: BLE001
        log.exception("ingest: conflict notification failed")


@bp.route("/api/agent/heartbeat", methods=["POST"])
def api_agent_heartbeat():
    inst, err = _authenticate()
    if err:
        return err
    admin_auth.limit_json_body()      # 64 KiB, chunked bodies included (a JSON 413)
    raw = request.get_data(cache=False)
    if len(raw) >= admin_auth.MAX_JSON_BODY:    # a chunked body stops at the cap
        return _err("the heartbeat is too large", 413)
    try:
        body = json.loads(raw or b"null")
        values = _heartbeat_values(body)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        return _err(f"bad heartbeat: {str(exc)[:200]}", 400)
    command = record_heartbeat(inst["id"], values, take_command=bool(inst.get("enabled", 1)))
    if "chemstation" in body:
        _record_chemstation(inst["id"], body.get("chemstation"), values["agent_time"])
    now = datetime.now()
    if values["agent_time"]:
        skew = (datetime.strptime(values["agent_time"], _AGENT_TIME)
                - now.replace(microsecond=0)).total_seconds()
        if abs(skew) > SKEW_WARN_SECONDS:
            if inst["id"] not in _skew_warned:
                _skew_warned.add(inst["id"])
                log.warning("agent %s clock is %+.0f s off the hub's local time", inst["id"], skew)
        else:
            _skew_warned.discard(inst["id"])
    try:
        pkg_sha = agent_package()[1]
    except Exception:  # noqa: BLE001 - a broken package must not stop heartbeats
        log.exception("agent package build failed")
        pkg_sha = ""
    if command:
        log.info("delivered command %r to agent %s", command, inst["id"])
    answer = {"command": command, "agent_package_sha256": pkg_sha,
              "server_time": now.strftime(_AGENT_TIME)}
    answer.update(_chemstation_answer(inst["id"]))
    return jsonify(answer)


def _record_chemstation(instrument_id: str, raw, agent_time=None) -> None:
    """v9: store the heartbeat's chemstation block (never breaks a heartbeat).
    v10.1.1: with its run status's age on the GC's own clock (``polled_age_s`` =
    agent_time − polled_at: the GC's clock skew cancels)."""
    try:
        import cs_status
        block = cs_status.clean_block(raw)
        if block is not None and block.get("stage"):
            block["polled_age_s"] = cs_status.polled_age_s(block, agent_time)
        cs_status.record_block(instrument_id, block)
    except Exception:  # noqa: BLE001
        log.exception("heartbeat: the chemstation block of %s was not recorded", instrument_id)


def _chemstation_answer(instrument_id: str) -> dict:
    """v9: ``cs_config`` and ``cs_sequence`` (both None if they can't be read:
    the agent then starts nothing)."""
    try:
        import cs_status
        return cs_status.heartbeat_answer(instrument_id)
    except Exception:  # noqa: BLE001
        log.exception("heartbeat: the chemstation answer for %s failed", instrument_id)
        return {"cs_config": None, "cs_sequence": None}


def _int_arg(name: str, default: int) -> int:
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    if len(raw) > 20:
        raise ValueError(name)
    value = int(raw)          # ValueError -> 400
    if not -MAX_INT <= value < MAX_INT:
        raise ValueError(name)
    return value


@bp.route("/api/agent/results", methods=["GET"])
def api_agent_results():
    inst, err = _authenticate(enabled_only=True)
    if err:
        return err
    try:
        after = _int_arg("after", 0)
        limit = _int_arg("limit", 500)
    except ValueError:
        return _err("after and limit must be integers", 400)
    if after < 0:
        return _err("after must be >= 0", 400)
    if limit < 1:
        return _err("limit must be >= 1", 400)
    limit = min(limit, 500)
    rows = store.export_rows.rows_after(inst["id"], after, limit + 1, db=_db(None))
    return jsonify({"header": list(distill.CSV_HEADER),
                    "rows": [{"seq": r["seq"], "line": r["line"]} for r in rows[:limit]],
                    "more": len(rows) > limit})


def _package_or_error():
    try:
        return agent_package(), None
    except Exception:  # noqa: BLE001
        log.exception("agent package build failed")
        return None, _err("the hub could not build the agent package", 503)


@bp.route("/api/agent/package", methods=["GET"])
def api_agent_package():
    _inst, err = _authenticate(enabled_only=True)
    if err:
        return err
    pkg, err = _package_or_error()
    if err:
        return err
    return jsonify({"version": hub_version(), "sha256": pkg[1]})


@bp.route("/api/agent/package.zip", methods=["GET"])
def api_agent_package_zip():
    _inst, err = _authenticate(enabled_only=True)
    if err:
        return err
    pkg, err = _package_or_error()
    if err:
        return err
    return Response(pkg[0], mimetype="application/zip", headers={
        "Content-Disposition": f'attachment; filename="gc-agent-{hub_version()}.zip"',
        "X-GC-SHA256": pkg[1]})


@bp.route("/api/agents", methods=["GET"])
def api_agents():
    """Every instrument's agent status (read-only; for the Instruments page)."""
    try:
        return jsonify({"agents": agents_status()})
    except admin_auth.NoStore:
        return jsonify({"agents": []})


# ── admin: installer download, hub URL, agent commands ──────────────────────

HUB_URL_KEY = admin_auth.HUB_URL_KEY


def _admin_body():
    """``(body, None)`` when the request is JSON and carries the admin
    password; else ``(None, error response)``. (The cross-site guard in
    app.py already covers these /api/ routes.) The body is capped at 64 KiB."""
    admin_auth.limit_json_body()
    if not request.is_json:
        return None, _err("Expected Content-Type: application/json", 415)
    body = admin_auth.get_json_object()
    if not isinstance(body, dict):
        return None, _err("Expected a JSON object", 400)
    try:
        ok = admin_auth.check_admin_body(body)
    except Exception:  # noqa: BLE001 - the gate never opens on an error
        log.exception("admin check failed")
        ok = False
    if not ok:
        return None, _err("Incorrect password", 403)
    return body, None


def configured_hub_url(*, db=None) -> Optional[str]:
    """The admin-set hub URL, or None (``admin_auth.configured_hub_url``)."""
    return admin_auth.configured_hub_url(db=_db(db))


def effective_hub_url(*, db=None) -> str:
    """What installers write: the admin-set hub URL, else
    https://gc.asaplabs.net (spec D5 rev 2: one hub address setting). Never
    derived from the request, so a page opened through the tunnel (or on
    localhost) can't put an address a GC PC can't use into an installer."""
    return admin_auth.effective_hub_url(db=_db(db))


def _valid_hub_url(url: str) -> bool:
    """A bare ``http(s)://host[:port]``, https unless the host is a LAN name
    or IP (``admin_auth.valid_hub_url``)."""
    return admin_auth.valid_hub_url(url) is not None


def lan_url(hub_url: str) -> Optional[str]:
    """The agents' fallback after a network/TLS error against ``hub_url``:
    ``http://<this machine's name>:<port>``, or None when ``hub_url`` already
    is a LAN address (the agent then has nothing to fall back to)."""
    import os
    import socket
    try:
        parts = urllib.parse.urlsplit(hub_url)
        if parts.scheme == "http" and admin_auth.is_lan_host(parts.hostname):
            return None
    except ValueError:
        pass
    try:
        port = int(os.environ.get("PORT") or os.environ.get("GC_PORT") or 5560)
    except ValueError:
        port = 5560
    try:
        name = (socket.gethostname() or "").strip().split(".")[0].lower()
    except OSError:
        name = ""
    if not name or not re.match(r"^[a-z0-9-]+$", name):
        return None
    url = f"http://{name}:{port}"
    return None if url == hub_url.rstrip("/") else url


def installer_zip(hub_url: str, token: str, package: tuple, version: str,
                  lan: Optional[str] = None) -> bytes:
    """The "Download installer" zip (contract §1): ``install.pyw``,
    ``launcher.pyw``, ``install.json`` ``{hub_url, token, lan_url}``,
    ``agent-package.zip`` and ``agent-package.json`` ``{version, sha256}``,
    at the zip root. The only place a token is ever written."""
    import io
    import zipfile
    data, sha = package
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("install.pyw", "launcher.pyw"):
            z.writestr(name, (AGENT_DIR / name).read_bytes())
        z.writestr("install.json", json.dumps({"hub_url": hub_url, "token": token,
                                               "lan_url": lan}, indent=2))
        z.writestr("agent-package.zip", data)
        z.writestr("agent-package.json", json.dumps({"version": version, "sha256": sha}, indent=2))
    return buf.getvalue()


@bp.route("/api/admin/instruments/<instrument_id>/installer", methods=["POST"])
def api_admin_installer(instrument_id):
    """Mint a new token for the instrument and return the installer zip. If it
    already has a token, the request must say ``confirm_revoke: true`` (the old
    token stops working); otherwise 409 and nothing changes."""
    body, err = _admin_body()
    if err:
        return err
    inst = store.instruments.get(instrument_id, db=_db(None))
    if inst is None:
        return _err(f"unknown instrument {instrument_id!r}", 404)
    hub_url = effective_hub_url()
    confirmed = body.get("confirm_revoke") is True
    needs_confirm = jsonify({
        "error": f"{inst.get('name') or instrument_id} already has an agent token (issued "
                 f"{inst.get('token_issued_at')}). A new installer revokes it: the agent using "
                 f"it stops until it gets the new one.",
        "needs_confirm": True, "hub_url": hub_url}), 409
    if inst.get("token_hash") and not confirmed:
        return needs_confirm
    pkg, err = _package_or_error()          # before minting: a failed build revokes nothing
    if err:
        return err
    token = new_token()                     # the zip is built before the hash is stored
    data = installer_zip(hub_url, token, pkg, hub_version(), lan_url(hub_url))
    try:
        mint_token(instrument_id, token=token, require_no_token=not confirmed, by=_actor())
    except TokenExists:                     # minted by someone else meanwhile
        return needs_confirm
    except LookupError:
        return _err(f"unknown instrument {instrument_id!r}", 404)
    log.warning("agent installer downloaded for %s by %s (hub_url %s)", instrument_id,
                _actor(), hub_url)
    return Response(data, mimetype="application/zip", headers={
        "Content-Disposition": f'attachment; filename="gc-agent-installer-{instrument_id}.zip"',
        "Cache-Control": "no-store", "X-GC-Hub-URL": hub_url})


@bp.route("/api/admin/instruments/<instrument_id>/revoke-token", methods=["POST"])
def api_admin_revoke_token(instrument_id):
    """Revoke the instrument's agent token (its agent gets 401 and holds)."""
    _body, err = _admin_body()
    if err:
        return err
    try:
        revoke_token(instrument_id, by=_actor())
    except LookupError as exc:
        return _err(str(exc), 404)
    log.warning("agent token of %s revoked by %s", instrument_id, _actor())
    return jsonify({"ok": True})


@bp.route("/api/admin/hub-url", methods=["POST"])
def api_admin_hub_url():
    """Set (or, with an empty value, clear) the hub URL written into installers."""
    body, err = _admin_body()
    if err:
        return err
    url = body.get("hub_url")
    if url is None or (isinstance(url, str) and not url.strip()):
        store.settings_kv.delete(HUB_URL_KEY, db=_db(None))
        log.warning("hub URL cleared by %s (now %s)", _actor(), admin_auth.DEFAULT_HUB_URL)
        return jsonify({"hub_url": None, "effective": admin_auth.DEFAULT_HUB_URL})
    good = admin_auth.valid_hub_url(url)
    if good is None:
        return _err("hub_url must be a bare https:// address such as https://gc.asaplabs.net "
                    "(http:// only for a lab-network name or IP, e.g. http://asapsv1:5560)", 400)
    store.settings_kv.set(HUB_URL_KEY, good, db=_db(None))
    log.warning("hub URL set to %s by %s", good, _actor())
    return jsonify({"hub_url": good, "effective": good})


def _actor() -> str:
    import web_auth
    return web_auth.actor()


@bp.route("/api/admin/instruments/<instrument_id>/agent-command", methods=["POST"])
def api_admin_agent_command(instrument_id):
    body, err = _admin_body()
    if err:
        return err
    command = body.get("command")
    if command not in AGENT_COMMANDS:
        return _err(f"command must be one of {', '.join(AGENT_COMMANDS)}", 400)
    try:
        set_agent_command(instrument_id, command)
    except LookupError as exc:
        return _err(str(exc), 404)
    log.info("agent command %r queued for %s by %s", command, instrument_id, _actor())
    return jsonify({"ok": True, "command": command})
