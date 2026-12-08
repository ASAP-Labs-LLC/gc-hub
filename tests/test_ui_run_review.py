"""v9 lane U review fixes in a real browser, on their own hub (these tests
edit GC-2's sequence, so they never share test_ui_run_smoke.py's): vials of
removed runs in Add runs, the run list's own edits (arrow keys, drag, Remove)
with focus kept, the resolve buttons per run state, a load never showing the
idle card during a live run, typed confirms, the builder's save, CSV errors
and the QC-first note, run setup's open <details>.

The hub is tests/run_ui_demo.py's (GC-1 idle, GC-2 running, GC-3 QC only);
no device has alerts on in it (lane U contract note 7). Here GC-2's PC
reports the abort command as supported (its status block), so the run page
offers Abort from the hub's own data, on every load; the vial variable is
still unconfirmed, so phase 0 still blocks remote control.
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

import cs_rules  # noqa: E402
import cs_store  # noqa: E402
import run_ui_demo  # noqa: E402
from bootapp import booted, browser_sign_in, get, setup_admin  # noqa: E402
from test_ui_run_smoke import _brows, _open, _page_errors, _run_ready, _text, _unlock  # noqa: E402
from test_ui_setup_pages_smoke import _driver, _js, _wait  # noqa: E402
from ui_wait import click_when_ready, wait_for  # noqa: E402


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("run-review")
    demo = run_ui_demo.build(tmp)
    # GC-2's agent says abort works (phase 0 half done: no vial variable yet).
    # The page reads this on every load; setting it in the page's state
    # instead was undone by a live reload on a slow runner (v9 CI)
    block, seen = cs_store.agent_cs.get("gc2", db=demo.db)
    assert block["vial_supported"] is False
    cs_store.agent_cs.record("gc2", dict(block, abort_supported=True), seen, db=demo.db)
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


def _waiting(port, demo, kind="sample"):
    return [r["id"] for r in sorted(_seq(port, demo)["runs"], key=lambda r: r["position"])
            if r["state"] == "waiting" and r["kind"] == kind]


def _active(drv):
    return _js(drv, "const a = document.activeElement; const tr = a && a.closest('tr[data-run]');"
                    "return a ? [tr ? +tr.dataset.run : null, a.dataset.action || (a.classList.contains('grip') ? 'grip' : a.tagName)] : null;")


DRAG_JS = """
const src = document.querySelector('#run-rows .grip[data-move="' + arguments[0] + '"]');
const dst = document.querySelector('#run-rows tr[data-run="' + arguments[1] + '"] td:nth-child(4)');
const dt = new DataTransfer();
const fire = (el, type) => el.dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer: dt}));
fire(src, 'dragstart'); fire(dst, 'dragenter'); fire(dst, 'dragover'); fire(dst, 'drop'); fire(src, 'dragend');
"""


def _keys_when_ready(drv, css, keys):
    """Find ``css`` and send it ``keys`` in one step, retried while the list is
    redrawn between the find and the keys (a stale or replaced element)."""
    def attempt():
        drv.find_element("css selector", css).send_keys(keys)
        return True
    assert wait_for(drv, attempt)


def _redraw_with_dialog_open(drv, dialog_id):
    """What a live event or the 15 s tick does on a slow machine while the
    password or confirm dialog is open: the list is drawn again, so the
    control that opened the dialog is replaced (v9 CI)."""
    assert _wait(lambda: _js(drv, "return document.getElementById(arguments[0]).open;", dialog_id))
    _js(drv, "window.GCRunPage.render();")


def test_run_list_arrow_keys_drag_and_remove_redraw_with_focus_kept(hub):
    """The list's own edits: the list redraws as soon as the hub has the change,
    while the focus stays on the moved run's grip (or, for a removed run, moves
    to the next run's Remove); nothing waits for the focus to leave the list.
    A redraw while a dialog is open, or any later one, keeps it there too."""
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    a, b, c = _waiting(port, demo)[3:6]
    # arrow keys: a goes below b
    _keys_when_ready(drv, f'#run-rows .grip[data-move="{a}"]', Keys.ARROW_DOWN)
    _redraw_with_dialog_open(drv, "admin-dialog")
    _unlock(drv, pw)
    assert _wait(lambda: _server_order(port, demo).index(a) > _server_order(port, demo).index(b), timeout=30)
    assert _wait(lambda: _order(drv).index(a) > _order(drv).index(b), timeout=10)
    assert _wait(lambda: _active(drv) == [a, "grip"]), _active(drv)
    _js(drv, "window.GCRunPage.render();")                         # any later redraw
    assert _active(drv) == [a, "grip"]
    # and back up, with the keyboard still on its grip
    drv.switch_to.active_element.send_keys(Keys.ARROW_UP)
    assert _wait(lambda: _order(drv).index(a) < _order(drv).index(b), timeout=30)
    assert _server_order(port, demo).index(a) < _server_order(port, demo).index(b)
    assert _active(drv) == [a, "grip"]
    # drag: c onto a's row puts c where a was
    _js(drv, DRAG_JS, c, a)
    assert _wait(lambda: _order(drv).index(c) < _order(drv).index(a), timeout=30)
    assert _server_order(port, demo).index(c) == _server_order(port, demo).index(a) - 1
    assert not _js(drv, "return !!document.querySelector('#run-rows tr.dragging, #run-rows tr.drop-above');")
    # Remove: the row goes at once; the keyboard lands on the next run's Remove
    nxt = _order(drv)[_order(drv).index(c) + 1]
    click_when_ready(drv, f'#run-rows tr[data-run="{c}"] [data-action=remove]')
    _redraw_with_dialog_open(drv, "confirm-dialog")
    click_when_ready(drv, "[data-testid=confirm-ok]")
    assert _wait(lambda: c not in _order(drv), timeout=30)
    assert next(r for r in _seq(port, demo)["runs"] if r["id"] == c)["state"] == "removed"
    assert _wait(lambda: _active(drv) == [nxt, "remove"]), _active(drv)
    _js(drv, "window.GCRunPage.render();")                         # any later redraw
    assert _active(drv) == [nxt, "remove"]
    assert _page_errors(drv) == []


SLOW_FIRST_VIEW_JS = """
const f0 = window.fetch;
let n = 0;
window.fetch = function (u, o) {
    if (/\\/api\\/sequences\\/\\d+$/.test(String(u)) && n++ === 0) {
        // the first load's sequence view comes late, and says something older (paused)
        return new Promise(res => setTimeout(async () => {
            const r = await f0(u, o);
            const b = await r.json();
            b.sequence.state = 'paused';
            res(new Response(JSON.stringify(b), {status: 200, headers: {'Content-Type': 'application/json'}}));
        }, 2500));
    }
    return f0(u, o);
};
window.GCRunPage.reload();
setTimeout(() => window.GCRunPage.reload(), 300);
"""


SLOW_VIEWS_JS = """
const f0 = window.fetch;
window.__slow = true;
window.fetch = function (u, o) {
    if (window.__slow && /\\/api\\/sequences\\/\\d+$/.test(String(u))) return new Promise(r => setTimeout(() => r(f0(u, o)), 3000));
    return f0(u, o);
};
window.GCRunPage.reload();
"""


def test_a_load_never_shows_the_idle_card_during_a_run_and_an_older_answer_loses(hub):
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    # a render while a load waits for the sequence view (the 15 s tick, onInstruments)
    _js(drv, SLOW_VIEWS_JS)
    time.sleep(1.0)
    _js(drv, "window.GCRunPage.render();")
    assert _js(drv, "return document.getElementById('run-idle').hidden;") is True
    assert _js(drv, "return document.getElementById('run-grid').hidden;") is False
    assert _text(drv, "state-pill") != "No sequence running"
    time.sleep(2.5)
    _js(drv, "window.__slow = false;")
    # an older load's answer that comes after a newer one is dropped
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    _js(drv, SLOW_FIRST_VIEW_JS)
    time.sleep(3.5)                                       # the first (older) answer has come by now
    _js(drv, "window.GCRunPage.render();")
    assert _text(drv, "state-pill") != "Paused"
    assert _js(drv, "return window.GCRunPage.state.view.sequence.state;") == "running"


def test_a_hub_out_of_reach_is_said_in_words(hub):
    """getJSON's network failure (fetch throws) is a plain line with Try again, the
    last view kept; never an unhandled rejection or an empty page."""
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    _js(drv, "window.__f0 = window.fetch; window.fetch = () => Promise.reject(new TypeError('Failed to fetch'));"
             "window.GCRunPage.reload();")
    assert _wait(lambda: (_text(drv, "run-gate") or "").startswith("The hub can't be reached"))
    assert _js(drv, "return document.getElementById('run-grid').hidden;") is False
    assert _js(drv, "return !!document.querySelector('#gate-way button');")
    _js(drv, "window.fetch = window.__f0; document.querySelector('#gate-way button').click();")
    assert _wait(lambda: not (_text(drv, "run-gate") or "").startswith("The hub can't be reached"))
    assert [e for e in _page_errors(drv) if "Failed to fetch" not in e] == []


def _buttons(drv, rid):
    return _js(drv, "return Array.from(document.querySelectorAll('#run-rows tr[data-run=\"' + arguments[0] + '\"] [data-action]'))"
                    ".map(b => b.textContent);", rid)


def test_the_resolve_buttons_are_what_the_hub_accepts(hub):
    """A QC that did not start offers Retry only (never Re-run QC or Treat as
    failed, which the hub refuses for it); a QC that ended without a verdict
    offers Re-run QC and Treat as failed; each button the page shows works."""
    import cs_store
    drv, port, demo, pw = hub
    ids = demo.runs["gc2"]
    failed_qc, ended_qc = ids[23], ids[39]                     # AF26 at runs 24 and 40, waiting
    cs_store.runs.update(failed_qc, state="failed", attempt=1, data_file="GC2_R999024",
                         state_detail="vial not found", db=demo.db)
    cs_store.runs.update(ended_qc, state="ended", attempt=1, data_file="GC2_R999040",
                         started_at="2026-12-02T08:00:00+00:00", ended_at="2026-12-02T08:17:00+00:00", db=demo.db)
    # a QC that ended two minutes ago: its result is coming, nothing to resolve yet
    from datetime import datetime, timedelta, timezone
    just_ended = ids[11]
    cs_store.runs.update(just_ended, state="ended", attempt=1, data_file="GC2_R999012",
                         started_at=(datetime.now(timezone.utc) - timedelta(minutes=19)).isoformat(timespec="seconds"),
                         ended_at=(datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(timespec="seconds"),
                         db=demo.db)
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    assert _buttons(drv, failed_qc) == ["Retry"]
    assert _buttons(drv, ended_qc) == ["Re-run QC", "Treat as failed"]          # ended long ago: late
    assert _buttons(drv, just_ended) == []
    assert "Waiting for its result (normally a few minutes)" in _js(
        drv, "return document.querySelector('#run-rows tr[data-run=\"' + arguments[0] + '\"]').textContent;", just_ended)
    click_when_ready(drv, f'#run-rows tr[data-run="{failed_qc}"] [data-action=retry]')
    _unlock(drv, pw)
    assert _wait(lambda: next(r for r in _seq(port, demo)["runs"] if r["id"] == failed_qc)["state"] == "waiting",
                 timeout=30)
    click_when_ready(drv, f'#run-rows tr[data-run="{ended_qc}"] [data-action=rerun-qc]')
    assert _wait(lambda: next(r for r in _seq(port, demo)["runs"] if r["id"] == ended_qc)["resolution"] == "rerun-qc",
                 timeout=30)
    assert _wait(lambda: _buttons(drv, ended_qc) == [])
    assert _text(drv, "list-msg") in (None, "")
    assert _page_errors(drv) == []


def test_a_qc_row_with_no_name_from_lem_says_so_and_waits(hub):
    """Never a made-up QC name ("QC" would never be judged): with no name from
    LEM the QC row says so and Check & start waits, with the way out."""
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    # LEM names no QC sample: set and clicked in one script, so a live reload (which
    # brings LEM's name back) can't come between them
    assert _js(drv, "window.GCRunPage.state.qc.qcName = null;"
                    "const b = document.querySelector('[data-testid=new-sequence]'); if (b) b.click(); return !!b;")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    assert _wait(lambda: _brows(drv) == [["1", "Blank", "blank"], ["2", "—", "qc"]])
    assert _js(drv, "return document.querySelector('#b-rows tr[data-i=\"1\"] .b-note').textContent;") == \
        "LEM names no QC sample for this GC yet"
    drv.find_element("id", "b-scan").send_keys("26-1", Keys.ENTER)
    click_when_ready(drv, "[data-testid=builder-start]")
    assert _wait(lambda: _text(drv, "builder-problems") ==
                 "LEM names no QC sample for this GC yet: choose its LEM machine on the instrument page, "
                 "or set the machine's QC sample in LEM.")
    click_when_ready(drv, "[data-testid=builder-discard]")
    click_when_ready(drv, "[data-testid=confirm-ok]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"))


def _setup_ready(drv):
    """v9.2: the run setup lines are parts 2 and 3 of the setup page."""
    return _wait(lambda: _js(drv, "return !!(window.GCSetupPage && window.GCSetupPage.ready() && window.GCSetupPage.live);"),
                 timeout=30)


def test_setup_keeps_open_details_open_across_a_redraw(hub):
    """The 15 s redraw and a live reload keep each <details> a person opened
    open (the timeline under "A week of runs watched", "When to alert" under
    "Tray and vials"), part 3 itself included."""
    drv, port, demo, _pw = hub
    _open(drv, port, "/setup?instrument=gc2#control")
    assert _setup_ready(drv)
    assert _wait(lambda: _js(drv, "return document.querySelectorAll('#control [data-testid=setup-item]').length;") == 6)
    assert _wait(lambda: _js(drv, "return document.getElementById('control-fold').open;"))     # the anchor opens part 3
    drv.find_element("css selector", "[data-testid=timeline-details] summary").click()
    drv.find_element("css selector", "li[data-key='tray'] details summary").click()
    assert _wait(lambda: len(_js(drv, "return document.querySelector('.rs-timeline').textContent;")) > 0)
    _js(drv, "document.activeElement && document.activeElement.blur();")
    _js(drv, "window.GCSetupPage.live.reload();")
    time.sleep(1.5)
    assert _js(drv, "return document.getElementById('control-fold').open;") is True
    assert _js(drv, "return document.querySelector('[data-testid=timeline-details]').open;") is True
    assert _js(drv, "return document.querySelector(\"li[data-key='tray'] details\").open;") is True
    assert len(_js(drv, "return document.querySelector('.rs-timeline').textContent;")) > 0
    assert _page_errors(drv) == []


def _gc1_draft_names(port):
    seqs = get(port, "/api/instruments/gc1/sequences")[1]
    if seqs["draft_id"] is None:
        return None
    runs = get(port, f"/api/sequences/{seqs['draft_id']}")[1]["runs"]
    return [r["name"] for r in sorted(runs, key=lambda r: r["position"])]


def test_the_builder_says_when_a_save_failed_and_saves_before_it_closes(hub):
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    click_when_ready(drv, "[data-testid=builder-save]")
    _unlock(drv, pw)
    assert _wait(lambda: _text(drv, "builder-saved") == "Saved to the hub", timeout=30)
    # the hub can't be reached: never "Saving…" for ever, and a way to try again
    _js(drv, "window.__f0 = window.fetch; window.fetch = (u, o) => (o && o.method === 'POST' && /\\/draft$/.test(String(u)))"
             " ? Promise.reject(new TypeError('Failed to fetch')) : window.__f0(u, o);")
    drv.find_element("id", "b-scan").send_keys("26-2001", Keys.ENTER)
    assert _wait(lambda: _text(drv, "builder-saved") == "Not saved: the hub can't be reached.", timeout=10)
    assert _text(drv, "builder-save") == "Save again"
    assert _js(drv, "return document.getElementById('b-save').hidden;") is False
    _js(drv, "window.fetch = window.__f0;")
    click_when_ready(drv, "[data-testid=builder-save]")
    assert _wait(lambda: _text(drv, "builder-saved") == "Saved to the hub", timeout=30)
    assert _gc1_draft_names(port)[-1] == "26-2001"
    # a change, then Close at once: the pending save goes first
    drv.find_element("id", "b-scan").send_keys("26-2002", Keys.ENTER)
    _js(drv, "document.getElementById('b-close').click();")
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"), timeout=30)
    assert _wait(lambda: (_gc1_draft_names(port) or [])[-1:] == ["26-2002"], timeout=10)
    # and Escape does the same
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    assert _wait(lambda: _brows(drv)[-1:] and _brows(drv)[-1][1] == "26-2002")
    drv.find_element("id", "b-scan").send_keys("26-2003", Keys.ENTER)
    drv.find_element("id", "b-scan").send_keys(Keys.ESCAPE)
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"), timeout=30)
    assert _wait(lambda: (_gc1_draft_names(port) or [])[-1:] == ["26-2003"], timeout=10)
    # leave GC-1 as it was
    click_when_ready(drv, "[data-testid=new-sequence]")
    click_when_ready(drv, "[data-testid=builder-discard]")
    click_when_ready(drv, "[data-testid=confirm-ok]")
    assert _wait(lambda: _gc1_draft_names(port) is None, timeout=30)
    assert [e for e in _page_errors(drv) if "Failed to fetch" not in e] == []


COUNT_LOADS_JS = """
window.__loads = 0;
const f0 = window.fetch;
window.fetch = function (u, o) {
    if (/\\/api\\/instruments\\/gc2\\/sequences/.test(String(u))) window.__loads++;
    return f0(u, o);
};
"""


def test_live_refreshes_only_for_this_gc_and_timers_rest_in_a_hidden_tab(hub):
    from bootapp import post
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    _js(drv, COUNT_LOADS_JS)
    time.sleep(4)                                         # the live poller's first answer (a reset) reloads once
    _js(drv, "window.__loads = 0;")
    # another GC's sequence changes (a 'sequence' event for GC-3): GC-2's page stays put
    seq3 = demo.seq["gc3"]
    assert post(port, f"/api/admin/sequences/{seq3}/pause", {"password": pw})[0] == 200
    try:
        time.sleep(7)                                     # two live polls at least
        assert _js(drv, "return window.__loads;") == 0
    finally:
        assert post(port, f"/api/admin/sequences/{seq3}/resume", {"password": pw})[0] == 200
    # this GC's change reloads it
    seq2 = demo.seq["gc2"]
    assert post(port, f"/api/admin/sequences/{seq2}/pause", {"password": pw})[0] == 200
    try:
        assert _wait(lambda: _js(drv, "return window.__loads;") >= 1, timeout=15)
        assert _wait(lambda: _text(drv, "state-pill") == "Paused", timeout=15)
    finally:
        assert post(port, f"/api/admin/sequences/{seq2}/resume", {"password": pw})[0] == 200
    assert _wait(lambda: _text(drv, "state-pill") == "Running", timeout=15)
    # a hidden tab: the 15 s redraw and the 60 s reload rest; showing it again reloads at once
    _js(drv, "Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});"
             "Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});"
             "document.dispatchEvent(new Event('visibilitychange'));")
    _js(drv, "window.__loads = 0; document.getElementById('eta-big').textContent = 'X';"
             "window.GCRunPage.tick(); window.GCRunPage.safetyNet();")
    time.sleep(1.0)
    assert _js(drv, "return [document.getElementById('eta-big').textContent, window.__loads];") == ["X", 0]
    _js(drv, "Object.defineProperty(document, 'hidden', {configurable: true, get: () => false});"
             "Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'visible'});"
             "document.dispatchEvent(new Event('visibilitychange'));")
    assert _wait(lambda: _js(drv, "return window.__loads;") >= 1, timeout=10)
    assert _wait(lambda: _js(drv, "return document.getElementById('eta-big').textContent;") != "X")
    assert _page_errors(drv) == []


def test_setup_and_the_builder_say_when_the_hub_cant_be_reached(hub):
    drv, port, demo, _pw = hub
    _open(drv, port, "/setup?instrument=gc2#live")
    assert _setup_ready(drv)
    count = "return document.querySelectorAll('#control [data-testid=setup-item]').length;"
    assert _wait(lambda: _js(drv, count) == 6)
    _js(drv, "window.__f0 = window.fetch; window.fetch = () => Promise.reject(new TypeError('Failed to fetch'));"
             "window.GCSetupPage.live.reload();")
    assert _wait(lambda: (_text(drv, "setup-problem") or "").startswith("The hub can't be reached"))
    assert _js(drv, count) == 6   # kept
    _js(drv, "window.fetch = window.__f0; window.GCSetupPage.live.reload();")
    assert _wait(lambda: _js(drv, "return document.getElementById('rs-problem').hidden;"))
    # the builder opens even when the GC's method list can't be read, and says so
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    _js(drv, "window.__f0 = window.fetch; window.fetch = (u, o) => /chemstation\\/methods/.test(String(u))"
             " ? Promise.reject(new TypeError('Failed to fetch')) : window.__f0(u, o);")
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    assert _wait(lambda: (_text(drv, "builder-problems") or "").startswith("The GC's methods could not be read"))
    _js(drv, "window.fetch = window.__f0;")
    click_when_ready(drv, "[data-testid=builder-discard]")
    click_when_ready(drv, "[data-testid=confirm-ok]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"))
    assert [e for e in _page_errors(drv) if "Failed to fetch" not in e] == []


def test_add_runs_checks_with_the_hub_before_it_sends(hub):
    """"Add runs" asks /api/sequences/check (the sequence's runs and the new ones in
    their place) first: a problem shows on its row and nothing is sent."""
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    before = len(_seq(port, demo)["runs"])
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    _js(drv, "window.__sent = 0; const f0 = window.fetch; window.fetch = function (u, o) {"
             " if (o && o.method === 'POST' && /\\/api\\/admin\\/sequences\\/\\d+\\/runs$/.test(String(u))) window.__sent++;"
             " return f0(u, o); };")
    click_when_ready(drv, "[data-testid=add-runs]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    drv.find_element("id", "b-scan").send_keys("bad'name", Keys.ENTER)
    assert _wait(lambda: _brows(drv) and _brows(drv)[0][1] == "bad'name")
    click_when_ready(drv, "[data-testid=builder-start]")
    assert _wait(lambda: (_text(drv, "builder-problems") or "").startswith("Row 1: "), timeout=15)
    assert _js(drv, "return document.querySelector('#b-rows tr[data-i=\"0\"] .b-note').classList.contains('bad');")
    assert _js(drv, "return window.__sent;") == 0
    assert len(_seq(port, demo)["runs"]) == before
    # fixed: it goes
    click_when_ready(drv, '#b-rows [data-del="0"]')
    drv.find_element("id", "b-scan").send_keys("26-1400", Keys.ENTER)
    click_when_ready(drv, "[data-testid=builder-start]")
    _unlock(drv, pw)
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"), timeout=30)
    assert [r["name"] for r in _seq(port, demo)["runs"]].count("26-1400") == 1
    assert _page_errors(drv) == []


def _confirm_ok_disabled(drv):
    return _js(drv, "return document.getElementById('cf-ok').disabled;")


def _type_confirm(drv, text):
    _js(drv, "const i = document.getElementById('cf-typed'); i.value = arguments[0];"
             "i.dispatchEvent(new Event('input', {bubbles: true}));", text)


def test_typed_confirms_wait_for_the_gc_name(hub):
    """Cancel and Abort (run page) and the trial (run setup) do nothing until the
    GC's name is typed (any case); the trial also waits for "someone is at the PC"."""
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc2/run")
    assert _run_ready(drv)
    _js(drv, "window.__posts = []; const f0 = window.fetch; window.fetch = function (u, o) {"
             " if (o && o.method === 'POST') window.__posts.push(String(u)); return f0(u, o); };")
    assert _js(drv, "return window.GCRunPage.state.cs.abortSupported;") is True    # the hub's block says so
    for button in ("cancel", "abort"):
        click_when_ready(drv, f"[data-testid={button}]")
        assert _wait(lambda: _js(drv, "return document.getElementById('confirm-dialog').open;"))
        assert _confirm_ok_disabled(drv) is True
        _type_confirm(drv, "GC-1")
        assert _confirm_ok_disabled(drv) is True
        _js(drv, "document.getElementById('cf-form').requestSubmit();")      # Enter in the field
        assert _js(drv, "return document.getElementById('confirm-dialog').open;")
        _type_confirm(drv, " gc-2 ")
        assert _confirm_ok_disabled(drv) is False
        _js(drv, "document.getElementById('cf-cancel').click();")
        assert _wait(lambda: not _js(drv, "return document.getElementById('confirm-dialog').open;"))
    assert _js(drv, "return window.__posts;") == []
    assert _seq(port, demo)["sequence"]["state"] in ("running", "paused")
    if cs_rules.BRIDGE_LOCKED:
        # v9.4 (spec §27), v9.5: the trial is the four phase-0 steps; step 3 waits for the
        # name of who is at the GC and the vials box, and sends nothing on Cancel
        _open(drv, port, "/setup?instrument=gc2#control-tried")
        assert _setup_ready(drv)
        assert _wait(lambda: _js(drv, "return !!document.querySelector('[data-testid=step-3]');"))
        _js(drv, "window.__posts = []; const f1 = window.fetch; window.fetch = function (u, o) {"
                 " if (o && o.method === 'POST') window.__posts.push(String(u)); return f1(u, o); };")
        assert _js(drv, "const st = window.GCSetupPage.live.state; st.cl.controlLocked = null;"   # the macro runs
                        "window.GCSetupPage.live.render();"
                        "const b = document.querySelector('[data-testid=step-3]'); const off = b.disabled;"
                        "b.click(); return off;") is False
        assert _wait(lambda: _js(drv, "return document.getElementById('confirm-dialog').open;"))
        assert _confirm_ok_disabled(drv) is True
        _js(drv, "const i = document.getElementById('cf-input'); i.value = 'Ana';"
                 "i.dispatchEvent(new Event('input'));")
        assert _confirm_ok_disabled(drv) is True                    # vials 1 and 2 loaded
        _js(drv, "document.getElementById('cf-check').click();")
        assert _confirm_ok_disabled(drv) is False
        _js(drv, "document.getElementById('cf-cancel').click();")
        assert _wait(lambda: not _js(drv, "return document.getElementById('confirm-dialog').open;"))
        assert _js(drv, "return window.__posts;") == []
        return
    # the 60-minute trial: the typed name and the box
    _open(drv, port, "/setup?instrument=gc2#control-tried")
    assert _setup_ready(drv)
    assert _wait(lambda: _js(drv, "return !!document.querySelector('[data-testid=start-trial]');"))
    # the page's own belief, set, drawn and clicked in one script: a live reload
    # (the hub's data: phase 0 not passed) can't come between them
    assert _js(drv, "const st = window.GCSetupPage.live.state; st.cl.items.forEach(i => { if (i.item <= 8) i.done = true; });"
                    "st.cs.block = Object.assign({}, st.cs.block, {vial_supported: true, abort_supported: true});"   # phase 0 passed
                    "window.GCSetupPage.live.render();"
                    "const b = document.querySelector('[data-testid=start-trial]'); const off = b.disabled;"
                    "b.click(); return off;") is False
    assert _wait(lambda: _js(drv, "return document.getElementById('confirm-dialog').open;"))
    _type_confirm(drv, "GC-2")
    assert _confirm_ok_disabled(drv) is True                    # someone has to be at the PC
    _js(drv, "document.getElementById('cf-check').click();")
    assert _confirm_ok_disabled(drv) is False
    _type_confirm(drv, "GC-3")
    assert _confirm_ok_disabled(drv) is True
    _js(drv, "document.getElementById('cf-cancel').click();")
    assert _wait(lambda: not _js(drv, "return document.getElementById('confirm-dialog').open;"))
    assert get(port, "/api/instruments/gc2/run-setup")[1]["trial"] is None


