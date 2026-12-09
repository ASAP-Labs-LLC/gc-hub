"""v9.6 in a real browser: the round sampler tray (GCTray, like ChemStation's
tray view) on the Instruments cards, the GC page and the Run page, and the Run
page's readable timeline.

On tests/run_ui_demo.py's hub (GC-1 idle, GC-2 running vial 9 of 40, GC-3 QC
only): ChemStation's layout (vial N at ChemStation's angle, the every-5
numbers), the turn to the injector (GC-2 by one spoke; GC-1 not at all), the
tracker line, pointing and tapping a vial (position, lab ID or "QC sample",
state, time; a run's vial opens its sample; the middle opens the Run page),
the keyboard (roving tabindex), live updates through GCLive, reduced motion,
and the timeline (each run its room, no overlap, the run in flight and now in
view, the track scrolling in its card). Every page at 1366x768, 1440x900 and
390x844 in both themes: no sideways scroll, nothing under the badge, AA.
Screenshots go to GC_UI_SHOTS when it is set.
"""
from __future__ import annotations

import re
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

from bootapp import get, post  # noqa: E402
from test_ui_run_smoke import (DESKTOP, PHONE, _frame, _js, _open, _page_errors,  # noqa: E402,F401
                               _run_ready, _shot, _wait, hub)

THEMES = ("light", "dark")


def _frame_any(drv, theme, size, where, page):
    """The run pages: the run smoke's frame. The GC page on a phone keeps the mobile
    smoke's rule (its other sections' tables scroll inside their card, by design):
    the page never scrolls sideways, nor does the sampler; nothing under the badge; AA."""
    if size != PHONE or page not in ("gc1-page", "gc2-page"):
        _frame(drv, theme, size, where)
        return
    from test_ui_mobile_smoke import BADGE_OVERLAP_JS as PHONE_BADGE
    from test_ui_setup_pages_smoke import CONTRAST_JS
    assert _js(drv, "return document.documentElement.dataset.theme;") == theme, where
    assert _js(drv, "return document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1;"), where
    assert _js(drv, "const s = document.getElementById('sampler'); return s.scrollWidth <= s.clientWidth + 1;"), where
    _js(drv, "window.scrollTo(0, document.documentElement.scrollHeight);")
    time.sleep(0.15)
    assert _js(drv, PHONE_BADGE) == [], where
    _js(drv, "document.getElementById('sampler').scrollIntoView({block: 'start'});")
    assert _js(drv, CONTRAST_JS) == [], where
SIZES = DESKTOP + [PHONE]


def _card_ready(drv, iid):
    return _wait(lambda: _js(drv, "const c = document.querySelector('[data-tray=\"' + arguments[0] + '\"] [data-testid=tray-tracker]');"
                                  "return !!c && c.textContent !== 'Loading the tray…';", iid))


def _tracker(drv, iid):
    return _js(drv, "return document.querySelector('[data-tray=\"' + arguments[0] + '\"] [data-testid=tray-tracker]').textContent;", iid)


def _turn(drv, scope):
    return _js(drv, "const s = document.querySelector(arguments[0] + ' .tray-svg');"
                    "return s ? s.style.getPropertyValue('--turn') : null;", scope)


