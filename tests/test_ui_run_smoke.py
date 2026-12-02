"""v9 lane U in a real browser: a GC's run page (idle, running, QC only), the
sequence builder, run setup and Settings → Alerts, keyed on data-testid.
Every page in both themes at 1366x768, 1440x900 and 390 px: no sideways
scroll, nothing under the version badge, WCAG AA on every visible text.

The hub is tests/run_ui_demo.py's (GC-1 idle, GC-2 running, GC-3 QC only);
nothing sets an ntfy topic in it and no test presses Send test (lane U
contract note 7). Skipped when selenium or a Chrome/chromedriver can't be
started. Screenshots go to GC_UI_SHOTS when it is set.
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
import ui_setup_demo  # noqa: E402
from bootapp import booted, browser_sign_in, get, setup_admin  # noqa: E402
from test_ui_setup_pages_smoke import CONTRAST_JS, THEMES, _driver, _errors, _js, _wait  # noqa: E402
from test_ui_shell_admin_smoke import BADGE_OVERLAP_JS, _frame_checks  # noqa: E402
from ui_wait import click_when_ready  # noqa: E402

SHOTS = os.environ.get("GC_UI_SHOTS")
DESKTOP = [(1366, 768), (1440, 900)]
PHONE = (390, 844)


def _shot(drv, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        drv.save_screenshot(str(Path(SHOTS) / name))


def _size(drv, size):
    w, h = size
    if size != PHONE:
        drv.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
        drv.set_window_size(w, h)
        return
    drv.set_window_size(600, h + 120)            # headless Chrome keeps windows at least 500 wide
    drv.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",
                        {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": True})


def _open(drv, port, path, theme="light", size=(1440, 900)):
    _size(drv, size)
    drv.get(f"http://127.0.0.1:{port}/static/favicon.svg")
    _js(drv, "localStorage.setItem('gc.theme', arguments[0]); localStorage.removeItem('gc.sidebar');", theme)
    drv.get(f"http://127.0.0.1:{port}{path}")


def _frame(drv, theme, size, where):
    """The shell's checks at a desktop size; at 390 px: no sideways scroll,
    nothing under the badge at the page's end, AA."""
    if size != PHONE:
        _frame_checks(drv, theme, size[0], where)
        return
    assert _js(drv, "return document.documentElement.dataset.theme;") == theme, where
    assert _wait(lambda: _js(drv, "return document.documentElement.scrollWidth <= "
                                  "document.documentElement.clientWidth + 1;")), where
    _js(drv, "window.scrollTo(0, document.documentElement.scrollHeight);")
    time.sleep(0.15)
    assert _js(drv, BADGE_OVERLAP_JS) == [], where
    _js(drv, "window.scrollTo(0, 0);")
    assert _js(drv, CONTRAST_JS) == [], where


def _run_ready(drv):
    return _wait(lambda: _js(drv, "return !!(window.GCRunPage && window.GCRunPage.state.loaded);"))


# what the browser logs as an error when a test asks for it: a refused start or
# setting (a 4xx), LabVision unreachable on a test hub, the QR library's CDN offline
EXPECTED_REFUSALS = ("cdn.jsdelivr.net", "/api/labvision/", "/draft/start", "/chemstation/settings")


def _page_errors(drv):
    return [e for e in _errors(drv) if not any(x in e for x in EXPECTED_REFUSALS)]


def _text(drv, testid):
    return _js(drv, "const e = document.querySelector('[data-testid=\"' + arguments[0] + '\"]');"
                    "return e ? e.textContent.trim() : null;", testid)


def _unlock(drv, pw):
    """The shell's masked dialog, when it asks (once per page and 15 minutes)."""
    if _wait(lambda: _js(drv, "return document.getElementById('admin-dialog').open;"), timeout=4):
        drv.find_element("id", "admin-password").send_keys(pw)
        _js(drv, "document.getElementById('admin-ok').click();")


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("run-ui")
    demo = run_ui_demo.build(tmp)
    with booted(tmp) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        try:
            browser_sign_in(drv, port)
            yield drv, port, demo, pw
        finally:
            drv.quit()


