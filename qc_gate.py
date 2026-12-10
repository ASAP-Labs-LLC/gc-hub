"""The QC judge (spec §9, master plan §3.5): LEM's limits in, a verdict out.

Pure and stdlib-only. The hub judges every QC from LEM's ``effective_specs``
and its own result row; LEM's RED/GREEN ``status`` is never read (on
2026-12-01 LEM showed both GCs RED while every cut was in spec).
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import cs_settings

@dataclass(frozen=True)
class Spec:
    test_name: str
    sample: str
    expected: float
    low: float
    high: float
    correction: float
    last_qc_value: float | None
    last_qc_at: str | None


@dataclass(frozen=True)
class QcSpecs:
    uid: str
    targets: dict[str, tuple[str, ...]]   # casefolded QC sample name -> its test names (LEM order)
    names: dict[str, str]                 # casefolded -> LEM's spelling
    specs: dict[tuple[str, str], Spec]    # (casefolded sample, test_name) -> Spec (valid entries only)
    fetched_at: datetime


@dataclass(frozen=True)
class Verdict:
    outcome: str                # pass|fail|no-verdict
    reason: str                 # plain words, e.g. "90% Recovery read 329.10, limits 331.48–338.32"
    cuts: tuple[dict, ...]      # {test, column, raw, value, low, high, expected, correction, form, ok}


def _number(value) -> float | None:
    """A finite JSON number (never a bool), else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _cell(value) -> float | None:
    """A result cell as a finite float: a number, or text that reads as one."""
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    return _number(value)


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _key(name) -> str:
    return name.strip().casefold() if isinstance(name, str) else ""


def short_test(test_name: str) -> str:
    """The part a person reads: after the last comma (``"90% Recovery"``)."""
    return test_name.rsplit(",", 1)[-1].strip() or test_name


def _spec(entry) -> Spec | None:
    if not isinstance(entry, Mapping):
        return None
    test, sample = entry.get("test_name"), entry.get("sample_id")
    if not (_text(test) and _text(sample)):
        return None
    numbers = [_number(entry.get(k)) for k in ("expected", "low", "high", "correction")]
    if any(n is None for n in numbers):
        return None
    expected, low, high, correction = numbers
    if low > high:
        return None
    at = entry.get("last_qc_at")
    return Spec(test_name=test, sample=sample.strip(), expected=expected, low=low, high=high,
                correction=correction, last_qc_value=_number(entry.get("last_qc_value")),
                last_qc_at=at if _text(at) else None)


def parse_qc_specs(payload, uid: str, fetched_at: datetime) -> QcSpecs | None:
    """The QC limits of LEM machine ``uid`` from a ``/api/machines`` body,
    or ``None`` when the body has no such machine.

    ``qc_targets`` entries need a non-empty ``sample`` and ``test``; test
    names keep LEM's spelling and order (repeats dropped). An
    ``effective_specs`` entry is kept only when ``test_name`` and
    ``sample_id`` are non-empty strings and ``expected``, ``low``, ``high``
    and ``correction`` are finite numbers (not bools) with ``low <= high``;
    the first valid entry for a (sample, test) wins. ``status`` is ignored.
    """
    if not isinstance(payload, Mapping):
        return None
    machine = next((m for m in _list(payload.get("machines"))
                    if isinstance(m, Mapping) and isinstance(uid, str)
                    and m.get("machine_uid") == uid), None)
    if machine is None:
        return None
    targets: dict[str, list[str]] = {}
    names: dict[str, str] = {}
    for target in _list(machine.get("qc_targets")):
        if not isinstance(target, Mapping):
            continue
        sample, test = target.get("sample"), target.get("test")
        if not (_text(sample) and _text(test)):
            continue
        key = _key(sample)
        names.setdefault(key, sample.strip())
        tests = targets.setdefault(key, [])
        if test not in tests:
            tests.append(test)
    specs: dict[tuple[str, str], Spec] = {}
    for entry in _list(machine.get("effective_specs")):
        spec = _spec(entry)
        if spec is not None:
            specs.setdefault((_key(spec.sample), spec.test_name), spec)
    return QcSpecs(uid=uid, targets={k: tuple(v) for k, v in targets.items()}, names=names,
                   specs=specs, fetched_at=fetched_at)