def test_csv_errors_and_the_qc_first_note_show_before_start(hub, tmp_path):
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, _pw = hub
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    assert _wait(lambda: len(_brows(drv)) == 2)
    _js(drv, "document.getElementById('b-csv').hidden = false;")
    bad = tmp_path / "bad vial.csv"
    bad.write_text("Lab ID,Vial\n26-3001,abc\n26-3002,\n", encoding="utf-8")
    drv.find_element("id", "b-csv").send_keys(str(bad))
    assert _wait(lambda: _text(drv, "builder-problems") == "bad vial.csv: Row 2: the vial must be a whole number.")
    assert [r[1] for r in _brows(drv)] == ["Blank", "AF26", "26-3002"]
    big = tmp_path / "too many.csv"
    big.write_text("\n".join(f"26-{4000 + i}" for i in range(201)) + "\n", encoding="utf-8")
    drv.find_element("id", "b-csv").send_keys(str(big))
    assert _wait(lambda: _text(drv, "builder-problems") ==
                 "too many.csv: The file has 201 rows; a sequence holds at most 200 runs. Nothing was added.")
    assert len(_brows(drv)) == 3
    # no QC before a sample: the hub's check says so on the row, before Check & start
    click_when_ready(drv, '#b-rows [data-del="1"]')                   # the QC row
    assert _wait(lambda: _js(drv, "const n = document.querySelector('#b-rows tr[data-i=\"1\"] .b-note');"
                                  "return n ? n.textContent : null;") == "Put a QC before the first sample.", timeout=15)
    click_when_ready(drv, "[data-testid=builder-start]")
    assert _wait(lambda: _text(drv, "builder-problems") == "Row 2: Put a QC before the first sample.", timeout=15)
    drv.find_element("id", "b-scan").send_keys(Keys.ESCAPE)
    click_when_ready(drv, "[data-testid=new-sequence]") if not _js(drv, "return document.getElementById('builder').open;") else None
    click_when_ready(drv, "[data-testid=builder-discard]")
    click_when_ready(drv, "[data-testid=confirm-ok]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"))


