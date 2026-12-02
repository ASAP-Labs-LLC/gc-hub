import pytest

from gc_agent.chemstation import transport as tr


def test_error_hierarchy():
    assert issubclass(tr.DdeTimeout, tr.DdeError)
    assert issubclass(tr.DdeNoServer, tr.DdeError)
    assert tr.TOPICS == ("SYSTEM", "CPWAIT", "CPNOWAIT")


def test_base_transport_is_abstract_and_close_is_safe():
    t = tr.Transport()
    with pytest.raises(NotImplementedError):
        t.request("SYSTEM", "Status")
    with pytest.raises(NotImplementedError):
        t.execute("CPNOWAIT", "x", False, 5)
    t.close()
    t.close()


@pytest.mark.parametrize("topic,wait", [("CPWAIT", True), ("CPNOWAIT", False)])
def test_execute_modes_allowed(topic, wait):
    tr.check_execute(topic, 'LoadMethod _MethPath$, "A.M"', wait, 60)


@pytest.mark.parametrize("topic,wait", [("SYSTEM", True), ("SYSTEM", False), ("CPWAIT", False),
                                        ("CPNOWAIT", True), ("CPWAIT", 1), ("CPNOWAIT", 0),
                                        ("OTHER", False)])
def test_execute_modes_refused(topic, wait):
    with pytest.raises(ValueError):
        tr.check_execute(topic, "x", wait, 5)


@pytest.mark.parametrize("cmd", ["", "a\nb", "a\rb", "a\0b", "x" * 256, None, 5])
def test_execute_command_shape(cmd):
    with pytest.raises(ValueError):
        tr.check_execute("CPNOWAIT", cmd, False, 5)


@pytest.mark.parametrize("timeout", [0, -1, 121, True, "5", None])
def test_execute_timeout_bounds(timeout):
    with pytest.raises(ValueError):
        tr.check_execute("CPNOWAIT", "x", False, timeout)


def test_request_checks():
    tr.check_request("SYSTEM", "Status")
    tr.check_request("CPNOWAIT", "ACQSTATUS$")
    for topic, item in (("NOPE", "x"), ("SYSTEM", ""), ("SYSTEM", None), ("SYSTEM", "x" * 65)):
        with pytest.raises(ValueError):
            tr.check_request(topic, item)
