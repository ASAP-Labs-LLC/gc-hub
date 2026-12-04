"""v9 lane W in a real browser: the Vetting page (spec D19, §23).

A booted hub (``tests/hub_boot.py``'s samples) where vetting is on for GC-1
and five results wait in two batches: one after a QC that passed, one after a
QC that failed. In both themes at 1440x900 and at 390x844 (a phone, CDP
device metrics): the batches with their QC words and cuts, no sideways
scroll, WCAG AA on the rendered page, the sidebar's "Vetting · N waiting".
Then approve the passing batch with a comment (the owner is the signed-in
account, no password), and see that the failed batch's pop-up says so in red
and waits for the tick.

Skipped when selenium or a Chrome/chromedriver can't be started.
Screenshots go to ``GC_UI_SHOTS`` when it is set.
"""
from __future__ import annotations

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

import store  # noqa: E402
from bootapp import TEST_USER, booted, browser_sign_in, setup_admin  # noqa: E402
from hub_boot import build_hub  # noqa: E402
from test_ui_setup_pages_smoke import CONTRAST_JS, THEMES, _driver, _errors, _js, _wait  # noqa: E402
from test_ui_shell_admin_smoke import BADGE_OVERLAP_JS, _frame_checks, _shot  # noqa: E402

DESKTOP, PHONE = (1440, 900), (390, 844)
COMMENT = "Checked the chromatograms against yesterday's runs"
CUTS = [("IBP", 155.2, 150.0, 160.0), ("10% Recovery", 187.8, 185.05, 190.21),
        ("50% Recovery", 262.1, 258.0, 266.0), ("90% Recovery", 334.9, 331.48, 338.32),
        ("FBP", 371.4, 365.0, 378.0)]


def _final(hub, lab: str, dt: str) -> int:
    base = store.samples.get(hub.ids["final"], db=hub.db)
    results = store.get_revision(hub.ids["final"], db=hub.db)["results"]
    with store.connection(hub.db) as conn:
        with store.write_txn(conn):
            sid = store.samples.insert_received(
                "gc1", lab, dt, "cdf", cdf_sha256=f"vet-{lab}-{dt}", cdf_path=base["cdf_path"],
                method_name=base["method_name"], status="received", db=conn)
            store.add_revision(conn, sid, results, reason="processed")
            store.samples.set_status(sid, "final", db=conn)
    return sid


def _verdict(sid: int, dt: str, *, fail: bool, db) -> None:
    import cs_store
    cuts = []
    for name, value, low, high in CUTS:
        if fail and name == "90% Recovery":
            value = 329.1
        cuts.append({"test": f"ASTM D2887/D86 - Distillation in Petroleum Products, {name}",
                     "column": name, "raw": value, "value": value, "low": low, "high": high,
                     "expected": (low + high) / 2, "correction": 0.0, "form": "corrected",
                     "ok": low <= value <= high})
    cs_store.verdicts.add(
        sample_id=sid, revision=1, instrument_id="gc1", run_id=None, qc_name="AF26",
        injection_dt=dt, at=store.now_iso(), outcome="fail" if fail else "pass",
        reason="90% Recovery read 329.10, limits 331.48–338.32" if fail else "Every cut is in LEM's limits.",
        cuts=cuts, limits={"source": "lem", "uid": "bf8e64b59f12", "fetched_at": store.now_iso()},
        first=True, db=db)


def _seed(hub) -> dict:
    import cs_store
    import vetting
    vetting.turn_on("gc1", by="Ryan C (10.0.0.5)", reason="LEM's GC module stopped on Nov 30",
                    since="2026-09-25T00:00:00+00:00", db=hub.db)
    ids = {}
    for key, lab, dt in (("qc1", "AF26", "2026-09-26 08:00:00"), ("a", "26-1180", "2026-09-26 08:30:00"),
                         ("b", "26-1181", "2026-09-26 09:00:00"), ("qc2", "AF26", "2026-09-26 09:30:00"),
                         ("c", "26-1182", "2026-09-26 10:00:00")):
        ids[key] = _final(hub, lab, dt)
    _verdict(ids["qc1"], "2026-09-26 08:00:00", fail=False, db=hub.db)
    _verdict(ids["qc2"], "2026-09-26 09:30:00", fail=True, db=hub.db)
    with store.connection(hub.db) as conn:
        with store.write_txn(conn):
            for sid in ids.values():
                cs_store.vetting.hold(sid, db=conn)
    return ids


