"""v9.1 (spec §24 "Settings and rollback"): agent.json chemstation.log_enabled
comes from the hub's cs_config.log_enabled. enabled/dde_service stay as
v9.0.1 left them (the core's lock writes them off); control_enabled is the
PC's own."""
from __future__ import annotations

import json

import pytest

from gc_agent import config

HUB = {"enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10}


def _file(tmp_path, cs=None):
    p = tmp_path / "agent.json"
    raw = {"hub_url": "https://gc.example", "token": "t", "watch_dir": ""}
    if cs is not None:
        raw["chemstation"] = cs
    p.write_text(json.dumps(raw), encoding="utf-8")
    return p


def _cs(p):
    return json.loads(p.read_text(encoding="utf-8"))["chemstation"]


def test_log_enabled_is_off_by_default(tmp_path):
    assert config.CS_DEFAULTS["log_enabled"] is False
    assert config.chemstation(config.load(_file(tmp_path)))["log_enabled"] is False


def test_log_enabled_must_be_true_or_false(tmp_path):
    with pytest.raises(config.ConfigError, match="chemstation.log_enabled"):
        config.chemstation(config.load(_file(tmp_path, {"log_enabled": "yes"})))


def test_the_hub_turns_log_reading_on_and_off(tmp_path):
    p = _file(tmp_path, {"control_enabled": True})
    assert config.apply_cs_config(p, dict(HUB, log_enabled=True)) is True
    cs = _cs(p)
    assert cs["log_enabled"] is True and cs["enabled"] is False and cs["dde_service"] is None
    assert cs["control_enabled"] is True                     # the PC's own, untouched
    assert config.apply_cs_config(p, dict(HUB, log_enabled=True)) is False     # unchanged
    assert config.apply_cs_config(p, dict(HUB, log_enabled=False)) is True
    assert _cs(p)["log_enabled"] is False


def test_a_hub_without_log_enabled_turns_it_off(tmp_path):
    """A rollback to v9.0.x: its cs_config has no log_enabled."""
    p = _file(tmp_path, {"log_enabled": True})
    assert config.apply_cs_config(p, HUB) is True
    assert _cs(p)["log_enabled"] is False


@pytest.mark.parametrize("bad", ["true", 1, None])
def test_a_bad_log_enabled_is_refused_and_nothing_written(tmp_path, bad):
    p = _file(tmp_path, {"log_enabled": True})
    before = p.read_bytes()
    with pytest.raises(config.ConfigError):
        config.apply_cs_config(p, dict(HUB, log_enabled=bad))
    assert p.read_bytes() == before


def test_the_lock_keeps_log_enabled(tmp_path):
    p = _file(tmp_path, {"enabled": True, "dde_service": "HPCORE", "log_enabled": True})
    assert config.lock_chemstation(p) is True
    cs = _cs(p)
    assert (cs["enabled"], cs["dde_service"], cs["log_enabled"]) == (False, None, True)
