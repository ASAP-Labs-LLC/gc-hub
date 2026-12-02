"""The control thread long-polls and hands requests to the bridge; the bridge
thread runs them (spec §4 Threads)."""
import threading
import time

from fakes.fake_chemstation import FakeChemStation
from gc_agent.chemstation.bridge import Bridge
from gc_agent.chemstation.control import ControlPoller
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger


def _wait(pred, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def test_once(hub):
    got = []
    c = HubClient(hub.url, hub.token, timeout=5)
    p = ControlPoller(lambda: c, got.append)
    assert p.once() == "empty" and hub.requests[-1].path.endswith("control?wait=25")
    hub.cs_control_queue.append({"id": "csr_1", "op": "wake", "args": {}})
    assert p.once() == "request" and got == [{"id": "csr_1", "op": "wake", "args": {}}]
    assert ControlPoller(lambda: None, got.append).once() == "no-client"


def test_errors_back_off_5_to_120(hub):
    c = HubClient(hub.url, hub.token, timeout=5)
    p = ControlPoller(lambda: c, lambda r: None)
    hub.legacy_v8 = True                                  # an old hub: 401
    delays = []
    for _ in range(7):
        assert p.once() == "retry"
        delays.append(p.backoff)
    assert delays == [5, 10, 20, 40, 80, 120, 120]
    hub.legacy_v8 = False
    hub.raw_script.append((200, {"Content-Type": "application/json"}, b'{"request": "x"}'))
    assert p.once() == "retry"
    assert p.once() == "empty" and p.backoff == 0
    hub.go_down("refused")
    assert p.once() == "retry"


def test_the_threads_run_a_wake_end_to_end(tmp_path, hub):
    cs = FakeChemStation(time.time)
    client = HubClient(hub.url, hub.token, timeout=5)
    b = Bridge(Ledger(tmp_path / "ledger.db"), client_fn=lambda: client,
               cs_cfg={"enabled": True, "instrument": 1, "dde_service": "HPCORE",
                       "control_enabled": True, "poll_seconds": 5},
               consent_fn=lambda: True, transport_factory=lambda s: cs).start()
    stop = threading.Event()
    p = ControlPoller(lambda: client, b.submit, wait_s=1)
    th = p.start(stop)
    hub.cs_control_queue.append({"id": "csr_wake", "op": "wake", "args": {}})
    try:
        assert _wait(lambda: [s["state"] for _r, s in hub.cs_control_reports]
                     == ["accepted", "done"])
        assert _wait(lambda: b.snapshot()["bridge"] == "ok")
    finally:
        stop.set()
        b.stop()
        th.join(10)
    assert not th.is_alive() and not b._thread.is_alive()
    assert cs.closes == 1 and cs.executed == []
