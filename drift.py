"""drift.py: blank cleanliness and QC drift series per GC (v10.4).

Reads recent ``final`` blank runs (with peak intensity outside the solvent
window against ``settings.json``'s ``blank_max_intensity_pa``) and recent
judged QC verdicts (``pass`` / ``fail``) with the worst signed ``% of
half-band`` cut per verdict.

Stdlib + SQLite via ``store`` / ``cs_store`` at import time; never imports
``app``. Reading a blank CDF lazily imports ``distill`` and caches the peak
height in memory by ``(sha256 | path, mtime_ns, size)``.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
from pathlib import Path
from typing import Any, Optional

import admin_auth
import cs_status
import cs_store
import paths
import store

log = logging.getLogger("drift")

DEFAULT_BLANK_MAX_PA = 200.0
_BLANK_NAME = re.compile(
    r"^(?:\[b\]\s*)?(?:blank[\s_\-]*\d*|\(\s*blank[\s_\-]*\d*\s*\))$", re.IGNORECASE
)
_PEAK_CACHE_MAX = 2048
_peak_lock = threading.Lock()
_peak_cache: dict[tuple, Optional[float]] = {}


def reset_cache() -> None:
    """Tests only."""
    with _peak_lock:
        _peak_cache.clear()


def _is_blank_name(name: Optional[str]) -> bool:
    return bool(_BLANK_NAME.match((name or "").strip()))


def _finite_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _candidate_data_dirs(db: Any) -> list[Path]:
    out: list[Path] = []
    d = paths.data_dir()
    if d is not None:
        out.append(d)
    if isinstance(db, (str, os.PathLike)):
        p = Path(db).resolve().parent
        if p not in out:
            out.append(p)
    return out


def _blank_threshold_pa(db: Any) -> float:
    for base in _candidate_data_dirs(db):
        cfg = base / "settings.json"
        if not cfg.is_file():
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and "blank_max_intensity_pa" in data:
            try:
                v = float(data["blank_max_intensity_pa"])
                if math.isfinite(v) and v > 0:
                    return v
            except (TypeError, ValueError):
                pass
        break
    return DEFAULT_BLANK_MAX_PA


def _peak_from_notes(notes_text: Any) -> Optional[float]:
    if not notes_text:
        return None
    try:
        notes = json.loads(notes_text) if isinstance(notes_text, str) else notes_text
    except ValueError:
        return None
    if not isinstance(notes, dict):
        return None
    val = _finite_float(notes.get("max_intensity_pa"))
    return round(val, 1) if val is not None else None


def _resolve_cdf(cdf_rel: Optional[str], db: Any) -> Optional[Path]:
    if not cdf_rel:
        return None
    p = Path(cdf_rel)
    if p.is_absolute():
        return p if p.is_file() else None
    for base in _candidate_data_dirs(db):
        cand = base / p
        if cand.is_file():
            return cand
    return None


def _peak_from_cdf(cdf_rel: Optional[str], cdf_sha256: Optional[str], db: Any) -> Optional[float]:
    full = _resolve_cdf(cdf_rel, db)
    if full is None:
        return None
    try:
        st = full.stat()
    except OSError:
        return None
    key = (cdf_sha256 or str(full), st.st_mtime_ns, st.st_size)
    with _peak_lock:
        if key in _peak_cache:
            return _peak_cache[key]
    val: Optional[float] = None
    try:
        import distill  # lazy: pulls numpy/netCDF4 only when measuring a real CDF

        t, y = distill._read_cdf(full)
        if t.size == y.size:
            raw = distill._peak_height_outside_solvent(t, y)
            f = _finite_float(raw)
            val = round(f, 1) if f is not None else None
    except Exception as exc:  # noqa: BLE001
        log.debug("drift: could not measure blank peak height for %s: %s", full.name, exc)
        return None
    with _peak_lock:
        if len(_peak_cache) >= _PEAK_CACHE_MAX:
            _peak_cache.pop(next(iter(_peak_cache)))
        _peak_cache[key] = val
    return val


def _worst_cut(cuts: Any) -> tuple[Optional[float], Optional[str]]:
    worst_pct: Optional[float] = None
    worst_test: Optional[str] = None
    if not isinstance(cuts, list):
        return None, None
    for cut in cuts:
        if not isinstance(cut, dict):
            continue
        val = _finite_float(cut.get("value"))
        low = _finite_float(cut.get("low"))
        high = _finite_float(cut.get("high"))
        if val is None or low is None or high is None:
            continue
        half = (high - low) / 2.0
        if half <= 0.0:
            continue
        mid = (low + high) / 2.0
        pct = round(((val - mid) / half) * 100.0, 1)
        if pct == 0.0:
            pct = 0.0
        if worst_pct is None or abs(pct) > abs(worst_pct):
            worst_pct = pct
            worst_test = cut.get("test") if isinstance(cut.get("test"), str) else None
    return worst_pct, worst_test


def instrument_drift(
    iid: str, *, db: store.Db = None, blank_limit: int = 20, qc_limit: int = 15
) -> dict:
    """Blank cleanliness and judged QC half-band drift for instrument ``iid``."""
    db = db if db is not None else admin_auth.hub_db()
    b_lim = max(0, min(int(blank_limit), 200))
    q_lim = max(0, min(int(qc_limit), 200))

    blank_rows: list[dict] = []
    verdict_rows: list[dict] = []
    with store.connection(db) as conn:
        if store.instruments.get(iid, db=conn) is None:
            raise cs_status.NotFound(f"unknown instrument {iid!r}")
        if b_lim > 0:
            sql = (
                "SELECT s.id, s.lab_id, s.injection_dt, s.is_blank, s.cdf_path, "
                "s.cdf_sha256, r.notes "
                "FROM samples s "
                "LEFT JOIN sample_results r "
                "  ON r.sample_id = s.id AND r.revision = s.current_revision "
                "WHERE s.instrument_id = ? AND s.status = 'final' "
                "  AND (s.is_blank = 1 OR LOWER(s.lab_id) LIKE '%blank%') "
                "ORDER BY s.injection_dt DESC, s.id DESC"
            )
            for row in store._rows(conn.execute(sql, (iid,))):
                if row["is_blank"] == 1 or _is_blank_name(row["lab_id"]):
                    blank_rows.append(row)
                    if len(blank_rows) >= b_lim:
                        break
            blank_rows.reverse()
        if q_lim > 0:
            raw_verdicts = cs_store.verdicts.list_for(
                iid, limit=min(500, max(q_lim * 5, 100)), db=conn
            )
            for v in raw_verdicts:
                if v.get("outcome") in ("pass", "fail"):
                    verdict_rows.append(v)
                    if len(verdict_rows) >= q_lim:
                        break
            verdict_rows.reverse()

    threshold_pa = _blank_threshold_pa(db)
    blanks = []
    for r in blank_rows:
        peak = _peak_from_notes(r.get("notes"))
        if peak is None:
            peak = _peak_from_cdf(r.get("cdf_path"), r.get("cdf_sha256"), db)
        ok = bool(peak <= threshold_pa) if peak is not None else bool(r["is_blank"])
        blanks.append({
            "sample_id": r["id"],
            "lab_id": r["lab_id"],
            "injection_dt": r["injection_dt"],
            "max_intensity_pa": peak,
            "threshold_pa": threshold_pa,
            "ok": ok,
        })

    qcs = []
    for v in verdict_rows:
        worst_pct, worst_test = _worst_cut(v.get("cuts"))
        qcs.append({
            "id": v["id"],
            "at": v.get("at"),
            "injection_dt": v.get("injection_dt"),
            "outcome": v["outcome"],
            "worst_pct": worst_pct,
            "worst_test": worst_test,
        })

    return {"instrument_id": iid, "blanks": blanks, "qcs": qcs}
