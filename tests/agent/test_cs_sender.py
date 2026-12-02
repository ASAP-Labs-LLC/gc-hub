"""Spec §8: a CDF whose stem is a run's data file, or that sits inside
<data_file>.D, is uploaded with X-GC-Run (and X-GC-Run-Folder for the
folder case, contract note 10)."""
import hashlib
import os

from gc_agent.chemstation.outbox import RunStore
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger
from gc_agent.sender import Sender

RUN = {"id": 417, "vial": 13, "name": "40329", "kind": "sample", "method": "DIESEL.M",
       "data_file": "GC2_R000417", "instrument_name": "GC2"}


def _setup(tmp_path, hub, clock, run_for=None):
    lg = Ledger(tmp_path / "ledger.db")
    rs = RunStore(lg, clock=clock)
    rs.begin(RUN, seq_id=5)
    s = Sender(lg, HubClient(hub.url, hub.token, timeout=5), clock=clock,
               run_for=rs.run_for_cdf if run_for is None else run_for)
    return lg, s


def _queue(lg, path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(str(path), (1000, 1000))
    st = os.stat(str(path))
    lg.add_queued(str(path), st.st_size, st.st_mtime_ns, hashlib.sha256(data).hexdigest())


def test_stem_match(tmp_path, hub, clock):
    lg, s = _setup(tmp_path, hub, clock)
    _queue(lg, tmp_path / "w" / "GC2_R000417.CDF", b"one")
    assert s.send_next() == "sent"
    req = hub.by_path("/api/ingest")[-1]
    assert req.header("X-GC-Run") == "417" and req.header("X-GC-Run-Folder") is None


def test_inside_the_d_folder(tmp_path, hub, clock):
    lg, s = _setup(tmp_path, hub, clock)
    _queue(lg, tmp_path / "w" / "GC2_R000417.D" / "FID1A.CDF", b"two")
    s.send_next()
    req = hub.by_path("/api/ingest")[-1]
    assert req.header("X-GC-Run") == "417" and req.header("X-GC-Run-Folder") == "GC2_R000417.D"


def test_other_files_carry_no_header(tmp_path, hub, clock):
    lg, s = _setup(tmp_path, hub, clock)
    _queue(lg, tmp_path / "w" / "40329.CDF", b"three")
    s.send_next()
    assert hub.by_path("/api/ingest")[-1].header("X-GC-Run") is None


def test_a_failing_lookup_still_sends(tmp_path, hub, clock):
    def boom(path):
        raise RuntimeError("db locked")
    lg, s = _setup(tmp_path, hub, clock, run_for=boom)
    _queue(lg, tmp_path / "w" / "GC2_R000417.CDF", b"four")
    assert s.send_next() == "sent"
    assert hub.by_path("/api/ingest")[-1].header("X-GC-Run") is None


def test_without_run_for_the_sender_is_unchanged(tmp_path, hub, clock):
    lg = Ledger(tmp_path / "ledger.db")
    s = Sender(lg, HubClient(hub.url, hub.token, timeout=5), clock=clock)
    _queue(lg, tmp_path / "w" / "GC2_R000417.CDF", b"five")
    assert s.send_next() == "sent" and s.run_for is None
