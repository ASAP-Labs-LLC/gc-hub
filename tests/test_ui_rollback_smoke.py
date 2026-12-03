"""v9.0 lane V in a real browser: Admin · Server > Roll back (spec D18).

* without the updater's ``releases.json`` the button is disabled and says
  why in plain words;
* with it, in both themes at 1366x768 and 1440x900: the button names the
  version, the inline confirmation lists what happens and the GC running a
  sequence, and Roll back stays disabled until the version is typed (any
  case, with or without the v); the page keeps the shell's checks (no
  sideways scroll, nothing under the version badge, WCAG AA);
* unlocked, a rollback request is written for the updater; the test plays
  the updater refusing it and the page says why and offers the button again;
  a first answer "busy" (the hub still checking another of this address's
  passwords: admin_auth's one check at a time) is sent again by itself and
  keeps the page unlocked (v9 CI: a slow runner's Roll back met the page's
  own loads after Unlock);
* with a real version in the badge (``v9.0.0``, wider than ``dev``) nothing
  you can click or type into sits under the badge on ``/admin/hub``, at
  1366x768 and 1440x900, locked and unlocked, from the top of the page to the
  bottom (coordinator fix for the plan's contract note 13: the Load folder
  section's "Force backfill" checkbox sat under it at 1440x900).

The hub runs as a checkout ("dev", like the other smoke tests: a longer
version string in the badge is the last test's business), so the updater's
file says ``current: "dev"``. Skipped when selenium or a Chrome/chromedriver
can't be started.
Screenshots go to ``GC_UI_SHOTS`` when it is set.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden", TESTS / "import_history"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")
pytest.importorskip("selenium.webdriver")

import ui_setup_demo  # noqa: E402
from bootapp import booted, browser_sign_in, setup_admin, sign_in  # noqa: E402
from test_rollback_boot import _boot_as, _claim, _releases  # noqa: E402
from test_ui_setup_pages_smoke import SIZES, THEMES, _driver, _errors, _js, _open, _wait  # noqa: E402
from test_ui_shell_admin_smoke import _frame_checks, _shot  # noqa: E402


def _text(drv, el_id):
    return _js(drv, "return document.getElementById(arguments[0]).textContent;", el_id)


def _button(drv):
    return _js(drv, "const b = document.getElementById('btn-rollback');"
                    "return [b.textContent, b.disabled];")


# The hub's "busy" answer to the first Roll back POST, played in the page (a
# real one is a 403 the browser logs, and the test keeps the console clean).
BUSY_ONCE_JS = r"""
const path = arguments[0];
const f0 = window.fetch;
window.__rollbackPosts = 0;
window.fetch = function (u, o) {
  if (o && o.method === 'POST' && String(u).endsWith(path) && ++window.__rollbackPosts === 1) {
    return Promise.resolve(new Response(JSON.stringify({
      error: 'Another admin password check from this address is in progress. Try again in 1 s.',
      refusal: 'busy', retry_after: 0.1}), {status: 403, headers: {'Content-Type': 'application/json'}}));
  }
  return f0.apply(this, arguments);
};
"""


def _running_sequence(data: Path) -> str:
    """A running sequence on the first instrument, straight into the store
    (schema v5's table; created here only before lane S has merged)."""
    conn = sqlite3.connect(data / "gc.db")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS sequences(id INTEGER PRIMARY KEY, "
                     "instrument_id TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL)")
        iid, name = conn.execute("SELECT id, name FROM instruments ORDER BY id LIMIT 1").fetchone()
        conn.execute("INSERT INTO sequences(instrument_id, state, created_at) "
                     "VALUES (?, 'running', '2026-12-02T10:00:00+00:00')", (iid,))
        conn.commit()
    finally:
        conn.close()
    return name


def test_roll_back_in_admin_server(tmp_path):
    ui_setup_demo.build(tmp_path)          # the hub the other admin smoke tests use
    with booted(tmp_path) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        browser_sign_in(drv, port)
        try:
            # ── no releases.json: disabled, with the reason
            _open(drv, port, "/admin/hub#server", "light", (1440, 900))
            assert _wait(lambda: "needs the v9 copy" in _text(drv, "rollback-msg"))
            assert _button(drv) == ["Roll back…", True]

            # ── the updater's file: the button, the confirmation, the typed version
            gc_name = _running_sequence(data)
            for theme in THEMES:
                for size in SIZES:
                    _releases(data, current="dev")
                    _open(drv, port, "/admin/hub#server", theme, size)
                    assert _wait(lambda: _button(drv) == ["Roll back to v8.4.0…", False]), _button(drv)
                    drv.find_element("id", "btn-rollback").click()
                    assert _wait(lambda: not _js(drv, "return document.getElementById('rollback-confirm').hidden;"))
                    assert _text(drv, "rollback-text") == "Roll back the hub from dev to v8.4.0?"
                    facts = _js(drv, "return Array.from(document.querySelectorAll('#rollback-facts li'))"
                                     ".map(li => li.textContent);")
                    assert f"{gc_name} is running a sequence: it stops after the run in progress." in facts
                    assert _text(drv, "rollback-type-label") == "Type v8.4.0 to confirm"
                    go = lambda: _js(drv, "return document.getElementById('btn-rollback-go').disabled;")  # noqa: E731
                    assert go() is True
                    field = drv.find_element("id", "rollback-typed")
                    assert _js(drv, "return document.activeElement.id;") == "rollback-typed"
                    field.send_keys("8.4")
                    assert go() is True
                    field.clear()
                    field.send_keys("V8.4.0")
                    assert _wait(lambda: go() is False)
                    time.sleep(0.3)
                    _frame_checks(drv, theme, size[0], "admin rollback")
                    if size == (1440, 900):
                        _js(drv, "document.getElementById('server').scrollIntoView();")
                        _shot(drv, f"admin-rollback{'' if theme == 'light' else '-dark'}.png")
                    drv.find_element("id", "btn-rollback-cancel").click()
                    assert _js(drv, "return document.getElementById('rollback-confirm').hidden;")

            # ── unlocked: the request, then the updater's refusal on the page
            _releases(data, current="dev")
            _open(drv, port, "/admin/hub#server", "light", (1440, 900))
            assert _wait(lambda: not _js(drv, "return document.getElementById('unlocked') === null;"))
            drv.find_element("id", "pw").send_keys(pw)
            drv.find_element("id", "btn-unlock").click()
            assert _wait(lambda: _js(drv, "return !document.getElementById('unlocked').hidden;"))
            # what Unlock loads goes first (the diagnostics sizes come last): a
            # Roll back sent while those are checked is answered "busy" for real,
            # which the browser logs; that answer is played below instead
            assert _wait(lambda: _js(drv, "return document.querySelector('#diag-options .diag-size')"
                                          ".textContent !== '';"), timeout=20)
            assert _wait(lambda: _button(drv) == ["Roll back to v8.4.0…", False])
            _js(drv, BUSY_ONCE_JS, "/api/admin/hub/rollback")
            drv.find_element("id", "btn-rollback").click()
            drv.find_element("id", "rollback-typed").send_keys("v8.4.0")
            drv.find_element("id", "btn-rollback-go").click()
            assert _wait(lambda: "Waiting for its answer" in _text(drv, "rollback-msg")), \
                _text(drv, "rollback-msg")
            assert _js(drv, "return window.__rollbackPosts;") == 2          # "busy", then sent again
            assert _js(drv, "return !document.getElementById('unlocked').hidden;")   # still unlocked
            assert _button(drv)[1] is True
            req = json.loads((data / "rollback-requested").read_text(encoding="utf-8"))
            assert (req["from"], req["to"]) == ("dev", "v8.4.0")
            _claim(data, "rollback-refused", {"why": "app is paused"})
            assert _wait(lambda: _text(drv, "rollback-msg") ==
                         "The server's updater refused the rollback: app is paused. Nothing changed.",
                         timeout=15), _text(drv, "rollback-msg")
            assert _button(drv) == ["Roll back to v8.4.0…", False]
            assert _errors(drv) == []
        finally:
            drv.quit()


# Every visible control a person can click or type into (or a label that
# toggles one) whose box meets the version badge's.
INTERACTIVE_UNDER_BADGE_JS = r"""
const b = document.getElementById('app-version');
if (!b) return ['no badge'];
const br = b.getBoundingClientRect();
if (!br.width) return ['badge not shown'];
const sel = 'a[href], button, input, select, textarea, label, summary, [role=button], ' +
            '[tabindex]:not([tabindex="-1"])';
const out = [];
for (const el of document.querySelectorAll(sel)) {
  if (el === b || b.contains(el) || el.closest('[hidden]')) continue;
  const cs = getComputedStyle(el);
  if (cs.visibility === 'hidden' || cs.display === 'none') continue;
  for (const r of el.getClientRects()) {
    if (!r.width || !r.height) continue;
    if (r.left < br.right && r.right > br.left && r.top < br.bottom && r.bottom > br.top) {
      out.push(el.tagName + '#' + el.id + '.' + el.className + ' '
               + (el.textContent || el.value || '').trim().slice(0, 40));
      break;
    }
  }
}
return out;
"""


def _under_badge_anywhere(drv) -> dict:
    """Scroll from the top to the bottom in steps; {scrollY: [what sits
    under the badge]} for every position where something does."""
    found = {}
    bottom = _js(drv, "return document.documentElement.scrollHeight - window.innerHeight;")
    for y in [0, *range(120, max(int(bottom), 0), 120), max(int(bottom), 0)]:
        _js(drv, "window.scrollTo({top: arguments[0], behavior: 'instant'});", y)
        time.sleep(0.05)
        got = _js(drv, INTERACTIVE_UNDER_BADGE_JS)
        if got:
            found[_js(drv, "return Math.round(window.scrollY);")] = got
    _js(drv, "window.scrollTo(0, 0);")
    return found


def test_nothing_to_click_under_a_real_version_badge_on_admin_hub(tmp_path):
    ui_setup_demo.build(tmp_path)
    with booted(tmp_path, cmd=_boot_as("v9.0.0")) as (port, _proc, data, _home):
        sign_in(port, data)
        pw = setup_admin(port, data)
        drv = _driver()
        browser_sign_in(drv, port)
        try:
            for size in SIZES:
                _open(drv, port, "/admin/hub", "light", size)
                assert _wait(lambda: _js(drv, "return document.querySelectorAll('#lf-inst option')"
                                              ".length;") >= 2)
                assert _text(drv, "app-version") == "v9.0.0"
                time.sleep(0.3)
                assert _under_badge_anywhere(drv) == {}, ("locked", size)
                # unlocked: every section loads its lists, tables and buttons
                drv.find_element("id", "pw").send_keys(pw)
                drv.find_element("id", "btn-unlock").click()
                assert _wait(lambda: _js(drv, "return !document.getElementById('unlocked').hidden;"))
                time.sleep(1.0)
                assert _under_badge_anywhere(drv) == {}, ("unlocked", size)
        finally:
            drv.quit()
