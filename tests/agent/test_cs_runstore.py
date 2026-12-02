import os

import pytest

from gc_agent.chemstation.outbox import RunStore
from gc_agent.ledger import Ledger

RUN = {"id": 417, "vial": 13, "name": "40329", "kind": "sample", "method": "DIESEL.M",
       "data_file": "GC2_R000417", "instrument_name": "GC2"}


@pytest.fixture
def rs(tmp_path, clock):
    return RunStore(Ledger(tmp_path / "ledger.db"), clock=clock)


def test_begin_and_in_flight(rs, clock):
    assert rs.in_flight() is None
    rs.begin(RUN, seq_id=5)
    r = rs.in_flight()
    assert (r["run_id"], r["seq_id"], r["data_file"], r["phase"], r["offline"]) == \
        (417, 5, "GC2_R000417", "go", False)
    assert (r["name"], r["vial"], r["method"], r["kind"], r["inst_name"]) == \
        ("40329", 13, "DIESEL.M", "sample", "GC2")
    assert r["created_ts"] == clock() and r["aborted_by"] is None


def test_phases(rs, clock):
    rs.begin(RUN, seq_id=5, offline=True)
    clock.advance(3)
    rs.set_phase("GC2_R000417", "sent")
    r = rs.in_flight()
    assert r["phase"] == "sent" and r["phase_ts"] == clock() and r["offline"] is True
    rs.mark_aborted("GC2_R000417", "Ryan")
    assert rs.in_flight()["aborted_by"] == "Ryan"
    rs.set_phase("GC2_R000417", "ended")
    assert rs.in_flight() is None
    assert rs.known_data_file("gc2_r000417") is True and rs.known_data_file("GC2_R1") is False


def test_bad_phase_is_refused(rs):
    rs.begin(RUN, seq_id=5)
    with pytest.raises(ValueError):
        rs.set_phase("GC2_R000417", "done")


def test_run_for_cdf(rs, tmp_path):
    rs.begin(RUN, seq_id=5)
    d = tmp_path / "DATA"
    (d / "GC2_R000417.D").mkdir(parents=True)
    assert rs.run_for_cdf(str(d / "GC2_R000417.CDF")) == (417, None)
    assert rs.run_for_cdf(str(d / "gc2_r000417.cdf")) == (417, None)
    assert rs.run_for_cdf(str(d / "GC2_R000417.D" / "FID1A.CDF")) == (417, "GC2_R000417.D")
    assert rs.run_for_cdf(str(d / "OTHER.CDF")) is None
    assert rs.run_for_cdf(str(d / "X.D" / "FID1A.CDF")) is None


def test_prune_keeps_30_days_and_never_a_run_in_flight(rs, clock):
    rs.begin(RUN, seq_id=5)
    rs.set_phase("GC2_R000417", "ended")
    rs.begin(dict(RUN, id=418, data_file="GC2_R000418"), seq_id=5)
    clock.advance(31 * 86400)
    assert rs.prune() == 1
    assert rs.known_data_file("GC2_R000417") is False
    assert rs.in_flight()["run_id"] == 418
