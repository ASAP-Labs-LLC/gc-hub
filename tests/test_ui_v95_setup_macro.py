"""v9.4 (spec §27), v9.5 (spec §28) in a real browser: once the GC Hub macro
runs in ChemStation on a GC's PC, Setup part 3 opens, and its "tried" line is
the four phase-0 steps, run from the page: four buttons, the plain words before step 2 (the
lab's table is kept and put back; no sequence file is ever saved), the table
read back by step 1, and "Put the lab's table back". Step 3 asks who is at
the GC and for the vials; each press sends a control request to the GC's PC.
DDE stays locked (the hub runs as shipped). While the macro doesn't run,
part 3 is locked and says the real reason with a link to its Help entry, and
opens on the macro's block: "Check GC-3 first" (the agent's dry-run words),
"Install on GC-3", then "Restart ChemStation once". At 1440 px and 390 px: no
sideways scroll. Screenshots go to GC_UI_SHOTS when it is set."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
for _p in (TESTS.parent, TESTS, TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("flask")
pytest.importorskip("netCDF4")
pytest.importorskip("selenium.webdriver")

import cs_control  # noqa: E402
import cs_store  # noqa: E402
import run_ui_demo  # noqa: E402
import store  # noqa: E402
import ui_setup_demo  # noqa: E402
from bootapp import booted, browser_sign_in, setup_admin  # noqa: E402
from test_ui_run_smoke import PHONE, _open, _page_errors, _text, _unlock  # noqa: E402
from test_ui_setup_pages_smoke import _driver, _js, _wait  # noqa: E402
from test_ui_unified_setup_smoke import BANNED, _cs_settings, _now, _ready  # noqa: E402

SHOTS = os.environ.get("GC_UI_SHOTS")
ROWS = [{"Vial": "1", "SampleName": "Blank", "Method": "SIMDISTB", "DataFilename": ""},
        {"Vial": "7", "SampleName": "42100", "Method": "SIMDISTB", "DataFilename": ""}]


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("setup-steps-ui")
    demo = run_ui_demo.build(tmp)
    _cs_settings(demo.db, "gc3", log_bridge=True)
    ui_setup_demo.touch_agent(demo.db, "gc3")
    from datetime import datetime
    block = run_ui_demo._block("GC 3", "PRERUN", datetime.now().astimezone(), service="log",
                               cp_status=None)
    block.update(macro="ok", macro_detail=None, macro_version="9.5.0", control_enabled=True)
    cs_store.agent_cs.record("gc3", block, _now().isoformat(timespec="seconds"), db=demo.db)
    seq = cs_store.sequences.active_for("gc3", db=demo.db)      # the demo's: steps wait for none
    if seq is not None:
        cs_store.sequences.update(seq["id"], state="cancelled",
                                  ended_at=_now().isoformat(timespec="seconds"), db=demo.db)
    # step 1 was done from the hub: its record and the table it read back
    cs_store.checklist.set("gc3", 95, done=True, by="Ryan", at=_now().isoformat(timespec="seconds"),
                           db=demo.db)
    cs_store.checklist.set("gc3", 96, done=True, by="Ryan", at=_now().isoformat(timespec="seconds"),
                           db=demo.db)
    store.settings_kv.set("cs_steps:gc3", json.dumps({"2": {
        "request_id": "csr_seed2", "op": "write-test-table", "issued_by": "Ryan", "issued_at": None,
        "person": None, "qc_name": "AF26", "state": "done", "finished_at": None, "error": None,
        "detail": "Wrote the 2-line test table and read it back.", "result": None}, "1": {
        "request_id": "csr_seed", "op": "read-table", "issued_by": "Ryan", "issued_at": None,
        "person": None, "qc_name": None, "state": "done", "finished_at": None, "error": None,
        "detail": "ChemStation's sequence table holds 2 rows (ChemStation PRERUN, method SIMDISTB.M). "
                  "Only read: nothing was changed.",
        "result": {"rows": ROWS, "count": 2, "missing_columns": []}}}), db=demo.db)
    with booted(tmp) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        try:
            browser_sign_in(drv, port)
            yield drv, port, demo, pw, block
        finally:
            drv.quit()


def _steps(drv):
    return _js(drv, "return Array.from(document.querySelectorAll('[data-testid=cs-step]'))"
                    ".map(d => [d.dataset.step, d.dataset.status, d.querySelector('button').textContent,"
                    " d.querySelector('[data-testid=step-text]').textContent]);")


def test_part_3_runs_the_four_steps_from_here(hub):
    drv, port, demo, pw, _block = hub
    drv.set_window_size(1440, 900)
    _open(drv, port, "/setup?instrument=gc3#control")
    assert _ready(drv)
    assert _wait(lambda: _js(drv, "return document.getElementById('control').dataset.available;") == "true")
    assert _wait(lambda: len(_steps(drv)) == 4, timeout=30)
    steps = _steps(drv)
    assert [s[2] for s in steps] == [
        "1. Read ChemStation's sequence table", "2. Write a 2-line test table (doesn't run it)",
        "3. Run the 2-line test table — someone must be at the GC with vials 1 and 2 loaded",
        "4. Start it again and abort it during the blank, then put the lab's table back"]
    assert steps[0][1] == "done" and steps[0][3].startswith("Done by Ryan")
    # the table step 1 read back, as a small table
    assert _js(drv, "return Array.from(document.querySelectorAll('[data-testid=step-table] td'))"
                    ".map(td => td.textContent);")[:2] == ["1", "Blank"]
    before = _js(drv, "return document.querySelector('[data-testid=before-step-2]').textContent;")
    assert "kept" in before and "put back" in before and "never" in before
    assert _js(drv, "return !!document.querySelector('[data-testid=restore-table]');")
    words = _js(drv, "return document.getElementById('control').innerText;")
    assert not BANNED.search(words), BANNED.search(words)
    assert "command line" not in words                         # v9.5: the macro, not the box
    # the macro's block first: running, with its version; nothing locked, no Help link
    assert _wait(lambda: "running (v9.5.0)" in (_text(drv, "macro-line") or ""))
    assert _js(drv, "return document.getElementById('control-help').hidden;") is True
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        drv.save_screenshot(str(Path(SHOTS) / "v95-setup-steps-1440.png"))

    # step 3 asks who is at the GC and for the vials, then sends run-test
    _js(drv, "document.querySelector('[data-testid=step-3]').click();")
    _unlock_then = _wait(lambda: _js(drv, "return document.getElementById('confirm-dialog').open;"))
    assert _unlock_then
    assert _js(drv, "return document.getElementById('cf-ok').disabled;") is True
    _js(drv, "const i = document.getElementById('cf-input'); i.value = 'Ana Ruiz';"
             "i.dispatchEvent(new Event('input'));"
             "const c = document.getElementById('cf-check'); c.click();")
    assert _js(drv, "return document.getElementById('cf-ok').disabled;") is False
    _js(drv, "document.getElementById('cf-ok').click();")
    _unlock(drv, pw)
    ok = _wait(lambda: any(r["op"] == "run-test" for r in cs_store.requests.list_for(
        "gc3", db=demo.db)), timeout=30)
    assert ok, _js(drv, "const m = document.querySelector('[data-key=tried] .rs-msg');"
                        "return m && m.textContent;")
    req = next(r for r in cs_store.requests.list_for("gc3", db=demo.db) if r["op"] == "run-test")
    assert set(req["args"]) == {"qc_name", "inst_name"} and req["state"] == "pending"
    assert _wait(lambda: _steps(drv)[2][1] == "sent", timeout=30)
    assert all(_js(drv, "return Array.from(document.querySelectorAll('[data-testid=cs-step] button'))"
                        ".map(b => b.disabled);"))                    # one step at a time
    assert _page_errors(drv) == []


def test_no_sideways_scroll_on_a_phone(hub):
    drv, port, _demo, _pw, _block = hub
    drv.set_window_size(*PHONE)
    _open(drv, port, "/setup?instrument=gc3#control")
    assert _ready(drv)
    assert _wait(lambda: len(_steps(drv)) == 4, timeout=30)
    assert _wait(lambda: _js(drv, "return document.documentElement.scrollWidth <= "
                                  "document.documentElement.clientWidth + 1;"))
    if SHOTS:
        drv.save_screenshot(str(Path(SHOTS) / "v95-setup-steps-390.png"))


LINES = ["ChemStation: C:\\Chem32 (from ChemStation.ini)", "",
         "Installing would add 3 lines to C:\\Chem32\\CORE\\user.mac (a copy is kept first)",
         "and write C:\\Chem32\\CORE\\gchub.mac"]


def _record(demo, block):
    cs_store.agent_cs.record("gc3", block, _now().isoformat(timespec="seconds"), db=demo.db)


def _agent_says(drv, demo, op, state, **body):
    """The GC's agent reports on the newest ``op`` request, as over its route; then
    the page is shown again (the test process's write raises no live event)."""
    req = next(r for r in sorted(cs_store.requests.list_for("gc3", db=demo.db),
                                 key=lambda r: r["issued_at"], reverse=True) if r["op"] == op)
    cs_control.report("gc3", req["id"], {"state": "accepted"}, db=demo.db)
    cs_control.report("gc3", req["id"], dict(body, state=state), db=demo.db)
    _js(drv, "document.dispatchEvent(new Event('visibilitychange'));")


def test_a_lock_says_why_links_help_and_installs_from_here(hub):
    drv, port, demo, pw, block = hub
    for r in cs_store.requests.list_for("gc3", db=demo.db):     # the step 3 sent above: ended
        if r["state"] in ("pending", "delivered", "accepted"):
            cs_store.requests.update(r["id"], state="cancelled", db=demo.db)
    _record(demo, dict(block, macro="not-installed", macro_detail=None, macro_version=None))
    try:
        _open(drv, port, "/setup?instrument=gc3")
        assert _ready(drv)
        assert _wait(lambda: _js(drv, "return document.getElementById('control').dataset.available;")
                     == "false")
        reason = _text(drv, "control-reason")
        assert reason.startswith("Remote control is locked: the GC Hub macro isn't installed")
        assert "command line" not in reason and "remote control is off" not in reason.lower()
        assert _js(drv, "return document.getElementById('control-help').getAttribute('href');") \
            == "/help#lock-not-installed"
        # the fold opens by itself: what fixes it is right here
        assert _wait(lambda: _js(drv, "return document.getElementById('control-fold').open;"))
        assert _wait(lambda: _text(drv, "macro-line") == "GC Hub macro on GC-3: not installed in ChemStation"), \
            _text(drv, "macro-line")
        assert _js(drv, "return document.querySelector('[data-testid=install-macro]').disabled;") is True
        assert _js(drv, "return document.querySelector('[data-testid=macro-settings] summary')"
                        ".textContent;") == "Phase 0 settings (the safe choices)"

        # 1. check first: the dry run, its words shown
        _js(drv, "document.querySelector('[data-testid=check-macro]').click();")
        _unlock(drv, pw)
        assert _wait(lambda: any(r["op"] == "macro-check" for r in cs_store.requests.list_for(
            "gc3", db=demo.db)), timeout=30)
        assert _wait(lambda: (_text(drv, "macro-text") or "").startswith("Checking: sent by"),
                     timeout=30)
        _agent_says(drv, demo, "macro-check", "done", detail="\n".join(LINES),
                    result={"lines": LINES, "installable": True})
        assert _wait(lambda: _js(drv, "return Array.from(document.querySelectorAll("
                                      "'[data-testid=macro-lines] li')).map(l => l.textContent);")
                     == LINES, timeout=30)
        # stage-2 review: installing is off until an admin allows it for this GC
        assert _js(drv, "return document.querySelector('[data-testid=install-macro]').disabled;") \
            is True
        assert _text(drv, "install-why") == ("Installing is off for GC-3 until an admin turns on "
                                             "the switch beside it.")
        assert "someone at GC-3 must say Yes" in _text(drv, "install-switch-why")
        assert _js(drv, "return document.querySelector('[data-testid=install-switch]').checked;") \
            is False
        _js(drv, "document.querySelector('[data-testid=install-switch]').click();")
        assert _wait(lambda: _js(drv, "const b = document.querySelector('[data-testid=install-macro]');"
                                      "return b && !b.disabled;"), timeout=30)
        assert _js(drv, "return document.querySelector('[data-testid=install-switch]').checked;") \
            is True

        # 2. install: the dialog waits for someone at the GC, then the agent's words
        _js(drv, "document.querySelector('[data-testid=install-macro]').click();")
        assert _wait(lambda: _js(drv, "return document.getElementById('confirm-dialog').open;"))
        assert _js(drv, "return document.getElementById('cf-ok').disabled;") is True
        _js(drv, "document.getElementById('cf-check').click();"
                 "document.getElementById('cf-ok').click();")
        _unlock(drv, pw)
        assert _wait(lambda: any(r["op"] == "install-macro" for r in cs_store.requests.list_for(
            "gc3", db=demo.db)), timeout=30)
        req = next(r for r in cs_store.requests.list_for("gc3", db=demo.db)
                   if r["op"] == "install-macro")
        assert req["args"] == {}                              # an op only: no path, no text
        _record(demo, dict(block, macro="installed-not-running", macro_detail=None))
        _agent_says(drv, demo, "install-macro", "done",
                    result={"lines": LINES + ["Restart ChemStation once: it starts the GC Hub "
                                              "macro from then on."], "installed": True})
        assert _wait(lambda: _text(drv, "macro-restart") == "Restart ChemStation once on GC-3, when "
                                                            "no run is going: it starts the GC Hub "
                                                            "macro from then on.",
                     timeout=30)
        assert _wait(lambda: "restart ChemStation once" in (_text(drv, "control-reason") or ""))
        assert _js(drv, "return document.getElementById('control-help').getAttribute('href');") \
            == "/help#lock-not-restarted"
        if SHOTS:
            drv.save_screenshot(str(Path(SHOTS) / "v95-setup-macro-1440.png"))
        assert _page_errors(drv) == []

        # the switch is in the GC's history: who turned it on (the Activity feed)
        _open(drv, port, "/instruments")
        assert _wait(lambda: any("allowed installing the GC Hub macro on GC-3" in x for x in _js(
            drv, "return Array.from(document.querySelectorAll('[data-testid=activity-feed] li'))"
                 ".map(li => li.textContent);")), timeout=30)
        assert _page_errors(drv) == []
        _open(drv, port, "/setup?instrument=gc3")
        assert _ready(drv)
        assert _wait(lambda: "restart ChemStation once" in (_text(drv, "control-reason") or ""))

        # 3. the link lands on its Help entry
        _js(drv, "document.getElementById('control-help').click();")
        assert _wait(lambda: drv.current_url.endswith("/help#lock-not-restarted"))
        assert _wait(lambda: _js(drv, "const t = document.querySelector(':target');"
                                      "return t && t.id;") == "lock-not-restarted")
        assert "Close ChemStation" in _js(drv, "return document.querySelector("
                                               "'#lock-not-restarted + dd').textContent;")
        assert _page_errors(drv) == []
    finally:
        _record(demo, block)


def test_phase_0_settings_save_and_reach_the_heartbeat(hub):
    drv, port, demo, pw, _block = hub
    _open(drv, port, "/setup?instrument=gc3#control")
    assert _ready(drv)
    assert _wait(lambda: _js(drv, "return !!document.querySelector('[data-testid=macro-settings]');"),
                 timeout=30)
    _js(drv, "const d = document.querySelector('[data-testid=macro-settings]'); d.open = true;"
             "const s = document.getElementById('rs-macro_mode'); s.value = 'direct';"
             "s.dispatchEvent(new Event('input', {bubbles: true}));"
             "document.getElementById('rs-macro_cmd_encoding').value = 'ansi';"
             "document.querySelector('[data-testid=save-macro-settings]').click();")
    _unlock(drv, pw)
    import cs_status
    assert _wait(lambda: cs_status.heartbeat_answer("gc3", db=demo.db)["cs_config"]["macro_mode"]
                 == "direct", timeout=30)
    cfg = cs_status.heartbeat_answer("gc3", db=demo.db)["cs_config"]
    assert cfg["macro_cp_guard"] is True and cfg["macro_cmd_encoding"] == "ansi"
    assert _wait(lambda: _js(drv, "return document.querySelector('[data-testid=macro-settings] "
                                  "summary').textContent;") == "Phase 0 settings", timeout=30)
    # back to the safe choice, as phase 0 hasn't decided
    _js(drv, "const s = document.getElementById('rs-macro_mode'); s.value = 'cp';"
             "document.getElementById('rs-macro_cmd_encoding').value = 'utf-16-le';"
             "document.querySelector('[data-testid=save-macro-settings]').click();")
    assert _wait(lambda: cs_status.heartbeat_answer("gc3", db=demo.db)["cs_config"]["macro_mode"]
                 == "cp", timeout=30)
    assert cs_status.heartbeat_answer("gc3", db=demo.db)["cs_config"]["macro_cmd_encoding"] == \
        "utf-16-le"
    assert _page_errors(drv) == []


def test_the_help_entries_on_a_phone(hub):
    drv, port, _demo, _pw, _block = hub
    _open(drv, port, "/help#lock-stopped", size=PHONE)
    assert _wait(lambda: _js(drv, "const t = document.querySelector(':target');"
                                  "return t && t.id;") == "lock-stopped")
    assert _js(drv, "return document.querySelectorAll('.help-reasons dt').length;") == 10
    assert _wait(lambda: _js(drv, "return document.documentElement.scrollWidth <= "
                                  "document.documentElement.clientWidth + 1;"))
    if SHOTS:
        drv.save_screenshot(str(Path(SHOTS) / "v95-help-locks-390.png"))
    assert _page_errors(drv) == []


# ── v9.5.1: a 60-row, 22-column table read back never widens the page ─────────
def _wide_rows():
    rows = [{"Vial": "1", "SampleName": "Blank"}, {"Vial": "2", "SampleName": "AF26"}]
    rows += [{"Vial": str(i), "SampleName": str(42097 + i)} for i in range(3, 61)]
    extra = ["Method", "InjVial", "InjVolume", "SampleType", "CalLevel", "UpdateRF", "UpdateRT",
             "Interval", "DataFilename", "Amount", "Multiplier", "ISTDAmt", "Dilution",
             "SampleInfo", "TargetMassCol", "LimsKField1", "LimsKField2", "LimsKField3",
             "CFSeqLineID", "CalLine"]
    return [dict(r, **{c: ("SIMDISTB" if c == "Method" else "a-long-cell-value") for c in extra})
            for r in rows]


def _widest(drv):
    return _js(drv, "const w = document.documentElement.clientWidth; return Array.from("
                    "document.querySelectorAll('body *')).filter(e => e.getBoundingClientRect().right > w + 1)"
                    ".slice(0, 6).map(e => e.tagName + '.' + e.className + ' ' + Math.round("
                    "e.getBoundingClientRect().right) + ' ' + (e.dataset.testid || ''));")


def _no_sideways_scroll(drv):
    return _js(drv, "return document.documentElement.scrollWidth <= "
                    "document.documentElement.clientWidth + 1;")


@pytest.mark.parametrize("size", [(1366, 768), PHONE], ids=["1366x768", "390x844"])
def test_a_60_by_22_table_read_back_never_widens_the_page(hub, size):
    """Ryan: "step 5.1 stretches past the screen when it gets the sequence back"."""
    drv, port, demo, _pw, _block = hub
    key = "cs_steps:gc3"
    saved = store.settings_kv.get(key, db=demo.db)
    runs = json.loads(saved)
    runs["1"] = dict(runs["1"], qc_name="AF26",
                     result={"rows": _wide_rows(), "count": 60, "missing_columns": [],
                                        "columns": {c: 0 for c in _wide_rows()[0]}})
    store.settings_kv.set(key, json.dumps(runs), db=demo.db)
    try:
        drv.set_window_size(*size)
        _open(drv, port, "/setup?instrument=gc3#control")
        assert _ready(drv)
        assert _wait(lambda: len(_steps(drv)) == 4, timeout=30)
        summary = _wait(lambda: _text(drv, "step-summary"), timeout=30)
        assert summary and summary.startswith("60 rows read: vial 1 Blank, vial 2 the QC sample")
        assert "AF26" not in summary                       # the QC sample, never its name
        assert _js(drv, "return document.querySelector('[data-testid=step-table-box]').open;") is False
        assert _no_sideways_scroll(drv), _widest(drv)
        _js(drv, "document.querySelector('[data-testid=step-table-box] summary').click();")
        assert _wait(lambda: _js(drv, "return document.querySelector('[data-testid=step-table-box]').open;"))
        assert _no_sideways_scroll(drv), _widest(drv)
        box = _js(drv, "const b = document.querySelector('.rs-tablebox');"
                       "return [b.scrollWidth > b.clientWidth, b.clientHeight <= window.innerHeight * 0.61,"
                       " getComputedStyle(b.querySelector('thead th')).position,"
                       " getComputedStyle(b.querySelector('tbody td')).position];")
        assert box == [True, True, "sticky", "sticky"], box
        if SHOTS:
            drv.save_screenshot(str(Path(SHOTS) / ("v951-table-%dx%d.png" % size)))
        assert _page_errors(drv) == []
    finally:
        store.settings_kv.set(key, saved, db=demo.db)


# ── v9.5.1 hotfix / v9.5.2: on the macro route the switch follows the server ──────
# GC-2 live: every line done and the server allowing the switch (item 10's action
# "control"), but the page kept it disabled on the DDE-era phase-0 flags (the vial
# variable, the abort command), never set on the macro route. Served here exactly that
# payload (the server's own gate is tests/chemstation/test_v95_control_lock.py's).
SERVER_SAYS_READY = """
window.__f0 = window.__f0 || window.fetch;
window.__on = false; window.__posted = null;
window.fetch = async (url, opts) => {
    const u = String(url), method = (opts && opts.method) || 'GET';
    if (u.includes('/chemstation/settings') && method === 'POST') {
        window.__posted = JSON.parse(opts.body);
        window.__on = window.__posted.control_enabled === true;
        return new Response(JSON.stringify({ ok: true, control_enabled: window.__on }),
                            { status: 200, headers: { 'Content-Type': 'application/json' } });
    }
    const r = await window.__f0(url, opts);
    if (u.includes('/run-setup') && method === 'GET' && r.ok) {
        const b = await r.clone().json();
        b.items.forEach(i => { if (i.item <= 9) i.done = true;
                               if (i.item === 10) { i.action = 'control'; i.done = window.__on; } });
        b.control_enabled = window.__on;
        b.control_locked = null;
        b.bridge_locked = b.bridge_locked || 'DDE stays locked';
        return new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }
    return r;
};
"""


def test_on_the_macro_route_the_switch_follows_the_server_and_turns_on(hub):
    drv, port, demo, pw, _block = hub
    drv.set_window_size(1366, 768)
    _open(drv, port, "/setup?instrument=gc3#control-on")
    assert _ready(drv)
    _js(drv, SERVER_SAYS_READY + "window.GCSetupPage.live.reload();")
    sw = "document.querySelector('[data-testid=control-switch]')"
    assert _wait(lambda: _js(drv, "const b = " + sw + "; return !!b && !b.disabled;"), timeout=30)
    # the DDE-era flags are not set on the macro route, and never block it
    assert not _js(drv, "const b = window.GCSetupPage.live.state.cs.block || {};"
                        "return b.vial_supported === true && b.abort_supported === true;")
    assert _js(drv, "return window.GCSetupPage.live.state.cl.fourSteps;") is True
    assert _text(drv, "control-text") == "Off · ready to turn on"
    _js(drv, sw + ".click();")
    assert _wait(lambda: _js(drv, "return !!document.querySelector('[data-testid=confirm-ok]');"))
    _js(drv, "document.querySelector('[data-testid=confirm-ok]').click();")
    _unlock(drv, pw)
    assert _wait(lambda: _js(drv, "return window.__posted && window.__posted.control_enabled;"), timeout=30)
    # turned on (here, or through the admin API): the page shows it on
    assert _wait(lambda: _js(drv, "const b = " + sw + "; return !!b && b.checked && !b.disabled;"), timeout=30)
    assert _text(drv, "control-text").startswith("On")
    assert _page_errors(drv) == []
    _js(drv, "window.fetch = window.__f0; window.GCSetupPage.live.reload();")
