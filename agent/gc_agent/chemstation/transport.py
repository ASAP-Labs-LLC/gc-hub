"""The Transport interface the bridge talks to (spec §4). The real one is
``dde.DdeTransport`` (Windows); tests use ``tests/fakes/fake_chemstation.py``.

``request(topic, item) -> str`` reads one item; ``execute(topic, command,
wait, timeout_s) -> None`` runs one command: ``(CPWAIT, wait=True)`` returns
when ChemStation finished it, ``(CPNOWAIT, wait=False)`` when it was queued.
Only ``ops._send`` calls ``execute``."""
from __future__ import annotations

TOPIC_SYSTEM = "SYSTEM"
TOPIC_CPWAIT = "CPWAIT"
TOPIC_CPNOWAIT = "CPNOWAIT"
TOPICS = (TOPIC_SYSTEM, TOPIC_CPWAIT, TOPIC_CPNOWAIT)
EXECUTE_MODES = ((TOPIC_CPWAIT, True), (TOPIC_CPNOWAIT, False))
MAX_COMMAND = 255
MAX_TIMEOUT_S = 120


class DdeError(Exception):
    """A DDE call failed: the conversation broke or the server refused it."""


class DdeTimeout(DdeError):
    """A DDE transaction did not finish within its timeout."""


class DdeNoServer(DdeError):
    """No DDE server answered for this service and topic (ChemStation closed)."""


def check_request(topic, item):
    if topic not in TOPICS:
        raise ValueError("unknown DDE topic %r" % (topic,))
    if not isinstance(item, str) or not item or len(item) > 64:
        raise ValueError("bad DDE item %r" % (item,))


def check_execute(topic, command, wait, timeout_s):
    if not isinstance(wait, bool) or (topic, wait) not in EXECUTE_MODES:
        raise ValueError("execute needs (CPWAIT, wait=True) or (CPNOWAIT, wait=False), got (%r, %r)"
                         % (topic, wait))
    if (not isinstance(command, str) or not command or len(command) > MAX_COMMAND
            or any(c in command for c in "\r\n\0")):
        raise ValueError("bad command %r" % (command,))
    if (not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool)
            or not 0 < timeout_s <= MAX_TIMEOUT_S):
        raise ValueError("bad timeout %r" % (timeout_s,))


class Transport:
    """One connection to ChemStation's DDE server, used by one thread."""

    def request(self, topic, item):
        raise NotImplementedError

    def execute(self, topic, command, wait, timeout_s):
        raise NotImplementedError

    def close(self):
        """Release the connection. Safe to call twice."""
