"""The pages outside the shell in a real browser: /login with its splash, and
/admin/setup and the link-missing page on the same stylesheet (entry.css).

Against a booted hub, the browser anonymous for /login, with the viewport
emulated over CDP at 1440x900, 1366x768 and 390x844:

* the splash beside the panel on a desktop, a short band above it on a phone;
  the mark; the panel dark;
* no sideways scroll, the version badge bottom-right, taps pass through it and
  nothing is under it, WCAG AA on every visible text;
* phones: 16px fields, 44px controls;
* the splash keeps still when the OS asks for reduced motion;
* what the page does is unchanged: an empty card scan is not an attempt,
  LabCore out of reach shows the hub's words and opens the admin break-glass
  (LAN only), and the break-glass signs in and goes to ``next``.

Skipped when selenium or a Chrome/chromedriver can't be started. Screenshots
go to ``GC_UI_SHOTS`` when it is set.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("selenium.webdriver")

from bootapp import booted, browser_sign_in, setup_admin  # noqa: E402
from test_ui_setup_pages_smoke import CONTRAST_JS, _driver, _js  # noqa: E402
from ui_wait import wait_for  # noqa: E402

SHOTS = os.environ.get("GC_UI_SHOTS")
SIZES = [(1440, 900), (1366, 768), (390, 844)]
PHONE_MAX = 759

# The version badge never takes a tap (as in test_ui_mobile_smoke).
BADGE_TAPS_THROUGH_JS = r"""
const b = document.getElementById('app-version');
if (!b) return 'no badge';
const r = b.getBoundingClientRect();
if (!r.width) return 'badge not shown';
const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
return hit === b || b.contains(hit) ? 'the badge takes taps' : '';
"""

# Every visible leaf (text, control, image, the splash's <svg>) whose box,
# clipped by its scrolling ancestors, meets the version badge's.
BADGE_OVERLAP_JS = r"""
const b = document.getElementById('app-version');
if (!b) return ['no badge'];
const br = b.getBoundingClientRect();
if (!br.width) return ['badge not shown'];
const out = [];
for (const el of document.body.querySelectorAll('*')) {
  if (el === b || el.contains(b) || b.contains(el)) continue;
  const cs = getComputedStyle(el);
  if (cs.visibility === 'hidden' || cs.display === 'none' || el.closest('[hidden]')
      || el.closest('details:not([open]) > :not(summary)')) continue;
  const leaf = ['INPUT','SELECT','BUTTON','TEXTAREA','IMG','SVG','CANVAS','A'].includes(el.tagName.toUpperCase())
    || Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim());
  if (!leaf) continue;
  let r = el.getBoundingClientRect();
  let box = { l: r.left, r: r.right, t: r.top, b: r.bottom };
  for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
    if (getComputedStyle(p).overflow === 'visible') continue;
    const q = p.getBoundingClientRect();
    box = { l: Math.max(box.l, q.left), r: Math.min(box.r, q.right), t: Math.max(box.t, q.top), b: Math.min(box.b, q.bottom) };
  }
  if (box.r <= box.l || box.b <= box.t) continue;
  if (box.l < br.right && box.r > br.left && box.t < br.bottom && box.b > br.top)
    out.push(el.tagName + '#' + el.id + '.' + el.className + ' ' + (el.textContent || '').trim().slice(0, 30));
}
return out;
"""

RECT_JS = r"""
const el = document.querySelector(arguments[0]);
if (!el) return null;
const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height,
        shown: r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden'};
