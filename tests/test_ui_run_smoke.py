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

import cs_rules  # noqa: E402
import run_ui_demo  # noqa: E402
import ui_setup_demo  # noqa: E402
from bootapp import (booted, browser_sign_in, get, setup_admin, sign_in,  # noqa: E402
                     unlocked_bridge_cmd)
from test_ui_setup_pages_smoke import CONTRAST_JS, THEMES, _driver, _errors, _js, _wait  # noqa: E402
from test_ui_shell_admin_smoke import BADGE_OVERLAP_JS, _frame_checks  # noqa: E402
# at 390 px the mobile smoke's check: a closed <details> (Settings' server folders) is still laid
# out by Chrome, and a box clipped by a scrolling ancestor is not under the badge
from test_ui_mobile_smoke import BADGE_OVERLAP_JS as PHONE_BADGE_OVERLAP_JS  # noqa: E402
from ui_wait import click_when_ready  # noqa: E402
from test_rollback_boot import _releases  # noqa: E402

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


# Every box that scrolls sideways on the page, the builder sheet's included (lane U
# review: a 390 px phone never scrolls a table sideways on the run pages). Settings
# and Admin keep their own phone patterns: the section strip and the standards table
# scroll in their card (mobile.css).
SIDEWAYS_JS = r"""
const out = [];
for (const el of document.querySelectorAll('*')) {
  const cs = getComputedStyle(el);
  if (!/(auto|scroll)/.test(cs.overflowX) || cs.display === 'none' || el.closest('[hidden]')) continue;
  if (el.id === 'set-nav' || el.classList.contains('adm-nav') || el.closest('#standards')) continue;
  if (!el.getBoundingClientRect().width) continue;
  if (el.scrollWidth > el.clientWidth + 1) out.push((el.id || el.className) + ' ' + el.scrollWidth + '>' + el.clientWidth);
}
return out;
"""


def _frame(drv, theme, size, where):
    """The shell's checks at a desktop size; at 390 px: no sideways scroll,
    nothing under the badge at the page's end, AA."""
    if size != PHONE:
        _frame_checks(drv, theme, size[0], where)
        return
    assert _js(drv, "return document.documentElement.dataset.theme;") == theme, where
    assert _wait(lambda: _js(drv, "return document.documentElement.scrollWidth <= "
                                  "document.documentElement.clientWidth + 1;")), where
    assert _js(drv, SIDEWAYS_JS) == [], where
    _js(drv, "window.scrollTo(0, document.documentElement.scrollHeight);")
    time.sleep(0.15)
    assert _js(drv, PHONE_BADGE_OVERLAP_JS) == [], where
    _js(drv, "window.scrollTo(0, 0);")
    assert _js(drv, CONTRAST_JS) == [], where


def _run_ready(drv):
    return _wait(lambda: _js(drv, "return !!(window.GCRunPage && window.GCRunPage.state.loaded);"))


# what the browser logs as an error when a test asks for it: a refused start or
# setting (a 4xx), LabVision unreachable on a test hub, and the Calibration page's
# own 409 for GC-3, which has no calibration CDF (it says so)
EXPECTED_REFUSALS = ("/api/labvision/", "/draft/start", "/chemstation/settings",
                     "/api/instruments/gc3/calibration - ")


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


