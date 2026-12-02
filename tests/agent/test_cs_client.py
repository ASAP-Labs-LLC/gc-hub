import socket
import time

import pytest

from fakehub import FakeHub
from gc_agent import client as client_mod
from gc_agent.client import HubClient, NetworkError

CS = "/api/agent/chemstation/"


def _c(hub, **kw):
    return HubClient(hub.url, hub.token, timeout=5, version="v9.0.0", **kw)


def test_every_cs_route_path_method_and_body(hub):
    c = _c(hub)
    assert c.cs_events([{"seq": 1}]).json == {"acked_seq": 1}
    assert c.cs_inventory(["A.M"]).json == {"count": 1}
    assert c.cs_control_wait(25).status == 204
    assert c.cs_control_report("csr_00ff", {"state": "done"}).json == {"ok": True}
    assert c.cs_next(5, {"restarted": True, "status": {}}).json["decision"] == "hold"
    assert c.cs_run_report(417, {"state": "started"}).json["ok"] is True
    got = [(r.method, r.path) for r in hub.requests]
    assert got == [("POST", CS + "events"), ("POST", CS + "inventory"),
                   ("GET", CS + "control?wait=25"), ("POST", CS + "control/csr_00ff"),
                   ("POST", CS + "sequences/5/next"), ("POST", CS + "runs/417")]
    assert all(r.header("Authorization") == "Bearer tok-123" for r in hub.requests)
    assert hub.cs_events == [{"seq": 1}] and hub.cs_inventories == [["A.M"]]
    assert hub.cs_control_reports == [("csr_00ff", {"state": "done"})]
    assert hub.cs_next_calls == [(5, {"restarted": True, "status": {}})]
    assert hub.cs_run_reports == [(417, {"state": "started"})]


def test_control_wait_is_clamped_and_hands_out_requests(hub):
    req = {"id": "csr_1", "op": "wake", "args": {}, "issued_by": "Ryan",
           "issued_at": "x", "expires_at": "y"}
    hub.cs_control_queue.append(req)
    r = _c(hub).cs_control_wait(99)
    assert r.status == 200 and r.json == {"request": req}
    assert hub.requests[-1].path == CS + "control?wait=25"


def test_timeouts():
    assert client_mod.NEXT_TIMEOUT == 10
    assert client_mod.CONTROL_READ_TIMEOUT == 35
    assert client_mod.CS_TIMEOUT == 15


def test_next_honours_its_timeout(hub):
    hub.cs_next_script.append((200, {"decision": "hold"}, 2.0))
    t0 = time.monotonic()
    with pytest.raises(NetworkError):
        _c(hub).cs_next(5, {}, timeout=0.5)
    assert time.monotonic() - t0 < 1.9


def test_cs_post_refuses_other_paths(hub):
    with pytest.raises(ValueError):
        _c(hub).cs_post("/api/ingest", {})


def test_ingest_carries_the_run_headers(hub):
    c = _c(hub)
    c.ingest("GC2_R000417.CDF", b"x", "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881", 0)
    assert hub.requests[-1].header("X-GC-Run") is None
    c.ingest("FID1A.CDF", b"y", "a1fce4363854ff888cff4b8e7875d600c2682390412a8cf79b37d0b11148b0fa", 0,
             run_id=417, run_folder="GC2_R000417.D")
    assert hub.requests[-1].header("X-GC-Run") == "417"
    assert hub.requests[-1].header("X-GC-Run-Folder") == "GC2_R000417.D"


def test_unreachable_classification(hub):
    from gc_agent.client import HubResponse
    assert client_mod.unreachable(HubResponse(502, b""))
    assert client_mod.unreachable(HubResponse(503, b"<html>", {"cf-ray": "1", "Content-Type": "text/html"}))
    assert client_mod.unreachable(HubResponse(403, b"<html>", {"cf-ray": "1", "Content-Type": "text/html"}))
    assert not client_mod.unreachable(HubResponse(401, b"{}"))
    assert not client_mod.unreachable(HubResponse(200, b"{}"))


def test_cs_post_tries_the_lan_address_when_the_hub_answers_5xx():
    hub, lan = FakeHub().start(), FakeHub().start()
    try:
        hub.go_down("502")
        c = HubClient(hub.url, hub.token, timeout=5, lan_url=lan.url)
        r = c.cs_next(5, {})
        assert r.status == 200 and len(lan.cs_next_calls) == 1
        lan.go_down("502")
        assert c.cs_next(5, {}).status == 502
        hub.come_back()
        lan.come_back()
        hub.raw_script.append((401, {}, b'{"error": "x"}'))
        assert c.cs_next(5, {}).status == 401                 # a 4xx never falls back
        assert len(lan.cs_next_calls) == 1
    finally:
        hub.stop()
        lan.stop()


def test_heartbeat_answer_carries_cs_fields(hub):
    hub.cs_config = {"enabled": True, "instrument": 1, "dde_service": None}
    hub.cs_sequence = {"id": 5}
    j = _c(hub).heartbeat({}).json
    assert j["cs_config"] == hub.cs_config and j["cs_sequence"] == {"id": 5}


def test_legacy_v8_hub(hub):
    hub.legacy_v8 = True
    c = _c(hub)
    j = c.heartbeat({}).json
    assert "cs_config" not in j and "cs_sequence" not in j
    for call in (lambda: c.cs_next(5, {}), lambda: c.cs_events([]),
                 lambda: c.cs_control_wait(25), lambda: c.cs_run_report(1, {})):
        assert call().status == 401
    assert hub.cs_next_calls == []


def test_down_refused_and_back(hub):
    c = _c(hub)
    hub.go_down("refused")
    with pytest.raises(NetworkError):
        c.cs_next(5, {})
    hub.come_back()
    assert c.cs_next(5, {}).status == 200