def test_cards_show_each_gcs_tray_and_tracker(hub):
    from selenium.webdriver import ActionChains
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments")
    for iid in ("gc1", "gc2", "gc3"):
        assert _card_ready(drv, iid), iid
        assert _js(drv, "return document.querySelectorAll('[data-tray=\"' + arguments[0] + '\"] .vial').length;", iid) == 100
    assert _tracker(drv, "gc1") == "No sequence"
    assert re.fullmatch(r"Vial 9 running · 8 done · 31 left · ends about .+ [ap]m", _tracker(drv, "gc2")), _tracker(drv, "gc2")
    assert _tracker(drv, "gc3").startswith("Vial 2 running · ")
    # idle: no turn; GC-2 turns one spoke (vial 9's spoke to the injector)
    assert _turn(drv, "[data-tray=gc1]") == "0deg"
    assert _turn(drv, "[data-tray=gc2]") == "18deg"
    # ChemStation's numbers every 5, 100 and 5 at 7-8 o'clock on an idle tray
    nums = _js(drv, "return Array.from(document.querySelectorAll('[data-tray=gc1] .tray-num')).map(t => t.textContent);")
    assert nums == [str(5 * i) for i in range(1, 21)]
    # the state of each vial, as on the Run page
    state = lambda n: _js(drv, "return document.querySelector('[data-tray=gc2] [data-vial=\"' + arguments[0] + '\"]').dataset.state;", n)  # noqa: E731
    assert (state(9), state(3), state(10), state(40)) == ("running", "done", "waiting", "empty")
    # the middle opens the Run page; the run line keeps its link too
    assert _js(drv, "return document.querySelector('[data-tray=gc2] a.tray-center').getAttribute('href');") == "/instruments/gc2/run"
    assert _js(drv, "return document.querySelector('[data-instrument=gc2] [data-testid=card-run] a').getAttribute('href');") \
        == "/instruments/gc2/run"
    # pointing at a vial: its position, lab ID, state and time; the middle names it
    v3 = drv.find_element("css selector", '[data-tray=gc2] [data-vial="3"] .v-dot')
    ActionChains(drv).move_to_element(v3).perform()
    assert _wait(lambda: _js(drv, "const t = document.querySelector('[data-tray=gc2] [data-testid=tray-tip]'); return !t.hidden;"))
    tip = _js(drv, "return Array.from(document.querySelectorAll('[data-tray=gc2] [data-testid=tray-tip] > *')).map(e => e.textContent);")
    assert tip[:2] == ["Vial 3", "26-1183"] and tip[2].startswith("Done · ended "), tip
    assert _js(drv, "return document.querySelector('[data-tray=gc2] .tray-c-num').textContent;") == "3"
    assert "Open in Samples" not in tip                    # this demo run has no sample of its own
    # the QC sample is never named
    v2 = drv.find_element("css selector", '[data-tray=gc2] [data-vial="2"] .v-dot')
    ActionChains(drv).move_to_element(v2).perform()
    assert _wait(lambda: "QC sample" in _js(drv, "return document.querySelector('[data-tray=gc2] [data-testid=tray-tip]').textContent;"))
    assert "AF26" not in _js(drv, "return document.querySelector('[data-tray=gc2] .card-sampler, [data-tray=gc2]').textContent;")
    assert "AF26" not in (_js(drv, "return document.querySelector('[data-tray=gc2] [data-vial=\"2\"]').getAttribute('aria-label');"))
    _shot(drv, "v96-cards-1440-light.png")
    # a run's vial with its sample: the tip links it and a click opens it in Samples (GC-3's vial 3)
    g3 = drv.find_element("css selector", '[data-tray=gc3] [data-vial="3"] .v-dot')
    ActionChains(drv).move_to_element(g3).perform()
    assert _wait(lambda: _js(drv, "const a = document.querySelector('[data-tray=gc3] [data-testid=tray-tip-link]');"
                                  "return a ? a.getAttribute('href') : null;") == f"/samples/{demo.samples['gc3-before-0']}")
    assert _page_errors(drv) == []
    ActionChains(drv).move_to_element(g3).click().perform()
    assert _wait(lambda: drv.current_url.endswith(f"/samples/{demo.samples['gc3-before-0']}"))
    time.sleep(1)
    _page_errors(drv)          # drained: a result-only run's curve is a 404 on the Samples page (its own rule)


