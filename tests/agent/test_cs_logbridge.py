"""v9.1 (spec §24): the log bridge, the agent's thread that reads
ChemStation's log every 2 s, lists processes every 30 s, and sends the
events (through the outbox) and the heartbeat block."""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import pytest

from gc_agent.chemstation import logbridge
from gc_agent.client import HubClient
from gc_agent.ledger import Ledger

CFG = {"enabled": False, "instrument": 1, "dde_service": None, "control_enabled": False,
       "poll_seconds": 5, "log_enabled": True}


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S.") + "%03d" % (dt.microsecond // 1000)


class Log:
    def __init__(self, path, clock):
        self.path, self.clock = path, clock

    def now(self, plus=0.0):
        return datetime.fromtimestamp(self.clock() + plus)

    def add(self, text, plus=0.0, bom=False):
        line = "Instr 1[%s]: %s\r\n" % (stamp(self.now(plus)), text)
        with open(str(self.path), "ab") as fh:
            fh.write((b"\xff\xfe" if bom else b"") + line.encode("utf-16-le"))


class Proc:
    def __init__(self, running=True):
        self.running = running
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.running


@pytest.fixture
def setup(tmp_path, hub, clock):
    log = Log(tmp_path / "HPCORELOG-ONLINE.TXT", clock)
    ini = tmp_path / "ChemStation.ini"
    # v9.3: the method folder (listed at start) is a temp one: tests never list C:\Chem32
    meth = tmp_path / "METHODS"
    ini.write_bytes(("[PCS,1]\r\nInstName=D7096\r\n_INSTPATH$=C:\\Chem32\\1\\\r\n"
                     "_METHPATH$=%s\r\n[PCS,2]\r\n_METHPATH$=%s\r\n" % (meth, meth)).encode("utf-16"))
    proc = Proc()
    client = HubClient(hub.url, hub.token, version="9.1.0")

    def make(**kw):
        args = dict(ledger=Ledger(tmp_path / "ledger.db"), client_fn=lambda: client, cs_cfg=CFG,
                    clock=clock, path=str(log.path), ini_path=str(ini), running_fn=proc)
        args.update(kw)
        return logbridge.LogBridge(**args)
    return make, log, proc


def kinds(hub):
    return [e["kind"] for e in hub.cs_events]


def test_start_learns_the_state_and_sends_nothing(setup, hub, clock):
    make, log, _ = setup
    log.add("ACQ: AcqSetNewAcqCpStatus: PRERUN", plus=-3600, bom=True)
    lb = make()
    lb.step()
    b = lb.snapshot()
    assert (b["bridge"], b["service"], b["acq_status"], b["inst_name"]) == ("ok", "log", "PRERUN",
                                                                          "D7096")
    assert b["cp_status"] is None and b["polled_at"] is not None
    assert hub.cs_events == [] and lb.outbox.pending() == 0


def test_new_lines_become_events_on_the_hub(setup, hub, clock):
    make, log, _ = setup
    log.add("ACQ: AcqSetNewAcqCpStatus: PRERUN", plus=-60, bom=True)
    lb = make()
    lb.step()
    log.add("SEQ: HandleGMStart: sequence valid, setting status: eSTAT_SequenceRunning")
    log.add("ACQ: AcqSetNewAcqCpStatus: RUN", plus=0.5)
    clock.advance(2)
    lb.step()
    assert kinds(hub) == ["state"]
    ev = hub.cs_events[0]
    assert (ev["from"], ev["to"]) == ("PRERUN", "RUN")
    assert ev["at"] == log.now(-1.5).strftime("%Y-%m-%dT%H:%M:%S")
    assert lb.snapshot()["method_on"] == 1 and lb.snapshot()["sequence_on"] == 1


