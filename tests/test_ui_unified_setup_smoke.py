"""v9.2 (spec §25) in a real browser: one Setup per GC. The setup page holds
part 1 Results (the eight steps), part 2 Live status and alerts (#live) and
part 3 Run from the hub (#control, collapsed and never counted while remote
control is locked); the old run setup address lands on part 2; every line
says in plain words what it is, what you do and its state. Both themes, at
1440 px and 390 px: no sideways scroll, nothing under the version badge,
WCAG AA. Screenshots go to GC_UI_SHOTS when it is set.

The hub is tests/run_ui_demo.py's, plus: GC-1 reads ChemStation's log once its
switch is on (a fresh log report, written right before looking), and GC-3's
agent has checked in and reads the log, where ChemStation calls it "GC 3".
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone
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
import cs_settings  # noqa: E402
import cs_store  # noqa: E402
import run_ui_demo  # noqa: E402
import store  # noqa: E402
import ui_setup_demo  # noqa: E402
from bootapp import booted, browser_sign_in, get, setup_admin  # noqa: E402
from test_ui_mobile_smoke import BADGE_OVERLAP_JS as PHONE_BADGE_OVERLAP_JS  # noqa: E402
from test_ui_run_smoke import PHONE, _frame, _open, _page_errors, _text, _unlock  # noqa: E402
from test_ui_setup_pages_smoke import CONTRAST_JS  # noqa: E402
from test_ui_setup_pages_smoke import THEMES, _driver, _js, _wait  # noqa: E402
from ui_wait import click_when_ready  # noqa: E402

SHOTS = os.environ.get("GC_UI_SHOTS")
SIZES = [(1440, 900), PHONE]
BANNED = re.compile(r"ACQSTATUS|bridge|\bblock\b|DDE|cs_inst_name", re.I)


def _shot(drv, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        drv.save_screenshot(str(Path(SHOTS) / name))


def _now():
    return datetime.now(timezone.utc)


def log_report(db, iid, name, acq="PRERUN"):
    """A fresh ChemStation report read from its log (spec §24), as the agent sends it."""
    block = run_ui_demo._block(name, acq, datetime.now().astimezone(), service="log", cp_status=None)
    cs_store.agent_cs.record(iid, block, _now().isoformat(timespec="seconds"), db=db)


def _cs_settings(db, iid, **over):
    row = dict(cs_settings.DEFAULTS, default_method=run_ui_demo.SIMDIS, cal_name=run_ui_demo.CAL, **over)
    with store.connection(db) as conn:
        with store.write_txn(conn):
            conn.execute("UPDATE instruments SET cs_settings=? WHERE id=?",
                         (json.dumps(row, sort_keys=True), iid))


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("setup-ui")
    demo = run_ui_demo.build(tmp)
    _cs_settings(demo.db, "gc3", log_bridge=True)
    ui_setup_demo.touch_agent(demo.db, "gc3")
    with booted(tmp) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        try:
            browser_sign_in(drv, port)
            yield drv, port, demo, pw
        finally:
            drv.quit()


def _frame_gc_page(drv, theme, size, where):
    """The GC page at 390 px keeps the mobile smoke's rules (its tables scroll in
    their card); at desktop sizes the run smoke's frame checks."""
    if size != PHONE:
        _frame(drv, theme, size, where)
        return
    assert _js(drv, "return document.documentElement.dataset.theme;") == theme, where
    assert _wait(lambda: _js(drv, "return document.documentElement.scrollWidth <= "
                                  "document.documentElement.clientWidth + 1;")), where
    _js(drv, "window.scrollTo(0, document.documentElement.scrollHeight);")
    time.sleep(0.15)
    assert _js(drv, PHONE_BADGE_OVERLAP_JS) == [], where
    _js(drv, "window.scrollTo(0, 0);")
    assert _js(drv, CONTRAST_JS) == [], where


def _ready(drv):
    """The setup page drew part 1 and parts 2/3 (or said why it couldn't)."""
    return _wait(lambda: _js(drv, "return !!(window.GCSetupPage && window.GCSetupPage.ready());"), timeout=30)


def _items(drv, part):
    return _js(drv, "return Array.from(document.querySelectorAll('#' + arguments[0] + ' [data-testid=setup-item]'))"
                    ".map(li => [li.dataset.key, li.dataset.state, li.querySelector('h3').textContent,"
                    " li.querySelector('[data-testid=item-text]').textContent]);", part)


def _item(drv, key, js):
    return _js(drv, "const li = document.querySelector('[data-testid=setup-item][data-key=\"' + arguments[0] + '\"]');"
                    + js, key)