@pytest.fixture(scope="module")
def hub_unlocked(tmp_path_factory):
    """The same demo on a hub with v9.0.1's bridge lock lifted (test-only:
    bootapp.unlocked_bridge_cmd), for what run setup offers once a later
    release unlocks it."""
    tmp = tmp_path_factory.mktemp("run-ui-unlocked")
    demo = run_ui_demo.build(tmp)
    with booted(tmp, cmd=unlocked_bridge_cmd()) as (port, _proc, data, _home):
        sign_in(port, data)                       # booted(cmd=) leaves it to us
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
    if cs_rules.BRIDGE_LOCKED:      # v9.0.1: GC-1's row was saved on (v9.0.0), stored off;
        # v9.1: the line is about reading ChemStation's log (not asked for here)
        assert _wait(lambda: _text(drv, "gc-state")
                     == "Not reading ChemStation's log for this GC: turn it on in Run setup.")
    else:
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
    # one pill for the sequence's state, one for the run injecting, the latest QC's (lane U review)
    assert _text(drv, "state-pill") == "Running"
    assert _text(drv, "running-pill") == "26-1189 · vial 9"
    assert _text(drv, "qc-pill").startswith("QC passed ")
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
    assert _wait(lambda: _text(drv, "state-pill") == "Running", timeout=30)
    assert not _js(drv, "return document.getElementById('admin-dialog').open;")

    # ── QC only: GC-3 ──────────────────────────────────────────────────────
    _open(drv, port, "/instruments/gc3/run")
    assert _run_ready(drv)
    assert _js(drv, "return document.getElementById('qc-only-pill').hidden;") is False
    # QC only holds the samples: the state is "held before" the first waiting sample's vial,
    # and the ETA is on hold (spec §13), whatever the estimate says
    assert _text(drv, "state-pill") == "Held before vial 12 · 23 waiting"
    assert _js(drv, "return document.getElementById('eta-big').textContent;") == "on hold"
    small = _js(drv, "return document.getElementById('eta-small').textContent;")
    assert small.startswith("was ~") and small.endswith(" · a new time when it resumes")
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


def test_a_refused_bar_action_stays_in_the_bar(hub):
    """Lane U contract note 4: a 409 from the run bar's own actions (here a Resume
    that raced another person's) is shown in the bar, in words, until the next
    action; never only in a toast."""
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    # the page believes it is paused: set, drawn and clicked in one script, so a
    # live reload (the hub's data: running) can't take Resume away in between
    assert _js(drv, "window.GCRunPage.state.view.sequence.state = 'paused'; window.GCRunPage.render();"
                    "const b = document.querySelector('[data-testid=resume]'); if (b) b.click(); return !!b;")
    _unlock(drv, pw)
    assert _wait(lambda: _text(drv, "bar-msg") == "Only a paused sequence can be resumed.", timeout=30)
    assert _js(drv, "return document.getElementById('bar-msg').hidden;") is False
    time.sleep(6)                                   # a toast would have gone by now
    assert _text(drv, "bar-msg") == "Only a paused sequence can be resumed."
    assert _wait(lambda: _text(drv, "state-pill") == "Running", timeout=30)
    click_when_ready(drv, "[data-testid=pause]")
    assert _wait(lambda: _text(drv, "state-pill") == "Paused", timeout=30)
    assert _js(drv, "return document.getElementById('bar-msg').hidden;") is True
    click_when_ready(drv, "[data-testid=resume]")
    assert _wait(lambda: _text(drv, "state-pill") == "Running", timeout=30)
    assert [e for e in _page_errors(drv) if "/resume" not in e] == []      # the refused resume's 409 only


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


def _brows(drv):
    """The builder's rows: [vial shown, name, kind]."""
    return _js(drv, "return Array.from(document.querySelectorAll('#b-rows tr[data-i]')).map(t => "
                    "[t.querySelector('input.vial-in').value, t.querySelector('.lab').textContent, t.querySelector('select').value]);")


def _vial_input(drv, i):
    return drv.find_element("css selector", f'#b-rows input.vial-in[data-v="{i}"]')


def _type_vial(drv, i, text):
    """Type a vial into row i the way a person's edit ends: one change event
    (WebDriver's clear() fires its own change, which re-renders the rows)."""
    _js(drv, "const el = document.querySelector('#b-rows input.vial-in[data-v=\"' + arguments[0] + '\"]');"
             "el.focus(); el.value = arguments[1]; el.dispatchEvent(new Event('change', {bubbles: true}));", i, text)


