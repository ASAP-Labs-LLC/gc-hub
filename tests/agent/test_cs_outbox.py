from gc_agent import util
from gc_agent.chemstation import outbox as ob
from gc_agent.ledger import Ledger


def _ob(tmp_path, clock):
    return ob.Outbox(Ledger(tmp_path / "ledger.db"), clock=clock)


def ev(at, kind="state", **kw):
    e = {"at": at, "kind": kind, "from": None, "to": None, "method": None, "data_file": None,
         "detail": None}
    e.update(kw)
    return e


def test_events_get_increasing_seq_that_survives_a_reopen(tmp_path, clock):
    o = _ob(tmp_path, clock)
    assert o.add_events([ev(clock(), to="RUN"), ev(clock(), "error", detail="x" * 300)]) == [1, 2]
    o.ledger.close()
    o2 = _ob(tmp_path, clock)
    assert o2.add_events([ev(clock())]) == [3]
    items = o2.items()
    assert [k for k, _p, _b in items] == ["event", "event", "event"]
    first = items[0][2]
    assert first == {"seq": 1, "at": util.local_iso(clock()), "kind": "state", "from": None,
                     "to": "RUN", "method": None, "data_file": None, "detail": None}
    assert len(items[1][2]["detail"]) == 200
    assert o2.ledger.get_kv("cs_event_seq") == "3"


def test_reports_keep_their_place_in_line(tmp_path, clock):
    o = _ob(tmp_path, clock)
    o.add_events([ev(1.0)])
    o.add_run_report(417, {"state": "started"})
    o.add_control_report("csr_ab", {"state": "done"})
    o.add_events([ev(2.0)])
    assert [(k, p) for k, p, _b in o.items()] == [
        ("event", "/api/agent/chemstation/events"),
        ("run", "/api/agent/chemstation/runs/417"),
        ("control", "/api/agent/chemstation/control/csr_ab"),
        ("event", "/api/agent/chemstation/events")]
    assert o.pending() == 4


def test_a_new_inventory_replaces_a_pending_one(tmp_path, clock):
    o = _ob(tmp_path, clock)
    o.add_inventory(["A.M"])
    o.add_inventory(["A.M", "B.M"])
    assert [(k, b) for k, _p, b in o.items()] == [("inventory", {"methods": ["A.M", "B.M"]})]


def test_events_are_capped_reports_never(tmp_path, clock, monkeypatch):
    monkeypatch.setattr(ob, "MAX_EVENT_ROWS", 5)
    o = _ob(tmp_path, clock)
    o.add_run_report(1, {"state": "started"})
    o.add_events([ev(float(i)) for i in range(8)])
    kinds = [k for k, _p, _b in o.items()]
    assert kinds.count("event") == 5 and kinds.count("run") == 1
    assert [b["seq"] for k, _p, b in o.items() if k == "event"] == [4, 5, 6, 7, 8]


def test_adding_inside_a_callers_transaction(tmp_path, clock):
    o = _ob(tmp_path, clock)
    with o.ledger.txn() as db:
        o.add_run_report(9, {"state": "ended"}, db=db)
        o.add_events([ev(1.0)], db=db)
    assert o.pending() == 2


import pytest  # noqa: E402

from gc_agent.client import HubClient  # noqa: E402


def _client(hub):
    return HubClient(hub.url, hub.token, timeout=5)


def test_delivers_in_order_and_batches_events(tmp_path, clock, hub):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_events([ev(1.0), ev(2.0)])
    o.add_run_report(417, {"state": "started"})
    o.add_events([ev(3.0)])
    assert o.deliver(_client(hub)) == 0
    paths = [r.path for r in hub.requests]
    assert paths == ["/api/agent/chemstation/events", "/api/agent/chemstation/runs/417",
                     "/api/agent/chemstation/events"]
    assert [e["seq"] for e in hub.cs_events] == [1, 2, 3]
    assert tries == ["delivered"] * 3


