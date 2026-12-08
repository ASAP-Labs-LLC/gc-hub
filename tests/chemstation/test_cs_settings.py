"""cs_settings (master plan §3.2): DEFAULTS, RESULT_COLUMNS, clean, from_row."""
from __future__ import annotations

import json

import pytest

import cs_rules
import cs_settings
from cs_settings import CsSettingsError, clean


@pytest.fixture()
def unlocked(monkeypatch):
    """The settings rules as they are once the v9.0.1 bridge lock is lifted
    (the lock itself: test_bridge_lock.py)."""
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", False)


def test_defaults_are_the_contract():
    assert cs_settings.DEFAULTS == {
        "bridge_enabled": False, "cs_instrument": 1, "dde_service": None, "cs_inst_name": None,
        "log_bridge": False,                                    # v9.1
        "tray_size": 100, "blank_vial": 1, "qc_vial": 2, "cal_vial": 100,
        "cal_name": None, "default_method": None,
        "stuck_minutes": 10, "verdict_minutes": 20, "qc_columns": {},
        "macro_mode": "cp", "macro_cp_guard": True,
        "macro_cmd_encoding": "utf-16-le", "macro_install_allowed": False,
        "abort_wait_s": 60, "run_minutes": {}}             # v9.5: phase 0 decides


def test_result_columns_are_distills_26_numeric_columns():
    assert len(cs_settings.RESULT_COLUMNS) == 26
    assert cs_settings.RESULT_COLUMNS[0] == "2887 IBP"
    assert cs_settings.RESULT_COLUMNS[-1] == "D86 FBP"
    pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    pytest.importorskip("netCDF4")
    pytest.importorskip("plotly")
    import distill
    assert cs_settings.RESULT_COLUMNS == tuple(distill.CSV_HEADER[2:28])


def test_clean_none_is_a_copy_of_the_defaults():
    out = clean(None)
    assert out == cs_settings.DEFAULTS
    out["qc_columns"]["x"] = "2887 T90"
    assert cs_settings.DEFAULTS["qc_columns"] == {}


def test_clean_updates_base_with_known_keys(unlocked):
    base = clean({"tray_size": 50, "cal_vial": 50})
    out = clean({"bridge_enabled": True, "cal_name": "CAL MIX", "default_method": "D2887.M",
                 "qc_columns": {"T90 test": "2887 T90"}}, base=base)
    assert out["tray_size"] == 50 and out["cal_vial"] == 50
    assert out["bridge_enabled"] is True and out["cal_name"] == "CAL MIX"
    assert out["default_method"] == "D2887.M"
    assert out["qc_columns"] == {"T90 test": "2887 T90"}
    assert base["bridge_enabled"] is False


def test_empty_strings_mean_none():
    out = clean({"dde_service": "  ", "cs_inst_name": "", "cal_name": "", "default_method": " "})
    assert out["dde_service"] is None and out["cs_inst_name"] is None
    assert out["cal_name"] is None and out["default_method"] is None
    assert clean({"cal_name": " CAL MIX "})["cal_name"] == "CAL MIX"


@pytest.mark.parametrize("raw,field", [
    ({"nope": 1}, "_"),
    ({"bridge_enabled": 1}, "bridge_enabled"),
    ({"bridge_enabled": "true"}, "bridge_enabled"),
    ({"cs_instrument": 0}, "cs_instrument"),
    ({"cs_instrument": 9}, "cs_instrument"),
    ({"cs_instrument": True}, "cs_instrument"),
    ({"dde_service": "bad;name"}, "dde_service"),
    ({"cs_inst_name": 'GC "2"'}, "cs_inst_name"),
    ({"cs_inst_name": "GC,2"}, "cs_inst_name"),
    ({"cs_inst_name": "G" * 41}, "cs_inst_name"),
    ({"cs_inst_name": 2}, "cs_inst_name"),
    ({"tray_size": 0}, "tray_size"),
    ({"tray_size": 151}, "tray_size"),
    ({"tray_size": 100.0}, "tray_size"),
    ({"tray_size": 50}, "cal_vial"),
    ({"blank_vial": 0}, "blank_vial"),
    ({"qc_vial": True}, "qc_vial"),
    ({"qc_vial": 1}, "qc_vial"),
    ({"cal_vial": 2}, "cal_vial"),
    ({"cal_vial": 1}, "cal_vial"),
    ({"cal_name": "CAL,1"}, "cal_name"),
    ({"cal_name": 'CAL "A"'}, "cal_name"),
    ({"default_method": "D2887"}, "default_method"),
    ({"default_method": "C:\\M\\D2887.M"}, "default_method"),
    ({"stuck_minutes": 1}, "stuck_minutes"),
    ({"stuck_minutes": 121}, "stuck_minutes"),
    ({"verdict_minutes": 4}, "verdict_minutes"),
    ({"verdict_minutes": 241}, "verdict_minutes"),
    ({"qc_columns": []}, "qc_columns"),
    ({"qc_columns": {"t": "2887 T99"}}, "qc_columns"),
    ({"qc_columns": {"t": "Lab ID"}}, "qc_columns"),
    ({"qc_columns": {"": "2887 T90"}}, "qc_columns"),
    ({"qc_columns": {"x" * 201: "2887 T90"}}, "qc_columns"),
    ({"qc_columns": {f"t{i}": "2887 T90" for i in range(21)}}, "qc_columns"),
])
def test_clean_refuses(raw, field):
    with pytest.raises(CsSettingsError) as info:
        clean(raw)
    assert info.value.field == field
    assert info.value.message


