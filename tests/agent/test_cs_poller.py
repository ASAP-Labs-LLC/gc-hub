import pytest

from cs_kit import status
from gc_agent.chemstation import poller
from gc_agent.chemstation.transport import Transport


class Canned(Transport):
    def __init__(self, values):
        self.values = values
        self.executed = []

    def request(self, topic, item):
        return self.values[(topic, item)]

    def execute(self, *a):
        self.executed.append(a)


def test_read_status_from_the_fake(cs):
    st = poller.read_status(cs)
    assert st == {"cp_status": "READY", "acq_status": "STANDBY", "method_on": 0,
                  "sequence_on": 0, "meth_path": "C:\\Chem32\\1\\METHODS",
                  "method": "DIESEL.M", "data_path": "C:\\Chem32\\1\\DATA",
                  "data_file": None, "sample": None, "inst_name": "GC2"}
    assert cs.executed == []
    assert {item for _t, item in cs.requests} == {"Status"} | {i for _k, i in poller.STATUS_ITEMS}


def test_read_status_parsing():
    vals = {("SYSTEM", "Status"): " busy\r\n", ("CPNOWAIT", "ACQSTATUS$"): "run\0",
            ("CPNOWAIT", "_MethodOn"): "1.000000", ("CPNOWAIT", "_SequenceOn"): "x",
            ("CPNOWAIT", "_MethPath$"): "C:\\M", ("CPNOWAIT", "_MethFile$"): "A.M",
            ("CPNOWAIT", "_DataPath$"): "", ("CPNOWAIT", "_DataFile$"): "D" * 300,
            ("CPNOWAIT", "_SAMPLE$"): " 40329 ", ("CPNOWAIT", "_InstName$"): "GC2"}
    t = Canned(vals)
    st = poller.read_status(t)
    assert st["cp_status"] == "BUSY" and st["acq_status"] == "RUN"
    assert st["method_on"] == 1 and st["sequence_on"] is None
    assert st["data_path"] is None and len(st["data_file"]) == 200 and st["sample"] == "40329"
    assert t.executed == []


@pytest.mark.parametrize("raw,want", [("0", 0), ("1", 1), ("0.0", 0), ("2", None), ("", None),
                                      ("nan", None), ("yes", None)])
def test_flag(raw, want):
    assert poller._flag(raw) == want


@pytest.mark.parametrize("st,running,idle,notready", [
    (status("STANDBY"), False, True, False),
    (status("NOTREADY"), False, True, True),
    (status("PRERUN", 0), False, False, True),
    (status("PRERUN", 1), True, False, False),
    (status("INJECTING", 1), True, False, False),
    (status("RUN", 1), True, False, False),
    (status("POSTRUN", 1), True, False, False),
    (status("POSTRUN", 0), False, False, False),
    (status("ERROR", 0), False, False, False),
    (status("STANDBY", 1), False, False, False),
])
def test_predicates(st, running, idle, notready):
    assert poller.is_running(st) is running
    assert poller.is_idle(st) is idle
    assert poller.not_ready(st) is notready


def test_list_methods(tmp_path):
    for name in ("DIESEL.M", "gas.m", "BAD NAME.M", "NOTAMETHOD", "X" * 40 + ".M"):
        (tmp_path / name).mkdir()
    (tmp_path / "FILE.M").write_text("not a folder")
    assert poller.list_methods(str(tmp_path)) == ["DIESEL.M", "gas.M"]
    assert poller.list_methods(str(tmp_path / "missing")) is None
    assert poller.list_methods(None) is None


def test_list_methods_caps_at_500(tmp_path):
    for i in range(510):
        (tmp_path / ("M%03d.M" % i)).mkdir()
    assert len(poller.list_methods(str(tmp_path))) == 500


def test_event_shape():
    e = poller.event(5.0, "state", frm="STANDBY", to="PRERUN")
    assert e == {"at": 5.0, "kind": "state", "from": "STANDBY", "to": "PRERUN", "method": None,
                 "data_file": None, "detail": None}
    assert set(poller.PROBLEM_KINDS) < set(poller.EVENT_KINDS)
