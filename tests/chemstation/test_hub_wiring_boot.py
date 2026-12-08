"""One booted hub (tests/bootapp.py, the real app.py) proves lane H's wiring:
the heartbeat's chemstation block and answer, the agent prefix open but
token-checked, /next through gate.decide, the session reads, X-GC-Run linking
a CDF to its run, /api/live's chemstation, and labvision_url refused like
lem_url."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("flask")
pytest.importorskip("netCDF4")

TESTS = Path(__file__).resolve().parent.parent
for _p in (TESTS, TESTS / "ingest", TESTS / "chemstation"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from bootapp import booted, get, post, send, setup_admin  # noqa: E402
from ingest_helpers import auth, heartbeat, ingest, prepared  # noqa: E402
from lane_h_helpers import OK_BLOCK  # noqa: E402

import cs_rules  # noqa: E402
import cs_store  # noqa: E402
import store  # noqa: E402

RUN_ROW = {"name": "26-1183", "kind": "sample", "vial": 3, "vial_pinned": 1, "method": None,
           "batch_id": None, "added_in_qc_only": 0, "note": None}


def test_the_real_app_wires_lane_h(tmp_path):
    hub = prepared(tmp_path)
    db = hub.db
    now = store.now_iso()
    seq_id = cs_store.sequences.create("gc2", state="starting", by="test", method="SIMDISTB.M",
                                       at=now, db=db)
    (run_id,) = cs_store.runs.insert(seq_id, [RUN_ROW], at_position=1, db=db)
    cs_store.sequences.update(seq_id, started_at=now, db=db)
    tok = hub.tokens["gc2"]
    with booted(tmp_path) as (port, _proc, data, _home):
        code, body = heartbeat(port, tok, chemstation=OK_BLOCK)
        # never saved: None, or (v9.0.1, while the bridge is locked) an explicit off
        off = {"enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10,
               "log_enabled": False,                            # v9.1
               "macro_mode": "cp", "macro_cp_guard": True,
        "macro_cmd_encoding": "utf-16-le", "macro_install_allowed": False,
        "abort_wait_s": 60}      # v9.5
        assert code == 200 and body["cs_sequence"]["id"] == seq_id       # v9.4: + state
        assert body["cs_config"] == (off if cs_rules.BRIDGE_LOCKED else None)
        assert cs_store.agent_cs.get("gc2", db=db)[0]["bridge"] == "ok"

        path = f"/api/agent/chemstation/sequences/{seq_id}/next"
        payload = json.dumps({"restarted": False, "status": OK_BLOCK}).encode()
        jh = {"Content-Type": "application/json"}
        assert send(port, path, payload, jh, auth=False)[0] == 401              # open, token-checked
        assert send(port, path, payload, {**jh, **auth(hub.tokens["gc1"])}, auth=False)[0] == 404
        code, body = send(port, path, payload, {**jh, **auth(tok)}, auth=False)
        assert code == 200, body
        assert (body["decision"], body["reason"], body["item"]) == ("hold", "control-off", 1)
        assert body["lease"] == [] and body["run"] is None
        assert cs_store.sequences.get(seq_id, db=db)["state"] == "running"

        code, view = get(port, f"/api/sequences/{seq_id}")
        assert code == 200 and view["gate"]["reason"] == "control-off"
        assert get(port, f"/api/sequences/{seq_id}", auth=False)[0] == 401    # session-gated

        cs_store.runs.update(run_id, state="ended", attempt=1, data_file="GC2_R000001",
                             started_at=now, ended_at=store.now_iso(), db=db)
        cdf = hub.cdf(name="26-1183").read_bytes()
        code, res = ingest(port, tok, cdf, filename="GC2_R000001.CDF",
                           extra={"X-GC-Run": str(run_id)})
        assert code == 201, res
        assert cs_store.runs.get(run_id, db=db)["sample_id"] == res["sample_id"]

        code, live = get(port, "/api/live")
        assert code == 200 and live["chemstation"]["gc2"]["sequence_id"] == seq_id

        pw = setup_admin(port, data)
        code, body = post(port, "/api/settings", {"password": pw,
                                                  "labvision_url": "http://127.0.0.1:1"})
        assert code == 400 and "labvision_url" in body["error"]
