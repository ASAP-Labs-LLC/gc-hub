"""The pages outside the shell in a real browser: /login with its splash, and
/admin/setup and the link-missing page on the same stylesheet (entry.css).

Against a booted hub, the browser anonymous for /login, with the viewport
emulated over CDP at 1440x900, 1366x768 and 390x844:

* the splash beside the panel on a desktop, drawn larger than the window (it
  leaves it at the top and both sides) with the tagline on its floor (no empty
  band), a short band above the form on a phone; the mark; the panel dark;
* the card reader's area: a button, not a text box, ready while focused (on
  load), "Click here, then tap your card" when not; a scan on it, or typed
  while the username or a password field has focus (there only all digits),
  goes to /api/login/card and never into the field or the page, while a
  person's typing stays put and a password manager's password + Enter signs
  in as usual;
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


# The sign-in art's load moment runs about 8 s (entry.css): a shot jumps it to
# its end instead of sleeping through it. The card area's pulse repeats for
# ever, so it is left running.
FINISH_LOAD_MOMENT_JS = """
document.getAnimations().forEach(function (a) {
  if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish();
});
"""


def _finish_load_moment(drv):
    _js(drv, FINISH_LOAD_MOMENT_JS)
    time.sleep(0.1)
for _p in (TESTS.parent, TESTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("selenium.webdriver")

from bootapp import booted, browser_sign_in, setup_admin  # noqa: E402
from test_ui_setup_pages_smoke import CONTRAST_JS, _driver, _js  # noqa: E402
from ui_wait import wait_for  # noqa: E402
from selenium.webdriver.common.action_chains import ActionChains  # noqa: E402
from selenium.webdriver.common.keys import Keys  # noqa: E402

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
    """No sideways scroll, the badge bottom-right and clear, AA (on the settled
    page: the art fades up on load, so its labels start invisible)."""
    _finish_load_moment(drv)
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


# Every POST the page makes, recorded (login.js calls the global fetch).
# Every sign-in request the page sends (window.__posts) and how many are still waiting for
# their answer (window.__inflight): a step waits for the page to be idle again, never for a
# fixed time (v10.1: login.js disables the form's buttons while a sign-in is in flight, so
# an Enter typed meanwhile submits nothing).
RECORD_FETCH_JS = r"""
window.__posts = [];
window.__inflight = 0;
const f = window.fetch;
window.fetch = function (url, opts) {
  if (!(opts && opts.method === 'POST')) return f.apply(this, arguments);
  window.__posts.push([String(url), JSON.parse(opts.body || '{}')]);
  window.__inflight += 1;
  return f.apply(this, arguments).finally(() => { window.__inflight -= 1; });
};
"""


# The headline's words as laid out: how many lines, where they end.
HEADLINE_BOX_JS = r"""
const head = document.querySelector('.entry-head');
const range = document.createRange(); range.selectNodeContents(head);
const tops = new Set(Array.from(range.getClientRects()).map(r => Math.round(r.top)));
const r = range.getBoundingClientRect();
return {lines: tops.size, l: r.left, r: r.right, size: parseFloat(getComputedStyle(head).fontSize)};
"""


def _posts(drv):
    return _js(drv, "return window.__posts;")


def _idle(drv):
    """Every sign-in request answered and the page ready for the next (its buttons back)."""
    return wait_for(drv, lambda: _js(drv, "return window.__inflight === 0 && "
                                          "document.getElementById('card').getAttribute('aria-busy') !== 'true';"))


def _sent(drv, expected):
    """The page sent exactly ``expected`` and has its answers: waits on the record."""
    assert wait_for(drv, lambda: _posts(drv) == expected), _posts(drv)
    assert _idle(drv)
    assert _posts(drv) == expected                 # nothing else came after


def _shown_text(drv, css):
    return _js(drv, "const e = document.querySelector(arguments[0]); "
                    "return e && e.offsetParent !== null ? e.textContent.trim() : null;", css)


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
    svg = _rect(drv, ".entry-art-svg")
    if w > PHONE_MAX:
        # beside: the art across the window, the panel on its faded right
        assert art["w"] >= w - 1 and art["b"] <= h - 20, (where, art)
        assert panel["l"] >= w * 0.55 and panel["r"] <= w - 24, (where, panel)
        assert brand["t"] < panel["t"], where
        # out of frame: the drawing is larger than the window on every side but the floor's
        assert svg["l"] < -100 and svg["t"] < -100 and svg["r"] > w + 100, (where, svg)
        # the tagline on the art's floor: the grid runs on behind it, no empty band above it
        line, floor, axis = _rect(drv, ".entry-line"), _rect(drv, ".art-floor"), _rect(drv, ".art-axis")
        assert line["shown"] and line["b"] <= h - 24, (where, line)
        assert floor["b"] >= line["b"], (where, floor, line)
        assert 0 <= line["t"] - axis["b"] <= 140, (where, line, axis)
        # the headline on one line, clear of the panel; the subline under it
        assert _shown_text(drv, ".entry-head") == "Run the GC. Watch the GC. Export the results."
        assert _shown_text(drv, ".entry-sub") == "All in one place."
        words = _js(drv, HEADLINE_BOX_JS)
        assert words["lines"] == 1, (where, words)
        assert words["r"] <= panel["l"] - 24, (where, words, panel)
    else:
        # a short band above the form, fading into the panel's top
        assert 150 <= art["h"] <= 240 and art["t"] == 0, (where, art)
        assert art["b"] - 40 <= panel["t"] <= art["b"], (where, art, panel)
        assert not _rect(drv, ".entry-line")["shown"], where
        assert panel["w"] >= w - 40, (where, panel)
        assert svg["l"] < 0 and svg["r"] > w, (where, svg)         # out of frame on both sides
        _phone_targets(drv, where, ("#username", "#password"), ("#card", "#password-go"))
        assert _rect(drv, "#admin-details > summary")["h"] >= 44, where
    _frame_checks(drv, where)
    _finish_load_moment(drv)                          # the load moment has drawn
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
        for css in (".entry-art", ".art-far", ".art-front", ".art-curve", ".art-dot"):
            assert _js(drv, anim, css) == "none", css
        # still, the whole curve is drawn; the ready card area does not pulse
        assert _js(drv, "return getComputedStyle(document.querySelector('.art-curve')).clipPath;") == "none"
        assert _js(drv, "return document.activeElement.id;") == "card"
        assert _js(drv, anim, ".cardtap-waves") == "none"
        drv.execute_cdp_cmd("Emulation.setEmulatedMedia",
                            {"features": [{"name": "prefers-reduced-motion", "value": "no-preference"}]})
        drv.get(base + "/login")
        # the picture fades up; the front run and the curve draw and fade in;
        # the points land (v10.1.1: slower, steadier; Ryan found 1.2 s "way too fast")
        assert _js(drv, anim, ".entry-art") == "entry-fade"
        assert _js(drv, anim, ".art-far") == "entry-fade"
        assert _js(drv, anim, ".art-front") == "entry-draw, entry-fade"
        assert _js(drv, anim, ".art-curve") == "entry-draw, entry-fade"
        assert _js(drv, anim, ".art-dot") == "entry-land"
        dur = "return getComputedStyle(document.querySelector(arguments[0])).animationDuration;"
        assert _js(drv, dur, ".art-curve").startswith("2.8s"), _js(drv, dur, ".art-curve")
        assert _js(drv, anim, ".cardtap-waves") == "cardtap-pulse"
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
    _js(drv, RECORD_FETCH_JS)
    # a stray Enter on the card area is not an attempt
    ActionChains(drv).send_keys(Keys.ENTER).perform()
    assert _idle(drv)
    assert _js(drv, "return document.getElementById('msg').textContent;") == "" and _posts(drv) == []
    # LabCore out of reach (the tests point it at a closed port): the hub's words,
    # the password field emptied, the break-glass opened (LAN only)
    assert _js(drv, "return document.getElementById('admin-details').open;") is False
    drv.find_element("id", "username").send_keys("ryan c")
    drv.find_element("id", "password").send_keys("labpass-1")
    drv.find_element("id", "password-go").click()
    # typed fast by the test, still typed: the fields' own words went to /api/login
    _sent(drv, [["/api/login", {"next": "/results", "username": "ryan c", "password": "labpass-1"}]])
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


def test_the_card_area_is_a_tap_area_not_a_text_box(hub):
    drv, port, _data = hub
    base = f"http://127.0.0.1:{port}"
    _size(drv, 1440, 900)
    _anonymous(drv, base)
    drv.get(base + "/login")
    assert wait_for(drv, lambda: _js(drv, "return document.activeElement.id;") == "card")
    _js(drv, RECORD_FETCH_JS)
    # a button with its words for a name: no text box, caret or placeholder
    assert _js(drv, "return document.getElementById('card').tagName;") == "BUTTON"
    assert _js(drv, "return document.querySelectorAll('#card input, #card textarea, [placeholder]').length;") == 0
    assert _shown_text(drv, ".cardtap-ready") == "Ready for your card"
    assert _shown_text(drv, ".cardtap-idle") is None
    _finish_load_moment(drv)
    _shot(drv, "card-focused-1440x900.png")
    # focus elsewhere: it asks for a click, and a click makes it ready again
    ActionChains(drv).move_to_element_with_offset(drv.find_element("css selector", ".entry-line"), 0, 0).click().perform()
    assert wait_for(drv, lambda: _shown_text(drv, ".cardtap-idle") == "Click here, then tap your card")
    assert _shown_text(drv, ".cardtap-ready") is None
    _shot(drv, "card-unfocused-1440x900.png")
    drv.find_element("id", "card").click()
    assert wait_for(drv, lambda: _shown_text(drv, ".cardtap-ready") == "Ready for your card")

    # a scan on the card area: the card sign-in, the number never on the page
    ActionChains(drv).send_keys("CARD-0042" + Keys.ENTER).perform()
    _sent(drv, [["/api/login/card", {"next": "/", "code": "CARD-0042"}]])
    assert wait_for(drv, lambda: _js(drv, "return document.getElementById('msg').className;") == "err")
    assert "CARD-0042" not in _js(drv, "return document.body.innerText;")

    # a scan while the username field has focus: out of the field, to the card sign-in
    user = drv.find_element("id", "username")
    user.click()
    for ch in "ry":                                     # a person, typing
        ActionChains(drv).send_keys(ch).perform()
        time.sleep(0.15)
    _js(drv, "window.__posts = []; document.getElementById('msg').textContent = '';")
    ActionChains(drv).send_keys("55071234" + Keys.ENTER).perform()     # the reader
    _sent(drv, [["/api/login/card", {"next": "/", "code": "55071234"}]])
    assert user.get_attribute("value") == "ry"
    assert _js(drv, "return document.activeElement.id;") == "username"
    # … and the person goes on typing where they were
    for ch in "an":
        ActionChains(drv).send_keys(ch).perform()
        time.sleep(0.15)
    assert user.get_attribute("value") == "ryan"

    # the same in the password field: nothing added to the password, no password sign-in
    pw = drv.find_element("id", "password")
    pw.click()
    ActionChains(drv).send_keys("p").perform()
    time.sleep(0.15)
    _js(drv, "window.__posts = [];")
    ActionChains(drv).send_keys("90817263" + Keys.ENTER).perform()
    _sent(drv, [["/api/login/card", {"next": "/", "code": "90817263"}]])
    assert pw.get_attribute("value") == "p"
    assert all("9081" not in (e.get_attribute("value") or "")
               for e in drv.find_elements("css selector", "input"))
    # … but in a password field only digits are a card: a password manager typing a
    # password and Enter signs in as usual, and nothing reaches /api/login/card
    # (which sends the code to LabCore as a username)
    _js(drv, "window.__posts = [];")
    ActionChains(drv).send_keys("Hunter2!x" + Keys.ENTER).perform()
    _sent(drv, [["/api/login", {"next": "/", "username": "ryan", "password": "pHunter2!x"}]])
    assert wait_for(drv, lambda: _js(drv, "return document.getElementById('msg').className;") == "err")
    assert pw.get_attribute("value") == ""                       # the submit empties it, as before
    # a quick burst that is not a scan (no Enter) is the person's: it stays typed
    user.click()
    ActionChains(drv).send_keys("xyz").perform()
    assert wait_for(drv, lambda: user.get_attribute("value") == "ryanxyz")
    _frame_checks(drv, "login 1440x900 after scans")