def test_builder_scan_paste_csv_pin_clash_insert_save(hub, tmp_path):
    from selenium.webdriver import ActionChains
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    # D9: a Blank and the QC sample first (LEM's QC sample for GC-1's machine: AF26)
    assert _wait(lambda: _brows(drv) == [["1", "Blank", "blank"], ["2", "AF26", "qc"]])
    assert _wait(lambda: _js(drv, "return document.getElementById('b-method').value;") == "SIMDISB.M")
    assert _text(drv, "builder-saved") == "Not saved to the hub yet"

    # the scan box: Enter adds one; commas and semicolons split; a paste with line breaks adds each
    scan = drv.find_element("id", "b-scan")
    scan.send_keys("26-1183", Keys.ENTER)
    scan.send_keys("26-1184, 26-1185;26-1186", Keys.ENTER)
    _js(drv, "const dt = new DataTransfer(); dt.setData('text/plain', '26-1187\\n26-1188\\n');"
             "document.getElementById('b-scan').dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));")
    assert _wait(lambda: [r[1] for r in _brows(drv)] ==
                 ["Blank", "AF26", "26-1183", "26-1184", "26-1185", "26-1186", "26-1187", "26-1188"])
    assert [r[0] for r in _brows(drv)] == ["1", "2", "3", "4", "5", "6", "7", "8"]
    assert _text(drv, "builder-count") == "8 runs · vials follow the run order"
    assert _text(drv, "builder-done-at").startswith("8 runs · done ~") and _text(drv, "builder-done-at").endswith(" if started now")

    # pin a vial by typing it; the rows after it follow the run order around it
    _type_vial(drv, 5, "20")
    assert _wait(lambda: [r[0] for r in _brows(drv)] == ["1", "2", "3", "4", "5", "20", "6", "7"])
    assert "set" in _vial_input(drv, 5).get_attribute("class")
    assert _text(drv, "builder-count") == "8 runs · 1 vial pinned by hand"
    # pointing at the row lights its vial in the tray
    ActionChains(drv).move_to_element(drv.find_element("css selector", '#b-rows tr[data-i="5"] .lab')).perform()
    assert _wait(lambda: _js(drv, "return document.querySelector('#b-tray [data-vial=\"20\"]').classList.contains('hl');"))

    # two rows on one vial: both red, a note on each, the tray's vial red; start refuses
    _type_vial(drv, 7, "20")
    assert _wait(lambda: "clash" in _vial_input(drv, 7).get_attribute("class"))
    notes = _js(drv, "return Array.from(document.querySelectorAll('#b-rows .b-note.bad')).map(n => n.textContent);")
    assert notes == ["vial 20 is used twice", "vial 20 is used twice"]
    assert _js(drv, "return document.querySelector('#b-tray [data-vial=\"20\"]').dataset.state;") == "clash"
    click_when_ready(drv, "[data-testid=builder-start]")
    assert _wait(lambda: _text(drv, "builder-problems") == "Fix the vials marked in red first.")
    _type_vial(drv, 7, "")                                   # clearing a typed vial unpins it
    assert _wait(lambda: not _js(drv, "return !!document.querySelector('#b-rows input.clash');"))

    # "+" on row 3: new rows go below it, the marker says so; "Back to the end"
    click_when_ready(drv, '#b-rows [data-ins="2"]')
    assert _wait(lambda: _text(drv, "builder-where").startswith("New Lab IDs go after row 3."))
    assert _js(drv, "return document.querySelectorAll('#b-rows tr.marker').length;") == 1
    drv.find_element("id", "b-scan").send_keys("26-1190", Keys.ENTER)
    assert _wait(lambda: _brows(drv)[3][1] == "26-1190")
    assert _text(drv, "builder-where").startswith("New Lab IDs go after row 4.")
    click_when_ready(drv, "#b-where button")
    assert _wait(lambda: _text(drv, "builder-where") == "New Lab IDs go to the end of the run order.")

    # move a row with the keyboard (the grip): 26-1190 back above 26-1183
    grip = drv.find_element("css selector", '#b-rows [data-grip="3"]')
    grip.send_keys(Keys.ARROW_UP)
    assert _wait(lambda: [r[1] for r in _brows(drv)][2:4] == ["26-1190", "26-1183"])

    # a CSV with a header: Lab ID, Vial, Kind
    csv = tmp_path / "run list.csv"
    csv.write_text("Customer,Lab ID,Vial,Kind\nAcme,26-1201,,\nAcme,26-1202,,test\n", encoding="utf-8")
    _js(drv, "document.getElementById('b-csv').hidden = false;")
    drv.find_element("id", "b-csv").send_keys(str(csv))
    assert _wait(lambda: [r[1:] for r in _brows(drv)][-2:] == [["26-1201", "sample"], ["26-1202", "test"]])

    # LabVision: a drawer; unreachable on a test hub, so it says so (no dead end) and closes
    click_when_ready(drv, "[data-testid=builder-labvision]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('b-drawer').hidden;"))
    assert _wait(lambda: len(_text(drv, "labvision-list") or "") > 0)
    _js(drv, "document.getElementById('lv-close').click();")
    assert _wait(lambda: _js(drv, "return document.getElementById('b-drawer').hidden;"))

    # Save draft: the one unlock; the hub holds the same rows and the pinned vial
    click_when_ready(drv, "[data-testid=builder-save]")
    _unlock(drv, pw)
    assert _wait(lambda: _text(drv, "builder-saved") == "Saved to the hub", timeout=30)
    _, seqs = get(port, "/api/instruments/gc1/sequences")
    assert seqs["draft_id"] is not None
    _, draft = get(port, f"/api/sequences/{seqs['draft_id']}")
    names = [r["name"] for r in sorted(draft["runs"], key=lambda r: r["position"])]
    assert names == [r[1] for r in _brows(drv)]
    assert [r["vial"] for r in draft["runs"] if r["name"] == "26-1186"] == [20]

    # Check & start on a test hub: the hub refuses (remote control is off) and the builder says why
    click_when_ready(drv, "[data-testid=builder-start]")
    assert _wait(lambda: len(_text(drv, "builder-problems") or "") > 10, timeout=30)
    assert _js(drv, "return document.getElementById('builder').open;")

    # close: the page offers the draft; reopen: the same rows; discard: gone
    click_when_ready(drv, "[data-testid=builder-close]")
    assert _wait(lambda: _text(drv, "new-sequence") == "Open the draft", timeout=30)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: [r[1] for r in _brows(drv)] == names)
    click_when_ready(drv, "[data-testid=builder-discard]")
    click_when_ready(drv, "[data-testid=confirm-ok]")
    assert _wait(lambda: _text(drv, "new-sequence") == "New sequence", timeout=30)
    assert get(port, "/api/instruments/gc1/sequences")[1]["draft_id"] is None
    assert _page_errors(drv) == []


