"""Review fix 7: the hub's Abort (StopMethod at the GC) is sent only while
ChemStation runs the hub's own sequence (a run of the GC's active sequence
starting or running), with remote control unlocked on the GC and allowed at
its PC. A run a person started at the PC is never stopped from the hub."""
from __future__ import annotations

import pytest

from lane_h_helpers import OK_BLOCK, cshub, make_sequence, set_admin_password  # noqa: F401

import cs_rules
import cs_store
import sequences
from cs_status import Refused

flask = pytest.importorskip("flask")


def _running(h):
    seq_id, ids = make_sequence(h.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    cs_store.runs.update(ids[0], state="running", db=h.db)
    return seq_id


def test_no_hub_run_no_abort(cshub):
    cshub.ready()
    with pytest.raises(Refused) as exc:
        sequences.abort_refusal("gc2", db=cshub.db)
        raise AssertionError("not refused")
    assert exc.value.reason == "not-hub-run" and "at the PC" in exc.value.message


def test_an_abort_of_the_hubs_run(cshub):
    cshub.ready()
    _running(cshub)
    assert sequences.abort_refusal("gc2", db=cshub.db) is None


def test_consent_off_at_the_pc_no_abort(cshub):
    cshub.ready()
    _running(cshub)
    cshub.heartbeat("gc2", block=dict(OK_BLOCK, control_enabled=False))
    with pytest.raises(Refused) as exc:
        sequences.abort_refusal("gc2", db=cshub.db)
    assert exc.value.reason == "consent"


def test_control_locked_no_abort(cshub, monkeypatch):
    cshub.ready()
    _running(cshub)
    monkeypatch.setattr(cs_rules, "BRIDGE_LOCKED", True)      # and no command line found
    with pytest.raises(Refused) as exc:
        sequences.abort_refusal("gc2", db=cshub.db)
    assert exc.value.reason == "control-locked"


def test_the_route_refuses_without_a_hub_run(cshub, monkeypatch):
    import sequences_api
    pw = set_admin_password(cshub.db, monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(sequences_api.bp)
    c = app.test_client()
    cshub.ready()
    r = c.post("/api/admin/instruments/gc2/chemstation/abort", json={"password": pw,
                                                                      "confirm": "GC-2"})
    assert r.status_code == 409 and r.get_json()["reason"] == "not-hub-run"
    assert cs_store.requests.list_for("gc2", db=cshub.db) == []
    _running(cshub)
    r = c.post("/api/admin/instruments/gc2/chemstation/abort", json={"password": pw,
                                                                      "confirm": "GC-2"})
    assert r.status_code == 200 and r.get_json()["request"]["op"] == "abort"