def missing_target_specs(specs: QcSpecs | None) -> tuple[tuple[str, str], ...]:
    """``(casefolded sample, test_name)`` pairs named in ``qc_targets`` that
    have no valid entry in ``effective_specs`` (e.g. after a QC standard
    changeover in LEM before the bench module republishes ``effective_specs``)."""
    if specs is None:
        return ()
    return tuple(
        (sample_cf, test)
        for sample_cf, tests in specs.targets.items()
        for test in tests
        if (sample_cf, test) not in specs.specs
    )


def _library_band(test_entry: Mapping) -> tuple[float, float, float] | None:
    """``(expected, low, high)`` from one ``/api/qc-samples`` test entry, or ``None``."""
    expected = _number(test_entry.get("expected"))
    if expected is None:
        return None
    low = _number(test_entry.get("low"))
    high = _number(test_entry.get("high"))
    if low is None or high is None:
        std_dev = _number(test_entry.get("std_dev"))
        k = _number(test_entry.get("k"))
        if std_dev is None or std_dev < 0 or k is None or k <= 0:
            return None
        low = expected - k * std_dev
        high = expected + k * std_dev
    if low > high:
        return None
    return expected, low, high


def fill_specs_from_library(machine: Mapping, qc_samples_payload: Any,
                            corrections_payload: Any) -> dict:
    """Fill ``qc_targets`` missing from ``machine['effective_specs']`` using
    LEM's ``/api/qc-samples`` library and ``/api/machines/<uid>/corrections``.

    Existing valid ``effective_specs`` entries are never overwritten. Under
    ISO/IEC 17025 §7.8.2, ``corrections_payload`` MUST carry a ``corrections``
    list (otherwise nothing is filled — a failed corrections read must never
    silently assume ``0.0``). Returns a new machine dict when any spec was
    added, else a shallow copy of ``machine``.
    """
    out = dict(machine) if isinstance(machine, Mapping) else {}
    if not out:
        return out
    if not isinstance(qc_samples_payload, Mapping) or not isinstance(corrections_payload, Mapping):
        return out
    raw_samples = qc_samples_payload.get("samples")
    raw_corrs = corrections_payload.get("corrections")
    if not isinstance(raw_samples, list) or not isinstance(raw_corrs, list):
        return out

    # Parse per-test correction factors; mark any corrupted entry as unreadable
    # so we never silently default a broken correction to 0.0.
    corr_map: dict[str, float | None] = {}
    for item in raw_corrs:
        if not isinstance(item, Mapping):
            continue
        tname = item.get("test_name")
        if not _text(tname):
            continue
        corr_map[tname.strip()] = _number(item.get("correction"))

    # Index /api/qc-samples by sample_id_val first, then name as fallback
    library: dict[str, dict[str, Mapping]] = {}
    for entry in raw_samples:
        if not isinstance(entry, Mapping):
            continue
        tests_map: dict[str, Mapping] = {}
        for t in _list(entry.get("tests")):
            if isinstance(t, Mapping) and _text(t.get("name")):
                tests_map.setdefault(t["name"], t)
        if not tests_map:
            continue
        sid_val = entry.get("sample_id_val")
        sname = entry.get("name")
        if _text(sid_val):
            library.setdefault(_key(sid_val), tests_map)
        if _text(sname):
            library.setdefault(_key(sname), tests_map)

    existing_list = list(_list(out.get("effective_specs")))
    have: set[tuple[str, str]] = set()
    for entry in existing_list:
        sp = _spec(entry)
        if sp is not None:
            have.add((_key(sp.sample), sp.test_name))

    added = False
    seen_targets: set[tuple[str, str]] = set()
    for target in _list(out.get("qc_targets")):
        if not isinstance(target, Mapping):
            continue
        sample, test = target.get("sample"), target.get("test")
        if not (_text(sample) and _text(test)):
            continue
        sample_clean = sample.strip()
        key = (_key(sample_clean), test)
        if key in have or key in seen_targets:
            continue
        seen_targets.add(key)
        test_entry = (library.get(key[0]) or {}).get(test)
        if test_entry is None:
            continue
        band = _library_band(test_entry)
        if band is None:
            continue
        corr_key = test.strip()
        if corr_key in corr_map:
            correction = corr_map[corr_key]
            if correction is None:
                continue
        else:
            correction = 0.0
        expected, low, high = band
        units = test_entry.get("units")
        existing_list.append({
            "test_name": test,
            "sample_id": sample_clean,
            "expected": expected,
            "low": low,
            "high": high,
            "correction": correction,
            "units": units if isinstance(units, str) else "",
            "last_qc_value": None,
            "last_qc_at": "",
        })
        have.add(key)
        added = True

    if added:
        out["effective_specs"] = existing_list
    return out