def test_tapping_and_the_keyboard(hub):
    drv, port, _demo, _pw = hub
    _open(drv, port, "/instruments", size=PHONE)
    assert _card_ready(drv, "gc2")
    # a tap pins the tip with its link (a phone has no pointing)
    _js(drv, "document.querySelector('[data-tray=gc2]').scrollIntoView({block: 'center'});")
    time.sleep(0.3)
    r = _js(drv, "const r = document.querySelector('[data-tray=gc2] [data-vial=\"4\"] .v-dot').getBoundingClientRect();"
                 "return [r.left + r.width / 2, r.top + r.height / 2];")
    drv.execute_cdp_cmd("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": r[0], "y": r[1]}]})
    drv.execute_cdp_cmd("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    assert _wait(lambda: _js(drv, "const t = document.querySelector('[data-tray=gc2] [data-testid=tray-tip]');"
                                  "return !t.hidden && t.classList.contains('pinned');"))
    assert _js(drv, "return document.querySelector('[data-tray=gc2] [data-testid=tray-tip] b').textContent;") == "Vial 4"
    assert "/instruments" in drv.current_url                  # a tap shows, it does not leave
    _shot(drv, "v96-card-tap-390-light.png")
    _frame(drv, "light", PHONE, "cards with a pinned tip")
    # the keyboard: one tab stop, arrows walk the vials, the tip follows, Escape hides it
    _open(drv, port, "/instruments/gc2")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#sampler-tray .tray-svg .vial').length;") == 100)
    assert _js(drv, "return document.querySelectorAll('#sampler-tray .tray-svg .vial[tabindex=\"0\"]').length;") == 1
    _js(drv, "document.querySelector('#sampler-tray .tray-svg .vial[tabindex=\"0\"]').focus();")
    start = _js(drv, "return +document.activeElement.dataset.vial;")
    from selenium.webdriver.common.keys import Keys
    drv.switch_to.active_element.send_keys(Keys.ARROW_RIGHT)
    assert _wait(lambda: _js(drv, "return +document.activeElement.dataset.vial;") == start % 100 + 1)
    drv.switch_to.active_element.send_keys(Keys.PAGE_DOWN)
    assert _wait(lambda: _js(drv, "return +document.activeElement.dataset.vial;") == (start % 100 + 1 + 4) % 100 + 1)
    assert _js(drv, "return document.querySelectorAll('#sampler-tray .tray-svg .vial[tabindex=\"0\"]').length;") == 1
    assert _js(drv, "return !document.querySelector('#sampler-tray [data-testid=tray-tip]').hidden;")
    assert _js(drv, "return getComputedStyle(document.querySelector('#sampler-tray .tray-cursor')).opacity;") == "1"
    drv.switch_to.active_element.send_keys(Keys.ESCAPE)
    assert _wait(lambda: _js(drv, "return document.querySelector('#sampler-tray [data-testid=tray-tip]').hidden;"))
    # the GC page's short legend and its line
    assert _js(drv, "return document.querySelector('#sampler-tray [data-testid=tray-legend]').textContent;").startswith("Empty")
    assert _page_errors(drv) == []


