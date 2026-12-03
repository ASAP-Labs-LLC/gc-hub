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
