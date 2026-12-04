"""dde.py imports anywhere (Windows-only ctypes is lazy); on Windows a
DdeTransport with no server fails cleanly with DdeNoServer.

v9.0.1: the transport's own tests lift the bridge lock (the conftest's
bridge_unlocked); while locked it refuses first, on every platform (below,
and test_cs_lock.py). The two that open a real DDE instance skip on a PC
with ChemStation unless GC_ALLOW_DDE_TESTS=1 (real_pc: a DdeConnect
broadcasts to every window, ChemStation's included)."""
import os
import sys
import threading

import pytest

import real_pc
from gc_agent.chemstation import dde
from gc_agent.chemstation.transport import DdeError, DdeNoServer, Transport


def test_imports_anywhere_and_is_a_transport():
    assert issubclass(dde.DdeTransport, Transport)
    assert dde.XTYP_REQUEST == 0x20B0 and dde.XTYP_EXECUTE == 0x4050
    assert dde.CF_TEXT == 1 and dde.EXECUTE_ENCODING == "utf-16-le"
    assert dde.errname(0x400A) == "DMLERR_NO_CONV_ESTABLISHED (0x400a)"


@pytest.mark.skipif(sys.platform == "win32", reason="the non-Windows behaviour")
def test_off_windows_a_transport_is_a_dde_error(bridge_unlocked):
    with pytest.raises(DdeError) as exc:
        dde.DdeTransport("HPCORE")
    assert str(exc.value) == "DDE needs Windows"


def test_while_locked_the_transport_refuses_first_on_every_platform(monkeypatch):
    from gc_agent.chemstation import rules
    monkeypatch.setattr(rules, "BRIDGE_LOCKED", True)
    with pytest.raises(DdeError) as exc:
        dde.DdeTransport("HPCORE")
    assert str(exc.value) == rules.BRIDGE_LOCKED_TEXT


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows DDEML")
@pytest.mark.skipif(real_pc.SKIP_REAL_DDE, reason=real_pc.DDE_SKIP_REASON)
def test_no_server_is_a_clean_dde_no_server(bridge_unlocked):
    t = dde.DdeTransport("GCHUB_NO_SUCH_SERVICE_%d" % os.getpid())
    try:
        with pytest.raises(DdeNoServer):
            t.request("SYSTEM", "Status")
        with pytest.raises(DdeNoServer):
            t.execute("CPNOWAIT", '_SAMPLE$ = "x"', False, 2)
    finally:
        t.close()
    t.close()
    with pytest.raises(DdeError):
        t.request("SYSTEM", "Status")


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows DDEML")
@pytest.mark.skipif(real_pc.SKIP_REAL_DDE, reason=real_pc.DDE_SKIP_REASON)
def test_another_thread_is_refused(bridge_unlocked):
    t = dde.DdeTransport("GCHUB_NO_SUCH_SERVICE_%d" % os.getpid())
    errors = []

    def other():
        try:
            t.request("SYSTEM", "Status")
        except DdeError as exc:
            errors.append(exc)

    th = threading.Thread(target=other)
    th.start()
    th.join()
    t.close()
    assert errors and "thread" in str(errors[0])


# ── review fix 9: execute data is UTF-16-LE with a double NUL ─────────────
def test_execute_data_is_utf16le_with_a_double_nul():
    assert dde.EXECUTE_ENCODING == "utf-16-le"
    assert dde.execute_data("AB") == b"A\x00B\x00\x00\x00"
    cmd = 'RunMethod _DataPath$,, "GC2_R000417"'
    assert dde.execute_data(cmd) == cmd.encode("utf-16-le") + b"\x00\x00"
