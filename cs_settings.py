"""Per-GC ChemStation settings, ``instruments.cs_settings`` (spec §6, master plan §3.2).

``log_bridge`` (v9.1, spec §24) reads ChemStation's own log on the GC PC
(sent to the agent as ``cs_config.log_enabled``); nothing is ever sent to
ChemStation, so the v9.0.1 bridge lock leaves it be. v9.0.x drops the key
from a stored row (``from_row`` keeps only keys it knows), so a rollback
never reads it.

``cs_inst_name`` is ChemStation's own name for this GC (``_InstName$``);
``None`` means the instrument's display name. The hub sends ``cs_inst_name``
or the display name as a ``go``'s ``instrument_name``, and the agent refuses a
vial when ChemStation's name differs (spec §4).

Pure and stdlib-only: ``clean`` validates what an admin saves, ``from_row``
reads what the store holds, and ``default_qc_column``/``qc_columns_for`` pair
LEM's QC test names with the hub's result columns (spec §9 "Pairing").

``RESULT_COLUMNS`` is ``tuple(distill.CSV_HEADER[2:28])`` written out, so this
module (and ``qc_gate``) import without numpy/scipy/netCDF4;
``tests/chemstation/test_cs_settings.py`` pins it to ``distill``.
"""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable, Mapping

import cs_rules

DEFAULTS = {"bridge_enabled": False, "cs_instrument": 1, "dde_service": None,
            "log_bridge": False, "cs_inst_name": None,
            "tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100,
            "cal_name": None, "default_method": None,
            "stuck_minutes": 10, "verdict_minutes": 20, "qc_columns": {},
            # v9.5 (spec §28): what phase 0 decides, safe until it does. "cp": a command
            # runs in ChemStation's own processor (CPMAIN) only after a no-op there
            # answered (the dialog guard); "direct": in the macro's own processor
            "macro_mode": "cp", "macro_cp_guard": True,
            # GC-2 (phase 0): ChemStation writes its files in UTF-16 LE; whether its Input #
            # reads ANSI isn't known, so the agent's command files are UTF-16 LE until then
            "macro_cmd_encoding": "utf-16-le",
            # stage-2 review: installing the GC Hub macro from the hub is off until an admin
            # allows it for this GC (the tray's own Install is a person at the PC)
            "macro_install_allowed": False,
            # v9.5.2 (GC-2's step 4: a StopMethod 2 s after the injection left the vial in the
            # turret): an abort waits this long after the injection, for the autosampler
            "abort_wait_s": 60,
            # v9.5.2 (the re-review of b9162fb): a full run's length per method on this GC,
            # minutes ({"SIMDISB.M": 11.6}); a sample under 80 % of it is a short run
            "run_minutes": {}}
MACRO_MODES = ("cp", "direct")
MACRO_ENCODINGS = ("utf-16-le", "ansi")
# what phase 0 decides: four steps recorded with other values are asked for again
PHASE0_SETTINGS = ("macro_mode", "macro_cp_guard", "macro_cmd_encoding")
RESULT_COLUMNS = (
    "2887 IBP", "2887 T5", "2887 T10", "2887 T20", "2887 T30", "2887 T40",
    "2887 T50", "2887 T60", "2887 T70", "2887 T80", "2887 T90", "2887 T95", "2887 FBP",
    "D86 IBP", "D86 T5", "D86 T10", "D86 T20", "D86 T30", "D86 T40",
    "D86 T50", "D86 T60", "D86 T70", "D86 T80", "D86 T90", "D86 T95", "D86 FBP",
)
QC_COLUMNS_MAX = 20
QC_TEST_NAME_MAX = 200
_VIAL_WORDS = {"blank_vial": "Blank", "qc_vial": "QC", "cal_vial": "CAL"}


def method_key(name) -> str:
    """A method as ``run_minutes`` knows it (v10.0.1): any folder and a ".M" ignored, in any
    case: "C:\\Chem32\\1\\METHODS\\simdisb.m", "SIMDISB.M" and "SIMDISB" are "SIMDISB"."""
    text = str(name or "").strip().replace("\\", "/").rsplit("/", 1)[-1].strip().upper()
    return text[:-2].strip() if text.endswith(".M") else text


class CsSettingsError(ValueError):
    """A setting that can't be saved: ``field`` names it (``"_"`` for the whole
    object), ``message`` says why in plain words."""

    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