def _size(drv, size):
    w, h = size
    if size == DESKTOP:
        drv.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
        drv.set_window_size(w, h)
        inner = _js(drv, "return window.innerWidth;")
        if inner != w:
            drv.set_window_size(w + (w - inner), h)
        return
    drv.set_window_size(600, h + 120)            # headless Chrome keeps windows at least 500 wide
    drv.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",
                        {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": True})


def _open(drv, port, theme, size):
    _size(drv, size)
    drv.get(f"http://127.0.0.1:{port}/static/favicon.svg")
    _js(drv, "localStorage.setItem('gc.theme', arguments[0]); localStorage.removeItem('gc.sidebar');", theme)
    drv.get(f"http://127.0.0.1:{port}/vetting")
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('[data-testid=vet-batch]').length;") >= 1)


def _batches(drv):
    return _js(drv, """return Array.from(document.querySelectorAll('[data-testid=vet-batch]')).map(b => ({
        title: b.querySelector('h3').textContent,
        qc: b.querySelector('[data-testid=vb-qc-pill]').textContent,
        samples: Array.from(b.querySelectorAll('[data-testid=vb-sample] th a')).map(a => a.textContent),
        cuts: b.querySelectorAll('[data-testid=vb-cuts] tbody tr').length,
        outs: b.querySelectorAll('[data-testid=vb-cuts] tbody tr.out').length}));""")


def _click_approve(drv, index):
    _js(drv, "document.querySelectorAll('[data-testid=vb-approve]')[arguments[0]].click();", index)
    assert _wait(lambda: _js(drv, "return document.getElementById('approve-dialog').open;"))


def _dialog(drv):
    return _js(drv, """const t = (id) => document.getElementById(id);
        return {title: t('ap-title').textContent, qc: t('ap-qc').textContent,
                warn: t('ap-warn').hidden ? null : t('ap-warn').textContent,
                tick: t('ap-tick-wrap').hidden ? null : t('ap-tick-text').textContent,
                owner: t('ap-owner').textContent, ok: t('ap-ok').disabled,
                samples: Array.from(t('ap-samples').querySelectorAll('b')).map(b => b.textContent)};""")


def test_the_vetting_page(tmp_path):
    hub = build_hub(tmp_path)
    ids = _seed(hub)
    with booted(tmp_path) as (port, _proc, _data, _home):
        drv = _driver()
        browser_sign_in(drv, port)
        try:
            for theme in THEMES:
                for size in (DESKTOP, PHONE):
                    where = (theme, size)
                    _open(drv, port, theme, size)
                    got = _batches(drv)
                    assert [(b["title"], b["qc"], b["samples"], b["cuts"], b["outs"]) for b in got] == [
                        ("QC AF26 · Sep 26 08:00", "QC passed", ["AF26", "26-1180", "26-1181"], 5, 0),
                        ("QC AF26 · Sep 26 09:30", "QC failed", ["AF26", "26-1182"], 5, 1)], where
                    assert _js(drv, "return document.getElementById('vet-total').textContent;") == \
                        "5 results wait for approval."
                    line = _js(drv, "return document.querySelector('[data-testid=vet-gc] [data-testid=vet-gc-line]').textContent;")
                    assert "LEM's GC module stopped on Nov 30 (Ryan C)" in line and "5 results wait" in line
                    # the sidebar's item (the drawer on a phone) and this page's own nav state
                    assert _wait(lambda: _js(drv, "return document.getElementById('nav-vetting-count').textContent;")
                                 == "5 waiting"), where
                    assert _js(drv, "return document.querySelector('.nav-item[data-nav=vetting]')"
                                    ".getAttribute('aria-current');") == "page"
                    time.sleep(0.3)
                    if size == DESKTOP:
                        _frame_checks(drv, theme, size[0], "vetting")
                    else:
                        assert _js(drv, "return document.documentElement.scrollWidth <= "
                                        "document.documentElement.clientWidth + 1;"), where
                        assert _js(drv, CONTRAST_JS) == [], where
                        # review nit: the QC cuts stack on a phone (no sideways scroll inside)
                        assert _js(drv, """return Array.from(document.querySelectorAll('[data-testid=vb-cuts]'))
                            .map(t => t.parentElement).every(w => w.scrollWidth <= w.clientWidth + 1);"""), where
                        assert _js(drv, "return getComputedStyle(document.querySelector("
                                        "'[data-testid=vb-cuts] thead')).display;") == "none", where
                        _js(drv, "window.scrollTo(0, document.documentElement.scrollHeight);")
                        time.sleep(0.15)
                        assert _js(drv, BADGE_OVERLAP_JS) == [], where
                        _js(drv, "window.scrollTo(0, 0);")
                    suffix = f"{'light' if theme == 'light' else 'dark'}-{size[0]}"
                    _shot(drv, f"vetting-{suffix}.png")
                    # the failed batch's pop-up: red words, a tick, the owner
                    _click_approve(drv, 1)
                    d = _dialog(drv)
                    assert d["title"] == "Approve 2 results on GC-1" and d["samples"] == ["AF26", "26-1182"]
                    assert d["warn"].startswith("The QC for these results failed: 90% Recovery read 329.10")
                    assert d["tick"] == "I've checked these results although the QC failed"
                    assert d["owner"].startswith(f"Approving as {TEST_USER}.") and d["ok"] is True
                    color = _js(drv, "return getComputedStyle(document.getElementById('ap-warn')).color;")
                    bad = _js(drv, "const s = document.createElement('span'); s.style.color = 'var(--pill-error-fg)';"
                                   "document.body.append(s); const c = getComputedStyle(s).color; s.remove(); return c;")
                    assert color == bad, where
                    drv.find_element("id", "ap-comment").send_keys(COMMENT)
                    assert _dialog(drv)["ok"] is True                  # still waits for the tick
                    drv.find_element("id", "ap-tick").click()
                    assert _wait(lambda: _dialog(drv)["ok"] is False)
                    assert _js(drv, CONTRAST_JS) == [], (where, "dialog")
                    _shot(drv, f"vetting-dialog-{suffix}.png")
                    drv.find_element("id", "ap-cancel").click()
                    assert not _js(drv, "return document.getElementById('approve-dialog').open;")

            # ── approve the passing batch with a comment, as the signed-in person
            _open(drv, port, "light", DESKTOP)
            _click_approve(drv, 0)
            d = _dialog(drv)
            assert d["warn"] is None and d["tick"] is None and d["ok"] is True
            drv.find_element("id", "ap-comment").send_keys("ok")
            assert _dialog(drv)["ok"] is True                          # 3 characters at least
            drv.find_element("id", "ap-comment").send_keys(" to go")
            assert _wait(lambda: _dialog(drv)["ok"] is False)
            drv.find_element("id", "ap-ok").click()
            assert _wait(lambda: len(_batches(drv)) == 1)
            assert _batches(drv)[0]["qc"] == "QC failed"
            for key in ("qc1", "a", "b"):
                s = store.samples.get(ids[key], db=hub.db)
                assert s["vetted_by"] == TEST_USER and store.samples.is_gated(ids[key], db=hub.db)
            with store.connection(hub.db) as conn:
                row = conn.execute("SELECT approved_by, comment, qc_outcome, qc_overridden "
                                   "FROM vetting_approvals").fetchone()
            assert tuple(row) == (TEST_USER, "ok to go", "pass", 0)
            assert _wait(lambda: _js(drv, "return document.getElementById('nav-vetting-count').textContent;")
                         == "2 waiting")

            # ── the sample's page shows its approval
            drv.get(f"http://127.0.0.1:{port}/samples/{ids['a']}")
            assert _wait(lambda: _js(drv, "const e = document.getElementById('d-approval');"
                                          "return !e.hidden && e.textContent;"))
            text = _js(drv, "return document.getElementById('d-approval').textContent;")
            assert text.startswith(f"Approved by {TEST_USER}, ") and "(batch of 3)" in text
            assert text.endswith("“ok to go”")
            drv.get(f"http://127.0.0.1:{port}/samples/{ids['c']}")
            assert _wait(lambda: _js(drv, "return document.getElementById('d-approval').textContent;")
                         .startswith("Waiting for approval"))

            # ── an admin turns vetting off (the admin password, through
            #    GCShell.adminPost / GCAdminUnlock.sendAdmin); what waits still waits
            pw = setup_admin(port, _data)
            _open(drv, port, "light", DESKTOP)
            _js(drv, "document.querySelector('[data-testid=vet-toggle]').click();")
            assert _wait(lambda: _js(drv, "return document.getElementById('confirm-dialog').open;"))
            assert _js(drv, "return document.getElementById('cf-text').textContent;").endswith(
                "turning vetting off approves nothing.")
            _js(drv, "document.getElementById('cf-ok').click();")
            assert _wait(lambda: _js(drv, "return document.getElementById('admin-dialog').open;"))
            drv.find_element("id", "admin-password").send_keys(pw)
            _js(drv, "document.getElementById('admin-ok').click();")
            assert _wait(lambda: _js(drv, "return document.querySelector('[data-testid=vet-gc-pill]').textContent;")
                         == "Off")
            assert _js(drv, "return document.querySelector('[data-testid=vet-toggle]').textContent;") == "Turn vetting on"
            assert len(_batches(drv)) == 1                              # approves nothing
            assert store.samples.get(ids["c"], db=hub.db)["vetted_at"] is None
            assert _errors(drv) == []
        finally:
            drv.quit()


def test_an_admin_turns_vetting_on_from_the_instrument_page(tmp_path):
    """Review fix 2: the switch on the GC's own pages (instrument, Run setup)."""
    hub = build_hub(tmp_path)
    with booted(tmp_path) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        browser_sign_in(drv, port)
        try:
            _size(drv, DESKTOP)
            drv.get(f"http://127.0.0.1:{port}/instruments/gc1")
            sel = "[data-testid=vetting-toggle]"
            assert _wait(lambda: _js(drv, f"const b = document.querySelector('{sel}');"
                                          "return !b.hidden && b.textContent;") == "Turn vetting on")
            assert _js(drv, "return document.querySelector('[data-testid=vetting-pill]').hidden;") is True
            _js(drv, f"document.querySelector('{sel}').click();")
            assert _wait(lambda: _js(drv, "return document.getElementById('confirm-dialog').open;"))
            assert _js(drv, "return document.getElementById('cf-ok').disabled;") is True    # a reason first
            drv.find_element("id", "cf-input").send_keys("LEM module stopped at the bench")
            _js(drv, "document.getElementById('cf-ok').click();")
            assert _wait(lambda: _js(drv, "return document.getElementById('admin-dialog').open;"))
            drv.find_element("id", "admin-password").send_keys(pw)
            _js(drv, "document.getElementById('admin-ok').click();")
            assert _wait(lambda: _js(drv, "const p = document.querySelector('[data-testid=vetting-pill]');"
                                          "return !p.hidden && p.textContent;") == "Vetting on", 30)
            assert _wait(lambda: _js(drv, f"return document.querySelector('{sel}').textContent;")
                         == "Turn vetting off")
            st = store.instruments.get("gc1", db=hub.db)
            assert st["vetting_since"] and st["vetting_reason"] == "LEM module stopped at the bench"
            # the GC's setup page (v9.2: where run setup lives) shows the same state and offers the off
            drv.get(f"http://127.0.0.1:{port}/setup?instrument=gc1")
            assert _wait(lambda: _js(drv, f"const b = document.querySelector('{sel}');"
                                          "return !b.hidden && b.textContent;") == "Turn vetting off")
            _shot(drv, "vetting-setup-switch.png")
            assert _errors(drv) == []
        finally:
            drv.quit()