def test_the_old_address_lands_on_part_2_and_the_page_has_three_parts(hub):
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc1/run-setup")
    assert _wait(lambda: drv.current_url.endswith("/setup?instrument=gc1#live"))
    assert _ready(drv)
    assert [_js(drv, f"return !!document.querySelector('[data-testid=part-{p}]');")
            for p in ("results", "live", "control")] == [True, True, True]
    lines = _js(drv, "return ['results', 'live', 'control'].map(p => "
                     "document.querySelector('#' + p + ' [data-testid=part-line]').textContent);")
    assert lines[0] == "Done"
    assert re.match(r"^\d of 5 done: ", lines[1]), lines[1]
    assert lines[2] == "Not available yet"
    # part 2 is where the old address points: on screen
    assert _wait(lambda: _js(drv, "const r = document.getElementById('live').getBoundingClientRect();"
                                  "return r.top < window.innerHeight && r.bottom > 0;"))
    # the index under the title names the three parts, each linking to its part
    assert _js(drv, "return Array.from(document.querySelectorAll('[data-testid=setup-part] a'))"
                    ".map(a => a.getAttribute('href'));") == ["#results", "#live", "#control"]

    # part 2: five plain lines; the switch is off, so it says what to do
    items = _items(drv, "live")
    assert [i[0] for i in items] == ["log", "found", "status", "qc", "alerts"]
    assert [i[2] for i in items] == ["Read ChemStation's log", "ChemStation's log found", "Status shows right",
                                     "QC check paired with LEM", "Alerts set up"]
    assert items[0][3] == "Lets the hub see what GC-1 is doing. Turn it on here."
    assert items[0][1] == "current"                       # the line to do now is highlighted
    assert items[2][3].startswith("Nothing to click. Run anything on GC-1 the usual way in ChemStation "
                                  "(the QC sample is a good choice).")
    assert items[2][1] == "waits"                         # it ticks itself: never a missed step
    assert _item(drv, "status", "return li.querySelector('.badge').textContent;").startswith("Nothing to do")
    assert items[4][3] == ("In Settings → Alerts: choose a topic, subscribe to it in the ntfy app on your phone, "
                           "then press Send test.")
    assert _item(drv, "alerts", "return li.querySelector('a[href=\"/settings#alerts\"]') !== null;")
    # meanwhile: what a person can do while a line waits (its blocker aside: it says so already)
    assert _item(drv, "status", "const m = li.querySelector('[data-testid=item-meanwhile]'); return m && m.textContent;") \
        == "Meanwhile you can do items 1 and 5."
    # nothing a person reads in parts 2 and 3 uses the hub's internal words or names a QC sample
    words = _js(drv, "return document.getElementById('live').innerText + '\\n' + document.getElementById('control').innerText;")
    assert not BANNED.search(words), BANNED.search(words)
    assert "AF26" not in _js(drv, "return document.getElementById('main').innerText;")

    # part 3: collapsed, with its reason in one line; nothing in it is counted or "next"
    assert _js(drv, "return document.getElementById('control-fold').open;") is False
    reason = _text(drv, "control-reason")
    assert reason and "Not available yet" not in reason and not BANNED.search(reason)
    assert _js(drv, "return document.querySelector('#control [data-state=current]');") is None
    _js(drv, "document.querySelector('#control-fold > summary').click();")
    assert _wait(lambda: _js(drv, "return document.getElementById('control-fold').open;"))
    assert [i[0] for i in _items(drv, "control")] == ["tray", "name", "week", "allowed", "tried", "on"]
    assert _js(drv, "return document.getElementById('rs-cal_name').value;") == run_ui_demo.CAL
    assert _page_errors(drv) == []


def test_the_log_switch_in_part_2(hub):
    drv, port, demo, pw = hub
    _open(drv, port, "/setup?instrument=gc1#live")
    assert _ready(drv)
    sw = "document.querySelector('[data-testid=log-switch]')"
    assert _js(drv, f"return {sw}.checked;") is False
    log_report(demo.db, "gc1", "GC-1")                   # GC-1's PC reads the log once asked
    _js(drv, "document.querySelector('[data-testid=log-switch]').closest('label').click();")
    _unlock(drv, pw)
    assert _wait(lambda: get(port, "/api/instruments/gc1/run-setup")[1]["settings"]["log_bridge"] is True, timeout=30)
    assert _wait(lambda: _item(drv, "log", "return li.querySelector('[data-testid=item-text]').textContent;")
                 == "On. GC-1's computer is reading ChemStation's log.", timeout=30)
    assert _item(drv, "log", "return li.dataset.state;") == "done"
    assert _item(drv, "found", "return li.dataset.state;") == "done"
    # item 3 now says what ChemStation says, and how to make it tick
    assert _item(drv, "status", "return li.querySelector('[data-testid=item-text]').textContent;").endswith(
        "Waiting for a run to start and finish; right now ChemStation says Ready.")
    assert re.match(r"^\d of 5 done: ", _js(drv, "return document.querySelector('#live [data-testid=part-line]').textContent;"))
    # and off again (the other tests' GC-1 reads nothing)
    _js(drv, "document.querySelector('[data-testid=log-switch]').closest('label').click();")
    assert _wait(lambda: get(port, "/api/instruments/gc1/run-setup")[1]["settings"]["log_bridge"] is False, timeout=30)
    assert _page_errors(drv) == []