def test_stuck_on_the_clock(setup, hub, clock):
    make, log, _ = setup
    log.add("ACQ: AcqSetNewAcqCpStatus: NOTREADY", plus=-60, bom=True)
    lb = make()
    lb.step()
    log.add("SEQ: HandleGMStart: sequence valid, setting status: eSTAT_SequenceRunning")
    log.add("ACQ: AcqSetNewAcqCpStatus: PRERUN")
    lb.step()
    lb.set_stuck_minutes(12)
    clock.advance(12 * 60)
    lb.step()
    assert "stuck" not in kinds(hub)
    clock.advance(2)
    lb.step()
    assert kinds(hub)[-1] == "stuck"
    assert hub.cs_events[-1]["detail"] == "PRERUN for over 12 min during a sequence"
    clock.advance(600)
    lb.step()
    assert kinds(hub).count("stuck") == 1


def test_the_process_list_every_30_s_and_a_closure(setup, hub, clock):
    make, log, proc = setup
    log.add("ACQ: AcqSetNewAcqCpStatus: PRERUN", bom=True)
    lb = make()
    lb.step()
    assert proc.calls == 1
    clock.advance(2)
    lb.step()
    assert proc.calls == 1
    proc.running = False
    clock.advance(29)
    lb.step()
    assert proc.calls == 2 and kinds(hub) == ["cs-closed"]
    assert hub.cs_events[0]["detail"] == "ChemStation closed unexpectedly"
    b = lb.snapshot()
    assert (b["bridge"], b["detail"], b["acq_status"]) == ("no-chemstation",
                                                         "ChemStation is not running", None)


def test_a_missing_log_then_the_log(setup, hub, clock):
    make, log, _ = setup
    lb = make()
    lb.step()
    b = lb.snapshot()
    assert (b["bridge"], b["service"], b["detail"]) == ("no-chemstation", "log",
                                                        "ChemStation's log isn't there")
    log.add("ACQ: AcqSetNewAcqCpStatus: PRERUN", bom=True)
    clock.advance(2)
    lb.step()
    assert lb.snapshot()["bridge"] == "ok" and lb.snapshot()["acq_status"] == "PRERUN"
    assert hub.cs_events == []                       # its first lines are a start-up tail


def test_the_path_comes_from_chemstation_ini(setup, tmp_path):
    make, _log, _ = setup
    lb = make(path=None)
    assert lb.path == "C:\\Chem32\\1\\TEMP\\HPCORELOG-ONLINE.TXT"
    lb2 = make(path=None, ini_path=str(tmp_path / "none.ini"))
    assert lb2.path == "C:\\Chem32\\1\\TEMP\\HPCORELOG-ONLINE.TXT"
    lb3 = make(path=None, cs_cfg=dict(CFG, instrument=2))
    assert lb3.path == "C:\\Chem32\\2\\TEMP\\HPCORELOG-ONLINE.TXT"


def test_another_instrument_number_starts_over(setup, tmp_path):
    make, log, _ = setup
    log.add("ACQ: AcqSetNewAcqCpStatus: PRERUN", bom=True)
    lb = make()
    lb.step()
    other = tmp_path / "other.TXT"
    lb.configure(dict(CFG, instrument=2), path=str(other))
    lb.step()
    assert lb.snapshot()["bridge"] == "no-chemstation"


def test_the_thread_runs_and_stops(setup, hub):
    make, log, _ = setup
    log.add("ACQ: AcqSetNewAcqCpStatus: PRERUN", bom=True)
    lb = make(clock=time.time)
    lb.start()
    try:
        deadline = time.time() + 5
        while lb.snapshot()["bridge"] != "ok" and time.time() < deadline:
            time.sleep(0.05)
        assert lb.snapshot()["acq_status"] == "PRERUN"
    finally:
        lb.stop()
    assert not lb._thread.is_alive()


def test_never_busy_and_nothing_to_hold(setup):
    make, _log, _ = setup
    lb = make()
    assert lb.busy() is False
    lb.hold_starts(True)
    lb.set_sequence(5)
    lb.close()
