"""v9 lane U review fixes in a real browser, on their own hub (these tests
edit GC-2's sequence, so they never share test_ui_run_smoke.py's): vials of
removed runs in Add runs, the run list's own edits (arrow keys, drag, Remove)
with focus kept, the resolve buttons per run state, a load never showing the
idle card during a live run, typed confirms, the builder's save, CSV errors
and the QC-first note, run setup's open <details>.

The hub is tests/run_ui_demo.py's (GC-1 idle, GC-2 running, GC-3 QC only);
nothing sets an ntfy topic in it (lane U contract note 7).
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

import run_ui_demo  # noqa: E402
from bootapp import booted, browser_sign_in, get, setup_admin  # noqa: E402
from test_ui_run_smoke import _brows, _open, _page_errors, _run_ready, _text, _unlock  # noqa: E402
from test_ui_setup_pages_smoke import _driver, _js, _wait  # noqa: E402
from ui_wait import click_when_ready  # noqa: E402


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("run-review")
    demo = run_ui_demo.build(tmp)
    with booted(tmp) as (port, _proc, data, _home):
        pw = setup_admin(port, data)
        drv = _driver()
        try:
            browser_sign_in(drv, port)
            yield drv, port, demo, pw
        finally:
            drv.quit()


def _seq(port, demo, iid="gc2"):
    return get(port, f"/api/sequences/{demo.seq[iid]}")[1]


def _order(drv):
    return _js(drv, "return Array.from(document.querySelectorAll('#run-rows tr[data-run]')).map(t => +t.dataset.run);")


def _server_order(port, demo):
    return [r["id"] for r in sorted(_seq(port, demo)["runs"], key=lambda r: r["position"]) if r["state"] != "removed"]


def test_add_runs_never_takes_a_removed_runs_vial(hub):
    """A removed run's tube stays in the tray: Add runs proposes (and the hub
    gives) a vial no run of the sequence ever had, removed ones included."""
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    gone = demo.runs["gc2"][38]                                    # 26-1217 at vial 37, waiting
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    click_when_ready(drv, f'#run-rows tr[data-run="{gone}"] [data-action=remove]')
    click_when_ready(drv, "[data-testid=confirm-ok]")
    _unlock(drv, pw)
    assert _wait(lambda: next(r for r in _seq(port, demo)["runs"] if r["id"] == gone)["state"] == "removed",
                 timeout=30)
    runs = _seq(port, demo)["runs"]
    taken = {r["vial"] for r in runs if r["vial"] is not None} | {1, 2, 100}
    expect = min(v for v in range(1, 101) if v not in taken)
    assert expect != 37
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=add-runs]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    drv.find_element("id", "b-scan").send_keys("26-1301", Keys.ENTER)
    assert _wait(lambda: _brows(drv) == [[str(expect), "26-1301", "sample"]])
    assert _js(drv, "return document.querySelector('#b-tray [data-vial=\"37\"]').dataset.state;") == "loaded"
    click_when_ready(drv, "[data-testid=builder-start]")
    _unlock(drv, pw)
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"), timeout=30)
    added = [r for r in _seq(port, demo)["runs"] if r["name"] == "26-1301"]
    assert len(added) == 1 and added[0]["vial"] == expect
    assert [e for e in _page_errors(drv)] == []
