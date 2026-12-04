"""Lane W (spec D19, §23) against a booted hub (``tests/bootapp.py``): the
export/QBench gate refuses a held result with the approval words, and the
sample lists say which results wait for approval.

One hub for the module (``tests/hub_boot.py``'s samples): ``final`` is held,
``rerun`` is held and already approved.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

try:
    import flask, netCDF4, scipy  # noqa: F401,E401
    HAVE_DEPS = True
except Exception:  # pragma: no cover
    HAVE_DEPS = False

pytestmark = pytest.mark.skipif(not HAVE_DEPS, reason="needs flask, netCDF4, scipy")

from bootapp import booted, get, post  # noqa: E402

WAIT = "Waiting for approval: LEM wasn't reading this GC (Vetting page)"


@pytest.fixture(scope="module")
def hub_app():
    import hub_boot
    import store
    tmp = Path(tempfile.mkdtemp(prefix="gc-vetting-"))
    try:
        hub = hub_boot.build_hub(tmp)
        store.samples.update(hub.ids["final"], vetting_hold=1, db=hub.db)
        store.samples.update(hub.ids["rerun"], vetting_hold=1, vetted_at=store.now_iso(),
                             vetted_by="Ryan C", db=hub.db)
        with booted(tmp) as (port, proc, data, home):
            yield port, hub, store
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_qbench_refuses_a_held_result_with_the_approval_words(hub_app):
    port, hub, _ = hub_app
    code, body = post(port, "/api/qbench-upload",
                      {"queue": [{"sample_id": hub.ids["final"], "standard_name": "Diesel"},
                                 {"sample_id": hub.ids["rerun"], "standard_name": "Diesel"}]})
    assert code == 409, body
    assert body["refused"] == [{"sample_id": hub.ids["final"], "lab_id": "40304", "error": WAIT}]


def test_export_to_lims_refuses_a_held_result(hub_app):
    port, hub, _ = hub_app
    code, body = post(port, "/api/export-lims", {"sample_ids": [hub.ids["final"]]})
    assert code == 409, body
    assert "waiting for approval" in body["refused"][0]["error"]


def test_the_sample_list_says_which_results_wait(hub_app):
    port, hub, _ = hub_app
    ids = ",".join(str(hub.ids[k]) for k in ("final", "rerun", "blank"))
    code, body = get(port, f"/api/files?ids={ids}")
    assert code == 200, body
    rows = {r["sample_id"]: r for r in body["samples"]}
    assert rows[hub.ids["final"]]["vetting"] == {"held": True, "approved": False}
    assert rows[hub.ids["rerun"]]["vetting"] == {"held": True, "approved": True}
    assert rows[hub.ids["blank"]]["vetting"] == {"held": False, "approved": False}


def test_the_sample_metadata_says_held_and_approved(hub_app):
    port, hub, _ = hub_app
    code, body = get(port, f"/api/samples/{hub.ids['rerun']}/metadata")
    assert code == 200 and body["vetting"] == {"held": True, "approved": True}
    code, body = get(port, f"/api/samples/{hub.ids['blank']}/metadata")
    assert body["vetting"] == {"held": False, "approved": False}


# ── the routes in the real app (session gate, cross-site guard, live) ─────────

def test_the_vetting_routes_need_a_session(hub_app):
    port, hub, _ = hub_app
    assert get(port, "/api/vetting", auth=False)[0] == 401
    code, _body = post(port, "/api/vetting/approve",
                       {"sample_ids": [hub.ids["final"]], "comment": "checked"}, auth=False)
    assert code == 401


def test_the_overview_and_the_page(hub_app):
    port, hub, _ = hub_app
    code, body = get(port, "/api/vetting")
    assert code == 200, body
    gc1 = next(g for g in body["instruments"] if g["instrument_id"] == "gc1")
    assert gc1["waiting"] == 1 and body["me"]["can_approve"] is True
    from bootapp import get_text
    page = get_text(port, "/vetting")
    assert 'data-testid="vetting-page"' in page


def test_approval_is_refused_cross_site(hub_app):
    port, hub, store = hub_app
    from bootapp import send
    import json as _json
    code, body = send(port, "/api/vetting/approve",
                      _json.dumps({"sample_ids": [hub.ids["final"]], "comment": "checked",
                                   "override_qc": True}).encode(),
                      headers={"Content-Type": "application/json",
                               "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert code == 403, body
    assert store.samples.get(hub.ids["final"], db=hub.db)["vetted_at"] is None


def test_live_carries_the_vetting_summary(hub_app):
    port, _hub, _ = hub_app
    from bootapp import wait_for
    assert wait_for(lambda: get(port, "/api/live")[1].get("vetting", {}).get("gc1")
                    == {"on": False, "waiting": 1}, timeout=30)


def test_approving_through_the_app_sends_the_result(hub_app):
    port, hub, store = hub_app
    sid = hub.ids["final"]
    code, body = post(port, "/api/vetting/approve",
                      {"sample_ids": [sid], "comment": "Checked against the chart",
                       "override_qc": True})
    assert code == 200, body
    s = store.samples.get(sid, db=hub.db)
    assert s["vetted_by"] == "Test Operator" and store.samples.is_gated(sid, db=hub.db)
    code, body = get(port, f"/api/samples/{sid}/vetting")
    assert code == 200 and body["approval"]["approved_by"] == "Test Operator"


def test_the_sidebar_always_has_the_vetting_item(hub_app):
    """Review fix 2: Vetting is reachable from every page, not only while
    something waits (its count is filled from /api/live)."""
    import re
    from bootapp import get_text
    port, _hub, _ = hub_app
    for path in ("/", "/instruments", "/setup?instrument=gc1", "/vetting"):
        html = get_text(port, path)
        tag = re.search(r'<a [^>]*id="nav-vetting"[^>]*>', html).group(0)
        assert " hidden" not in tag, (path, tag)


def test_each_gc_page_has_the_vetting_switch(hub_app):
    """Review fix 2: an admin turns vetting on (with a reason) or off from the
    GC's setup page (v9.2: the run setup page is its parts 2 and 3) and
    instrument page too, not only the Vetting page."""
    import re
    from bootapp import get_text
    port, _hub, _ = hub_app
    for path in ("/instruments/gc1", "/setup?instrument=gc1"):
        html = get_text(port, path)
        assert re.search(r'<button [^>]*data-vetting-toggle="gc1"', html), path
        for js in ("vetting_logic.js", "confirm_dialog.js", "vetting_toggle.js"):
            assert f"js/{js}" in html, (path, js)
        assert 'id="confirm-dialog"' in html, path
