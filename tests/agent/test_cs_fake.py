"""The fake ChemStation itself (spec §19): reads, the virtual clock, closed."""
import pytest

from gc_agent.chemstation.transport import DdeError, DdeNoServer, DdeTimeout


def test_reads_every_status_variable(cs):
    assert cs.request("CPNOWAIT", "ACQSTATUS$") == "STANDBY"
    assert cs.request("CPNOWAIT", "_MethodOn") == "0"
    assert cs.request("CPNOWAIT", "_SequenceOn") == "0"
    assert cs.request("CPNOWAIT", "_MethFile$") == "DIESEL.M"
    assert cs.request("CPNOWAIT", "_InstName$") == "GC2"
    for item in ("_MethPath$", "_DataPath$", "_DataFile$", "_SAMPLE$"):
        assert isinstance(cs.request("CPNOWAIT", item), str)
    assert cs.request("SYSTEM", "Status") == "READY"
    assert "CPWAIT" in cs.request("SYSTEM", "Topics")
    assert len(cs.requests) == 11


def test_unknown_items_are_dde_errors(cs):
    with pytest.raises(DdeError):
        cs.request("CPNOWAIT", "_Secret$")
    with pytest.raises(DdeError):
        cs.request("SYSTEM", "Nope")


def test_cp_busy_follows_the_clock(cs, clock):
    cs.set_cp_busy(30)
    assert cs.request("SYSTEM", "Status") == "BUSY"
    clock.advance(31)
    assert cs.request("SYSTEM", "Status") == "READY"


def test_closed_chemstation_is_no_server_and_nothing_is_recorded(cs):
    cs.quit()
    with pytest.raises(DdeNoServer):
        cs.request("SYSTEM", "Status")
    with pytest.raises(DdeNoServer):
        cs.execute("CPNOWAIT", '_SAMPLE$ = "x"', False, 10)
    assert cs.executed == [] and cs.requests == []
    cs.launch()
    assert cs.request("SYSTEM", "Status") == "READY"


@pytest.mark.parametrize("fault,exc", [("error", DdeError), ("timeout", DdeTimeout)])
def test_dde_faults(cs, fault, exc):
    cs.dde_fault = fault
    with pytest.raises(exc):
        cs.request("CPNOWAIT", "ACQSTATUS$")


def test_forced_status_wins(cs):
    cs.force = ("NOTREADY", 0)
    assert cs.request("CPNOWAIT", "ACQSTATUS$") == "NOTREADY"
    cs.force = None
    assert cs.request("CPNOWAIT", "ACQSTATUS$") == "STANDBY"


def test_close_is_counted_and_harmless(cs):
    cs.close()
    cs.close()
    assert cs.closes == 2
    assert cs.request("SYSTEM", "Status") == "READY"
