from cs_kit import status
from gc_agent.chemstation.poller import Watcher


def kinds(evs):
    return [e["kind"] for e in evs]


def test_first_read_is_not_a_transition(clock):
    w = Watcher(clock)
    assert w.observe(status("NOTREADY")) == []
    assert w.acq_since == clock()


def test_state_change_and_external_run(clock):
    w = Watcher(clock)
    w.observe(status("STANDBY"))
    clock.advance(5)
    evs = w.observe(status("PRERUN", 1, data_file="OLD"))
    assert kinds(evs) == ["state", "external-run"]
    assert evs[0]["from"] == "STANDBY" and evs[0]["to"] == "PRERUN" and evs[0]["at"] == clock()
    assert evs[1]["detail"] == "a run was started at the PC"
    assert w.acq_since == clock()
    clock.advance(40)
    assert kinds(w.observe(status("RUN", 1))) == ["state"]          # raised once per run
    clock.advance(600)
    assert kinds(w.observe(status("NOTREADY", 0))) == ["state"]
    assert kinds(w.observe(status("PRERUN", 1))) == ["state", "external-run"]


def test_the_runners_own_run_is_not_external(clock):
    w = Watcher(clock)
    w.observe(status("STANDBY"))
    assert kinds(w.observe(status("PRERUN", 1), owns_run=True)) == ["state"]
    assert kinds(w.observe(status("RUN", 1), owns_run=True)) == ["state"]


def test_agent_started_during_a_manual_run(clock):
    w = Watcher(clock)
    assert kinds(w.observe(status("RUN", 1))) == ["external-run"]


def test_error_and_break(clock):
    w = Watcher(clock)
    w.observe(status("RUN", 1), owns_run=True)
    evs = w.observe(status("ERROR", 0), owns_run=True)
    assert kinds(evs) == ["state", "error"] and evs[1]["detail"] == "ChemStation is in ERROR"
    assert kinds(w.observe(status("ERROR", 0))) == []
    w2 = Watcher(clock)
    assert kinds(w2.observe(status("BREAK", 0))) == ["error"]


def test_method_loaded_and_cs_closed(clock):
    w = Watcher(clock)
    w.observe(status(method="DIESEL.M"))
    assert kinds(w.observe(status(method="GASOLINE.M"))) == ["method-loaded"]
    assert kinds(w.observe(None)) == ["cs-closed"]
    assert w.observe(None) == []
    assert w.observe(status()) == []                                # reconnect: no transition


def test_hook_log_takes_over_method_and_close(clock):
    w = Watcher(clock)
    w.emit_method_and_close = False
    w.observe(status(method="DIESEL.M"))
    assert w.observe(status(method="GASOLINE.M")) == []
    assert w.observe(None) == []


def test_stuck_idle_not_ready_once(clock):
    w = Watcher(clock)
    w.observe(status("NOTREADY"), stuck_minutes=10)
    clock.advance(599)
    assert w.observe(status("NOTREADY"), stuck_minutes=10) == []
    clock.advance(1)
    evs = w.observe(status("NOTREADY"), stuck_minutes=10)
    assert kinds(evs) == ["stuck"] and evs[0]["detail"] == "idle and not ready (NOTREADY) for 10 min"
    clock.advance(600)
    assert w.observe(status("NOTREADY"), stuck_minutes=10) == []
    w.observe(status("STANDBY"))
    w.observe(status("NOTREADY"), stuck_minutes=10)
    clock.advance(600)
    assert kinds(w.observe(status("NOTREADY"), stuck_minutes=10)) == ["stuck"]


def test_not_ready_while_holding_a_go_is_the_runners_business(clock):
    w = Watcher(clock)
    w.observe(status("NOTREADY"), holds_go=True)
    clock.advance(3600)
    assert w.observe(status("NOTREADY"), holds_go=True) == []


def test_cp_busy_stuck_and_busy_for(clock):
    w = Watcher(clock)
    w.observe(status(cp="BUSY"), stuck_minutes=2)
    clock.advance(61)
    assert w.busy_for() == 61
    w.observe(status(cp="BUSY"), stuck_minutes=2)
    clock.advance(60)
    evs = w.observe(status(cp="BUSY"), stuck_minutes=2)
    assert kinds(evs) == ["stuck"] and "command processor" in evs[0]["detail"]
    w.observe(status(cp="READY"))
    assert w.busy_for() == 0
