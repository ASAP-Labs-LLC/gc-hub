"""v10.2 in a real browser: the From LabVision drawer's Tests button and popup
checkbox picker on the sequence builder (per-GC saved choice, unavailable list
fallback, filter, Esc + focus return, drawer refresh, per-GC isolation, contrast
and 390x844 phone layout).

Screenshots go to GC_UI_SHOTS when set.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")
pytest.importorskip("selenium.webdriver")

import run_ui_demo  # noqa: E402
from bootapp import booted, browser_sign_in, get, setup_admin  # noqa: E402
from labcore_stub import LabCoreStub  # noqa: E402
from test_ui_run_smoke import (PHONE, SIDEWAYS_JS, _open, _page_errors,  # noqa: E402
                               _run_ready, _text)
from test_ui_setup_pages_smoke import CONTRAST_JS, _driver, _js, _wait  # noqa: E402
from ui_wait import click_when_ready  # noqa: E402

SHOTS = os.environ.get("GC_UI_SHOTS")


def _shot(drv, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        drv.save_screenshot(str(Path(SHOTS) / name))


@pytest.fixture(scope="module")
def lv_hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("lvtests-ui")
    run_ui_demo.build(tmp)
    accounts = {"test operator": ("labpass-3", "Test Operator")}
    with LabCoreStub(accounts=accounts) as stub:
        stub.samples = [
            {"sample_id": "26-1183", "customer": "Acme Fuels", "test": "D2887", "status": "Logged"},
            {"sample_id": "26-1183", "customer": "Acme Fuels", "test": "D86", "status": "Logged"},
            {"sample_id": "26-1184", "customer": "Bay Diesel", "test": "D2887", "status": "Logged"},
            {"sample_id": "26-1185", "customer": "Cove Oil", "test": "D86", "status": "Logged"},
        ]
        # 12 distinct tests total so the filter box (> 10 tests) shows up
        stub.more_tests = [
            "D2887 Ext.", "D445", "D93", "D97", "D4052",
            "D5453", "D6371", "D7096", "D7501", "API Gravity",
        ]
        with booted(tmp, extra_env={"LABCORE_URL": stub.url, "LABVISION_URL": stub.url}) \
                as (port, _proc, data, _home):
            setup_admin(port, data)
            drv = _driver()
            try:
                browser_sign_in(drv, port)
                yield drv, port, stub
            finally:
                drv.quit()


def _open_drawer(drv, port, iid="gc1", theme="light", size=(1440, 900)):
    _open(drv, port, f"/instruments/{iid}/run", theme=theme, size=size)
    assert _run_ready(drv)
    trigger = "[data-testid=new-sequence]" if iid == "gc1" else "[data-testid=add-runs]"
    click_when_ready(drv, trigger)
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    click_when_ready(drv, "[data-testid=builder-labvision]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('b-drawer').hidden;"))


def test_labvision_tests_picker_flow_and_isolation(lv_hub):
    from selenium.webdriver.common.keys import Keys
    drv, port, _stub = lv_hub

    # 1. Signed out of LabVision: popup still shows saved test (D2887) and explains why rest aren't listed
    _open_drawer(drv, port, "gc1")
    assert _wait(lambda: _text(drv, "labvision-tests-btn") == "Tests: D2887")
    assert _wait(lambda: not _js(drv, "return document.getElementById('lv-signin').hidden;"))

    click_when_ready(drv, "[data-testid=labvision-tests-btn]")
    assert _wait(lambda: _js(drv, "return document.getElementById('lv-tests-dialog').open;"))
    assert _wait(lambda: "Sign in to LabVision in the From LabVision panel"
                 in (_text(drv, "labvision-tests-note") or ""))
    boxes = _js(drv, "return Array.from(document.querySelectorAll('#lvt-list input[type=checkbox]'))"
                     ".map(cb => [cb.value, cb.checked]);")
    assert boxes == [["D2887", True]]

    # Unchecking the last test disables Save and shows validation error
    _js(drv, "document.querySelector('#lvt-list input[value=\"D2887\"]').click();")
    assert _wait(lambda: _js(drv, "return document.getElementById('lvt-save').disabled;"))
    assert _text(drv, "labvision-tests-err") == "Choose at least one test."

    # Escape closes the popup (without closing the builder) and returns focus to the Tests button
    drv.switch_to.active_element.send_keys(Keys.ESCAPE)
    assert _wait(lambda: not _js(drv, "return document.getElementById('lv-tests-dialog').open;"))
    assert _js(drv, "return document.getElementById('builder').open;") is True
    assert _js(drv, "return document.activeElement.id;") == "lv-tests-btn"

    # 2. Sign in inline to LabVision -> initially only D2887 samples are shown
    drv.find_element("id", "lv-user").send_keys("test operator")
    drv.find_element("id", "lv-pass").send_keys("labpass-3")
    click_when_ready(drv, "[data-testid=labvision-signin-go]")
    assert _wait(lambda: _js(drv, "return document.getElementById('lv-signin').hidden;"))
    assert _wait(lambda: _js(drv, "return Array.from(document.querySelectorAll('#lv-list input[data-lv]'))"
                                  ".map(i => i.dataset.lv);") == ["26-1183", "26-1184"])

    # 3. Open popup with live list: filter works, check D86 + D2887 Ext., Save without admin password
    click_when_ready(drv, "[data-testid=labvision-tests-btn]")
    assert _wait(lambda: _js(drv, "return document.getElementById('lv-tests-dialog').open;"))
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#lvt-list input[type=checkbox]').length;") == 12)
    assert _js(drv, "return document.getElementById('lvt-note').hidden;") is True
    assert _js(drv, "return document.getElementById('lvt-find-wrap').hidden;") is False

    # Filter to "ext", tick D2887 Ext., clear filter, tick D86 -> all 3 preserved
    find = drv.find_element("id", "lvt-find")
    find.send_keys("ext")
    assert _wait(lambda: _js(drv, "return Array.from(document.querySelectorAll('#lvt-list input[type=checkbox]'))"
                                  ".map(cb => cb.value);") == ["D2887 Ext."])
    _js(drv, "document.querySelector('#lvt-list input[value=\"D2887 Ext.\"]').click();")
    assert _text(drv, "labvision-tests-count") == "2 tests chosen"
    _js(drv, "const f = document.getElementById('lvt-find'); f.value = ''; f.dispatchEvent(new Event('input', {bubbles: true}));")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#lvt-list input[type=checkbox]').length;") == 12)
    _js(drv, "document.querySelector('#lvt-list input[value=\"D86\"]').click();")
    assert _text(drv, "labvision-tests-count") == "3 tests chosen"

    click_when_ready(drv, "[data-testid=labvision-tests-save]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('lv-tests-dialog').open;"))
    assert not _js(drv, "return document.getElementById('admin-dialog').open;")
    assert _js(drv, "return document.activeElement.id;") == "lv-tests-btn"
    assert _wait(lambda: _text(drv, "labvision-tests-btn") == "Tests: 3 chosen")
    assert _text(drv, "labvision-saved-line") == "Saved for GC-1: D2887, D2887 Ext., D86."

    # Drawer refreshed and now includes the D86-only sample 26-1185
    assert _wait(lambda: _js(drv, "return Array.from(document.querySelectorAll('#lv-list input[data-lv]'))"
                                  ".map(i => i.dataset.lv);") == ["26-1183", "26-1184", "26-1185"])
    # Server persisted the choice for gc1, while gc2 stays at default D2887
    _, c1 = get(port, "/api/instruments/gc1/labvision/tests")
    _, c2 = get(port, "/api/instruments/gc2/labvision/tests")
    assert c1["tests"] == ["D2887", "D2887 Ext.", "D86"] and c1["saved"] is True
    assert c2["tests"] == ["D2887"] and c2["saved"] is False

    # 4. Per-GC isolation in the UI: GC-2 still shows "Tests: D2887"
    _open_drawer(drv, port, "gc2")
    assert _wait(lambda: _text(drv, "labvision-tests-btn") == "Tests: D2887")
    assert _wait(lambda: _js(drv, "return Array.from(document.querySelectorAll('#lv-list input[data-lv]'))"
                                  ".map(i => i.dataset.lv);") == ["26-1183", "26-1184"])
    assert _page_errors(drv) == []


@pytest.mark.parametrize("theme,size,tag", [
    ("light", (1440, 900), "1440-light"),
    ("dark", (1440, 900), "1440-dark"),
    ("light", PHONE, "390-light"),
])
def test_labvision_tests_drawer_and_popup_layout_and_contrast(lv_hub, theme, size, tag):
    drv, port, _stub = lv_hub
    _open_drawer(drv, port, "gc1", theme=theme, size=size)
    assert _wait(lambda: _text(drv, "labvision-tests-btn") == "Tests: 3 chosen")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#lv-list input[data-lv]').length;") == 3)
    time.sleep(0.2)
    assert _js(drv, "return document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1;"), tag
    assert _js(drv, SIDEWAYS_JS) == [], ("drawer", tag)
    assert _js(drv, CONTRAST_JS) == [], ("drawer", tag)
    if size == PHONE:
        btn_h = _js(drv, "return document.getElementById('lv-tests-btn').getBoundingClientRect().height;")
        assert btn_h >= 44, (tag, btn_h)
    _shot(drv, f"drawer-{tag}.png")

    click_when_ready(drv, "[data-testid=labvision-tests-btn]")
    assert _wait(lambda: _js(drv, "return document.getElementById('lv-tests-dialog').open;"))
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#lvt-list input[type=checkbox]').length;") == 12)
    time.sleep(0.2)
    assert _js(drv, "return document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1;"), tag
    assert _js(drv, "const d = document.getElementById('lv-tests-dialog'); return d.scrollWidth <= d.clientWidth + 1;"), tag
    assert _js(drv, SIDEWAYS_JS) == [], ("popup", tag)
    assert _js(drv, CONTRAST_JS) == [], ("popup", tag)
    if size == PHONE:
        lbl_h = _js(drv, "return document.querySelector('#lvt-list label').getBoundingClientRect().height;")
        assert lbl_h >= 44, (tag, lbl_h)
    _shot(drv, f"popup-{tag}.png")
    _js(drv, "document.getElementById('lvt-cancel').click();")
    assert _wait(lambda: not _js(drv, "return document.getElementById('lv-tests-dialog').open;"))
    assert _page_errors(drv) == []


def test_v1051_range_expansion_builder_polish_and_lv_filter(lv_hub):
    """v10.5.1: sample range expansion (4438-4442 -> 5 samples + live preview),
    quick + Blank insert, click-to-edit Lab ID, multi-select bulk remove, and
    LabVision drawer Lab ID search & date presets."""
    from selenium.webdriver.common.keys import Keys
    drv, port, _stub = lv_hub
    _open(drv, port, "/instruments/gc1/run", theme="light", size=(1440, 900))
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))

    # Sample range preview & expansion (4438-4442 -> 5 samples; 26-1183 stays single)
    scan = drv.find_element("id", "b-scan")
    scan.send_keys("4438-4442")
    assert _wait(lambda: "4438–4442 → 5 samples" in (_text(drv, "builder-range-preview") or ""))
    scan.send_keys(Keys.ENTER)
    assert _wait(lambda: _js(drv, "return Array.from(document.querySelectorAll('#b-rows tr[data-i] .lab'))"
                                  ".map(e => e.textContent);")
                 == ["Blank", "AF26", "4438", "4439", "4440", "4441", "4442"])

    # Quick + Blank insert
    click_when_ready(drv, "[data-testid=builder-add-blank]")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#b-rows tr[data-i]').length;") == 8)

    # Inline click-to-edit Lab ID (survives background /api/sequences/check render)
    _js(drv, "document.querySelector('#b-rows tr[data-i=\"2\"] td.lab').click();")
    assert _wait(lambda: _js(drv, "return !!document.querySelector('#b-rows input.lab-in');"))
    drv.switch_to.active_element.send_keys("4438-R", Keys.ENTER)
    assert _wait(lambda: _js(drv, "return document.querySelector('#b-rows tr[data-i=\"2\"] td.lab').textContent;") == "4438-R")

    # Multi-select bulk remove
    _js(drv, "document.querySelector('#b-rows input[data-bsel=\"6\"]').click();")
    _js(drv, "document.querySelector('#b-rows input[data-bsel=\"7\"]').click();")
    assert _wait(lambda: not _js(drv, "return document.getElementById('b-sel-bar').hidden;"))
    click_when_ready(drv, "[data-testid=builder-sel-del]")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#b-rows tr[data-i]').length;") == 6)

    # LabVision drawer live filter & date presets
    click_when_ready(drv, "[data-testid=builder-labvision]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('b-drawer').hidden;"))
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#lv-list input[data-lv]').length;") == 3)
    drv.find_element("id", "lv-find").send_keys("1185")
    assert _wait(lambda: _js(drv, "return Array.from(document.querySelectorAll('#lv-list input[data-lv]'))"
                                  ".map(i => i.dataset.lv);") == ["26-1185"])
    _js(drv, "const f = document.getElementById('lv-find'); f.value = ''; f.dispatchEvent(new Event('input', {bubbles: true}));")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#lv-list input[data-lv]').length;") == 3)
    assert _page_errors(drv) == []