REJECT_DRAFT_POSTS_JS = ("window.__f0 = window.__f0 || window.fetch; window.fetch = (u, o) => (o && o.method === 'POST' && "
                         "/\\/draft$/.test(String(u))) ? Promise.reject(new TypeError('Failed to fetch')) : window.__f0(u, o);")


def test_the_builder_can_always_be_closed_and_offers_its_copy_back(hub):
    """While saves fail, × (and Escape) still close: the first try offers "Close
    without saving"; this tab keeps the rows and the builder offers them back."""
    from selenium.webdriver.common.keys import Keys
    drv, port, demo, pw = hub
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _js(drv, "return document.getElementById('builder').open;"))
    click_when_ready(drv, "[data-testid=builder-save]")
    _unlock(drv, pw)
    assert _wait(lambda: _text(drv, "builder-saved") == "Saved to the hub", timeout=30)
    _js(drv, REJECT_DRAFT_POSTS_JS)
    drv.find_element("id", "b-scan").send_keys("26-5001", Keys.ENTER)
    _js(drv, "document.getElementById('b-close').click();")
    assert _wait(lambda: _js(drv, "return !document.getElementById('b-close-anyway').hidden;"), timeout=15)
    assert _js(drv, "return document.getElementById('builder').open;")
    assert _text(drv, "builder-close-anyway") == "Close without saving"
    assert "keeps a copy" in _text(drv, "builder-problems")
    click_when_ready(drv, "[data-testid=builder-close-anyway]")
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"))
    # a new page, the hub back: the builder offers this tab's copy, and Save keeps it
    _open(drv, port, "/instruments/gc1/run")
    assert _run_ready(drv)
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _brows(drv)[-1:] and _brows(drv)[-1][1] == "26-5001")
    assert _text(drv, "builder-saved") == "This tab's copy: not saved to the hub yet"
    click_when_ready(drv, "[data-testid=builder-save]")
    _unlock(drv, pw)
    assert _wait(lambda: (_gc1_draft_names(port) or [])[-1:] == ["26-5001"], timeout=30)
    # Escape: the same, and a second Escape closes without saving
    _js(drv, REJECT_DRAFT_POSTS_JS)
    drv.find_element("id", "b-scan").send_keys("26-5002", Keys.ENTER)
    drv.find_element("id", "b-scan").send_keys(Keys.ESCAPE)
    assert _wait(lambda: _js(drv, "return !document.getElementById('b-close-anyway').hidden;"), timeout=15)
    assert _js(drv, "return document.getElementById('builder').open;")
    _js(drv, "document.getElementById('builder').dispatchEvent(new Event('cancel', {cancelable: true}));")
    assert _wait(lambda: not _js(drv, "return document.getElementById('builder').open;"))
    _js(drv, "window.fetch = window.__f0;")
    click_when_ready(drv, "[data-testid=new-sequence]")
    assert _wait(lambda: _brows(drv)[-1:] and _brows(drv)[-1][1] == "26-5002")
    click_when_ready(drv, "[data-testid=builder-discard]")
    click_when_ready(drv, "[data-testid=confirm-ok]")
    assert _wait(lambda: _gc1_draft_names(port) is None, timeout=30)
    assert [e for e in _page_errors(drv) if "Failed to fetch" not in e] == []