def test_add_runs_to_a_running_sequence_keeps_vials(hub):
    """While running, "Add runs…" opens the builder on the frozen tray: a new
    sample takes the lowest vial the sequence has not used."""
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=add-runs]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    assert _js(drv, "return document.getElementById('b-title').textContent;") == "GC-2 · Add runs to the sequence"
    assert _brows(drv) == []
    drv.find_element("id", "b-scan").send_keys("26-1300", Keys.ENTER)
    assert _wait(lambda: _brows(drv) == [["38", "26-1300", "sample"]])        # vials 1-37 are the sequence's
    assert _js(drv, "return document.querySelector('#b-tray [data-vial=\"5\"]').dataset.state;") == "loaded"
    _js(drv, "document.getElementById('b-place').value = 'end';")
    click_when_ready(drv, "[data-testid=builder-start]")
    _unlock(drv, pw)
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"), timeout=30)
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#run-rows tr').length;") == 41, timeout=30)
    _, v = get(port, f"/api/sequences/{demo.seq['gc2']}")
    added = [r for r in v["runs"] if r["name"] == "26-1300"]
    assert len(added) == 1 and added[0]["vial"] == 38 and added[0]["position"] == 41


def _item(drv, n, script):
    return _js(drv, "const li = document.querySelector('li[data-item=\"' + arguments[0] + '\"]'); " + script, n)


def _type_field(drv, el_id, text):
    """Type into a field as a person does (trusted input events): the item being
    edited is never redrawn by a live reload or the 15 s redraw meanwhile."""
    from selenium.common.exceptions import (ElementNotInteractableException,
                                            StaleElementReferenceException)
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait
    # after a save the item is redrawn: wait for the new field to take input, and
    # type again once if the redraw swapped it out mid-way (it did ~1 run in 4)
    for attempt in range(3):
        el = WebDriverWait(drv, 10, ignored_exceptions=(StaleElementReferenceException,)).until(
            EC.element_to_be_clickable(("id", el_id)))
        try:
            el.send_keys(Keys.COMMAND if sys.platform == "darwin" else Keys.CONTROL, "a")
            el.send_keys(text)
            return
        except (ElementNotInteractableException, StaleElementReferenceException):
            if attempt == 2:
                raise


