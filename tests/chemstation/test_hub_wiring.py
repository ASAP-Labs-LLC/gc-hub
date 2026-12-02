"""hub.start runs the ChemStation ticker and the alert Sender beside
Maintenance, chains qc_check.on_final into the Worker's on_final hook (a
failing judge never breaks the hook), and HubRuntime.stop stops both."""
from __future__ import annotations

import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent
for _p in (TESTS.parent, TESTS, TESTS / "pipeline", TESTS / "golden"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from pipeline_helpers import hub as h  # noqa: E402,F401

import hub  # noqa: E402
import qc_check  # noqa: E402


def _start(h, **kw):
    return hub.start(h.conf, data_dir=h.data, notifier=None, conf_fn=lambda: h.conf,
                     maintenance=False, **kw)


def test_the_threads_and_the_qc_hook(h, monkeypatch):
    judged, app_hook = [], []
    monkeypatch.setattr(qc_check, "on_final", lambda sid, db=None, now=None: judged.append(sid))
    rt = _start(h, on_final=app_hook.append)
    try:
        assert rt.cs_ticker.is_alive() and rt.alert_sender.is_alive()
        rt.worker.on_final(123)
        assert judged == [123] and app_hook == [123]
    finally:
        rt.stop(timeout=5)
    assert not rt.cs_ticker.is_alive() and not rt.alert_sender.is_alive()


def test_a_failing_judge_never_breaks_the_hook(h, monkeypatch):
    app_hook = []

    def boom(*a, **k):
        raise RuntimeError("judge failed")
    monkeypatch.setattr(qc_check, "on_final", boom)
    rt = _start(h, on_final=app_hook.append)
    try:
        rt.worker.on_final(7)
        assert app_hook == [7]
    finally:
        rt.stop(timeout=5)


def test_chemstation_off_starts_neither(h):
    rt = _start(h, chemstation=False)
    try:
        assert rt.cs_ticker is None and rt.alert_sender is None
    finally:
        rt.stop(timeout=5)
