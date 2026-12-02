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


from fakes.fake_chemstation import FakeRejected  # noqa: E402

LOAD = 'LoadMethod _MethPath$, "GASOLINE.M"'


def _status(cs):
    return cs.request("CPNOWAIT", "ACQSTATUS$"), cs.request("CPNOWAIT", "_MethodOn")


def _start(cs, data_file="GC2_R000417", name="40329", vial=13):
    cs.execute("CPNOWAIT", '_SAMPLE$ = "%s"' % name, False, 10)
    cs.execute("CPNOWAIT", "TESTVIAL = %d" % vial, False, 10)
    cs.execute("CPNOWAIT", 'RunMethod _DataPath$,, "%s"' % data_file, False, 10)


def test_load_method_waits_and_changes_the_method(cs, clock):
    t0 = clock()
    cs.execute("CPWAIT", LOAD, True, 60)
    assert cs.method == "GASOLINE.M" and clock() - t0 == cs.load_seconds
    assert cs.executed == [("CPWAIT", LOAD, True, 60)]


def test_load_method_rules(cs, clock):
    with pytest.raises(DdeError):
        cs.execute("CPWAIT", 'LoadMethod _MethPath$, "NOPE.M"', True, 60)
    with pytest.raises(FakeRejected):
        cs.execute("CPNOWAIT", LOAD, False, 10)
    cs.load_seconds = 90
    with pytest.raises(DdeTimeout):
        cs.execute("CPWAIT", LOAD, True, 60)


def test_a_normal_run_and_its_cooldown(cs, clock):
    _start(cs)
    assert (cs.sample, cs.vial) == ("40329", 13)
    T = cs.timing
    seen = []
    for dt in (1, T.prerun, T.injecting, T.run, T.postrun, 1, T.cooldown):
        clock.advance(dt)
        seen.append(_status(cs))
    assert seen == [("PRERUN", "1"), ("INJECTING", "1"), ("RUN", "1"), ("POSTRUN", "1"),
                    ("NOTREADY", "0"), ("NOTREADY", "0"), ("STANDBY", "0")]
    assert cs.request("CPNOWAIT", "_DataFile$") == "GC2_R000417"
    assert cs.runs[0]["injected"] is True and cs.runs[0]["external"] is False


def test_run_method_while_running_is_refused(cs, clock):
    _start(cs)
    with pytest.raises(DdeError):
        cs.execute("CPNOWAIT", 'RunMethod _DataPath$,, "GC2_R000418"', False, 10)


@pytest.mark.parametrize("cmd", ['Print "hello"', "RunMacro \"x.mac\"",
                                 'RunMethod _DataPath$,, "A"; LoadMethod', "TESTVIAL = 1000",
                                 "OTHERVAR = 3", '_SAMPLE$ = "a"b"', "Abort"])
def test_anything_else_is_rejected_and_recorded(cs, cmd):
    with pytest.raises(FakeRejected):
        cs.execute("CPNOWAIT", cmd, False, 10)
    assert cs.executed_commands() == [cmd]


def test_vial_variable_unknown_to_this_fake_is_rejected(cs):
    cs.vial_variable = None
    with pytest.raises(FakeRejected):
        cs.execute("CPNOWAIT", "TESTVIAL = 3", False, 10)


def test_abort_ends_the_run(cs, clock):
    _start(cs)
    clock.advance(cs.timing.prerun + cs.timing.injecting + 5)
    assert _status(cs) == ("RUN", "1")
    cs.execute("CPNOWAIT", "TESTABORT", False, 10)
    assert _status(cs) == ("STANDBY", "0")
    assert cs.runs[0]["aborted"] is True


def test_fault_error(cs, clock):
    cs.fault = "error"
    _start(cs)
    clock.advance(cs.timing.prerun + cs.timing.injecting + 1)
    assert _status(cs) == ("ERROR", "0")
    cs.clear_error()
    assert _status(cs) == ("STANDBY", "0")


def test_fault_stuck_prerun(cs, clock):
    cs.fault = "stuck-prerun"
    _start(cs)
    clock.advance(3600)
    assert _status(cs) == ("PRERUN", "1")


def test_fault_no_injection(cs, clock):
    cs.fault = "no-injection"
    _start(cs)
    clock.advance(cs.timing.prerun + 1)
    assert _status(cs) == ("STANDBY", "0")
    assert cs.request("CPNOWAIT", "_DataFile$") == ""
    assert cs.runs[0]["injected"] is False


def test_fault_no_start(cs, clock):
    cs.fault = "no-start"
    _start(cs)
    clock.advance(120)
    assert _status(cs) == ("STANDBY", "0")
    assert cs.runs[0]["started"] is False


def test_fault_applies_to_one_run_only(cs, clock):
    cs.fault = "no-start"
    _start(cs)
    _start(cs, data_file="GC2_R000418")
    clock.advance(1)
    assert _status(cs) == ("PRERUN", "1")


def test_external_run(cs, clock):
    cs.start_external_run("MANUAL01", "walk-in")
    clock.advance(1)
    assert _status(cs) == ("PRERUN", "1")
    assert cs.runs[0]["external"] is True and cs.executed == []
