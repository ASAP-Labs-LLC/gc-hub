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