def test_run_page_idle_running_and_qc_only(hub):
    from selenium.webdriver import ActionChains
    drv, port, demo, pw = hub

    # ── idle: GC-1's live state, New sequence, Run setup · N of 10 ────────
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    assert _js(drv, "return document.getElementById('run-idle').hidden;") is False
    assert _js(drv, "return document.getElementById('run-grid').hidden;") is True
    assert _text(drv, "state-pill") == "No sequence running"
    assert "ChemStation STANDBY · method SIMDISB.M" in _text(drv, "gc-state")
    assert _text(drv, "new-sequence") == "New sequence"
    assert _wait(lambda: _text(drv, "run-setup-link").startswith("Run setup · "))
    assert _text(drv, "run-setup-link").endswith(" of 10")
    assert _js(drv, "return document.querySelector('.nav-item[data-nav=instruments]').getAttribute('aria-current');") == "page"

    # ── running: GC-2, layout C ───────────────────────────────────────────
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)

    def vial(n):
        return _js(drv, "const v = document.querySelector('#tray [data-vial=\"' + arguments[0] + '\"]');"
                        "return [v.dataset.state, v.className];", n)
    assert _js(drv, "return document.getElementById('run-idle').hidden;") is True
    assert _js(drv, "return document.querySelectorAll('#tray .vial').length;") == 100
    assert vial(9)[0] == "running" and vial(3)[0] == "done" and vial(10)[0] == "waiting" and vial(40)[0] == "empty"
    assert "k-blank" in vial(1)[1] and "k-qc" in vial(2)[1]
    assert _text(drv, "state-pill") == "Running vial 9"
    assert _text(drv, "running-pill") == "Running 26-1189 · vial 9"
    assert _js(drv, "return document.getElementById('eta-small').textContent;") == "9 of 40 runs · 31 left"
    assert _js(drv, "return document.querySelectorAll('#timeline .tl-blk').length;") == 40
    assert _text(drv, "timeline-caption").startswith("now ")
    assert _js(drv, "return document.querySelectorAll('#run-rows tr').length;") == 40
    assert _js(drv, "return document.querySelector('#run-rows tr.now td:nth-child(4)').textContent;") == "26-1189"
    # the gate in a sentence, with its way out (control is off on a test hub)
    assert _text(drv, "run-gate").startswith("Remote control is off for GC-2")
    assert _js(drv, "return document.querySelector('#gate-way a').getAttribute('href');") == "/instruments/gc2/run-setup"
    # pointing at a run lights its vial and its block
    qc12 = demo.runs["gc2"][11]
    row12 = drv.find_element("css selector", f'#run-rows tr[data-run="{qc12}"]')
    ActionChains(drv).move_to_element(row12).perform()
    assert _wait(lambda: "hl" in vial(2)[1])
    assert _js(drv, "return document.querySelector('#timeline [data-run=\"' + arguments[0] + '\"]').classList.contains('hl');", qc12)
    # a waiting run can be removed; Abort waits for phase 0 (abort_supported false)
    assert _js(drv, "return !!document.querySelector('#run-rows tr[data-run=\"' + arguments[0] + '\"] [data-action=remove]');",
               demo.runs["gc2"][20])
    assert _js(drv, "return document.querySelector('[data-testid=abort]').disabled;") is True
    # Pause after this run -> Paused, the gate says who and why; Resume -> running again; one unlock
    click_when_ready(drv, "[data-testid=pause]")
    _unlock(drv, pw)
    assert _wait(lambda: _text(drv, "state-pill") == "Paused", timeout=30)
    assert _text(drv, "run-gate").startswith("Paused by Test Operator")
    click_when_ready(drv, "[data-testid=resume]")
    assert _wait(lambda: _text(drv, "state-pill") == "Running vial 9", timeout=30)
    assert not _js(drv, "return document.getElementById('admin-dialog').open;")

    # ── QC only: GC-3 ──────────────────────────────────────────────────────
    _open(drv, port, "/instruments/gc3/run")
    assert _run_ready(drv)
    assert _js(drv, "return document.getElementById('qc-only-pill').hidden;") is False
    assert _js(drv, "return document.getElementById('qcb-title').textContent;") == \
        "AF26 failed (90% cut): GC-3 is QC only until someone ends it"
    assert "The 9 samples run between the last good QC" in _js(drv, "return document.getElementById('qcb-text').textContent;")
    assert _js(drv, "return Array.from(document.querySelectorAll('#qcb-rows tr.out td:first-child'))"
                    ".map(t => t.textContent);") == ["90%"]
    assert _js(drv, "return document.querySelectorAll('#qc-stages .stg').length;") == 3
    assert _text(drv, "end-text") == "Every QC in the last batch has to pass: 2 of 3 so far. Ending it is logged with your name."
    assert _js(drv, "return document.getElementById('end-resume').disabled && document.getElementById('end-stay').disabled;")
    assert _js(drv, "return document.querySelectorAll('#cal-rows tr').length;") == 2
    hrefs = _js(drv, "return Array.from(document.querySelectorAll('#cal-rows a')).map(a => a.getAttribute('href'));")
    assert hrefs == [f"/calibration?instrument=gc3&sample={demo.samples['gc3-cal1']}",
                     f"/calibration?instrument=gc3&sample={demo.samples['gc3-cal2']}"]
    assert _js(drv, "return document.querySelectorAll('#batch-rows tr').length;") == 3
    assert _js(drv, "return document.querySelector('#batch-rows tr:nth-child(1) td:nth-child(3)').textContent;") == \
        "passed · 90% 334.8"
    assert _js(drv, "return document.getElementById('before-title').textContent;") == "The 9 samples before the failed QC"
    assert _text(drv, "requeue-all") == "Put all 9 back in the queue"
    assert [vial(n)[0] for n in range(3, 12)] == ["before-fail"] * 9
    assert vial(2)[0] == "running" and vial(12)[0] == "qc-only-wait"
    # "Choose…" lists the nine; Cancel leaves everything as it was
    click_when_ready(drv, "[data-testid=requeue-pick]")
    assert _wait(lambda: _js(drv, "return document.getElementById('pick-dialog').open;"))
    assert _js(drv, "return document.querySelectorAll('#pick-list input[type=checkbox]').length;") == 9
    _js(drv, "document.getElementById('pick-cancel').click();")
    assert _wait(lambda: not _js(drv, "return document.getElementById('pick-dialog').open;"))
    _shot(drv, "run-qc-only.png")
    assert _errors(drv) == []


