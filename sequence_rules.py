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


def _reserved_for(vial, kind, settings: dict) -> bool:
    """A typed ``vial`` that is a saved blank/qc/cal vial of a kind other than ``kind``."""
    owners = {k for k, key in REUSABLE.items() if settings[key] == vial}
    return bool(owners) and kind not in owners


def assign_vials(rows: list[dict], settings: dict) -> list[dict]:
    """One ``{"vial", "pinned", "problem"}`` per row, in run order.

    1. A typed vial (``row["vial"]`` not ``None``) is kept, ``pinned``;
       ``"over-tray"`` when it is not a whole number from 1 to ``tray_size``,
       else ``"reserved"`` when it is the saved blank, qc or cal vial and the
       row's kind is not that vial's kind (a customer sample never sits in the
       QC vial).
    2. An untyped ``blank``/``qc``/``cal`` takes its saved vial, not pinned.
    3. Every other untyped row, in order, takes the lowest vial from 1 that no
       row typed, that is not reserved (the three saved vials) and that no
       earlier row was given; none left: vial ``None``, ``"no-vial"``.
    4. Two or more rows on one vial (inside the tray) all get ``"clash"``,
       unless every row on it is the same reusable kind and the vial is that
       kind's saved vial (re-injecting from one vial). ``"over-tray"`` wins
       over ``"reserved"``, which wins over ``"clash"``.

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
            if not (_is_int(vial) and 1 <= vial <= tray):
                problem = "over-tray"
            elif _reserved_for(vial, kind, settings):
                problem = "reserved"
            else:
                problem = None
            out.append({"vial": vial, "pinned": True, "problem": problem})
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


def vial_for_insert(kind: str, typed: int | None, used: set[int],
                    settings: dict) -> tuple[int | None, str | None]:
    """The vial for a run inserted after start (vials are frozen then).

    Typed: ``(typed, problem)``, problem ``"over-tray"`` outside 1..tray_size,
    ``"reserved"`` for a saved blank/qc/cal vial of another kind, ``"clash"`` when ``typed`` is in ``used`` and it is not a reusable kind on
    its saved vial, else ``None``. Untyped reusable kind: its saved vial.
    Otherwise the lowest vial not in ``used`` and not reserved; none left:
    ``(None, "no-vial")``. ``typed`` must be an ``int`` or ``None``
    (``ValueError`` otherwise: the route answers 400).
    """
    tray = settings["tray_size"]
    if typed is not None:
        if not _is_int(typed):
            raise ValueError("the vial must be a whole number")
        if not 1 <= typed <= tray:
            return typed, "over-tray"
        if _reserved_for(typed, kind, settings):
            return typed, "reserved"
        own = kind in REUSABLE and settings[REUSABLE[kind]] == typed
        if typed in used and not own:
            return typed, "clash"
        return typed, None
    if kind in REUSABLE:
        return settings[REUSABLE[kind]], None
    reserved = _reserved(settings)
    for vial in range(1, tray + 1):
        if vial not in used and vial not in reserved:
            return vial, None
    return None, "no-vial"


def data_file_name(instrument_id: str, run_id: int, attempt: int) -> str:
    """``<CODE>_R<run id, 6 digits>`` for attempt 1, ``…_<n>`` for attempt n > 1.

    CODE is the instrument id upper-cased with only ``A-Z0-9`` kept, at most 8
    characters (``"gc2"`` → ``"GC2"``, ``"gc-2"`` → ``"GC2"``). The name always
    passes ``cs_rules.valid_data_file``; a run id or attempt below 1 is a
    ``ValueError``.
    """
    for label, value in (("run_id", run_id), ("attempt", attempt)):
        if not _is_int(value) or value < 1:
            raise ValueError(f"{label} must be a whole number from 1")
    code = re.sub(r"[^A-Z0-9]", "", str(instrument_id).upper())[:8]
    name = f"{code}_R{run_id:06d}" + (f"_{attempt}" if attempt > 1 else "")
    if not cs_rules.valid_data_file(name):
        raise ValueError(f"{name!r} is not a valid data file name")
    return name


_PASTE_SPLIT = re.compile(r"[\r\n,;\t]")
LAB_ID_NAMES = ("lab id", "labid", "lab_id", "sample id")
HEADER_NAMES = LAB_ID_NAMES + ("sample",)
COLUMN_NAMES = LAB_ID_NAMES + ("vial", "kind")
_VIAL_TEXT = re.compile(r"[0-9]{1,4}")
MAX_CELL = 1000
MAX_TEXT = 1_000_000
csv.field_size_limit(max(csv.field_size_limit(), MAX_TEXT + 1))
_TRIM = " \t"          # only spaces and tabs are trimmed (JS mirror: no String.trim)


def _cell_at(cells: list[str], col: int | None) -> str:
    return cells[col] if col is not None and col < len(cells) else ""


def split_paste(text: str) -> list[str]:
    """A scan box paste as names: a leading BOM dropped, split on CR, LF,
    comma, semicolon and tab; each trimmed of spaces and tabs; empties
    dropped; order kept. Not text: ``[]``."""
    if not isinstance(text, str):
        return []
    if text.startswith("\ufeff"):
        text = text[1:]
    return [part for part in (p.strip(_TRIM) for p in _PASTE_SPLIT.split(text)) if part]


def parse_csv(text: str) -> dict:
    """``{"rows": [{"name", "vial", "kind"}], "errors": [str]}`` from a CSV upload.

    Pinned by ``tests/fixtures/chemstation/csv_cases.json``. Records per
    Python's ``csv.reader`` (excel dialect: RFC 4180 quotes, comma-separated);
    a leading BOM is dropped; only spaces and tabs are trimmed; records whose
    cells are all blank are skipped. A text over ``MAX_TEXT`` characters, or a
    cell over ``MAX_CELL``, refuses the file. The first non-blank record is a
    header when one of its cells (lower-cased) is in ``LAB_ID_NAMES``, or
    ``sample`` is one and another cell is in ``COLUMN_NAMES``: that cell's
    column holds the names, and optional ``vial`` and ``kind`` columns are
    read. Without a header the first cell of each record is the name. More
    than ``MAX_RUNS`` data rows: no rows and one error. A row with no name, a
    vial not matching ``[0-9]{1,4}`` (checked first), or a kind not in
    ``RUN_KINDS`` is left out with one ``Row n: ...`` error (n is the
    record's number in the file, header and blank records counted). Names are
    not checked here (``check_runs`` does that).
    """
    if not isinstance(text, str):
        return {"rows": [], "errors": ["The file is not text."]}
    if len(text) > MAX_TEXT:
        return {"rows": [], "errors": ["The file is too large (more than 1,000,000 characters)."]}
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        records = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        return {"rows": [], "errors": [f"The file could not be read as CSV ({exc})."]}
    for n, record in enumerate(records, start=1):
        if any(len(cell) > MAX_CELL for cell in record):
            return {"rows": [], "errors": [
                f"Row {n}: a cell is longer than {MAX_CELL} characters. Nothing was added."]}
    numbered = [(n, [cell.strip(_TRIM) for cell in record])
                for n, record in enumerate(records, start=1)]
    numbered = [(n, cells) for n, cells in numbered if any(cells)]
    name_col, vial_col, kind_col = 0, None, None
    if numbered:
        first = [cell.lower() for cell in numbered[0][1]]
        header = next((i for i, cell in enumerate(first) if cell in LAB_ID_NAMES), None)
        if header is None and "sample" in first:
            at = first.index("sample")
            if any(cell in COLUMN_NAMES for i, cell in enumerate(first) if i != at):
                header = at
        if header is not None:
            name_col = header
            vial_col = first.index("vial") if "vial" in first else None
            kind_col = first.index("kind") if "kind" in first else None
            numbered = numbered[1:]
    if len(numbered) > MAX_RUNS:
        return {"rows": [], "errors": [
            f"The file has {len(numbered)} rows; a sequence holds at most {MAX_RUNS} runs. "
            "Nothing was added."]}
    rows: list[dict] = []
    errors: list[str] = []
    for n, cells in numbered:
        name = _cell_at(cells, name_col)
        if not name:
            errors.append(f"Row {n}: no Lab ID.")
            continue
        vial_text, kind = _cell_at(cells, vial_col), _cell_at(cells, kind_col).lower()
        if vial_text and not _VIAL_TEXT.fullmatch(vial_text):
            errors.append(f"Row {n}: the vial must be a whole number.")
            continue
        if kind and kind not in RUN_KINDS:
            errors.append(f"Row {n}: the kind must be one of {', '.join(RUN_KINDS)}.")
            continue
        rows.append({"name": name, "vial": int(vial_text) if vial_text else None,
                     "kind": kind or None})
    if not rows and not errors:
        errors.append("The file has no Lab IDs.")
    return {"rows": rows, "errors": errors}


NAME_RULE = ("The name must be 1–40 letters, digits, spaces, _ - or ., "
             "with no space at either end.")


def check_runs(rows: list[dict], settings: dict, inventory: set[str], method: str | None,
               already_run: dict[str, str]) -> dict:
    """The checks before a draft starts (spec §7 "Checks"); no side effects.

    ``{"ok", "errors": [{"row", "message"}], "notes": [{"row", "message"}],
    "vials": assign_vials(rows, settings)}``. ``row`` is the 0-based index
    into ``rows`` (``None`` for the whole sequence); messages never repeat the
    row number (the page shows them beside the row). ``ok`` is "no errors";
    notes never block. ``inventory`` is the GC PC's method names (exact
    match); ``already_run`` maps a Lab ID (matched case-insensitively) to
    where and when it ran, e.g. ``"Ran on GC-1 yesterday"``. Notes are for
    ``sample`` runs only: a Lab ID that is in the list more than once, and
    one that already ran. A ``sample`` with no ``qc`` run before it in the
    list is one error, at the first such row.
    """
    errors: list[dict] = []
    notes: list[dict] = []
    count = len(rows)
    if count == 0:
        errors.append({"row": None, "message": "Add at least one run."})
    if count > MAX_RUNS:
        errors.append({"row": None,
                       "message": f"A sequence holds at most {MAX_RUNS} runs; this one has {count}."})
    if method is None:
        errors.append({"row": None, "message": "Choose a method."})
    elif not cs_rules.valid_method(method):
        errors.append({"row": None,
                       "message": "The method must be a ChemStation method name like D2887.M."})
    elif not inventory:
        errors.append({"row": None, "message": "The GC PC hasn't sent its method list yet."})
    elif method not in inventory:
        errors.append({"row": None, "message": f"{method} is not on the GC PC."})
    vials = assign_vials(rows, settings)
    tray = settings["tray_size"]
    ran = {str(key).casefold(): text for key, text in (already_run or {}).items()}
    first_at: dict[str, int] = {}
    seen_qc = False
    need_qc_at: int | None = None
    for i, (row, vial) in enumerate(zip(rows, vials)):
        kind, name = row.get("kind"), row.get("name")
        if kind == "qc":
            seen_qc = True
        elif kind == "sample" and not seen_qc and need_qc_at is None:
            need_qc_at = i
        if kind not in RUN_KINDS:
            errors.append({"row": i, "message": "The kind must be one of "
                                                f"{', '.join(RUN_KINDS)}."})
        if not cs_rules.valid_sample_name(name):
            errors.append({"row": i, "message": NAME_RULE})
        if vial["problem"] == "clash":
            errors.append({"row": i, "message": f"Vial {vial['vial']} is used by more than one run."})
        elif vial["problem"] == "reserved":
            errors.append({"row": i, "message": f"Vial {vial['vial']} is kept for another kind of run."})
        elif vial["problem"] == "over-tray":
            errors.append({"row": i, "message": f"This vial is not in the tray (1–{tray})."})
        elif vial["problem"] == "no-vial":
            errors.append({"row": i, "message": "No free vial is left in the tray."})
        if kind == "sample" and isinstance(name, str):
            key = name.casefold()
            if key in first_at:
                notes.append({"row": i,
                              "message": f"This Lab ID is also run {first_at[key] + 1} in this list."})
            else:
                first_at[key] = i
            if key in ran:
                notes.append({"row": i, "message": f"{ran[key]} · run again?"})
    if need_qc_at is not None:
        errors.append({"row": need_qc_at, "message": "Put a QC before the first sample."})
    return {"ok": not errors, "errors": errors, "notes": notes, "vials": vials}
