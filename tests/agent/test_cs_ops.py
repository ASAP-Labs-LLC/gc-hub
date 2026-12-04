import logging
import os

import pytest

from gc_agent.chemstation import ops
from gc_agent.chemstation.transport import DdeError

HOSTILE = ['X.M"; Print "x', "A.M\n", 'a"b', "a\nb", " x", "x" * 41, "../x", "a b;c",
           None, -5, True, ["A.M"]]


def test_builders_exact_strings(phase0_done):
    assert ops._cmd_load_method("DIESEL.M") == 'LoadMethod _MethPath$, "DIESEL.M"'
    assert ops._cmd_set_sample("40329") == '_SAMPLE$ = "40329"'
    assert ops._cmd_set_sample("Blank") == '_SAMPLE$ = "Blank"'
    assert ops._cmd_set_vial(13) == "TESTVIAL = 13"
    assert ops._cmd_run_method("GC2_R000417") == 'RunMethod _DataPath$,, "GC2_R000417"'
    assert ops._cmd_abort() == "TESTABORT"


@pytest.mark.parametrize("value", HOSTILE)
def test_builders_refuse_hostile_values(value, phase0_done):
    for build in (ops._cmd_load_method, ops._cmd_set_sample, ops._cmd_run_method,
                  ops._cmd_set_vial):
        with pytest.raises(ops.BadArgument):
            build(value)


@pytest.mark.parametrize("vial", [0, 151, -1, True, "3", 2.0, None])
def test_vial_bounds(vial, phase0_done):
    with pytest.raises(ops.BadArgument):
        ops._cmd_set_vial(vial)


def test_phase0_refuses_vial_and_abort():
    assert ops.VIAL_VARIABLE is None and ops.ABORT_COMMAND is None
    assert ops.PHASE0 == "not confirmed on this ChemStation yet (phase 0)"
    with pytest.raises(ops.Refused) as ei:
        ops._cmd_set_vial(3)
    assert ei.value.reason == ops.PHASE0
    with pytest.raises(ops.Refused):
        ops._cmd_abort()
    assert ops.supported("load-method") is True
    assert ops.supported("run-vial") is False and ops.supported("abort") is False
    assert ops.supported("run-macro") is False


def test_supported_after_phase0(phase0_done):
    assert ops.supported("run-vial") and ops.supported("abort")


@pytest.mark.parametrize("const", ['X"; Print', "1ABC", "A B", 7])
def test_a_bad_phase0_constant_is_refused(monkeypatch, const):
    monkeypatch.setattr(ops, "VIAL_VARIABLE", const)
    monkeypatch.setattr(ops, "ABORT_COMMAND", const if const != "A B" else 'A"')
    with pytest.raises(ops.Refused):
        ops._cmd_set_vial(3)
    with pytest.raises(ops.Refused):
        ops._cmd_abort()


def test_send_logs_every_command_and_calls_execute(cs, caplog):
    caplog.set_level(logging.INFO, logger="gc_agent.chemstation.ops")
    ops._send(cs, "CPNOWAIT", '_SAMPLE$ = "40329"', False, 10, True)
    assert cs.executed == [("CPNOWAIT", '_SAMPLE$ = "40329"', False, 10)]
    assert 'DDE execute CPNOWAIT: _SAMPLE$ = "40329"' in caplog.text


def test_send_logs_and_reraises_dde_errors(cs, caplog):
    cs.dde_fault = "error"
    with pytest.raises(DdeError):
        ops._send(cs, "CPNOWAIT", '_SAMPLE$ = "40329"', False, 10, True)
    assert "failed" in caplog.text


from cs_kit import status  # noqa: E402


