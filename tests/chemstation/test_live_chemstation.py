"""Master §6 Live and §7: sequence/qc events name their instrument, /api/live
carries chemstation (memory only), the agent prefix is open, and app.py
registers lane H's Blueprints (checked by source: never import app)."""
from __future__ import annotations

from pathlib import Path

import pytest

import live

ROOT = Path(__file__).resolve().parent.parent.parent


def test_sequence_and_qc_events_name_the_instrument():
    b = live.Bus(boot_id="b")
    c = b.cursor()
    b.publish("sequence", {"instrument_id": "gc2"})
    b.publish("qc", {"instrument_id": "gc1"})
    out = b.since(c)
    assert out["instruments"] == ["gc1", "gc2"] and set(out["kinds"]) == {"sequence", "qc"}


def test_poll_carries_chemstation():
    out = live.poll(None, bus=live.Bus(), chemstation=lambda: {"gc2": {"state": "RUN"}})
    assert out["chemstation"] == {"gc2": {"state": "RUN"}}
    assert live.poll(None, bus=live.Bus(), chemstation=lambda: 1 / 0)["chemstation"] == {}
    assert live.poll(None, bus=live.Bus())["chemstation"] == {}


def test_the_agent_prefix_is_open():
    pytest.importorskip("flask")
    import web_auth
    for path in ("/api/agent/chemstation/events", "/api/agent/chemstation/sequences/12/next",
                 "/api/agent/chemstation/control/<request_id>"):
        assert web_auth.route_class(path) == "open"
    for path in ("/api/agent/chemstationx", "/api/agent/chemstation",
                 "/api/instruments/gc2/chemstation", "/api/admin/sequences/1/pause"):
        assert web_auth.route_class(path) == "session"


def test_app_wires_lane_h():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "app.register_blueprint(chemstation_api.bp)" in src
    assert "app.register_blueprint(sequences_api.bp)" in src
    assert "chemstation=cs_status.live_summary" in src
    assert "_NON_ACTIVITY_PREFIXES = (\"/static/\", web_auth.AGENT_CS_PREFIX)" in src
    assert "path.startswith(_NON_ACTIVITY_PREFIXES)" in src