def test_live_through_gclive_and_reduced_motion(hub):
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments")
    assert _card_ready(drv, "gc2")
    before = _tracker(drv, "gc2")
    m = re.search(r"(\d+) left", before)
    # a waiting run removed on the hub: the card follows by itself (GCLive names GC-2)
    last = demo.runs["gc2"][-2]
    code, body = post(port, f"/api/admin/sequences/{demo.seq['gc2']}/runs", {"password": pw, "remove": [last]})
    assert code == 200, body
    assert _wait(lambda: f"{int(m.group(1)) - 1} left" in _tracker(drv, "gc2"), timeout=20)
    # reduced motion: the turn jumps
    drv.execute_cdp_cmd("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
    try:
        _open(drv, port, "/instruments/gc2/run")
        assert _run_ready(drv)
        # (shell.css's own reduced-motion rule makes every transition 0.001 ms: a jump)
        assert float(_js(drv, "return getComputedStyle(document.querySelector('#tray .tray-turn')).transitionDuration;")
                     .rstrip("s")) < 0.01
    finally:
        drv.execute_cdp_cmd("Emulation.setEmulatedMedia", {"features": []})
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    assert _js(drv, "return getComputedStyle(document.querySelector('#tray .tray-turn')).transitionDuration;") != "0s"
    assert _turn(drv, "#tray") == "18deg"


def test_the_timeline_reads_at_a_glance(hub):
    drv, port, _demo, _pw = hub
    for size in SIZES:
        _open(drv, port, "/instruments/gc2/run", size=size)
        assert _run_ready(drv)
        where = ("timeline", size)
        sc = _js(drv, "const s = document.getElementById('tl-scroll');"
                      "return [s.scrollWidth, s.clientWidth, s.scrollLeft];")
        # many runs: the track scrolls inside its card, never the page
        assert sc[0] > sc[1], where
        assert _js(drv, "return document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1;"), where
        # each run its room, none overlapping, neither lab ID nor length/time truncated; blocks ~2x taller (v10.2)
        rects = _js(drv, "return Array.from(document.querySelectorAll('#timeline .tl-blk')).map(b => {"
                         "const r = b.getBoundingClientRect(); const spans = Array.from(b.querySelectorAll('span'));"
                         "return [r.left, r.right, r.width, r.height, spans.every(s => s.scrollWidth <= s.clientWidth + 1), spans[0].textContent]; });")
        assert len(rects) == _js(drv, "return document.querySelectorAll('#run-rows tr[data-run]').length;") >= 39, where
        assert all(r[2] >= 120 and r[3] >= 58 for r in rects), where
        assert all(rects[i][0] >= rects[i - 1][1] for i in range(1, len(rects))), where
        assert all(r[4] for r in rects), where
        assert any(r[5] == "26-1187" for r in rects), where
        # the timeline sits full width under the tray and run order; its key is behind a toggle (closed by default)
        if size != PHONE:
            span = _js(drv, "const g = document.getElementById('run-grid').getBoundingClientRect();"
                            "const t = document.getElementById('run-tl').getBoundingClientRect();"
                            "return [t.width, g.width];")
            assert span[0] >= span[1] - 4, (where, span)
        assert _js(drv, "return document.getElementById('tray-key-panel').hidden && document.getElementById('tl-key-panel').hidden;") is True, where
        # the run in flight and "now" are in view
        inview = _js(drv, "const s = document.getElementById('tl-scroll').getBoundingClientRect();"
                          "const b = document.querySelector('#timeline .tl-blk[data-state=running]').getBoundingClientRect();"
                          "const n = document.getElementById('tl-now').getBoundingClientRect();"
                          "return [b.left >= s.left - 1 && b.right <= s.right + 1, n.left >= s.left && n.left <= s.right];")
        assert inview == [True, True], where
        assert _js(drv, "return document.querySelector('[data-testid=timeline-next-qc]').textContent;").startswith("Next QC ~")
        assert _js(drv, "return document.querySelector('#tl-now span').textContent;") == "now"
        # finished, running, queued and held each read at a glance (the legend says which)
        assert _js(drv, "return Array.from(document.querySelectorAll('#tl-legend li')).map(l => l.textContent);") == \
            ["Done", "Running", "Queued", "Held", "QC"]
        # a tap on a block says its run and lights its vial in the tray
        _js(drv, "document.querySelector('#timeline .tl-blk[data-run]:nth-child(4)').click();")
        assert _wait(lambda: not _js(drv, "return document.getElementById('tl-tip').hidden;"))
        assert _js(drv, "return document.querySelector('#tray [data-vial=\"4\"]').classList.contains('hl');")
    # v10.2: Key toggles open and remember their state in localStorage (clean up after)
    _open(drv, port, "/instruments/gc2/run", size=DESKTOP[1])
    assert _run_ready(drv)
    assert _js(drv, "return document.getElementById('tray-key-panel').hidden;") is True
    _js(drv, "document.getElementById('tray-key-btn').click(); document.getElementById('tl-key-btn').click();")
    assert _js(drv, "return !document.getElementById('tray-key-panel').hidden && !document.getElementById('tl-key-panel').hidden;") is True
    _open(drv, port, "/instruments/gc2/run", size=DESKTOP[1])
    assert _run_ready(drv)
    assert _js(drv, "return !document.getElementById('tray-key-panel').hidden && !document.getElementById('tl-key-panel').hidden;") is True
    _js(drv, "localStorage.removeItem('gc.run.trayKey'); localStorage.removeItem('gc.run.tlKey');")
    assert _page_errors(drv) == []


def test_every_tray_page_in_both_themes_at_three_sizes(hub):
    drv, port, _demo, _pw = hub
    pages = [("cards", "/instruments"), ("gc1-page", "/instruments/gc1"), ("gc2-page", "/instruments/gc2"),
             ("run-gc2", "/instruments/gc2/run"), ("run-gc3", "/instruments/gc3/run")]
    for theme in THEMES:
        for size in SIZES:
            for name, path in pages:
                _open(drv, port, path, theme, size)
                if path.endswith("/run"):
                    assert _run_ready(drv)
                    _js(drv, "document.getElementById('run-left').scrollIntoView({block: 'start'});")
                else:
                    assert _wait(lambda: _js(drv, "return Array.from(document.querySelectorAll('[data-testid=tray-tracker]'))"
                                                  ".every(t => t.textContent !== 'Loading the tray…');"))
                    if name != "cards":
                        _js(drv, "document.getElementById('sampler').scrollIntoView({block: 'start'});")
                time.sleep(0.4)
                _frame_any(drv, theme, size, (name, theme, size), name)
                _shot(drv, f"v96-{name}-{size[0]}-{theme}.png")
    # the round tray at the run page's size, idle (the builder's, before a start) in both themes
    for theme in THEMES:
        _open(drv, port, "/instruments/gc1/run", theme)
        assert _run_ready(drv)
        _js(drv, "window.GCRunPage.openBuilder('draft');")
        assert _wait(lambda: _js(drv, "return document.querySelectorAll('#b-tray .vial').length;") == 100)
        assert _turn(drv, "#b-tray") == "0deg"
        time.sleep(0.4)
        _shot(drv, f"v96-builder-tray-1440-{theme}.png")
        _js(drv, "document.getElementById('b-close').click();")
    assert _page_errors(drv) == []


def test_review_fixes_focus_marks_and_screen_readers(hub):
    """v9.6 review: a card redrawn by a heartbeat keeps the focus on its vial; the
    polite tracker is not rewritten when nothing changed; every state carries a
    mark or shape besides its colour; the timeline's runs are one tab stop, walked
    with the arrows, and keep the focus across a redraw."""
    from selenium.webdriver.common.keys import Keys
    drv, port, _demo, _pw = hub
    _open(drv, port, "/instruments")
    assert _card_ready(drv, "gc2")
    _js(drv, "document.querySelector('[data-tray=gc2] .vial[data-vial=\"5\"]').focus();")
    assert _js(drv, "return document.activeElement.dataset.vial;") == "5"
    _js(drv, "window.GCShell.loadInstruments(false);")
    time.sleep(1.0)
    assert _js(drv, "const a = document.activeElement; return [a.dataset.vial, !!a.closest('[data-tray=gc2]')];") == ["5", True]
    # the tracker is aria-live: a redraw with the same words does not touch it
    n = _js(drv, "const el = document.querySelector('[data-tray=gc2] [data-testid=tray-tracker]');"
                 "window.__mut = 0; new MutationObserver(m => { window.__mut += m.length; })"
                 ".observe(el, {childList: true, characterData: true, subtree: true});"
                 "document.querySelector('[data-tray=gc2]').gcTray.render(); return window.__mut;")
    time.sleep(0.3)
    assert _js(drv, "return window.__mut;") == 0 == n
    # marks: done a check, a failed QC a cross, a run that needs a person "!", a loaded vial none
    marks = _js(drv, "const m = {}; for (const g of document.querySelectorAll('[data-tray=gc2] .tray-svg .vial, [data-tray=gc3] .tray-svg .vial'))"
                     " { if (g.dataset.state !== 'empty') m[g.dataset.state] = [g.dataset.mark, g.querySelector('.v-mark').getAttribute('d') !== '']; }"
                     " return m;")
    assert marks["done"] == ["check", True] and marks["waiting"] == ["none", False]
    assert marks["running"] == ["none", False]
    assert marks["before-fail"] == ["query", True]
    # v10.2: outcome vials are solid green/red with white marks (never colour alone); running is enlarged
    vial_styles = _js(drv, "const f = s => getComputedStyle(document.querySelector('[data-tray=gc2] .vial[data-state=' + s + '] .v-dot'));"
                           "const r = s => +document.querySelector('[data-tray=gc2] .vial[data-state=' + s + '] .v-dot').getAttribute('r');"
                           "return [f('done').fill, f('waiting').fill, r('running') > r('waiting')];")
    assert vial_styles[0] != vial_styles[1] and vial_styles[2] is True, vial_styles
    # the timeline: one tab stop, the arrows walk it, the tip says the run, a redraw keeps the focus
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    assert _js(drv, "return document.querySelectorAll('#timeline .tl-blk[tabindex=\"0\"]').length;") == 1
    # (no vial shows a failed QC in this demo: the legend's own vial carries the same marks)
    legend = _js(drv, "return Array.from(document.querySelectorAll('#legend .vial')).map(g => g.dataset.state + ':' + g.dataset.mark);")
    assert "qc-fail:cross" in legend and "done:check" in legend and "problem:bang" in legend and "waiting:none" in legend
    _js(drv, "document.querySelector('#timeline .tl-blk[tabindex=\"0\"]').focus();")
    first = _js(drv, "return +document.activeElement.dataset.run;")
    drv.switch_to.active_element.send_keys(Keys.ARROW_RIGHT)
    assert _wait(lambda: _js(drv, "return +document.activeElement.dataset.run;") != first)
    now_run = _js(drv, "return document.activeElement.dataset.run;")
    assert _wait(lambda: not _js(drv, "return document.getElementById('tl-tip').hidden;"))
    assert _js(drv, "return document.getElementById('tl-tip').textContent;") == \
        _js(drv, "return document.activeElement.getAttribute('title');")
    _js(drv, "window.GCRunPage.tick();")
    assert _js(drv, "return document.activeElement.dataset.run;") == now_run
    assert _js(drv, "return document.querySelectorAll('#timeline .tl-blk[tabindex=\"0\"]').length;") == 1
    drv.switch_to.active_element.send_keys(Keys.ESCAPE)
    assert _wait(lambda: _js(drv, "return document.getElementById('tl-tip').hidden;"))
    assert _page_errors(drv) == []


def test_the_live_stage_with_a_fake_status(hub):
    """The run status v10.0.0's agent reports (cs_status.RUN_STATUS_KEYS), written as a
    fake block for GC-2: the cards read it from /api/live's ChemStation summary and show it
    once, in the tray's line (worded by GCRunView.runStatusText; the card's run line no
    longer repeats it), with the ring round the vial injecting, the middle's timer and the
    bar; the Run page shows v10.0.0's status line inside the tray's card, the timeline's run
    in flight fills in, and the timer ticks in the browser."""
    from datetime import datetime, timedelta
    import cs_store
    import run_ui_demo
    drv, port, demo, _pw = hub
    now = datetime.now().astimezone()
    at = (now - timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
    block = run_ui_demo._block("GC-2", "RUN", now, stage="Data capture", run_time_min=6.3, run_time_at=at,
                               expected_run_min=11.6, vial=9, seq_line=9, polled_at=at)
    cs_store.agent_cs.record("gc2", block, now, db=demo.db)
    _agent_seen(demo.db, "gc2", 0)                     # v10.1.1: GC-2's agent reporting (GCLive: live)
    try:
        _open(drv, port, "/instruments")
        assert _card_ready(drv, "gc2")
        stage = lambda: _js(drv, "const e = document.querySelector('[data-tray=gc2] [data-testid=tray-stage]');"  # noqa: E731
                                 "return e && !e.closest('[hidden]') ? e.textContent : null;")
        # the summary moves on with the hub's 15 s live refresh
        assert _wait(lambda: (stage() or "").startswith("Data capture · 6:"), timeout=30)
        assert re.fullmatch(r"Data capture · 6:\d\d of about 11:36 · vial 9 \(26-1189\)", stage()), stage()
        first = stage()
        assert _wait(lambda: stage() != first, timeout=5)                   # it ticks
        bar = _js(drv, "return document.querySelector('[data-tray=gc2] .stage-bar').getAttribute('aria-valuenow');")
        assert 50 <= int(bar) <= 62
        assert _js(drv, "return document.querySelector('[data-tray=gc2] .tray-progress').classList.contains('on');")
        assert _js(drv, "return document.querySelector('[data-tray=gc2] .tray-c-cap').textContent;") == "Capture"
        assert re.fullmatch(r"6:\d\d", _js(drv, "return document.querySelector('[data-tray=gc2] [data-testid=tray-timer]').textContent;"))
        name = _js(drv, "return document.querySelector('[data-tray=gc2] [data-vial=\"9\"]').getAttribute('aria-label');")
        assert "Data capture" in name and not re.search(r"\d+:\d\d", name.split("Data capture", 1)[1])
        time.sleep(2.2)                     # the timer ticks; the vial's accessible name does not
        assert _js(drv, "return document.querySelector('[data-tray=gc2] [data-vial=\"9\"]').getAttribute('aria-label');") == name
        # said once: the card's run line does not repeat it
        assert "Data capture" not in _js(drv, "return document.querySelector('[data-instrument=gc2] [data-role=card-run-text]').textContent;")
        # GC-1 says nothing it doesn't know
        assert _js(drv, "return document.querySelector('[data-tray=gc1] [data-testid=tray-stage]').closest('[hidden]') !== null;")
        _shot(drv, "v101-cards-stage-1440-light.png")
        # the Run page: v10.0.0's line, in the tray's card; the run in flight filling in
        _open(drv, port, "/instruments/gc2/run")
        assert _run_ready(drv)
        line = lambda: _js(drv, "const e = document.querySelector('.run-rack #start-stage [data-testid=run-status]');"  # noqa: E731
                                "return e ? e.textContent : '';")
        assert _wait(lambda: line().startswith("Data capture · 6:"))
        assert "(the QC sample)" not in line() and "vial 9 (26-1189)" in line()
        assert _js(drv, "return document.querySelectorAll('[data-testid=start-stage]').length;") == 1
        # the line ticks but is not live; the live region says only its words, so two ticks of
        # the same stage (v10.0.0 redraws it every 5 s) announce nothing
        assert _js(drv, "const b = document.getElementById('start-stage');"
                        "return [b.getAttribute('aria-live'), b.getAttribute('role')];") == [None, None]
        said = _js(drv, "return document.querySelector('[data-testid=stage-live]').textContent;")
        assert said == "Data capture · vial 9 (26-1189)"
        _js(drv, "window.__said = 0; new MutationObserver(m => { window.__said += m.length; })"
                 ".observe(document.querySelector('[data-testid=stage-live]'), {childList: true, characterData: true, subtree: true});")
        before = line()
        time.sleep(11)                                  # two of the line's 5 s redraws
        assert line() != before                         # the line ticked …
        assert _js(drv, "return window.__said;") == 0   # … the live region did not
        assert _js(drv, "return document.querySelector('[data-testid=stage-live]').textContent;") == said
        p = _js(drv, "return document.querySelector('#timeline .tl-blk[data-state=running]').style.getPropertyValue('--p');")
        assert 50 <= int(p.rstrip("%")) <= 62, p
        assert re.fullmatch(r"6:\d\d", _js(drv, "return document.querySelector('#tray [data-testid=tray-timer]').textContent;"))
        _js(drv, "document.getElementById('run-left').scrollIntoView({block: 'start'});")
        time.sleep(0.3)
        _shot(drv, "v101-run-stage-1440-light.png")
        assert _page_errors(drv) == []
    finally:
        cs_store.agent_cs.record("gc2", None, now, db=demo.db)
        _agent_seen(demo.db, "gc2", None)


def _agent_seen(db, iid, seconds_ago):
    """Test plumbing: the agent's last check-in (None: never), as a heartbeat stores it;
    the hub's live snapshot reads it within its 5 s refresh."""
    import sqlite3
    from datetime import datetime, timedelta, timezone
    at = None if seconds_ago is None else \
        (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat(timespec="microseconds")
    con = sqlite3.connect(db)
    try:
        con.execute("UPDATE agents SET last_seen=? WHERE instrument_id=?", (at, iid))
        con.commit()
    finally:
        con.close()


def test_a_stale_run_status_never_reads_fresh(hub):
    """v10.1.1: a run status's age is measured on the GC's own clock (the heartbeat's
    agent_time − polled_at) plus the hub's own time since, never one clock against another.
    GC-3's computer, its clock 90 s behind the hub's, sends a status it read 3 min before:
    the card says "as of 3 min ago" and its timer counts those 3 min, not 90 s more or less.
    Then no word for 90 s: "GC-3's computer isn't reporting." with no stage, timer, ring or
    bar. (A real heartbeat through the hub's own route, with a token minted for GC-3.)"""
    import json
    import urllib.request
    from datetime import datetime, timedelta
    import cs_store
    import ingest_api
    import run_ui_demo
    drv, port, demo, _pw = hub
    token = ingest_api.mint_token("gc3", db=demo.db, by="tests")
    # clear run_ui_demo's hub-clock-seeded block before simulating a GC whose clock is 90 s behind
    cs_store.agent_cs.record("gc3", None, datetime.now().astimezone(), db=demo.db)
    gc_now = datetime.now() - timedelta(seconds=90)                   # the GC's own clock, 90 s behind
    read = (gc_now - timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%S")
    block = run_ui_demo._block("GC-3", "RUN", datetime.now().astimezone(), stage="Data capture", run_time_min=2.0,
                               run_time_at=read, expected_run_min=11.6, vial=2, seq_line=17, polled_at=read)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/agent/heartbeat", method="POST",
                                 data=json.dumps({"version": "v10.1.0", "state": "idle",
                                                  "agent_time": gc_now.strftime("%Y-%m-%dT%H:%M:%S"),
                                                  "chemstation": block}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 200
    stage = lambda: _js(drv, "const e = document.querySelector('[data-tray=gc3] [data-testid=tray-stage]');"  # noqa: E731
                             "return e && !e.closest('[hidden]') ? e.textContent : null;")
    try:
        _open(drv, port, "/instruments")
        assert _card_ready(drv, "gc3")
        expected = "Data capture · 2:00 of about 11:36 · vial 2 (the QC sample) · as of 3 min ago"
        assert _wait(lambda: stage() == expected, timeout=20), stage()
        # v10.2: stale reading ("as of 3 min ago") freezes its timer at the reading's value (2:00)
        time.sleep(2.5)
        assert stage() == expected, stage()
        assert _js(drv, "return document.querySelector('[data-tray=gc3] [data-testid=tray-timer]').textContent;") == "2:00"
        # no word from GC-3's computer for 90 s: the line says so, and nothing ticks or fills
        assert _wait(lambda: stage() == "GC-3's computer isn't reporting.", timeout=110), stage()
        assert _js(drv, "return document.querySelector('[data-tray=gc3] .tray-progress').classList.contains('on');") is False
        assert _js(drv, "return document.querySelector('[data-tray=gc3] .stage-bar').hidden;") is True
        assert _js(drv, "return document.querySelector('[data-tray=gc3] [data-testid=tray-timer]').textContent;") == ""
        assert _js(drv, "return document.querySelector('[data-tray=gc3] .tray-c-cap').textContent;") == "Injecting"
        _shot(drv, "v1011-card-not-reporting-1440-light.png")
        assert _page_errors(drv) == []
    finally:
        cs_store.agent_cs.record("gc3", None, datetime.now().astimezone(), db=demo.db)


def test_run_page_stale_and_not_reporting(hub):
    """v10.2: the Run page's stage line and tray obey both /chemstation's live:false and
    GCLive's ~90 s agent liveness (without waiting for the 60 s reload), and freeze the timer
    on stale readings ("as of N min ago")."""
    from datetime import datetime, timedelta
    import cs_store
    import run_ui_demo
    drv, port, demo, _pw = hub
    now = datetime.now().astimezone()
    at = (now - timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
    # Part A: /chemstation says live:false (cs_seen 120 s old) while agents.last_seen is fresh
    # (GCLive says live). Exercises the st.cs.live === false guard directly.
    block_gc2 = run_ui_demo._block("GC-2", "RUN", now, stage="Data capture", run_time_min=6.3,
                                   run_time_at=at, expected_run_min=11.6, vial=9, seq_line=9, polled_at=at)
    cs_store.agent_cs.record("gc2", block_gc2, now - timedelta(seconds=120), db=demo.db)
    _agent_seen(demo.db, "gc2", 0)
    line = lambda: _js(drv, "const e = document.querySelector('.run-rack #start-stage [data-testid=run-status]');"  # noqa: E731
                            "return e ? e.textContent : '';")
    try:
        _open(drv, port, "/instruments/gc2/run")
        assert _run_ready(drv)
        # Wait until GCLive actually sees gc2 as live (after hub_control's 5 s refresh) so
        # only st.cs.live === false keeps the stage/ring/timer off.
        assert _wait(lambda: _js(
            drv, "const a = (window.GCLive && window.GCLive.agents() || []).find(x => x.instrument_id === 'gc2');"
                 "return !!(a && window.GCLive.agentLive(a, Date.now()));"), timeout=15)
        time.sleep(1.5)
        assert line() == "GC-2's computer isn't reporting.", line()
        assert _js(drv, "return document.querySelector('#tray .tray-progress').classList.contains('on');") is False
        assert _js(drv, "return document.querySelector('#tray [data-testid=tray-timer]').textContent;") == ""
        assert _js(drv, "return document.querySelector('[data-testid=stage-live]').textContent;") == "GC-2's computer isn't reporting."
        assert _page_errors(drv) == []
    finally:
        cs_store.agent_cs.record("gc2", None, now, db=demo.db)
        _agent_seen(demo.db, "gc2", None)

    # Part B: a stale reading (3 min old) freezes at 2:00 on the Run page, then when GCLive
    # crosses the 90 s agent-liveness threshold (long before the 60 s reload, and while cs_seen
    # is still fresh), the Run page flips to not reporting on its own.
    now2 = datetime.now().astimezone()
    gc_now = datetime.now() - timedelta(seconds=90)
    read = (gc_now - timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%S")
    block_gc3 = run_ui_demo._block("GC-3", "RUN", now2, stage="Data capture",
                                   run_time_min=2.0, run_time_at=read, expected_run_min=11.6,
                                   vial=2, seq_line=17, polled_at=read, polled_age_s=180.0)
    cs_store.agent_cs.record("gc3", block_gc3, now2, db=demo.db)
    _agent_seen(demo.db, "gc3", 75)          # live now; crosses 90 s in ~15 s (no 60 s reload)
    try:
        _open(drv, port, "/instruments/gc3/run")
        assert _run_ready(drv)
        expected = "Data capture · 2:00 of about 11:36 · vial 2 (the QC sample) · as of 3 min ago"
        assert _wait(lambda: line() == expected, timeout=15), line()
        time.sleep(2.5)
        assert line() == expected, line()
        assert _js(drv, "return document.querySelector('#tray [data-testid=tray-timer]').textContent;") == "2:00"
        assert _js(drv, "return document.querySelector('#tray .tray-progress').classList.contains('on');") is True
        # crosses 90 s in ~15 s: GCLive reports GC-3 not live (without waiting for the 60 s reload)
        assert _wait(lambda: line() == "GC-3's computer isn't reporting.", timeout=25), line()
        assert _js(drv, "return document.querySelector('#tray .tray-progress').classList.contains('on');") is False
        assert _js(drv, "return document.querySelector('#tray [data-testid=tray-timer]').textContent;") == ""
        assert _page_errors(drv) == []
    finally:
        cs_store.agent_cs.record("gc3", None, datetime.now().astimezone(), db=demo.db)
        _agent_seen(demo.db, "gc3", None)
