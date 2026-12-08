"""v9.5.2: "Abort waits for the autosampler" is a per-GC setting (default 60 s,
20 to 600), sent to the agent in cs_config."""
from __future__ import annotations

import pytest

import cs_settings


def test_the_default_and_its_bounds():
    assert cs_settings.DEFAULTS["abort_wait_s"] == 60
    assert cs_settings.clean({"abort_wait_s": 90}, base={})["abort_wait_s"] == 90
    for bad in (19, 601, 60.5, "60", True):
        with pytest.raises(cs_settings.CsSettingsError) as exc:
            cs_settings.clean({"abort_wait_s": bad}, base={})
        assert str(exc.value).startswith("abort_wait_s:")


def test_the_agent_gets_it(cshub):     # noqa: F811
    import cs_status
    cshub.save_settings("gc2", abort_wait_s=45)
    assert cs_status.heartbeat_answer("gc2", db=cshub.db)["cs_config"]["abort_wait_s"] == 45


from lane_h_helpers import cshub  # noqa: E402,F401
