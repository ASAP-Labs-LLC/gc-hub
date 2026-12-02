"""Sequence rules (spec §7, master plan §3.3): vials, data file names, paste
and CSV input, and the checks before a draft starts.

Pure and stdlib-only. ``static/js/sequence_logic.js`` mirrors ``assign_vials``;
both run every case in ``tests/fixtures/chemstation/assign_vials_cases.json``.
"""
from __future__ import annotations

import csv
import io
import re

import cs_rules

RUN_KINDS = ("sample", "test", "qc", "blank", "cal")
REUSABLE = {"blank": "blank_vial", "qc": "qc_vial", "cal": "cal_vial"}
MAX_RUNS = 200


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _reserved(settings: dict) -> set:
    return {settings[key] for key in REUSABLE.values()}


def assign_vials(rows: list[dict], settings: dict) -> list[dict]:
    """One ``{"vial", "pinned", "problem"}`` per row, in run order.

    1. A typed vial (``row["vial"]`` not ``None``) is kept, ``pinned``;
       ``"over-tray"`` when it is not a whole number from 1 to ``tray_size``.
    2. An untyped ``blank``/``qc``/``cal`` takes its saved vial, not pinned.
    3. Every other untyped row, in order, takes the lowest vial from 1 that no
       row typed, that is not reserved (the three saved vials) and that no
       earlier row was given; none left: vial ``None``, ``"no-vial"``.
    4. Two or more rows on one vial (inside the tray) all get ``"clash"``,
       unless every row on it is the same reusable kind and the vial is that
       kind's saved vial (re-injecting from one vial). ``"over-tray"`` wins
       over ``"clash"``.

    ``settings`` needs ``tray_size``, ``blank_vial``, ``qc_vial``, ``cal_vial``.
    """
    tray = settings["tray_size"]
    reserved = _reserved(settings)
    typed = {row.get("vial") for row in rows if _is_int(row.get("vial"))}
    out: list[dict] = []
    candidate = 1
    for row in rows:
        kind, vial = row.get("kind"), row.get("vial")
        if vial is not None:
            ok = _is_int(vial) and 1 <= vial <= tray
            out.append({"vial": vial, "pinned": True, "problem": None if ok else "over-tray"})
        elif kind in REUSABLE:
            saved = settings[REUSABLE[kind]]
            out.append({"vial": saved, "pinned": False,
                        "problem": None if 1 <= saved <= tray else "over-tray"})
        else:
            while candidate <= tray and (candidate in typed or candidate in reserved):
                candidate += 1
            if candidate <= tray:
                out.append({"vial": candidate, "pinned": False, "problem": None})
                candidate += 1
            else:
                out.append({"vial": None, "pinned": False, "problem": "no-vial"})
    on_vial: dict[int, list[int]] = {}
    for i, assigned in enumerate(out):
        if assigned["problem"] is None:
            on_vial.setdefault(assigned["vial"], []).append(i)
    for vial, indexes in on_vial.items():
        if len(indexes) < 2:
            continue
        kinds = {rows[i].get("kind") for i in indexes}
        if len(kinds) == 1:
            kind = next(iter(kinds))
            if kind in REUSABLE and settings[REUSABLE[kind]] == vial:
                continue
        for i in indexes:
            out[i]["problem"] = "clash"
    return out