def test_use_chemstation_s_name_in_part_3(hub):
    drv, port, demo, pw = hub
    log_report(demo.db, "gc3", "GC 3", acq="RUN")
    _open(drv, port, "/setup?instrument=gc3#control-name")
    assert _ready(drv)
    # the anchor opens the collapsed part
    assert _wait(lambda: _js(drv, "return document.getElementById('control-fold').open;"))
    assert _item(drv, "name", "return li.querySelector('h3').textContent;") == \
        "ChemStation's name for GC-3 matches the hub's"
    assert _item(drv, "name", "return li.querySelector('[data-testid=item-text]').textContent;").startswith(
        "ChemStation calls this GC 'GC 3', but the hub would send 'GC-3'")
    # part 2's "log found" is done although the names differ: the name only matters for vials
    assert _item(drv, "found", "return li.dataset.state;") == "done"
    assert _text(drv, "use-cs-name") == "Use 'GC 3'"
    click_when_ready(drv, "[data-testid=use-cs-name]")
    _unlock(drv, pw)
    assert _wait(lambda: get(port, "/api/instruments/gc3/run-setup")[1]["settings"]["cs_inst_name"] == "GC 3", timeout=30)
    assert _wait(lambda: _item(drv, "name", "return li.dataset.state;") == "done", timeout=30)
    assert _item(drv, "name", "return li.querySelector('[data-testid=item-text]').textContent;") == \
        "Done: ChemStation and the hub both call it GC 3."
    # the control gate still needs everything it needed (remote control stays locked)
    if cs_rules.BRIDGE_LOCKED:
        assert get(port, "/api/instruments/gc3/run-setup")[1]["control_enabled"] is False
    assert _page_errors(drv) == []


def test_add_a_new_gc_and_no_instrument_still_work(hub):
    drv, port, _demo, _pw = hub
    _open(drv, port, "/setup?new=1")
    assert _wait(lambda: _js(drv, "return !!document.querySelector('[data-testid=new-form]');"))
    assert _js(drv, "return document.getElementById('live').hidden && document.getElementById('control').hidden;")
    _open(drv, port, "/setup")
    assert _wait(lambda: _js(drv, "return document.getElementById('picker').options.length;") >= 4)
    assert _page_errors(drv) == []


def test_the_setup_page_in_both_themes_at_two_sizes(hub):
    drv, port, demo, _pw = hub
    for theme in THEMES:
        for size in SIZES:
            where = ("setup", theme, size)
            log_report(demo.db, "gc3", "GC 3", acq="RUN")
            _open(drv, port, "/setup?instrument=gc3", theme, size)
            assert _ready(drv), where
            _js(drv, "document.getElementById('control-fold').open = true;")
            time.sleep(0.4)
            _frame(drv, theme, size, where)
            for part in ("results", "live", "control"):
                _js(drv, "document.getElementById(arguments[0]).scrollIntoView({block: 'start'});", part)
                time.sleep(0.2)
                _shot(drv, f"setup-{part}-{theme}-{size[0]}.png")
    assert _page_errors(drv) == []


