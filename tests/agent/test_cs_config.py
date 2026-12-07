import json

import pytest

from gc_agent import config

HUB = {"enabled": True, "instrument": 2, "dde_service": "HPCORE2"}


def _good(tmp_path, **kw):
    d = {"hub_url": "http://h:5560", "token": "t", "watch_dir": str(tmp_path)}
    d.update(kw)
    return d


def _file(tmp_path, **kw):
    p = tmp_path / "agent.json"
    p.write_text(json.dumps(_good(tmp_path, **kw)), encoding="utf-8")
    return p


def test_defaults():
    assert config.CS_DEFAULTS == {"enabled": False, "instrument": 1, "dde_service": None,
                                  "control_enabled": False, "poll_seconds": 5,
                                  "log_enabled": False,            # v9.1
                                  "macro_mode": "cp", "macro_cp_guard": True,   # v9.5
                                  "macro_cmd_encoding": "utf-16-le",            # GC-2
                                  "macro_install_allowed": False}               # review


def test_validate_fills_and_merges_the_block(tmp_path):
    assert config.validate(_good(tmp_path))["chemstation"] == config.CS_DEFAULTS
    cfg = config.validate(_good(tmp_path, chemstation={"enabled": True, "extra": 1}))
    assert cfg["chemstation"] == dict(config.CS_DEFAULTS, enabled=True, extra=1)
    a = config.validate(_good(tmp_path))
    a["chemstation"]["enabled"] = True
    assert config.CS_DEFAULTS["enabled"] is False                  # never shared


@pytest.mark.parametrize("key,value", [("enabled", "yes"), ("control_enabled", 1),
                                       ("instrument", 0), ("instrument", 9),
                                       ("instrument", True), ("dde_service", "bad|x"),
                                       ("dde_service", ""), ("poll_seconds", 0),
                                       ("poll_seconds", 61), ("poll_seconds", "5")])
def test_a_bad_block_never_fails_validate(tmp_path, key, value):
    cfg = config.validate(_good(tmp_path, chemstation={key: value}))
    with pytest.raises(config.ConfigError) as ei:
        config.chemstation(cfg)
    assert "chemstation." + key in str(ei.value)


def test_a_block_that_is_not_an_object(tmp_path):
    cfg = config.validate(_good(tmp_path, chemstation=[1]))
    with pytest.raises(config.ConfigError):
        config.chemstation(cfg)


def test_apply_cs_config_writes_three_keys_only(tmp_path):
    """... and v9.1's log_enabled (false when the hub doesn't send it)."""
    p = _file(tmp_path, chemstation={"control_enabled": True, "poll_seconds": 3}, paused=True)
    assert config.apply_cs_config(p, dict(HUB, control_enabled=False, stuck_minutes=12)) is True
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["chemstation"] == {"enabled": True, "instrument": 2, "dde_service": "HPCORE2",
                                  "control_enabled": True, "poll_seconds": 3,
                                  "log_enabled": False, "macro_mode": "cp", "macro_cp_guard": True,
                                  "macro_cmd_encoding": "utf-16-le", "macro_install_allowed": False}
    assert raw["paused"] is True and raw["token"] == "t"
    assert config.apply_cs_config(p, HUB) is False


@pytest.mark.parametrize("bad", [None, [], {"enabled": True, "instrument": 1},
                                 dict(HUB, instrument=9), dict(HUB, dde_service="a|b"),
                                 dict(HUB, enabled="yes"), dict(HUB, instrument="2")])
def test_apply_cs_config_refuses_bad_values_and_leaves_the_file(tmp_path, bad):
    p = _file(tmp_path)
    before = p.read_bytes()
    with pytest.raises(config.ConfigError):
        config.apply_cs_config(p, bad)
    assert p.read_bytes() == before


def test_set_chemstation_key(tmp_path):
    p = _file(tmp_path)
    config.set_chemstation_key(p, "control_enabled", True)
    assert json.loads(p.read_text())["chemstation"]["control_enabled"] is True
    with pytest.raises(config.ConfigError):
        config.set_chemstation_key(p, "something", True)


def test_v95_macro_settings_from_the_hub_with_safe_defaults(tmp_path):
    """Spec §28: the settings phase 0 decides; an older hub sends none."""
    from gc_agent import config as c
    p = tmp_path / "agent.json"
    c.save(p, {"hub_url": "https://h", "token": "t", "watch_dir": str(tmp_path)})
    c.apply_cs_config(p, {"enabled": False, "instrument": 1, "dde_service": None})
    cs = c.chemstation(c.read_raw(p))
    assert (cs["macro_mode"], cs["macro_cp_guard"]) == ("cp", True)
    c.apply_cs_config(p, {"enabled": False, "instrument": 1, "dde_service": None,
                          "macro_mode": "direct", "macro_cp_guard": False})
    cs = c.chemstation(c.read_raw(p))
    assert (cs["macro_mode"], cs["macro_cp_guard"]) == ("direct", False)
    import pytest
    for bad in ({"macro_mode": "typed"}, {"macro_cp_guard": "yes"}):
        with pytest.raises(c.ConfigError):
            c.apply_cs_config(p, dict({"enabled": False, "instrument": 1, "dde_service": None},
                                      **bad))


def test_v95_command_file_encoding_from_the_hub(tmp_path):
    """Phase 0 on GC-2: ChemStation writes UTF-16 LE; whether its Input # reads
    ANSI isn't known, so the agent writes UTF-16 LE unless the hub says ansi."""
    import pytest
    from gc_agent import config as c
    p = tmp_path / "agent.json"
    c.save(p, {"hub_url": "https://h", "token": "t", "watch_dir": str(tmp_path)})
    c.apply_cs_config(p, {"enabled": False, "instrument": 1, "dde_service": None})
    assert c.chemstation(c.read_raw(p))["macro_cmd_encoding"] == "utf-16-le"
    c.apply_cs_config(p, {"enabled": False, "instrument": 1, "dde_service": None,
                          "macro_cmd_encoding": "ansi"})
    assert c.chemstation(c.read_raw(p))["macro_cmd_encoding"] == "ansi"
    with pytest.raises(c.ConfigError):
        c.apply_cs_config(p, {"enabled": False, "instrument": 1, "dde_service": None,
                              "macro_cmd_encoding": "utf-8"})
