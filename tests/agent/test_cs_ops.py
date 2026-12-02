import logging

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
    ops._send(cs, "CPNOWAIT", '_SAMPLE$ = "40329"', False, 10)
    assert cs.executed == [("CPNOWAIT", '_SAMPLE$ = "40329"', False, 10)]
    assert 'DDE execute CPNOWAIT: _SAMPLE$ = "40329"' in caplog.text


def test_send_logs_and_reraises_dde_errors(cs, caplog):
    cs.dde_fault = "error"
    with pytest.raises(DdeError):
        ops._send(cs, "CPNOWAIT", '_SAMPLE$ = "40329"', False, 10)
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