def test_cs_inst_name_is_chemstations_own_name_for_the_gc():
    # None means "send the instrument's display name"; a saved name is sent instead.
    assert clean(None)["cs_inst_name"] is None
    assert clean({"cs_inst_name": "GC 2"})["cs_inst_name"] == "GC 2"
    assert clean({"cs_inst_name": "  Instrument_1 "})["cs_inst_name"] == "Instrument_1"
    assert clean({"cs_inst_name": "G" * 40})["cs_inst_name"] == "G" * 40
    assert clean({"cs_inst_name": None}, base=clean({"cs_inst_name": "GC 2"}))["cs_inst_name"] is None


def test_clean_refuses_a_non_mapping():
    with pytest.raises(CsSettingsError) as info:
        clean(["bridge_enabled"])
    assert info.value.field == "_"


def test_clean_accepts_the_edges(unlocked):
    out = clean({"tray_size": 150, "blank_vial": 150, "qc_vial": 149, "cal_vial": 1,
                 "stuck_minutes": 2, "verdict_minutes": 240, "cs_instrument": 8,
                 "dde_service": "HPCore", "cal_name": "C" * 40,
                 "qc_columns": {f"t{i}": "D86 T50" for i in range(20)}})
    assert out["tray_size"] == 150 and len(out["qc_columns"]) == 20


def test_error_is_a_value_error():
    assert issubclass(CsSettingsError, ValueError)


def test_from_row_round_trip(unlocked):
    saved = clean({"bridge_enabled": True, "tray_size": 60, "cal_vial": 60, "cs_inst_name": "GC 2"})
    assert cs_settings.from_row(json.dumps(saved)) == saved


@pytest.mark.parametrize("text", [None, "", "   ", "not json", "[1, 2]", '"text"',
                                  json.dumps({"tray_size": 999}), "[" * 100000])
def test_from_row_bad_or_absent_gives_defaults(text):
    assert cs_settings.from_row(text) == cs_settings.DEFAULTS


def test_from_row_drops_keys_from_a_newer_release(unlocked):
    text = json.dumps({"bridge_enabled": True, "camera": {"on": True}})
    out = cs_settings.from_row(text)
    assert out["bridge_enabled"] is True and "camera" not in out


def test_from_row_returns_a_fresh_copy():
    out = cs_settings.from_row(None)
    out["qc_columns"]["x"] = "2887 T90"
    assert cs_settings.from_row(None)["qc_columns"] == {}


LEM = "ASTM D2887/D86 - Distillation in Petroleum Products, "


@pytest.mark.parametrize("name,column", [
    (LEM + "IBP", "2887 IBP"),
    (LEM + "5% Recovery", "2887 T5"),
    (LEM + "10% Recovery", "2887 T10"),
    (LEM + "20% Recovery", "2887 T20"),
    (LEM + "30% Recovery", "2887 T30"),
    (LEM + "40% Recovery", "2887 T40"),
    (LEM + "50% Recovery", "2887 T50"),
    (LEM + "60% Recovery", "2887 T60"),
    (LEM + "70% Recovery", "2887 T70"),
    (LEM + "80% Recovery", "2887 T80"),
    (LEM + "90% Recovery", "2887 T90"),
    (LEM + "95% Recovery", "2887 T95"),
    (LEM + "FBP", "2887 FBP"),
    ("IBP", "2887 IBP"),
    ("90% recovery", "2887 T90"),
    ("  fbp  ", "2887 FBP"),
    ("Distillation FBP", "2887 FBP"),
    (LEM + "15% Recovery", None),
    (LEM + "100% Recovery", None),
    (LEM + "90% Recovered", None),
    (LEM + "Density", None),
    ("IBP, Density", None),
    ("", None),
    (None, None),
    (90, None),
])
def test_default_qc_column(name, column):
    assert cs_settings.default_qc_column(name) == column


def test_qc_columns_for_saved_pairing_wins():
    tests = [LEM + "IBP", LEM + "90% Recovery", "Odd test"]
    settings = clean({"qc_columns": {LEM + "90% Recovery": "D86 T90", "Odd test": "2887 T50"}})
    assert cs_settings.qc_columns_for(settings, tests) == {
        LEM + "IBP": "2887 IBP", LEM + "90% Recovery": "D86 T90", "Odd test": "2887 T50"}


def test_qc_columns_for_defaults_and_unpaired():
    tests = (LEM + "FBP", "Density")
    assert cs_settings.qc_columns_for(cs_settings.DEFAULTS, tests) == {
        LEM + "FBP": "2887 FBP", "Density": None}
    assert cs_settings.qc_columns_for({}, tests) == {LEM + "FBP": "2887 FBP", "Density": None}