def _no_verdict(reason: str) -> Verdict:
    return Verdict(outcome="no-verdict", reason=reason, cuts=())


def _cut_reason(cut: dict) -> str:
    name = short_test(cut["test"])
    if cut["value"] is None:
        return f"{name} had no value"
    return (f"{name} read {cut['value']:.2f}, limits {cut['low']:.2f}–{cut['high']:.2f}")


def judge(row: Mapping[str, Any], qc_name: str, specs: QcSpecs | None,
          columns: Mapping[str, str | None], forms: Mapping[str, str], now: datetime,
          max_age: timedelta = timedelta(hours=24)) -> Verdict:
    """Judge one QC result row against LEM's limits (spec §9 "Judging").

    ``no-verdict`` (never a pass) when: no limits; limits older than
    ``max_age``; LEM names no QC sample; ``qc_name`` (case-insensitive) is
    not one of them; any of its target tests has no valid limits; any target
    test has no paired result column. Otherwise, per target test in LEM's
    order: ``raw`` is the paired cell as a number (empty or not a number:
    ``None``, the cut fails with "no value"); ``form`` is ``"raw"`` only when
    ``forms[test] == "raw"``, else ``"corrected"`` (spec §9: until the pairing
    is known, add the correction); ``value`` is ``raw`` or ``raw +
    correction``, rounded to 6 places; ``ok`` is ``low <= value <= high``.
    Any cut not ok: ``fail``; else ``pass``.
    """
    if specs is None:
        return _no_verdict("LEM's limits are not available.")
    if specs.fetched_at > now:
        return _no_verdict("LEM's limits have a time in the future.")
    if now - specs.fetched_at > max_age:
        hours = int(max_age.total_seconds() // 3600)
        return _no_verdict(f"LEM's limits are more than {hours} hours old.")
    if not specs.targets:
        return _no_verdict("LEM names no QC sample for this GC.")
    key = _key(qc_name)
    tests = specs.targets.get(key)
    if not tests:
        return _no_verdict(f"LEM has no QC tests for {str(qc_name).strip()}.")
    label = specs.names.get(key, str(qc_name).strip())
    for test in tests:
        if (key, test) not in specs.specs:
            return _no_verdict(f"LEM's limits for {label} are incomplete "
                               f"(no valid limits for {short_test(test)}).")
    for test in tests:
        if columns.get(test) not in cs_settings.RESULT_COLUMNS:
            return _no_verdict(f"No result column is paired with {short_test(test)}.")
    row = row if isinstance(row, Mapping) else {}
    cuts = []
    for test in tests:
        spec = specs.specs[(key, test)]
        column = columns[test]
        raw = _cell(row.get(column))
        form = "raw" if forms.get(test) == "raw" else "corrected"
        value = None if raw is None else round(raw + spec.correction if form == "corrected"
                                               else raw, 6)
        cuts.append({"test": test, "column": column, "raw": raw, "value": value,
                     "low": spec.low, "high": spec.high, "expected": spec.expected,
                     "correction": spec.correction, "form": form,
                     "ok": value is not None and spec.low <= value <= spec.high})
    failed = [cut for cut in cuts if not cut["ok"]]
    if failed:
        return Verdict(outcome="fail", reason="; ".join(_cut_reason(c) for c in failed),
                       cuts=tuple(cuts))
    return Verdict(outcome="pass", reason=f"All {len(cuts)} cuts within LEM's limits.",
                   cuts=tuple(cuts))


def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol + 1e-9


def _matching_column(hub_row: Mapping[str, Any], lem: float, correction: float,
                     tol: float) -> str | None:
    for column in cs_settings.RESULT_COLUMNS:
        raw = _cell(hub_row.get(column))
        if raw is not None and (_close(lem, raw, tol) or _close(lem, raw + correction, tol)):
            return column
    return None


def pairing_check(specs: QcSpecs, qc_name: str, columns: Mapping[str, str | None],
                  hub_row: Mapping[str, Any] | None, tol: float = 0.005) -> list[dict]:
    """Does each paired column hold what LEM recorded? (spec §9 "The pairing check")

    ``hub_row`` is the hub's result row for LEM's ``last_qc_at`` injection on
    this GC (``None``: not in the hub yet). One entry per target test of
    ``qc_name``, in LEM's order: ``{test, column, lem_value, hub_raw,
    hub_corrected, state, form, matching_column}``.

    * ``unknown``: no hub row, no valid limits for the test, or LEM has no
      ``last_qc_value``.
    * ``matches``: ``|lem - (raw + correction)| <= tol`` (form
      ``"corrected"``, checked first, so a zero correction records
      ``"corrected"``, the spec's default) or ``|lem - raw| <= tol`` (form
      ``"raw"``); ``matching_column`` is the paired column.
    * ``differs``: neither (or the paired cell is empty, or no column is
      paired); ``matching_column`` is the first of ``RESULT_COLUMNS`` whose
      raw or corrected value matches LEM, else ``None``.
    """
    key = _key(qc_name)
    out = []
    for test in specs.targets.get(key, ()):
        spec = specs.specs.get((key, test))
        column = columns.get(test)
        column = column if column in cs_settings.RESULT_COLUMNS else None
        lem = spec.last_qc_value if spec is not None else None
        correction = spec.correction if spec is not None else 0.0
        raw = _cell(hub_row.get(column)) if hub_row is not None and column else None
        corrected = None if raw is None else round(raw + correction, 6)
        entry = {"test": test, "column": column, "lem_value": lem, "hub_raw": raw,
                 "hub_corrected": corrected, "state": "unknown", "form": None,
                 "matching_column": None}
        if hub_row is not None and spec is not None and lem is not None:
            if corrected is not None and _close(lem, corrected, tol):
                entry.update(state="matches", form="corrected", matching_column=column)
            elif raw is not None and _close(lem, raw, tol):
                entry.update(state="matches", form="raw", matching_column=column)
            else:
                entry.update(state="differs",
                             matching_column=_matching_column(hub_row, lem, correction, tol))
        out.append(entry)
    return out


def _local(text: str) -> datetime:
    value = datetime.fromisoformat(str(text).strip())
    if value.tzinfo is not None:
        raise ValueError(f"{text!r} has a time zone; injection times are naive local")
    return value


def samples_before_bounds(failed_injection: str, last_pass_injection: str | None,
                          last_qc_only_end_local: str | None) -> tuple[str, str]:
    """The window of "samples that ran before a failed QC" (spec §9).

    ``start`` is the latest of the last passing QC's injection, the end of
    the GC's last QC only (as a hub-local time) and 24 hours before the
    failed QC; ``end`` is the failed QC's injection. Inputs are naive local
    ISO strings with ``T`` or a space; both come back in the store's
    ``samples.injection_dt`` form (``YYYY-MM-DD HH:MM:SS``, ``store.local_dt``)
    so the caller compares them with ``injection_dt`` as strings. Both bounds
    are exclusive (``start < injection_dt < end``).
    """
    failed = _local(failed_injection)
    start = failed - timedelta(hours=24)
    for other in (last_pass_injection, last_qc_only_end_local):
        if other is not None:
            start = max(start, _local(other))
    fmt = "%Y-%m-%d %H:%M:%S"
    return start.strftime(fmt), failed.strftime(fmt)
