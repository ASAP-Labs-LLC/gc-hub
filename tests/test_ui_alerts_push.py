"""v9.3 (spec §26) in a real browser: Settings → Alerts, both themes, at 1440
and 390 px. Notifications are allowed over CDP (``Browser.grantPermissions``)
and the browser's push subscription is a stub (headless Chrome has no push
service); the booted hub has GC_PUSH_OFFLINE, so nothing reaches a real push
service. The service worker itself is the real one (http://127.0.0.1 is a
secure context). States: off, on (with a failed and then a passed test),
blocked, not https (the hub at this machine's LAN address), an iPhone not yet
added to the Home Screen; your devices, rename, the phone's QR code, every
device (admin), and off again. Screenshots go to ``GC_UI_SHOTS`` when set."""
from __future__ import annotations

import json
import os
import socket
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
pytest.importorskip("http_ece")

from bootapp import _SESSIONS, booted, browser_sign_in, get, setup_admin  # noqa: E402
from test_ui_setup_pages_smoke import CONTRAST_JS, THEMES, _driver, _js, _wait  # noqa: E402

SHOTS = os.environ.get("GC_UI_SHOTS")
SIZES = {"1440": (1440, 900), "390": (390, 844)}
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1")
STUB = """
(() => {
  const KEY = '__fakePush', FAKE = %s;
  const make = (j) => ({ endpoint: j.endpoint, options: { applicationServerKey: null },
                         toJSON: () => j, unsubscribe: async () => { localStorage.removeItem(KEY); return true; } });
  if (window.__noPush) { try { delete window.PushManager; } catch (e) {} }
  if (window.PushManager) {
    PushManager.prototype.getSubscription = async function () {
      const v = localStorage.getItem(KEY); return v ? make(JSON.parse(v)) : null; };
    PushManager.prototype.subscribe = async function (opts) {
      window.__subscribeKeyLength = opts && opts.applicationServerKey ? opts.applicationServerKey.length : 0;
      if (localStorage.getItem(KEY)) throw new Error('subscribe over a live subscription');
      const n = Number(localStorage.getItem('__fakePushN') || 0) + 1;         // a fresh endpoint each time
      localStorage.setItem('__fakePushN', String(n));
      const sub = Object.assign({}, FAKE, { endpoint: FAKE.endpoint + '-' + n });
      localStorage.setItem(KEY, JSON.stringify(sub)); return make(sub); };
  }
})();
"""


def _fake_subscription() -> dict:
    """A browser's subscription with real P-256 keys (the hub checks them)."""
    import push
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": "https://fcm.googleapis.com/fcm/send/ui-test-device", "expirationTime": None,
            "keys": {"p256dh": push.b64url(pub), "auth": push.b64url(b"0123456789abcdef")}}


def _lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))                # no packet is sent
            ip = s.getsockname()[0]
    except OSError:
        return None
    return None if ip.startswith("127.") else ip


