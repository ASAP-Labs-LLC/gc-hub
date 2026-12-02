"""Only a 200 go whose run passes rules.py starts a vial (spec §5, master §5);
the lease is cut after its first qc run (spec D17)."""
import calendar
import json
import time

import pytest

from gc_agent.chemstation import runner as rn
from gc_agent.client import HubResponse

RUN = {"id": 417, "vial": 13, "name": "40329", "kind": "sample", "method": "DIESEL.M",
       "data_file": "GC2_R000417", "instrument_name": "GC2"}
NOW = 1_800_000_000.0


def R(status, obj):
    body = obj if isinstance(obj, bytes) else json.dumps(obj).encode("utf-8")
    return HubResponse(status, body)


def GO(run=None, **top):
    d = {"decision": "go", "reason": "go", "run": dict(RUN) if run is None else run,
         "item": None, "lease": [], "lease_expires_at": None}
    d.update(top)
    return d


def bad_run(**over):
    r = dict(RUN)
    r.update(over)
    return r


def test_a_well_formed_go():
    d, run, why = rn.parse_next(R(200, GO()))
    assert (d, run, why) == ("go", RUN, None)


def test_hold_and_stop():
    assert rn.parse_next(R(200, {"decision": "hold", "reason": "waiting-qc", "run": None}))[:2] \
        == ("hold", None)
    assert rn.parse_next(R(200, {"decision": "hold", "reason": "x"}))[2] == "x"
    assert rn.parse_next(R(200, {"decision": "stop", "reason": "stopped"}))[:2] == ("stop", None)
    assert rn.parse_next(R(200, {"decision": "hold", "run": RUN}))[:2] == ("hold", None)


EXTRA = dict(RUN, extra=1)
MISSING = {k: v for k, v in RUN.items() if k != "vial"}


@pytest.mark.parametrize("resp", [
    R(401, {"error": "sign in"}), R(404, {"error": "no"}), R(409, {"error": "x"}),
    R(500, {"error": "x"}), R(502, b"<html>bad gateway</html>"), R(201, GO()),
    R(200, b"<html>not json</html>"), R(200, b""), R(200, [GO()]), R(200, "go"),
    R(200, {"decision": "GO", "run": RUN}), R(200, {"decision": ["go"], "run": RUN}),
    R(200, {"run": RUN}), R(200, dict(GO(), run=None)),
    R(200, GO(run=EXTRA)), R(200, GO(run=MISSING)), R(200, GO(run=[RUN])),
    R(200, GO(run=bad_run(id=0))), R(200, GO(run=bad_run(id=True))),
    R(200, GO(run=bad_run(id="417"))), R(200, GO(run=bad_run(vial=0))),
    R(200, GO(run=bad_run(vial=151))), R(200, GO(run=bad_run(vial="13"))),
    R(200, GO(run=bad_run(name='a"b'))), R(200, GO(run=bad_run(name=""))),
    R(200, GO(run=bad_run(kind="customer"))), R(200, GO(run=bad_run(kind=None))),
    R(200, GO(run=bad_run(method="x.m"))), R(200, GO(run=bad_run(data_file="a b"))),
    R(200, GO(run=bad_run(instrument_name=""))), R(200, GO(run=bad_run(instrument_name=" "))),
    R(200, GO(run=bad_run(instrument_name="x" * 201))),
    R(200, GO(run=bad_run(instrument_name="GC\n2"))), R(200, GO(run=bad_run(instrument_name=5))),
])
def test_everything_else_is_bad(resp):
    d, run, why = rn.parse_next(resp)
    assert d == "bad" and run is None and why


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def L(i, kind="sample"):
    return dict(RUN, id=417 + i, vial=13 + i, name="S%d" % i, kind=kind,
                data_file="GC2_R%06d" % (417 + i))


def lease_answer(runs, expires=None):
    return GO(lease=runs, lease_expires_at=iso(NOW + 3600) if expires is None else expires)


def test_lease_is_cut_after_its_first_qc():
    runs, exp = rn.parse_lease(lease_answer([L(1), L(2, "blank"), L(3, "qc"), L(4), L(5, "qc")]),
                               RUN, NOW)
    assert [r["id"] for r in runs] == [418, 419, 420] and exp == NOW + 3600


def test_lease_without_a_qc_is_kept_as_sent():
    runs, _exp = rn.parse_lease(lease_answer([L(1), L(2)]), RUN, NOW)
    assert [r["id"] for r in runs] == [418, 419]


@pytest.mark.parametrize("answer,go_run", [
    (lease_answer([L(1)]), dict(RUN, kind="qc")),
    (lease_answer([L(1), dict(L(2), vial=0)]), RUN),
    (lease_answer([L(1), dict(L(2), extra=1)]), RUN),
    (lease_answer([L(1), L(1)]), RUN),
    (lease_answer([dict(L(1), data_file="gc2_r000417")]), RUN),
    (lease_answer([dict(L(1), id=417)]), RUN),
    (lease_answer([L(i) for i in range(1, 52)]), RUN),
    (dict(lease_answer([L(1)]), lease_expires_at=None), RUN),
    (lease_answer([L(1)], expires="tomorrow"), RUN),
    (lease_answer([L(1)], expires=iso(NOW - 1)), RUN),
    (lease_answer([L(1)], expires="2027-01-15T08:00:00-05:00"), RUN),
    (GO(lease="x", lease_expires_at=iso(NOW + 60)), RUN),
    (GO(), RUN),
    ({"decision": "go", "run": RUN}, RUN),
])
def test_no_lease(answer, go_run):
    assert rn.parse_lease(answer, go_run, NOW) == ([], None)


def test_lease_expiry_is_capped_at_12_hours():
    _runs, exp = rn.parse_lease(lease_answer([L(1)], expires="2099-01-01T00:00:00Z"), RUN, NOW)
    assert exp == NOW + 12 * 3600


@pytest.mark.parametrize("s,ok", [("2027-01-15T08:00:00Z", True), ("2027-01-15T08:00:00", True),
                                  ("2027-01-15T08:00:00+00:00", True),
                                  ("2027-01-15T08:00:00.123Z", True),
                                  ("2027-01-15T08:00:00+0000", True),
                                  ("2027-13-15T08:00:00Z", False), ("2027-01-15 08:00:00", False),
                                  ("2027-01-15T08:00:00+01:00", False), (None, False), (5, False)])
def test_parse_utc(s, ok):
    got = rn.parse_utc(s)
    if ok:
        assert got == calendar.timegm((2027, 1, 15, 8, 0, 0, 0, 0, 0))
    else:
        assert got is None