def test_the_gc_page_has_one_setup_card(hub):
    """Ryan: "theres literally a 'Setup Complete' thing on the page and a open the setup
    guide and then 'run' and run setup 0 of 10". One Setup card: the three parts with
    their lines and one button to the next thing; the Run button stays."""
    drv, port, demo, _pw = hub
    for theme in THEMES:
        for size in SIZES:
            where = ("gc page", theme, size)
            _open(drv, port, "/instruments/gc1", theme, size)
            assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=setup-card] "
                                          "[data-testid=setup-part]').length;") == 3), where
            card = _js(drv, "return document.querySelector('[data-testid=setup-card]').innerText;")
            assert "Setup" in card
            for gone in ("Setup complete", "Setup checklist", "Run setup", "setup guide", "of 10"):
                assert gone not in _js(drv, "return document.body.innerText;"), (gone, where)
            assert _js(drv, "return !!document.getElementById('open-guide') || "
                            "!!document.querySelector('[data-testid=open-run-setup]');") is False
            assert _js(drv, "return document.querySelector('[data-testid=open-run]').getAttribute('href');") == \
                "/instruments/gc1/run"
            parts = _js(drv, "return Array.from(document.querySelectorAll('[data-testid=setup-card] [data-testid=setup-part]'))"
                             ".map(li => [li.dataset.part, li.querySelector('[data-testid=setup-part-line]').textContent,"
                             " li.querySelector('a').getAttribute('href')]);")
            assert [p[0] for p in parts] == ["results", "live", "control"]
            assert parts[0][1] == "Done" and parts[2][1] == "Not available yet"
            assert re.match(r"^\d of 5 done: ", parts[1][1]), parts[1][1]
            assert [p[2] for p in parts] == ["/setup?instrument=gc1#results", "/setup?instrument=gc1#live",
                                             "/setup?instrument=gc1#control"]
            go = "document.querySelector('[data-testid=setup-continue]')"
            assert _js(drv, f"return {go}.textContent;") == "Continue setup"
            assert _js(drv, f"return {go}.getAttribute('href');") == "/setup?instrument=gc1#live-log"
            # the summary's overall line, with what is next
            assert _text(drv, "setup-summary").startswith("Live status: ")
            time.sleep(0.3)
            _frame_gc_page(drv, theme, size, where)
            _js(drv, "window.scrollTo(0, 0);")
            _shot(drv, f"gc-page-{theme}-{size[0]}.png")
    # the card's button takes you to that line, part 2 on screen
    _open(drv, port, "/instruments/gc1")
    assert _wait(lambda: _js(drv, "return document.querySelector('[data-testid=setup-continue]').getAttribute('href');")
                 == "/setup?instrument=gc1#live-log")
    _js(drv, "document.querySelector('[data-testid=setup-continue]').click();")
    assert _wait(lambda: drv.current_url.endswith("/setup?instrument=gc1#live-log")), drv.current_url
    assert _ready(drv)
    assert _page_errors(drv) == []


def test_the_sidebar_the_cards_and_the_run_page_say_the_same(hub):
    """One summary everywhere (GCUi.setupSummary): the sidebar's Setup item names the GC
    and what's left, the Instruments cards and the run page's link use the same line."""
    drv, port, demo, _pw = hub
    for theme in THEMES:
        for size in SIZES:
            _open(drv, port, "/instruments/gc1", theme, size)
            assert _wait(lambda: _js(drv, "return document.querySelector('[data-testid=setup-continue]')"
                                          ".getAttribute('href');") == "/setup?instrument=gc1#live-log")
            if size == PHONE:
                _js(drv, "document.getElementById('nav-open').click();")
                assert _wait(lambda: _js(drv, "return document.documentElement.classList.contains('nav-open');"))
            nav = "document.getElementById('nav-setup')"
            assert _wait(lambda: _js(drv, f"return !{nav}.hidden;"))
            assert _js(drv, f"return {nav}.querySelector('.sb-label').textContent;") == "Setup"
            assert re.fullmatch(r"GC-1 · Live status: \d left",
                                _js(drv, "return document.getElementById('nav-setup-step').textContent;"))
            assert _js(drv, f"return {nav}.getAttribute('href');") == "/setup?instrument=gc1#live-log"
            assert _js(drv, f"return {nav}.title;").startswith("Setup: GC-1 · Live status: ")
            _shot(drv, f"sidebar-{theme}-{size[0]}.png")
    # the Instruments cards: the same overall line, and a bar of what can be done now
    _open(drv, port, "/instruments")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=instrument-card]').length;") == 3)
    label = _js(drv, "return document.querySelector('[data-instrument=gc1] [data-testid=setup-label]').textContent;")
    assert re.fullmatch(r"Live status: \d left · Next: Read ChemStation's log", label), label
    assert _js(drv, "return document.querySelector('[data-instrument=gc1] [role=progressbar]').getAttribute('aria-valuemax');") \
        != "8"
    # the run page's link goes to part 2
    _open(drv, port, "/instruments/gc1/run")
    assert _wait(lambda: (_text(drv, "run-setup-link") or "").startswith("Setup · Live status: "))
    assert _js(drv, "return document.querySelector('[data-testid=run-setup-link]').getAttribute('href');") == \
        "/setup?instrument=gc1#live"
    # GC-2's gate holds on remote control: its way out opens the setup line that holds it
    _open(drv, port, "/instruments/gc2/run")
    assert _wait(lambda: (_text(drv, "run-gate") or "").startswith("Remote control is off for GC-2"))
    href = _js(drv, "return document.querySelector('#gate-way a').getAttribute('href');")
    assert href.startswith("/setup?instrument=gc2#control") or href.startswith("/setup?instrument=gc2#live"), href
    assert "run setup" not in _text(drv, "run-gate").lower()
    assert _page_errors(drv) == []