@pytest.mark.parametrize("st,kw,verdict,why", [
    (status("STANDBY"), {}, "ready", "ready"),
    (status("NOTREADY"), {}, "wait", "not ready (NOTREADY)"),
    (status("PRERUN", 0), {}, "wait", "not ready (PRERUN)"),
    (status("STANDBY", cp="BUSY"), {"busy_for_s": 30}, "wait", "command processor is busy"),
    (status("STANDBY", cp="BUSY"), {"busy_for_s": 61}, "refuse", "busy for over 60 s"),
    (status("STANDBY", seq=1), {}, "refuse", "sequence is running"),
    (status("PRERUN", 1), {}, "refuse", "a method is running"),
    (status("RUN", 1), {}, "refuse", "a method is running"),
    (status("ERROR", 0), {}, "refuse", "ChemStation is in ERROR"),
    (status("BREAK", 0), {}, "refuse", "ChemStation is in BREAK"),
    (status("POSTRUN", 0), {}, "refuse", "ChemStation is in POSTRUN"),
    (status("STANDBY", inst="GC1"), {"expected_inst": "GC2"}, "refuse", "instrument is 'GC1'"),
    (status("STANDBY", inst=" gc2 "), {"expected_inst": "GC2"}, "ready", "ready"),
    (status("STANDBY", inst="GC 2"), {"expected_inst": " gc 2 "}, "ready", "ready"),
    (status("STANDBY", inst=None), {"expected_inst": "GC2"}, "refuse", "instrument is None"),
    (status("STANDBY", mon=None), {}, "refuse", "could not be read"),
])
def test_interlock_table(st, kw, verdict, why):
    v, reason = ops.interlock(st, consent=True, **kw)
    assert v == verdict and why in reason, (v, reason)


def test_consent_off_refuses_first():
    v, reason = ops.interlock(status("STANDBY"), consent=False)
    assert (v, reason) == ("refuse", ops.CONSENT_OFF)


from gc_agent.chemstation.poller import read_status  # noqa: E402
from gc_agent.chemstation.transport import Transport  # noqa: E402

RUN = dict(name="40329", vial=13, data_file="GC2_R000417", expected_inst="GC2")
LOAD_GAS = ("CPWAIT", 'LoadMethod _MethPath$, "GASOLINE.M"', True, 60)


class FailOn(Transport):
    """Delegates to the fake, but the n-th execute raises a DdeError."""

    def __init__(self, inner, n):
        self.inner, self.n, self.calls = inner, n, 0

    def request(self, topic, item):
        return self.inner.request(topic, item)

    def execute(self, topic, command, wait, timeout_s):
        self.calls += 1
        if self.calls == self.n:
            raise DdeError("boom")
        return self.inner.execute(topic, command, wait, timeout_s)


def test_load_method(cs):
    after = ops.load_method(cs, "GASOLINE.M", consent=True)
    assert after["method"] == "GASOLINE.M"
    assert cs.executed == [LOAD_GAS]


@pytest.mark.parametrize("setup,exc,why", [
    (lambda cs: None, ops.Refused, ops.CONSENT_OFF),
    (lambda cs: setattr(cs, "force", ("RUN", 1)), ops.Refused, "running"),
    (lambda cs: setattr(cs, "sequence_on", 1), ops.Refused, "running"),
    (lambda cs: setattr(cs, "force", ("ERROR", 0)), ops.Refused, "ERROR"),
])
def test_load_method_refusals_send_nothing(cs, setup, exc, why):
    setup(cs)
    consent = why != ops.CONSENT_OFF
    with pytest.raises(exc) as ei:
        ops.load_method(cs, "GASOLINE.M", consent=consent)
    assert why in ei.value.reason and cs.executed == []


def test_load_method_bad_name_sends_nothing(cs):
    with pytest.raises(ops.BadArgument):
        ops.load_method(cs, 'X.M"; Print "', consent=True)
    assert cs.executed == []


def test_load_method_checks_the_method_folder(cs, tmp_path):
    cs.meth_path = str(tmp_path)
    with pytest.raises(ops.Refused) as ei:
        ops.load_method(cs, "GASOLINE.M", consent=True)
    assert "is not in" in ei.value.reason and cs.executed == []
    (tmp_path / "GASOLINE.M").mkdir()
    ops.load_method(cs, "GASOLINE.M", consent=True)
    assert cs.executed == [LOAD_GAS]


