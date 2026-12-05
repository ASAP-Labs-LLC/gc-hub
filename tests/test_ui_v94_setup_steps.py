"""v9.4 (spec §27) in a real browser: once a GC's agent found ChemStation's
command line, Setup part 3 opens, and its "tried" line is the four phase-0
steps, run from the page: four buttons, the plain words before step 2 (the
lab's table is kept and put back; no sequence file is ever saved), the table
read back by step 1, and "Put the lab's table back". Step 3 asks who is at
the GC and for the vials; each press sends a control request to the GC's PC.
DDE stays locked (the hub runs as shipped). At 1440 px and 390 px: no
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

import cs_store  # noqa: E402
import run_ui_demo  # noqa: E402
import store  # noqa: E402
import ui_setup_demo  # noqa: E402
from bootapp import booted, browser_sign_in, setup_admin  # noqa: E402
from test_ui_run_smoke import PHONE, _open, _page_errors, _unlock  # noqa: E402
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
    block.update(cmdline="ok", cmdline_detail=None, control_enabled=True)
    cs_store.agent_cs.record("gc3", block, _now().isoformat(timespec="seconds"), db=demo.db)
    seq = cs_store.sequences.active_for("gc3", db=demo.db)      # the demo's: steps wait for none
    if seq is not None:
        cs_store.sequences.update(seq["id"], state="cancelled",
                                  ended_at=_now().isoformat(timespec="seconds"), db=demo.db)
    # step 1 was done from the hub: its record and the table it read back
    cs_store.checklist.set("gc3", 91, done=True, by="Ryan", at=_now().isoformat(timespec="seconds"),
                           db=demo.db)
    cs_store.checklist.set("gc3", 92, done=True, by="Ryan", at=_now().isoformat(timespec="seconds"),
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
            yield drv, port, demo, pw
        finally:
            drv.quit()


def _steps(drv):
    return _js(drv, "return Array.from(document.querySelectorAll('[data-testid=cs-step]'))"
                    ".map(d => [d.dataset.step, d.dataset.status, d.querySelector('button').textContent,"
                    " d.querySelector('[data-testid=step-text]').textContent]);")


def test_part_3_runs_the_four_steps_from_here(hub):
    drv, port, demo, pw = hub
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
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        drv.save_screenshot(str(Path(SHOTS) / "v94-setup-steps-1440.png"))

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
    drv, port, _demo, _pw = hub
    drv.set_window_size(*PHONE)
    _open(drv, port, "/setup?instrument=gc3#control")
    assert _ready(drv)
    assert _wait(lambda: len(_steps(drv)) == 4, timeout=30)
    assert _wait(lambda: _js(drv, "return document.documentElement.scrollWidth <= "
                                  "document.documentElement.clientWidth + 1;"))
    if SHOTS:
        drv.save_screenshot(str(Path(SHOTS) / "v94-setup-steps-390.png"))