def test_run_setup_page_checklist_settings_ticks_trial_switch(hub):
    import re
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc2/run-setup")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=setup-item]').length;") == 10)
    assert re.match(r"^\d+ of 10 done · next: \S", _text(drv, "setup-summary"))
    assert re.match(r"^\d+ of 10$", _text(drv, "setup-count"))
    assert _text(drv, "control-pill") == "Remote control locked"
    if cs_rules.BRIDGE_LOCKED:
        # v9.0.1: GC-2's row was saved on (v9.0.0) and is stored off; no bridge switch.
        # v9.1 (spec §24): item 1 is the "Read ChemStation's log" switch, off until
        # turned on; the lock's reason is on item 9, and there is nothing to tick
        import run_setup_rules
        assert _js(drv, "return !!document.querySelector('[data-testid=bridge-switch]');") is False
        sw = "document.querySelector('[data-testid=log-switch]')"
        assert _js(drv, f"return {sw}.disabled;") is False
        assert _js(drv, f"return {sw}.checked;") is False
        assert _text(drv, "log-text") == "Not reading ChemStation's log"
        assert _text(drv, "log-explain").startswith("The GC PC reads ChemStation's own log file.")
        assert _item(drv, 1, "return li.querySelector('h3').textContent;") == "1 · Read ChemStation's log"
        assert _item(drv, 1, "return li.querySelector('.rs-d').textContent;") == run_setup_rules.LOG_OFF_TEXT
        assert _item(drv, 1, "return li.dataset.state;") != "done"
        assert _item(drv, 1, "return li.querySelectorAll('button').length;") == 0
        assert _item(drv, 9, "return li.querySelector('.rs-d').textContent;").startswith(
            cs_rules.BRIDGE_LOCKED_TEXT)
    titles = _js(drv, "return Array.from(document.querySelectorAll('[data-testid=setup-item] h3')).map(h => h.textContent);")
    assert [t.split(" · ")[0] for t in titles] == [str(n) for n in range(1, 11)]
    assert titles[6] == "7 · A week of runs watched"              # the hub's own title (run_setup_rules)
    # exactly one item is "current", and it is the first one not done and not blocked
    states = _js(drv, "return Array.from(document.querySelectorAll('[data-testid=setup-item]')).map(li => li.dataset.state);")
    assert states.count("current") == 1
    assert states.index("current") == next(i for i, s in enumerate(states) if s not in ("done", "blocked"))
    # item 4: the GC's saved settings, the methods the GC PC reported
    assert _js(drv, "return document.getElementById('rs-cal_name').value;") == "D2887 Cal Std"
    assert _js(drv, "return document.getElementById('rs-default_method').value;") == "SIMDISB.M"
    assert _js(drv, "return document.getElementById('rs-cs_inst_name').value;") == ""
    assert _js(drv, "return document.getElementById('rs-cs_inst_name').closest('label').textContent;").startswith("ChemStation's name for this GC")
    assert _js(drv, "return !!document.querySelector('[data-testid=use-cs-name]');") is False     # GC-2's names agree
    assert _js(drv, "return Array.from(document.getElementById('rs-default_method').options)"
                    ".map(o => o.value).filter(Boolean);") == ["D7096.M", "SIMDISB.M"]
    # item 10: locked until 1-9; the trial (item 9) needs 1-8; GC-2's PC hasn't passed phase 0
    # (its status block: no vial variable, no abort), so both, and item 9's tick, say that first
    assert _js(drv, "return document.querySelector('[data-testid=control-switch]').disabled;") is True
    assert _text(drv, "control-text") == "Off · waits for the phase 0 check at the GC PC"
    assert _js(drv, "return document.querySelector('[data-testid=start-trial]').disabled;") is True
    assert _text(drv, "trial-why") == "Waits for the phase 0 check at the GC PC"
    assert _js(drv, "return document.querySelector('[data-testid=tick-9]').disabled;") is True
    assert _text(drv, "tick9-why") == "Waits for the phase 0 check at the GC PC"
    # item 6 points at Settings → Alerts
    assert _item(drv, 6, "return li.querySelector('a').getAttribute('href');") == "/settings#alerts"

    # a bad setting is refused in its item (the QC vial on the Blank's), nothing saved
    _type_field(drv, "rs-qc_vial", "1")
    click_when_ready(drv, "[data-testid=save-tray]")
    _unlock(drv, pw)
    assert _wait(lambda: _item(drv, 4, "const m = li.querySelector('.rs-msg'); return m && m.classList.contains('err');"), timeout=30)
    assert get(port, "/api/instruments/gc2/run-setup")[1]["settings"]["qc_vial"] == 2
    # a good one is saved (one unlock), then put back
    _type_field(drv, "rs-qc_vial", "3")
    click_when_ready(drv, "[data-testid=save-tray]")
    assert _wait(lambda: get(port, "/api/instruments/gc2/run-setup")[1]["settings"]["qc_vial"] == 3, timeout=30)
    assert _wait(lambda: _js(drv, "return document.getElementById('rs-qc_vial').value;") == "3")
    _type_field(drv, "rs-qc_vial", "2")
    click_when_ready(drv, "[data-testid=save-tray]")
    assert _wait(lambda: get(port, "/api/instruments/gc2/run-setup")[1]["settings"]["qc_vial"] == 2, timeout=30)
    assert not _js(drv, "return document.getElementById('admin-dialog').open;")

    # item 7: a person's tick, then untick
    click_when_ready(drv, "[data-testid=tick-7]")
    assert _wait(lambda: _item(drv, 7, "return li.dataset.state;") == "done", timeout=30)
    assert _text(drv, "tick-7") == "Untick"
    click_when_ready(drv, "[data-testid=tick-7]")
    assert _wait(lambda: _item(drv, 7, "return li.dataset.state;") != "done", timeout=30)
    # the timeline, on demand
    _js(drv, "const d = document.querySelector('[data-testid=timeline-details]'); d.open = true; d.dispatchEvent(new Event('toggle'));")
    assert _wait(lambda: len(_item(drv, 7, "return li.querySelector('.rs-timeline').textContent;")) > 0)
    _shot(drv, "run-setup.png")
    assert _page_errors(drv) == []