def _whole(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _none_if_blank(value):
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def clean(raw: Mapping | None, *, base: Mapping | None = None) -> dict:
    """``base`` (default ``DEFAULTS``) updated with ``raw``'s keys, validated.

    An unknown key, or any rule broken, raises ``CsSettingsError``. Empty
    strings in ``dde_service``, ``cs_inst_name``, ``cal_name`` and
    ``default_method`` mean ``None``. Returns a new dict; neither argument is changed.
    While ``cs_rules.BRIDGE_LOCKED`` (v9.0.1), ``bridge_enabled`` true or any
    ``dde_service`` is refused with ``cs_rules.BRIDGE_LOCKED_TEXT``.
    """
    out = copy.deepcopy(dict(DEFAULTS if base is None else base))
    if raw is not None:
        if not isinstance(raw, Mapping):
            raise CsSettingsError("_", "The settings must be a JSON object.")
        for key, value in raw.items():
            if key not in DEFAULTS:
                raise CsSettingsError("_", f"Unknown setting: {str(key)[:40]!r}.")
            out[key] = copy.deepcopy(value)
    for key in list(out):
        if key not in DEFAULTS:
            raise CsSettingsError("_", f"Unknown setting: {str(key)[:40]!r}.")
    for key, value in DEFAULTS.items():
        out.setdefault(key, copy.deepcopy(value))
    for key in ("dde_service", "cs_inst_name", "cal_name", "default_method"):
        out[key] = _none_if_blank(out[key])

    if not isinstance(out["bridge_enabled"], bool):
        raise CsSettingsError("bridge_enabled", "Bridge on must be true or false.")
    if not isinstance(out["log_bridge"], bool):
        raise CsSettingsError("log_bridge", "Read ChemStation's log must be true or false.")
    if cs_rules.BRIDGE_LOCKED and out["bridge_enabled"]:
        raise CsSettingsError("bridge_enabled", cs_rules.BRIDGE_LOCKED_TEXT)
    if not cs_rules.valid_instrument_number(out["cs_instrument"]):
        raise CsSettingsError("cs_instrument",
                              "The ChemStation instrument number must be a whole number from 1 to 8.")
    if not cs_rules.valid_dde_service(out["dde_service"]):
        raise CsSettingsError("dde_service", "The DDE service name must be 1–64 letters, digits, "
                                             "spaces, _ . or -, or empty to read it from win.ini.")
    if cs_rules.BRIDGE_LOCKED and out["dde_service"] is not None:
        raise CsSettingsError("dde_service", cs_rules.BRIDGE_LOCKED_TEXT)
    if out["cs_inst_name"] is not None and not cs_rules.valid_sample_name(out["cs_inst_name"]):
        raise CsSettingsError("cs_inst_name", "ChemStation's instrument name must be 1–40 letters, "
                                              "digits, spaces, _ - or ., with no space at either "
                                              "end, or empty to use the GC's name.")
    if not _whole(out["tray_size"], 1, cs_rules.TRAY_MAX):
        raise CsSettingsError("tray_size",
                              f"The tray size must be a whole number from 1 to {cs_rules.TRAY_MAX}.")
    tray = out["tray_size"]
    for key, word in _VIAL_WORDS.items():
        if not cs_rules.valid_vial(out[key], tray):
            raise CsSettingsError(key, f"The {word} vial must be a whole number from 1 to {tray}.")
    if out["qc_vial"] == out["blank_vial"]:
        raise CsSettingsError("qc_vial", "The Blank, QC and CAL vials must be three different vials.")
    if out["cal_vial"] in (out["blank_vial"], out["qc_vial"]):
        raise CsSettingsError("cal_vial", "The Blank, QC and CAL vials must be three different vials.")
    if out["cal_name"] is not None and not cs_rules.valid_sample_name(out["cal_name"]):
        raise CsSettingsError("cal_name", "The CAL name must be 1–40 letters, digits, spaces, _ - "
                                          "or ., with no space at either end.")
    if out["default_method"] is not None and not cs_rules.valid_method(out["default_method"]):
        raise CsSettingsError("default_method",
                              "The default method must be a ChemStation method name like D2887.M.")
    if not _whole(out["stuck_minutes"], 2, 120):
        raise CsSettingsError("stuck_minutes",
                              "Stuck after must be a whole number of minutes from 2 to 120.")
    if not _whole(out["verdict_minutes"], 5, 240):
        raise CsSettingsError("verdict_minutes",
                              "QC result late after must be a whole number of minutes from 5 to 240.")
    if out["macro_mode"] not in MACRO_MODES:
        raise CsSettingsError("macro_mode", 'Where the macro runs commands must be "cp" '
                                            "(ChemStation's own processor) or \"direct\".")
    if not isinstance(out["macro_cp_guard"], bool):
        raise CsSettingsError("macro_cp_guard", "The dialog check must be true or false.")
    if out["macro_cmd_encoding"] not in MACRO_ENCODINGS:
        raise CsSettingsError("macro_cmd_encoding", 'The command files\' encoding must be '
                                                    '"utf-16-le" or "ansi".')
    runs = out["run_minutes"]
    if not isinstance(runs, Mapping) or len(runs) > 50 or not all(
            isinstance(k, str) and 0 < len(method_key(k)) <= 64 and isinstance(v, (int, float))
            and not isinstance(v, bool) and 1 <= v <= 240 for k, v in runs.items()):
        raise CsSettingsError("run_minutes", "A run's length must be minutes from 1 to 240 for "
                                             "each method name.")
    keyed = {method_key(k): v for k, v in runs.items()}
    if len(keyed) != len(runs):
        raise CsSettingsError("run_minutes", "Each method once: SIMDISB and SIMDISB.M are the "
                                             "same method.")
    out["run_minutes"] = keyed
    if not _whole(out["abort_wait_s"], 20, 600):
        raise CsSettingsError("abort_wait_s", "Abort waits for the autosampler must be a whole "
                                              "number of seconds from 20 to 600.")
    if not isinstance(out["macro_install_allowed"], bool):
        raise CsSettingsError("macro_install_allowed",
                              "Allow installing the GC Hub macro must be true or false.")
    columns = out["qc_columns"]
    if not isinstance(columns, Mapping):
        raise CsSettingsError("qc_columns", "The QC column pairing must be an object.")
    if len(columns) > QC_COLUMNS_MAX:
        raise CsSettingsError("qc_columns", f"At most {QC_COLUMNS_MAX} QC column pairings.")
    for test, column in columns.items():
        if not isinstance(test, str) or not 1 <= len(test) <= QC_TEST_NAME_MAX:
            raise CsSettingsError("qc_columns",
                                  f"Each LEM test name must be 1–{QC_TEST_NAME_MAX} characters.")
        if column not in RESULT_COLUMNS:
            raise CsSettingsError("qc_columns", f"{str(column)[:40]!r} is not a result column.")
    out["qc_columns"] = dict(columns)
    return out


def from_row(text: str | None) -> dict:
    """The stored JSON, cleaned. Keys this version doesn't know are dropped
    (a newer release's row after a rollback); anything unreadable or invalid
    gives a copy of ``DEFAULTS`` (bridge off). While ``cs_rules.BRIDGE_LOCKED``
    a row saved on (before v9.0.1) reads as off with no DDE service; its other
    settings are kept."""
    if not isinstance(text, str) or not text.strip():
        return copy.deepcopy(DEFAULTS)
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        return copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        return copy.deepcopy(DEFAULTS)
    raw = {k: v for k, v in raw.items() if k in DEFAULTS}
    if cs_rules.BRIDGE_LOCKED:
        raw.update(bridge_enabled=False, dde_service=None)
    try:
        return clean(raw)
    except CsSettingsError:
        return copy.deepcopy(DEFAULTS)


RECOVERY_LEVELS = (5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95)
_ENDING_RE = re.compile(r"(?:^|\s)(ibp|fbp|(\d{1,2})% recovery)$")


def default_qc_column(test_name: str) -> str | None:
    """The result column a LEM test name pairs with by default (spec §9): by
    the name's ending, case-insensitive, after the last comma if any.
    ``IBP``/``FBP`` and ``<n>% Recovery`` for n in 5, 10, 20 … 90, 95 map to
    the ``2887`` columns (LEM's own GC mapping uses them); anything else is
    ``None`` (an admin pairs it on the run setup page)."""
    if not isinstance(test_name, str):
        return None
    tail = test_name.rsplit(",", 1)[-1].strip().casefold()
    match = _ENDING_RE.search(tail)
    if match is None:
        return None
    if match.group(1) == "ibp":
        return "2887 IBP"
    if match.group(1) == "fbp":
        return "2887 FBP"
    level = int(match.group(2))
    return f"2887 T{level}" if level in RECOVERY_LEVELS else None


def qc_columns_for(settings: dict, test_names: Iterable[str]) -> dict[str, str | None]:
    """``{test name: column or None}``: the saved pairing
    (``settings["qc_columns"]``) wins, else ``default_qc_column``."""
    saved = settings.get("qc_columns") if isinstance(settings, Mapping) else None
    saved = saved if isinstance(saved, Mapping) else {}
    out: dict[str, str | None] = {}
    for name in test_names:
        column = saved.get(name)
        out[name] = column if column in RESULT_COLUMNS else default_qc_column(name)
    return out
