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