def test_run_setup_uses_chemstation_s_name(hub_unlocked):
    """Item 2 on GC-3, whose ChemStation calls it "GC 3": the button saves that name
    as cs_settings.cs_inst_name (what the hub sends as a go's instrument_name).
    On the unlocked hub: while locked, item 2 waits for item 1 and offers nothing."""
    drv, port, demo, pw = hub_unlocked
    _open(drv, port, "/instruments/gc3/run-setup")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=setup-item]').length;") == 10)
    assert _wait(lambda: _text(drv, "use-cs-name") == "Use 'GC 3'")
    assert "ChemStation calls this GC 'GC 3'; the hub sends 'GC-3'" in _item(drv, 2, "return li.textContent;")
    click_when_ready(drv, "[data-testid=use-cs-name]")
    _unlock(drv, pw)
    assert _wait(lambda: get(port, "/api/instruments/gc3/run-setup")[1]["settings"]["cs_inst_name"] == "GC 3", timeout=30)
    assert _wait(lambda: _js(drv, "return document.getElementById('rs-cs_inst_name').value;") == "GC 3")
    assert _wait(lambda: not _js(drv, "return !!document.querySelector('[data-testid=use-cs-name]');"), timeout=30)
    assert _page_errors(drv) == []


def test_settings_alerts_section(tmp_path):
    """Its own hub (ui_setup_demo: no sequence, so nothing is ever enqueued while a
    topic is set); Send test is never pressed (lane U contract note 7)."""
    import re
    ui_setup_demo.build(tmp_path)
    with booted(tmp_path) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        browser_sign_in(drv, port)
        try:
            _open(drv, port, "/settings#alerts")
            assert _wait(lambda: (_text(drv, "alerts-status") or "Checking…") != "Checking…")
            assert _text(drv, "alerts-status") == "Not set up: make a topic, save, then send a test to your phone."
            assert _js(drv, "return !!document.querySelector('#set-nav a[data-section=alerts]');")
            assert _js(drv, "return document.querySelectorAll('#al-event-list input[type=checkbox]').length;") >= 10
            assert _js(drv, "return document.getElementById('al-test').disabled;") is True
            assert _js(drv, "return document.getElementById('al-sub').hidden;") is True
            # the form edits the saved server; a test hub's NTFY_URL wins, and the page says so
            assert _js(drv, "return document.getElementById('al-server').value;") == "https://ntfy.sh"
            assert _text(drv, "alerts-override").startswith("Alerts go to http://127.0.0.1:9 for now: NTFY_URL is set")
            # the builder's LabVision address sits in the LEM section (lane H's admin key);
            # that section comes from /api/settings, its own load (not the alerts one)
            assert _wait(lambda: (_js(drv, "const e = document.getElementById('set-labvision_url');"
                                           "return e ? e.value : '';") or "").startswith("http"))
            # New topic: the hub makes one (24 URL-safe characters), through the one unlock
            click_when_ready(drv, "[data-testid=alerts-new-topic]")
            _unlock(drv, pw)
            assert _wait(lambda: re.fullmatch(r"[A-Za-z0-9_-]{24}", _js(drv, "return document.getElementById('al-topic').value;") or ""),
                         timeout=30)
            topic = _js(drv, "return document.getElementById('al-topic').value;")
            assert get(port, "/api/alerts/settings")[1]["topic"] == topic
            assert _text(drv, "alerts-link") == get(port, "/api/alerts/settings")[1]["subscribe_url"]
            assert _text(drv, "alerts-link").endswith("/" + topic)
            # the vendored qrcode-generator draws it, internet or not (lane U review)
            assert _wait(lambda: _js(drv, "return !!document.querySelector('#al-qr svg path') && "
                                          "document.getElementById('al-qr-note').hidden;"))
            # one event off: only that changes
            _js(drv, "document.querySelector('#al-event-list input[data-event=\"sequence-started\"]').click();")
            click_when_ready(drv, "[data-testid=save-alerts]")
            assert _wait(lambda: get(port, "/api/alerts/settings")[1]["events"]["sequence-started"] is False, timeout=30)
            after = get(port, "/api/alerts/settings")[1]
            assert after["topic"] == topic and after["has_token"] is False and after["events"]["qc-failed"] is True
            assert _js(drv, "return document.getElementById('al-test').disabled;") is False
            # a bad topic is refused before anything is sent
            _js(drv, "document.getElementById('al-topic').value = 'bad topic!';")
            click_when_ready(drv, "[data-testid=save-alerts]")
            assert _wait(lambda: (_text(drv, "alerts-msg") or "").startswith("A topic is"))
            assert get(port, "/api/alerts/settings")[1]["topic"] == topic
            assert _page_errors(drv) == []
        finally:
            drv.quit()