def test_load_method_timeout_and_dde_error(cs):
    cs.load_seconds = 90
    with pytest.raises(ops.Failed) as ei:
        ops.load_method(cs, "GASOLINE.M", consent=True)
    assert "did not finish within 60 s" in ei.value.reason
    os.mkdir(os.path.join(cs.meth_path, "NOPE.M"))      # on disk, but ChemStation can't load it
    with pytest.raises(ops.Failed):
        ops.load_method(cs, "NOPE.M", consent=True)


def test_load_method_post_check(cs):
    reads = iter([status(), status(method="DIESEL.M")])
    with pytest.raises(ops.Failed) as ei:
        ops.load_method(cs, "GASOLINE.M", consent=True, read=lambda t: next(reads))
    assert "shows method DIESEL.M after loading GASOLINE.M" in ei.value.reason


def test_run_vial_sends_exactly_three_commands(cs, clock, phase0_done, caplog):
    caplog.set_level(logging.INFO, logger="gc_agent.chemstation.ops")
    ops.run_vial(cs, consent=True, **RUN)
    assert ops.SET_TIMEOUT_S == 30
    assert cs.executed == [("CPWAIT", '_SAMPLE$ = "40329"', True, 30),
                           ("CPWAIT", "TESTVIAL = 13", True, 30),
                           ("CPNOWAIT", 'RunMethod _DataPath$,, "GC2_R000417"', False, 10)]
    for cmd in ('_SAMPLE$ = "40329"', "TESTVIAL = 13", 'RunMethod _DataPath$,, "GC2_R000417"'):
        assert cmd in caplog.text
    clock.advance(1)
    assert ops.run_started(read_status(cs))
    assert (cs.runs[0]["sample"], cs.runs[0]["vial"]) == ("40329", 13)


def test_run_vial_phase0_refuses_before_anything(cs):
    with pytest.raises(ops.Refused) as ei:
        ops.run_vial(cs, consent=True, **RUN)
    assert ei.value.reason == ops.PHASE0 and cs.executed == [] and cs.requests == []


@pytest.mark.parametrize("over", [{"name": 'a"b'}, {"vial": 0}, {"data_file": "a b"},
                                  {"vial": 151}, {"name": None}])
def test_run_vial_bad_arguments_send_nothing(cs, phase0_done, over):
    kw = dict(RUN, **over)
    with pytest.raises(ops.BadArgument):
        ops.run_vial(cs, consent=True, **kw)
    assert cs.executed == []


@pytest.mark.parametrize("setup,kw,exc", [
    (lambda cs: None, {"consent": False}, ops.Refused),
    (lambda cs: setattr(cs, "force", ("NOTREADY", 0)), {}, ops.NotReady),
    (lambda cs: setattr(cs, "force", ("RUN", 1)), {}, ops.Refused),
    (lambda cs: setattr(cs, "sequence_on", 1), {}, ops.Refused),
    (lambda cs: setattr(cs, "inst_name", "GC1"), {}, ops.Refused),
    (lambda cs: setattr(cs, "force", ("ERROR", 0)), {}, ops.Refused),
    (lambda cs: cs.set_cp_busy(300), {"busy_for_s": 61}, ops.Refused),
    (lambda cs: cs.set_cp_busy(300), {"busy_for_s": 5}, ops.NotReady),
])
def test_run_vial_interlocks_send_nothing(cs, phase0_done, setup, kw, exc):
    kw = dict(kw)
    setup(cs)
    args = dict(RUN, consent=kw.pop("consent", True), **kw)
    with pytest.raises(exc):
        ops.run_vial(cs, **args)
    assert cs.executed == []


def test_run_vial_refuses_an_existing_data_file(cs, phase0_done, tmp_path):
    cs.data_path = str(tmp_path)
    (tmp_path / "GC2_R000417.D").mkdir()
    with pytest.raises(ops.Refused) as ei:
        ops.run_vial(cs, consent=True, **RUN)
    assert "already exists" in ei.value.reason and cs.executed == []