def _shot(drv, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        drv.save_screenshot(str(Path(SHOTS) / name))


def _size(drv, size):
    w, h = size
    if w >= 1000:
        drv.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
        drv.set_window_size(w, h)
        inner = _js(drv, "return window.innerWidth;")
        if inner != w:
            drv.set_window_size(w + (w - inner), h)
    else:
        drv.set_window_size(600, h + 120)
        drv.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",
                            {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": True})


def _open(drv, base, theme, size):
    _size(drv, size)
    drv.get(base + "/static/favicon.svg")
    _js(drv, "localStorage.setItem('gc.theme', arguments[0]); localStorage.removeItem('gc.sidebar');", theme)
    drv.get(base + "/settings#alerts")
    assert _wait(lambda: _js(drv, "return !!(window.GCAlertsPage && window.GCAlertsPage.loaded);"), 30)


def _state(drv):
    return _js(drv, "return document.getElementById('alerts-here').dataset.state;")


def _text(drv, tid):
    return _js(drv, "const e = document.querySelector('[data-testid=\"' + arguments[0] + '\"]');"
                    "return e ? e.textContent.trim() : null;", tid)


def _checks(drv, theme, where):
    assert _js(drv, "return document.documentElement.dataset.theme;") == theme
    assert _js(drv, "return document.documentElement.scrollWidth <= "
                    "document.documentElement.clientWidth + 1;"), where
    _js(drv, "document.getElementById('alerts').scrollIntoView();")
    time.sleep(0.2)
    assert _js(drv, CONTRAST_JS) == [], where


def _permission(drv, origin, setting):
    drv.execute_cdp_cmd("Browser.setPermission", {"origin": origin, "permission": {"name": "notifications"},
                                                  "setting": setting})


def test_settings_alerts_states_both_themes_both_sizes(tmp_path):
    sub = _fake_subscription()
    # each theme and size sends a test: no 15 s wait between them (GC_PUSH_TEST_INTERVAL_S)
    with booted(tmp_path, extra_env={"GC_PUSH_TEST_INTERVAL_S": "0"}) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        base = f"http://127.0.0.1:{port}"
        drv = _driver()
        try:
            browser_sign_in(drv, port)
            drv.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": STUB % json.dumps(sub)})
            for theme in THEMES:
                for tag, size in SIZES.items():
                    sfx = f"{tag}-{theme}"
                    _permission(drv, base, "granted")
                    _open(drv, base, theme, size)
                    # ── off: the switch is there, no device yet
                    assert _wait(lambda: _state(drv) == "off")
                    assert _text(drv, "alerts-status") == "Off: this computer or phone gets no alerts."
                    assert _js(drv, "return document.getElementById('al-switch').disabled;") is False
                    assert _js(drv, "return document.getElementById('al-test').disabled;") is True
                    assert _js(drv, "return document.getElementById('al-mine-empty').hidden;") is False
                    _checks(drv, theme, "off " + sfx)
                    _shot(drv, f"alerts-off-{sfx}.png")
                    # ── on: permission, the real worker, the (stub) subscription, the hub
                    _js(drv, "document.getElementById('al-switch').click();")
                    assert _wait(lambda: _state(drv) == "on", 30), _text(drv, "alerts-msg")
                    assert _js(drv, "return window.__subscribeKeyLength;") == 65
                    assert _wait(lambda: _js(drv, "return navigator.serviceWorker.getRegistration('/')"
                                                  ".then(r => !!(r && (r.active || r.waiting || r.installing)));"))
                    code, mine = get(port, "/api/push/devices")
                    assert code == 200 and len(mine["devices"]) == 1
                    assert mine["devices"][0]["user_name"] == "Test Operator"
                    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#al-mine .al-here-chip').length;") == 1)
                    # Send a test: the stub's push service can't be reached, and the page says so
                    _js(drv, "document.getElementById('al-test').click();")
                    assert _wait(lambda: _text(drv, "alerts-msg") ==
                                 "Sending is off on this hub (GC_PUSH_OFFLINE is set).", 30)
                    assert _wait(lambda: "didn't reach it" in (_text(drv, "alerts-status") or ""))
                    _checks(drv, theme, "test failed " + sfx)
                    _shot(drv, f"alerts-test-failed-{sfx}.png")
                    # a test that reached the push service (recorded as the hub would)
                    _mark_tested(data)
                    _open(drv, base, theme, size)
                    assert _wait(lambda: (_text(drv, "alerts-status") or "").startswith(
                        "On: alerts show here as notifications, even with no hub tab open. Last test sent"))
                    _rename(drv)
                    _js(drv, "document.querySelector('[data-testid=alerts-phone]').open = true;")
                    assert _wait(lambda: _js(drv, "return !!document.querySelector('#al-qr svg path');"))
                    assert _text(drv, "alerts-phone-link") == "https://gc.asaplabs.net/settings#alerts"
                    _checks(drv, theme, "on " + sfx)
                    _shot(drv, f"alerts-on-{sfx}.png")
                    _shared_pc(drv, base, data, theme, size, sfx)
                    # ── every device (admin)
                    _js(drv, "document.getElementById('al-all').click();")
                    _unlock(drv, pw)
                    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#al-all-rows tr').length;") == 1, 30)
                    _js(drv, "document.getElementById('al-all-wrap').scrollIntoView();")
                    _shot(drv, f"alerts-every-device-{sfx}.png")
                    # ── blocked in the browser
                    _permission(drv, base, "denied")
                    _open(drv, base, theme, size)
                    assert _wait(lambda: _state(drv) == "blocked")
                    assert _js(drv, "return document.getElementById('al-controls').hidden;") is True
                    _checks(drv, theme, "blocked " + sfx)
                    _shot(drv, f"alerts-blocked-{sfx}.png")
                    # ── off again (allowed again): the hub forgets the device
                    _permission(drv, base, "granted")
                    _open(drv, base, theme, size)
                    assert _wait(lambda: _state(drv) == "on")
                    _js(drv, "document.getElementById('al-switch').click();")
                    assert _wait(lambda: _state(drv) == "off", 30)
                    assert get(port, "/api/push/devices")[1]["devices"] == []
                    _dead_subscription(drv, base, data, theme, size, sub)
                    _ios(drv, base, theme, size, sfx)
                    _insecure(drv, port, theme, size, sfx)
        finally:
            drv.quit()


def _mark_tested(data):
    import push
    import push_devices
    import store
    db = Path(data) / store.DB_FILENAME
    (d,) = push_devices.list_all(db=db)
    push_devices.record(d["id"], push.Outcome("ok", 201, None), at=store.now_iso(), db=db, test=True)


def _endpoints(data):
    import push_devices
    import store
    return [s["endpoint"] for s in push_devices.for_sending(db=Path(data) / store.DB_FILENAME)]


def _dead_subscription(drv, base, data, theme, size, sub):
    """Review (v9.3): this browser still holds a subscription the hub dropped
    (its push service answered 410). Off, and turning on makes a fresh one."""
    dead = dict(sub, endpoint="https://fcm.googleapis.com/fcm/send/dead-one")
    _js(drv, "localStorage.setItem('__fakePush', arguments[0]);", json.dumps(dead))
    _open(drv, base, theme, size)
    assert _wait(lambda: _state(drv) == "off")
    _js(drv, "document.getElementById('al-switch').click();")
    assert _wait(lambda: _state(drv) == "on", 30), _text(drv, "alerts-msg")
    (endpoint,) = _endpoints(data)
    assert endpoint != dead["endpoint"] and endpoint.startswith(sub["endpoint"] + "-")
    _js(drv, "document.getElementById('al-switch').click();")      # off again for what follows
    assert _wait(lambda: _state(drv) == "off", 30)


def _set_owner(data, name):
    import store
    with store.connection(Path(data) / store.DB_FILENAME) as conn:
        conn.execute("UPDATE push_subscriptions SET user_name=?", (name,))


def _accept_confirm(drv, contains):
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait
    alert = WebDriverWait(drv, 10).until(EC.alert_is_present())
    assert contains in alert.text, alert.text
    alert.accept()


def _shared_pc(drv, base, data, theme, size, sfx):
    """Review (v9.3): someone else turned alerts on in this browser. The page
    says whose they are; "Make it mine" asks first, naming them."""
    _set_owner(data, "Sam P")
    _open(drv, base, theme, size)
    assert _wait(lambda: _state(drv) == "on-other")
    assert _text(drv, "alerts-status") == ("On (turned on by Sam P): alerts show here as notifications, "
                                           "even with no hub tab open.")
    assert _js(drv, "return document.getElementById('al-take').hidden;") is False
    assert _js(drv, "return document.getElementById('al-test').hidden;") is True
    assert _js(drv, "return document.getElementById('al-mine-empty').hidden;") is False   # not yours
    _checks(drv, theme, "shared pc " + sfx)
    _shot(drv, f"alerts-shared-pc-{sfx}.png")
    _js(drv, "setTimeout(() => document.getElementById('al-take').click(), 0);")
    _accept_confirm(drv, "turned on by Sam P")
    assert _wait(lambda: _state(drv) == "on", 30)
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#al-mine .al-dev').length;") == 1)


def _rename(drv):
    _js(drv, "document.querySelector('#al-mine [data-act=rename]').click();")
    assert _wait(lambda: _js(drv, "return !!document.querySelector('#al-mine .al-rename');"))
    _js(drv, "const i = document.querySelector('#al-mine .al-rename'); i.value = 'Lab bench PC';"
             "i.nextElementSibling.click();")
    assert _wait(lambda: _js(drv, "return document.querySelector('#al-mine .al-dev-name').textContent;")
                 == "Lab bench PC")


def _unlock(drv, pw):
    assert _wait(lambda: _js(drv, "return document.getElementById('admin-dialog').open;"))
    _js(drv, "document.getElementById('admin-password').value = arguments[0];"
             "document.getElementById('admin-form').requestSubmit();", pw)


def _ios(drv, base, theme, size, sfx):
    """An iPhone in Safari, not yet added to the Home Screen: no push there."""
    drv.execute_cdp_cmd("Emulation.setUserAgentOverride", {"userAgent": IPHONE_UA, "platform": "iPhone"})
    script = drv.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument",
                                 {"source": "window.__noPush = true; try { delete window.PushManager; } catch (e) {}"})
    try:
        _open(drv, base, theme, size)
        assert _wait(lambda: _state(drv) == "ios-install")
        assert _text(drv, "alerts-status").startswith("Add the hub to your Home Screen from Safari first")
        _checks(drv, theme, "ios " + sfx)
        _shot(drv, f"alerts-iphone-not-installed-{sfx}.png")
    finally:
        drv.execute_cdp_cmd("Page.removeScriptToEvaluateOnNewDocument", {"identifier": script["identifier"]})
        drv.execute_cdp_cmd("Emulation.setUserAgentOverride", {"userAgent": ""})


def _insecure(drv, port, theme, size, sfx):
    """The hub at its LAN address over http: not a secure context, no push."""
    ip = _lan_ip()
    if ip is None:
        return
    base = f"http://{ip}:{port}"
    drv.get(base + "/static/favicon.svg")
    drv.add_cookie({"name": "gc_session", "value": _SESSIONS[port], "path": "/"})
    _open(drv, base, theme, size)
    assert _js(drv, "return window.isSecureContext;") is False
    assert _wait(lambda: _state(drv) == "insecure")
    assert _text(drv, "alerts-status") == ("Open https://gc.asaplabs.net to turn on alerts: browsers "
                                           "allow them only on the hub's secure address.")
    assert _js(drv, "return document.querySelector('[data-testid=alerts-open-https]').href;") == \
        "https://gc.asaplabs.net/settings#alerts"
    _checks(drv, theme, "insecure " + sfx)
    _shot(drv, f"alerts-not-https-{sfx}.png")
