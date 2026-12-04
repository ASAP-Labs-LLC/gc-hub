import pytest

from gc_agent import config, settings_ui, tray
from gc_agent.chemstation import rules

LOCKED_LABEL = "Remote control: locked (not available yet)"


@pytest.mark.parametrize("state,colour", [
    ("idle", "green"), ("sending", "green"), ("hub-unreachable", "amber"),
    ("auth-error", "red"), ("config-error", "red"), ("paused", "grey"),
])
def test_tray_colour(state, colour):
    assert tray.tray_colour(state) == colour
    assert len(tray.COLOURS[colour]) == 3


def test_status_lines():
    snap = {"version": "v2.3.0", "state": "sending", "queued": 4, "rejected": 1,
            "last_sent": "S1.CDF", "mirror_seq": 17, "last_error": None,
            "hub_url": "http://h", "log": "/x/agent.log", "paused": False}
    lines = tray.status_lines(snap)
    text = "\n".join(lines)
    for part in ("v2.3.0", "sending", "Queued: 4", "Rejected: 1", "Last sent: S1.CDF",
                 "Mirror seq: 17"):
        assert part in text
    snap["last_sent"], snap["last_error"] = None, "HTTP 401: bad token"
    text = "\n".join(tray.status_lines(snap))
    assert "Last sent: -" in text and "HTTP 401: bad token" in text


def test_menu_labels_follow_pause_state():
    assert tray.pause_label({"paused": False}) == "Pause"
    assert tray.pause_label({"paused": True}) == "Resume"


def test_icon_image_when_pillow_present():
    pytest.importorskip("PIL")
    img = tray.make_image("amber")
    assert img.size == (64, 64)
    assert img.getpixel((32, 32))[:3] == tray.COLOURS["amber"]


def _cfg():
    return config.validate({"hub_url": "http://h:5560", "token": "old", "watch_dir": "C:/w"})


def test_apply_settings_blank_token_keeps_old():
    new = settings_ui.apply_settings(_cfg(), {
        "hub_url": "http://h2:5560", "token": "", "watch_dir": "C:/w2", "include_subdirs": False,
        "poll_seconds": "7", "stable_seconds": "45", "results_mirror_path": ""})
    assert new["token"] == "old" and new["hub_url"] == "http://h2:5560"
    assert new["poll_seconds"] == 7 and new["stable_seconds"] == 45
    assert new["include_subdirs"] is False


def test_apply_settings_normalises_watch_dir():
    import os
    new = settings_ui.apply_settings(_cfg(), {"watch_dir": "C:/w/sub/../x/"})
    assert new["watch_dir"] == os.path.normpath("C:/w/x")


def test_apply_settings_new_token_and_validation():
    new = settings_ui.apply_settings(_cfg(), {"token": " new "})
    assert new["token"] == "new"
    with pytest.raises(config.ConfigError):
        settings_ui.apply_settings(_cfg(), {"poll_seconds": "soon"})
    with pytest.raises(config.ConfigError):
        settings_ui.apply_settings(_cfg(), {"hub_url": "ftp://x"})


# ── v9.3 (spec §26): "Allow remote control" while remote control is locked ──
# Ryan, 2026-12-04: "turn on remote control isn't showing". While locked
# (chemstation.rules.BRIDGE_LOCKED, the snapshot's remote_control_locked) the
# item is always shown, greyed out, unchecked, and a click does nothing.

@pytest.mark.parametrize("snap", [
    {"remote_control_locked": True},
    {"remote_control_locked": True, "chemstation_enabled": False, "control_enabled": False},
    {"remote_control_locked": True, "chemstation_enabled": True, "control_enabled": True},
    {"remote_control_locked": True, "log_enabled": True, "control_enabled": True},
])
def test_while_locked_the_item_is_shown_greyed_out(snap):
    assert tray.remote_control_label(snap) == LOCKED_LABEL
    assert tray.remote_control_visible(snap) is True
    assert tray.remote_control_enabled(snap) is False
    assert tray.remote_control_checked(snap) is False
    assert tray.remote_control_action(snap) is None              # a click sends nothing


def test_once_unlocked_it_is_the_old_item():
    off = {"remote_control_locked": False, "chemstation_enabled": False, "control_enabled": True}
    assert tray.remote_control_label(off) == "Allow remote control"
    assert tray.remote_control_visible(off) is False              # only while the bridge is on
    on = dict(off, chemstation_enabled=True)
    assert tray.remote_control_visible(on) is True and tray.remote_control_enabled(on) is True
    assert tray.remote_control_checked(on) is True
    assert tray.remote_control_action(on) == "deny-remote-control"
    on["control_enabled"] = False
    assert tray.remote_control_checked(on) is False
    assert tray.remote_control_action(on) == "allow-remote-control"


def test_without_the_key_the_lock_is_read_at_call_time(monkeypatch):
    snap = {"chemstation_enabled": True, "control_enabled": False}
    assert rules.BRIDGE_LOCKED is True                            # as shipped
    assert tray.remote_control_locked(snap) is True
    assert tray.remote_control_label(snap) == LOCKED_LABEL
    assert tray.remote_control_enabled(snap) is False and tray.remote_control_action(snap) is None
    monkeypatch.setattr(rules, "BRIDGE_LOCKED", False)
    assert tray.remote_control_locked(snap) is False
    assert tray.remote_control_label(snap) == "Allow remote control"
    assert tray.remote_control_enabled(snap) is True
    assert tray.remote_control_action(snap) == "allow-remote-control"


def test_the_key_wins_over_the_module(bridge_unlocked):
    assert tray.remote_control_locked({"remote_control_locked": True}) is True
    assert tray.remote_control_locked({"remote_control_locked": False}) is False