@pytest.mark.parametrize("n,why", [(1, "nothing was started"), (2, "nothing was started"),
                                   (3, "may have started")])
def test_run_vial_dde_failure(cs, phase0_done, n, why):
    t = FailOn(cs, n)
    with pytest.raises(ops.Failed) as ei:
        ops.run_vial(t, consent=True, **RUN)
    assert why in ei.value.reason


def test_post_checks():
    assert not ops.run_started(status("STANDBY")) and not ops.run_started(None)
    assert ops.run_started(status("PRERUN", 1)) and ops.run_started(status("NOTREADY", 1))
    assert ops.abort_done(status("STANDBY")) and ops.abort_done(status("NOTREADY"))
    assert not ops.abort_done(status("RUN", 1)) and not ops.abort_done(None)


def test_abort(cs, clock, phase0_done):
    ops.run_vial(cs, consent=True, **RUN)
    clock.advance(60)
    ops.abort(cs, consent=True)
    assert cs.executed[-1] == ("CPNOWAIT", "TESTABORT", False, 10)
    assert ops.abort_done(read_status(cs))


def test_abort_refusals(cs):
    with pytest.raises(ops.Refused) as ei:
        ops.abort(cs, consent=True)
    assert ei.value.reason == ops.PHASE0
    assert cs.executed == []


def test_abort_consent_off(cs, phase0_done):
    with pytest.raises(ops.Refused):
        ops.abort(cs, consent=False)
    assert cs.executed == []


# ── review fix 1: consent is checked right before every command ───────────
def test_send_checks_consent_right_before_executing(cs):
    with pytest.raises(ops.Refused) as ei:
        ops._send(cs, "CPNOWAIT", '_SAMPLE$ = "40329"', False, 10, lambda: False)
    assert ei.value.reason == ops.CONSENT_LOST and cs.executed == []


def test_run_vial_rechecks_consent_before_each_command(cs, phase0_done):
    answers = iter([True, True, False])      # up front, the sample name, then off before the vial
    with pytest.raises(ops.Refused) as ei:
        ops.run_vial(cs, consent=lambda: next(answers), **RUN)
    assert ei.value.reason == ops.CONSENT_LOST
    assert [c for _t, c, _w, _s in cs.executed] == ['_SAMPLE$ = "40329"']


# ── review fix 6: the sample name and vial are set with CPWAIT and read back ─
class Log(Transport):
    """Delegates to the fake and keeps one log of executes and reads."""

    def __init__(self, inner):
        self.inner, self.log = inner, []

    def request(self, topic, item):
        self.log.append(("read", item))
        return self.inner.request(topic, item)

    def execute(self, topic, command, wait, timeout_s):
        self.log.append(("exec", command))
        return self.inner.execute(topic, command, wait, timeout_s)


def test_run_vial_reads_the_sample_and_vial_back_before_the_run(cs, phase0_done):
    t = Log(cs)
    ops.run_vial(t, consent=True, **RUN)
    tail = t.log[t.log.index(("exec", '_SAMPLE$ = "40329"')):]
    assert tail == [("exec", '_SAMPLE$ = "40329"'), ("exec", "TESTVIAL = 13"),
                    ("read", "_SAMPLE$"), ("read", "TESTVIAL"),
                    ("exec", 'RunMethod _DataPath$,, "GC2_R000417"')]


@pytest.mark.parametrize("what,why", [("sample", "did not take the sample name"),
                                      ("vial", "did not take the vial")])
def test_run_vial_refuses_when_chemstation_did_not_take_it(cs, phase0_done, what, why):
    cs.ignore_sets = {what}
    with pytest.raises(ops.Refused) as ei:
        ops.run_vial(cs, consent=True, **RUN)
    assert ei.value.reason.startswith("ChemStation " + why)
    assert not any(c.startswith("RunMethod") for c in cs.executed_commands())
    assert cs.runs == []