def test_a_refused_setup_change_shows_the_hub_s_reason_in_its_line(hub):
    """"Remote control on"'s switch, turned on when the hub won't (409): the hub's
    words in that line, where the person acted (integration review)."""
    drv, port, demo, pw = hub
    _open(drv, port, "/setup?instrument=gc2#control-on")
    assert _setup_ready(drv)
    assert _wait(lambda: _js(drv, "return !!document.querySelector('[data-testid=control-switch]');"))
    # the page believes 1-9 are done and phase 0 passed; the hub knows better
    # set, drawn and clicked in one script: a live reload can't come between them
    assert _js(drv, "const st = window.GCSetupPage.live.state; st.cl.items.forEach(i => { if (i.item <= 9) i.done = true; if (i.item === 10) i.action = 'control'; });"
                    "st.cs.block = Object.assign({}, st.cs.block, {vial_supported: true, abort_supported: true});"
                    "window.GCSetupPage.live.render();"
                    "const b = document.querySelector('[data-testid=control-switch]'); const off = b.disabled;"
                    "b.click(); return off;") is False
    click_when_ready(drv, "[data-testid=confirm-ok]")
    _unlock(drv, pw)
    assert _wait(lambda: _js(drv, "const m = document.querySelector(\"li[data-key='on'] .rs-msg.err\");"
                                  "return m ? m.textContent : '';").startswith("Finish these setup lines first: "),
                 timeout=30)
    assert get(port, "/api/instruments/gc2/run-setup")[1]["control_enabled"] is False
    assert [e for e in _page_errors(drv) if "/chemstation/settings" not in e] == []