def test_batches_are_at_most_500(tmp_path, clock, hub):
    o = _ob(tmp_path, clock)
    o.add_events([ev(float(i)) for i in range(1200)])
    while o.deliver(_client(hub)):
        pass
    assert [len(r.json()["events"]) for r in hub.requests] == [500, 500, 200]


@pytest.mark.parametrize("status,kept,cls", [
    (409, False, "answered"), (400, False, "answered"), (404, False, "answered"),
    (413, False, "answered"), (401, True, "answered"), (403, True, "answered"),
    (429, True, "answered"), (500, True, "unreachable"), (502, True, "unreachable"),
    (503, True, "unreachable"), (524, True, "unreachable")])
def test_answers(tmp_path, clock, hub, status, kept, cls):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_run_report(417, {"state": "ended"})
    o.add_run_report(418, {"state": "ended"})
    hub.cs_run_script.append((status, {"error": "stale attempt"}))
    left = o.deliver(_client(hub))
    assert tries[0] == cls
    if kept:
        assert left == 2 and o.backoff == 5 and len(hub.cs_run_reports) == 1
    else:
        assert left == 0 and [r for r, _b in hub.cs_run_reports] == [417, 418]


def test_network_error_keeps_and_backs_off(tmp_path, clock, hub):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_run_report(1, {"state": "ended"})
    hub.go_down("refused")
    c = _client(hub)
    assert o.deliver(c) == 1 and tries == ["unreachable"] and o.backoff == 5
    assert o.deliver(c) == 1 and tries == ["unreachable"]           # still backing off
    clock.advance(5)
    assert o.deliver(c) == 1 and o.backoff == 10
    clock.advance(10)
    hub.come_back()
    assert o.deliver(c) == 0 and o.backoff == 0 and tries[-1] == "delivered"


def test_cloudflare_block_is_unreachable(tmp_path, clock, hub):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_run_report(1, {"state": "ended"})
    hub.raw_script.append((403, {"cf-ray": "1-LHR", "Content-Type": "text/html"},
                           b"<html>blocked</html>"))
    assert o.deliver(_client(hub)) == 1 and tries == ["unreachable"]


def test_backoff_caps_at_300(tmp_path, clock, hub):
    o = _ob(tmp_path, clock)
    o.add_run_report(1, {"state": "ended"})
    hub.go_down("502")
    for _ in range(10):
        clock.advance(o.backoff)
        o.deliver(_client(hub))
    assert o.backoff == 300


def test_no_client_sends_nothing(tmp_path, clock):
    o = _ob(tmp_path, clock)
    o.add_run_report(1, {"state": "ended"})
    assert o.deliver(None) == 1


# ── review fix 8: only an HTTP 200 with a JSON object is a delivery ───────
JSON = {"Content-Type": "application/json"}
HTML = {"Content-Type": "text/html"}


@pytest.mark.parametrize("answers", [
    [(201, JSON, b'{"ok": true}')],
    [(202, JSON, b'{"ok": true}')],
    [(204, {}, b"")],
    [(200, HTML, b"<html><body>Sign in</body></html>")],
    [(200, JSON, b"[]")],
    [(302, {"Location": "/login"}, b""), (200, HTML, b"<html><body>Sign in</body></html>")],
])
def test_only_a_200_with_a_json_object_is_delivered(tmp_path, clock, hub, answers):
    tries = []
    o = _ob(tmp_path, clock)
    o.on_try = tries.append
    o.add_run_report(417, {"state": "ended"})
    o.add_run_report(418, {"state": "ended"})
    hub.raw_script.extend(answers)
    left = o.deliver(_client(hub))
    assert left == 2 and tries == ["answered"] and o.backoff == 5
    assert hub.cs_run_reports == []


def test_a_200_with_a_json_object_is_delivered(tmp_path, clock, hub):
    o = _ob(tmp_path, clock)
    o.add_run_report(417, {"state": "ended"})
    assert o.deliver(_client(hub)) == 0 and [r for r, _b in hub.cs_run_reports] == [417]
