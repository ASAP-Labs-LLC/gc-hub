"""v10.2: which LabVision tests a GC's "From LabVision" list asks for
(``labvision_choice``). Per GC, in ``settings_kv`` (no schema step: v10.1.0
never reads the key), D2887 until someone saves a choice, 1 to 20 short
printable names, each change an ``instrument_events`` row and an app.log line
by ``web_auth.actor()``."""
from __future__ import annotations

import json
import logging

import pytest

from lane_h_helpers import cshub  # noqa: F401

import labvision
import labvision_choice as lc
import store
from cs_status import BadRequest

BY = "Ryan C (10.0.0.5)"


def test_the_default_is_today_s_list(cshub):
    assert labvision.D2887_TESTS == ("D2887",)
    got = lc.chosen("gc2", db=cshub.db)
    assert got == {"instrument_id": "gc2", "tests": ["D2887"], "default": ["D2887"],
                   "saved": False, "by": None, "at": None}
    assert lc.tests_for("gc2", db=cshub.db) == ("D2887",)
    assert store.settings_kv.get("labvision_tests:gc2", db=cshub.db) is None


def test_a_choice_is_kept_until_someone_changes_it(cshub):
    out = lc.save("gc2", ["D2887 Ext.", "D2887"], by=BY, name="GC-2", db=cshub.db)
    assert out["changed"] is True and out["saved"] is True
    assert out["tests"] == ["D2887", "D2887 Ext."]              # sorted A-Z
    assert out["by"] == BY and out["at"]
    assert lc.tests_for("gc2", db=cshub.db) == ("D2887", "D2887 Ext.")
    raw = json.loads(store.settings_kv.get("labvision_tests:gc2", db=cshub.db))
    assert raw["tests"] == ["D2887", "D2887 Ext."] and raw["by"] == BY
    again = lc.save("gc2", ["D86"], by="Jane Doe (10.0.0.6)", name="GC-2", db=cshub.db)
    assert again["tests"] == ["D86"] and lc.tests_for("gc2", db=cshub.db) == ("D86",)


def test_one_gc_s_choice_never_reaches_another(cshub):
    lc.save("gc2", ["D2887 Ext."], by=BY, name="GC-2", db=cshub.db)
    assert lc.tests_for("gc1", db=cshub.db) == ("D2887",)
    assert lc.chosen("gc1", db=cshub.db)["saved"] is False
    lc.save("gc1", ["D86"], by=BY, name="GC-1", db=cshub.db)
    assert lc.tests_for("gc2", db=cshub.db) == ("D2887 Ext.",)
    assert lc.tests_for("gc1", db=cshub.db) == ("D86",)


def test_each_change_is_an_event_and_a_log_line(cshub, caplog):
    caplog.set_level(logging.INFO, logger="labvision")
    lc.save("gc2", ["D2887", "D2887 Ext."], by=BY, name="GC-2", db=cshub.db)
    events = [e for e in store.instrument_events.list("gc2", db=cshub.db) if e["kind"] == "labvision_tests"]
    assert len(events) == 1
    assert events[0]["by"] == BY
    assert events[0]["detail"] == {"tests": ["D2887", "D2887 Ext."], "before": ["D2887"]}
    lines = [r.getMessage() for r in caplog.records if "LabVision tests for" in r.getMessage()]
    assert lines == ["LabVision tests for GC-2: D2887, D2887 Ext. (by Ryan C (10.0.0.5))"]


def test_saving_the_same_choice_again_changes_nothing(cshub, caplog):
    caplog.set_level(logging.INFO, logger="labvision")
    lc.save("gc2", ["D2887", "D86"], by=BY, name="GC-2", db=cshub.db)
    out = lc.save("gc2", ["d86 ", "D2887"], by=BY, name="GC-2", db=cshub.db)
    # "d86" differs only in letter case: LabVision's parse_multi would drop it as a repeat,
    # and the saved names are kept as LabVision spells them
    assert out["changed"] is True and out["tests"] == ["D2887", "d86"]
    out = lc.save("gc2", ["d86", "D2887"], by=BY, name="GC-2", db=cshub.db)
    assert out["changed"] is False
    assert len([e for e in store.instrument_events.list("gc2", db=cshub.db)
                if e["kind"] == "labvision_tests"]) == 2


def test_saving_the_default_while_nothing_is_saved_changes_nothing(cshub):
    out = lc.save("gc2", ["D2887"], by=BY, name="GC-2", db=cshub.db)
    assert out["changed"] is False and out["saved"] is False     # nothing to change


@pytest.mark.parametrize("raw,words", [
    ([], "Choose at least one test."),
    (["  "], "Choose at least one test."),
    ([f"T{i}" for i in range(21)], "Choose 20 tests at most."),
    (["D2887", "x" * 81], "A test's name is 1 to 80 printable characters."),
    (["D2887\nD86"], "A test's name is 1 to 80 printable characters."),
    (["D2887\t"], None),                          # trimmed: fine
    (["D 2887"], "A test's name is 1 to 80 printable characters."),
    (["D2887", 5], "A test's name is 1 to 80 printable characters."),
    ("D2887", "tests must be a list of test names"),
    (None, "tests must be a list of test names"),
])
def test_what_a_choice_may_be(raw, words):
    if words is None:
        assert lc.clean(raw) == ["D2887"]
        return
    with pytest.raises(BadRequest) as exc:
        lc.clean(raw)
    assert str(exc.value) == words


def test_twenty_tests_and_eighty_characters_are_allowed():
    assert len(lc.clean([f"T{i:02d}" for i in range(20)])) == 20
    assert lc.clean(["x" * 80]) == ["x" * 80]
    # 21 names that are 20 once repeats are dropped
    assert len(lc.clean([f"T{i:02d}" for i in range(20)] + ["t00"])) == 20


def test_a_damaged_row_reads_as_the_default(cshub):
    for raw in ("not json", json.dumps({"tests": []}), json.dumps({"tests": "D86"}),
                json.dumps(["D86"]), json.dumps({"tests": ["ok", "bad\nname"]})):
        store.settings_kv.set("labvision_tests:gc2", raw, db=cshub.db)
        assert lc.tests_for("gc2", db=cshub.db) == ("D2887",), raw
        assert lc.chosen("gc2", db=cshub.db)["saved"] is False


def test_the_event_kind_is_known():
    assert "labvision_tests" in store.EVENT_KINDS