def test_instrument_pages_link_run_and_run_setup(hub):
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc2")
    assert _wait(lambda: (_text(drv, "open-run-setup") or "").startswith("Run setup · "))
    assert _text(drv, "open-run-setup").endswith(" of 10")
    assert _js(drv, "return document.querySelector('[data-testid=open-run]').getAttribute('href');") == "/instruments/gc2/run"
    assert _js(drv, "return document.querySelector('[data-testid=open-run-setup]').getAttribute('href');") == "/instruments/gc2/run-setup"
    _open(drv, port, "/instruments")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=card-run]').length;") == 3)
    assert _js(drv, "return document.querySelector('[data-instrument=gc2] [data-testid=card-run] a').getAttribute('href');") == \
        "/instruments/gc2/run"
    # the run line follows /api/live's chemstation summary (lane H refreshes it at least every 15 s)
    assert _wait(lambda: len(_js(drv, "return document.querySelector('[data-instrument=gc2] [data-role=card-run-text]')"
                                      ".textContent;") or "") > 0, timeout=40)
    # the card's own link still opens the instrument; the run link sits above it
    assert _js(drv, "const a = document.querySelector('[data-instrument=gc2] [data-testid=card-run] a');"
                    "const r = a.getBoundingClientRect();"
                    "return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) === a;")
    assert _errors(drv) == []