"""


def _shot(drv, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        drv.save_screenshot(str(Path(SHOTS) / name))


def _size(drv, w, h):
    drv.set_window_size(max(w, 600), h + 140)       # headless Chrome keeps windows at least 500 wide
    drv.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",
                        {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": w <= PHONE_MAX})


def _rect(drv, css):
    return _js(drv, RECT_JS, css)


def _anonymous(drv, base):
    drv.get(base + "/static/favicon.svg")
    drv.delete_all_cookies()


def _frame_checks(drv, where):
    """No sideways scroll, the badge bottom-right and clear, AA."""
    w, h = _js(drv, "return [document.documentElement.clientWidth, document.documentElement.clientHeight];")
    assert _js(drv, "return document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1;"), where
    badge = _rect(drv, "#app-version")
    assert badge and badge["shown"], where
    assert w - badge["r"] <= 16 and h - badge["b"] <= 16, (where, badge)
    assert _js(drv, BADGE_TAPS_THROUGH_JS) == "", where
    _js(drv, "window.scrollTo(0, document.documentElement.scrollHeight);")
    time.sleep(0.1)
    assert _js(drv, BADGE_OVERLAP_JS) == [], where
    _js(drv, "window.scrollTo(0, 0);")
    assert _js(drv, CONTRAST_JS) == [], where


def _phone_targets(drv, where, fields, buttons):
    for css in fields:
        h = _rect(drv, css)["h"]
        fs = _js(drv, "return parseFloat(getComputedStyle(document.querySelector(arguments[0])).fontSize);", css)
        assert h >= 44 and fs >= 16, (where, css, h, fs)
    for css in buttons:
        assert _rect(drv, css)["h"] >= 44, (where, css)


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("entry-ui")
    with booted(tmp) as (port, _proc, data, _home):
        drv = _driver()
        try:
            yield drv, port, data
        finally:
            drv.quit()


@pytest.mark.parametrize("w,h", SIZES, ids=[f"{w}x{h}" for w, h in SIZES])
def test_the_login_page_and_its_splash(hub, w, h):
    drv, port, _data = hub
    base = f"http://127.0.0.1:{port}"
    _size(drv, w, h)
    _anonymous(drv, base)
    drv.get(base + "/login")
    assert wait_for(drv, lambda: (_rect(drv, "#password-go") or {}).get("shown"))
    where = f"login {w}x{h}"
    # the dark theme, always (the panel is the black box)
    assert _js(drv, "return document.documentElement.dataset.theme;") == "dark"
    assert _js(drv, "return getComputedStyle(document.body).backgroundColor;") == "rgb(13, 13, 13)"
    assert _js(drv, "return getComputedStyle(document.getElementById('login')).backgroundColor;") == "rgb(20, 20, 20)"
    # the mark
    brand = _rect(drv, ".entry-brand")
    assert brand["shown"] and _js(drv, "return document.querySelector('.entry-brand').textContent.trim();") == "GC Hub"
    art, panel = _rect(drv, '[data-testid="login-splash"]'), _rect(drv, "#login")
    assert art["shown"] and _js(drv, "return document.querySelectorAll('.entry-art-svg .art-run').length;") >= 3
    if w > PHONE_MAX:
        # beside: the art across the window, the panel on its faded right, the line under the art
        assert art["w"] >= w - 1 and art["b"] <= h - 20, (where, art)
        assert panel["l"] >= w * 0.55 and panel["r"] <= w - 24, (where, panel)
        assert _rect(drv, ".entry-line")["shown"], where
        assert brand["t"] < panel["t"], where
    else:
        # a short band above the form, fading into the panel's top
        assert 150 <= art["h"] <= 240 and art["t"] == 0, (where, art)
        assert art["b"] - 40 <= panel["t"] <= art["b"], (where, art, panel)
        assert not _rect(drv, ".entry-line")["shown"], where
        assert panel["w"] >= w - 40, (where, panel)
        _phone_targets(drv, where, ("#card", "#username", "#password"), ("#password-go",))
        assert _rect(drv, "#admin-details > summary")["h"] >= 44, where
    _frame_checks(drv, where)
    time.sleep(2.2)                                   # the load moment has drawn
    _shot(drv, f"login-{w}x{h}.png")


def test_the_splash_keeps_still_for_reduced_motion(hub):
    drv, port, _data = hub
    base = f"http://127.0.0.1:{port}"
    _size(drv, 1366, 768)
    anim = "return getComputedStyle(document.querySelector(arguments[0])).animationName;"
    try:
        drv.execute_cdp_cmd("Emulation.setEmulatedMedia",
                            {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
        drv.get(base + "/login")
        for css in (".art-front", ".art-curve", ".art-dots"):
            assert _js(drv, anim, css) == "none", css
        # still, the whole curve is drawn
        assert _js(drv, "return getComputedStyle(document.querySelector('.art-curve')).strokeDasharray;") == "none"
        drv.execute_cdp_cmd("Emulation.setEmulatedMedia",
                            {"features": [{"name": "prefers-reduced-motion", "value": "no-preference"}]})
        drv.get(base + "/login")
        assert _js(drv, anim, ".art-front") == "entry-draw"
    finally:
        drv.execute_cdp_cmd("Emulation.setEmulatedMedia", {"features": []})


def test_admin_setup_and_the_link_missing_page_match(hub):
    drv, port, _data = hub
    base = f"http://127.0.0.1:{port}"
    for w, h in ((1440, 900), (390, 844)):
        _size(drv, w, h)
        _anonymous(drv, base)
        drv.get(base + "/admin/setup")                 # no admin password yet: the form
        assert wait_for(drv, lambda: (_rect(drv, "#go") or {}).get("shown"))
        where = f"admin setup {w}x{h}"
        assert _js(drv, "return document.documentElement.dataset.theme;") == "dark"
        assert _js(drv, "return document.querySelector('a.entry-brand').getAttribute('href');") == "/"
        if w <= PHONE_MAX:
            _phone_targets(drv, where, ("#code", "#pw", "#pw2"), ("#go",))
        _frame_checks(drv, where)
        _shot(drv, f"admin-setup-{w}x{h}.png")
        # its script still answers (moved out of the page)
        drv.find_element("id", "code").send_keys("not-the-code")
        drv.find_element("id", "pw").send_keys("one-password-x")
        drv.find_element("id", "pw2").send_keys("another-one-x")
        drv.find_element("id", "go").click()
        assert wait_for(drv, lambda: _js(drv, "return document.getElementById('msg').textContent;")
                        == "The two passwords differ.")

    _size(drv, 1440, 900)
    drv.get(base + "/static/favicon.svg")
    browser_sign_in(drv, port)
    try:
        drv.get(base + "/lab/99999")
        box = drv.find_element("css selector", '[data-testid="link-not-found"]')
        assert "No GC result for lab ID 99999 yet" in box.text
        assert _js(drv, "return document.documentElement.dataset.theme;") == "dark"
        assert _rect(drv, "#signed-in")["shown"]
        _frame_checks(drv, "link missing 1440x900")
        _shot(drv, "link-missing-1440x900.png")
    finally:
        _anonymous(drv, base)


def test_signing_in_works_as_before(hub):
    drv, port, data = hub
    base = f"http://127.0.0.1:{port}"
    _size(drv, 1366, 768)
    _anonymous(drv, base)
    drv.get(base + "/login?next=/results")
    assert wait_for(drv, lambda: (_rect(drv, "#password-go") or {}).get("shown"))
    assert _js(drv, "return document.activeElement.id;") == "card"          # card first
    # a stray Enter in the card field is not an attempt
    drv.find_element("id", "card").send_keys("\n")
    time.sleep(0.3)
    assert _js(drv, "return document.getElementById('msg').textContent;") == ""
    # LabCore out of reach (the tests point it at a closed port): the hub's words,
    # the password field emptied, the break-glass opened (LAN only)
    assert _js(drv, "return document.getElementById('admin-details').open;") is False
    drv.find_element("id", "username").send_keys("ryan c")
    drv.find_element("id", "password").send_keys("labpass-1")
    drv.find_element("id", "password-go").click()
    assert wait_for(drv, lambda: _js(drv, "return document.getElementById('msg').className;") == "err")
    assert _js(drv, "return document.getElementById('msg').textContent;").strip()
    assert _js(drv, "return document.getElementById('password').value;") == ""
    assert wait_for(drv, lambda: _js(drv, "return document.getElementById('admin-details').open;") is True)
    _frame_checks(drv, "login 1366x768, break-glass open")
    _shot(drv, "login-1366x768-labcore-down.png")
    # the break-glass signs in and goes to next
    password = setup_admin(port, data)
    drv.find_element("id", "admin-password").send_keys(password)
    drv.find_element("id", "admin-go").click()
    assert wait_for(drv, lambda: _js(drv, "return location.pathname;") == "/results", timeout=20)
    _anonymous(drv, base)