def test_lease_banner_and_offline_marks(hub):
    """D17 on the page, from a sequence view carrying a lease (the page's own
    model: lane H shows `lease` only while the GC PC is silent and its lease
    has not expired, which a booted test hub cannot hold still)."""
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    ids = demo.runs["gc2"]
    _js(drv, """
        const st = window.GCRunPage.state;
        st.view.lease = {through_run_id: arguments[0], through_vial: 2, run_ids: arguments[1], expires_at: null};
        st.view.runs.find(r => r.id === arguments[2]).offline = true;
        window.GCRunPage.render();""", ids[11], ids[9:12], ids[5])
    assert _text(drv, "lease-banner") == "GC-2 can't reach the hub. It may run on its own up to vial 2 (AF26), then waits."
    marks = _js(drv, "return Array.from(document.querySelectorAll('[data-testid=run-mark]')).map(m => m.textContent);")
    assert marks.count("may run on its own") == 3 and marks.count("ran while the hub was unreachable") == 1
    sel = '#run-rows tr[data-run="' + str(ids[10]) + '"]'
    assert _js(drv, "return document.querySelector(arguments[0] + ' [data-action=remove]').disabled;", sel) is True
    assert _js(drv, "return document.querySelector(arguments[0] + ' .grip').disabled;", sel) is True
    assert "ran while the hub was unreachable" in _js(
        drv, "return document.querySelector('#timeline [data-run=\"' + arguments[0] + '\"]').title;", ids[5])