def test_calibration_opens_a_cal_run(hub):
    """The QC card's Open: the Calibration page names the run and offers to use it.
    (The fixture's CAL runs are result-only, so Use is not pressed here: the
    route's own refusal is tested by lane H's and the instrument page's tests.)"""
    drv, port, demo, _pw = hub
    sid = demo.samples["gc3-cal1"]
    _open(drv, port, f"/calibration?instrument=gc3&sample={sid}")
    assert _wait(lambda: not _js(drv, "return document.getElementById('cal-run').hidden;"))
    assert _text(drv, "cal-run").startswith("CAL run D2887 Cal Std (")
    # GC-3 has no calibration CDF in the fixture: the line names the GC (not its id) and offers the run
    assert _wait(lambda: "is not GC-3's calibration run yet" in _text(drv, "cal-run"))
    assert _js(drv, "return document.getElementById('cal-run-use').hidden;") is False
    # without &sample= the page is as it was
    _open(drv, port, "/calibration?instrument=gc3")
    time.sleep(0.5)
    assert _js(drv, "return document.getElementById('cal-run').hidden;") is True
    assert _page_errors(drv) == []


SWEEP = [("idle", "/instruments/gc1/run"), ("running", "/instruments/gc2/run"), ("qc-only", "/instruments/gc3/run"),
         ("run-setup", "/instruments/gc2/run-setup"), ("alerts", "/settings#alerts")]


def _ready(drv, path, where):
    if path.endswith("/run"):
        assert _run_ready(drv), where
    elif path.endswith("/run-setup"):
        assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=setup-item]').length;") == 10), where
    else:
        assert _wait(lambda: (_text(drv, "alerts-status") or "Checking…") != "Checking…"), where
        _js(drv, "document.getElementById('alerts').scrollIntoView();")


def test_every_run_page_in_both_themes_at_three_sizes(hub):
    """AA on every visible text, no sideways scroll, nothing under the version
    badge, the shell (rail at 1366, full sidebar at 1440, the drawer at 390):
    the run page idle, running and QC only, run setup, Settings → Alerts, and
    the builder sheet open over the run page."""
    drv, port, demo, _pw = hub
    for theme in THEMES:
        for size in DESKTOP + [PHONE]:
            for name, path in SWEEP:
                where = (name, theme, size)
                _open(drv, port, path, theme, size)
                _ready(drv, path, where)
                time.sleep(0.4)                                     # lists, tray and fonts settled
                _frame(drv, theme, size, where)
                _shot(drv, f"{name}-{size[0]}-{theme}.png")
            # the builder, open over GC-1's run page
            _open(drv, port, "/instruments/gc1/run", theme, size)
            assert _run_ready(drv)
            click_when_ready(drv, "[data-testid=new-sequence]")
            assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
            assert _wait(lambda: _js(drv, "return document.querySelectorAll('#b-rows tr[data-i]').length;") >= 2)
            time.sleep(0.3)
            where = ("builder", theme, size)
            assert _js(drv, "return document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1;"), where
            assert _js(drv, "const b = document.getElementById('builder'); return b.scrollWidth <= b.clientWidth + 1;"), where
            assert _js(drv, SIDEWAYS_JS) == [], where
            assert _js(drv, "const b = document.getElementById('builder').getBoundingClientRect();"
                            "return b.left >= 0 && b.right <= window.innerWidth + 1;"), where
            assert _js(drv, CONTRAST_JS) == [], where
            _shot(drv, f"builder-{size[0]}-{theme}.png")
            _js(drv, "document.getElementById('b-close').click();")
            assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"))
            if size == PHONE:
                # lane V's Roll back confirmation (Admin · Server) on a phone (integration review)
                _releases(Path(demo.db).parent, current="dev")
                _open(drv, port, "/admin/hub#server", theme, size)
                assert _wait(lambda: _js(drv, "const b = document.getElementById('btn-rollback'); return !!b && !b.disabled;"))
                _js(drv, "document.getElementById('btn-rollback').click();")
                assert _wait(lambda: not _js(drv, "return document.getElementById('rollback-confirm').hidden;"))
                _js(drv, "document.getElementById('rollback-confirm').scrollIntoView({block: 'center'});")
                time.sleep(0.3)
                where = ("rollback-confirm", theme, size)
                _frame(drv, theme, size, where)
                _js(drv, "document.getElementById('rollback-confirm').scrollIntoView({block: 'center'});")
                _shot(drv, f"rollback-confirm-{size[0]}-{theme}.png")
                _js(drv, "document.getElementById('btn-rollback-cancel').click();")
    assert _page_errors(drv) == []
