"""``agent.json``: defaults, validation, load and atomic save (contract §1)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import util
from .chemstation import rules

DEFAULTS = {
    "hub_url": "",
    "lan_url": "",       # optional: tried only after a network/TLS error on hub_url
    "token": "",
    "watch_dir": "",
    "include_subdirs": True,
    "poll_seconds": 5,
    "stable_seconds": 30,
    "results_mirror_path": "",
    "paused": False,
    "python": "",
}

# spec §4 Config: all off by default. The hub may set enabled/instrument/
# dde_service (cs_config); only the person at the PC sets control_enabled.
# v9.1 (spec §24): log_enabled (read ChemStation's own log) is the hub's
# cs_config.log_enabled; a hub that doesn't send it (v9.0.x) means off.
# v9.5 (spec §28): the two settings phase 0 decides come from the hub too, with
# the safe defaults when it sends none: commands run in ChemStation's own
# processor ("cp"), the dialog guard (a no-op in CP first) is on, and command
# files are UTF-16 LE, as ChemStation writes its own (GC-2, phase 0).
CS_DEFAULTS = {"enabled": False, "instrument": 1, "dde_service": None,
               "control_enabled": False, "poll_seconds": 5, "log_enabled": False,
               "macro_mode": "cp", "macro_cp_guard": True, "macro_cmd_encoding": "utf-16-le",
               # stage-2 review: installing from the hub (and the tray's Install/Remove)
               # only where an admin allowed it for this GC
               "macro_install_allowed": False}
CS_FROM_HUB = ("enabled", "instrument", "dde_service")
CS_LOG_KEY = "log_enabled"
CS_MACRO_KEYS = ("macro_mode", "macro_cp_guard", "macro_cmd_encoding", "macro_install_allowed")
MACRO_MODES = ("cp", "direct")
MACRO_ENCODINGS = ("utf-16-le", "ansi")


class ConfigError(Exception):
    pass


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate(raw):
    """Return a copy of *raw* with defaults filled; raise ConfigError naming
    every bad field. Unknown keys are kept untouched."""
    if not isinstance(raw, dict):
        raise ConfigError("agent.json must hold a JSON object")
    cfg = dict(DEFAULTS)
    cfg.update(raw)
    bad = []
    url = cfg["hub_url"]
    if not isinstance(url, str) or not (url.startswith("http://") or url.startswith("https://")) \
            or len(url) <= len("http://"):
        bad.append("hub_url (must start with http:// or https://)")
    lan = cfg["lan_url"]
    if lan is None:
        lan = cfg["lan_url"] = ""
    if not isinstance(lan, str) or (lan and (not lan.startswith(("http://", "https://"))
                                            or len(lan) <= len("http://"))):
        bad.append("lan_url (must be empty or start with http:// or https://)")
    if not isinstance(cfg["token"], str) or not cfg["token"].strip():
        bad.append("token (missing)")
    for key in ("watch_dir", "results_mirror_path", "python"):
        if not isinstance(cfg[key], str):
            bad.append("%s (must be text)" % key)
    for key in ("include_subdirs", "paused"):
        if not isinstance(cfg[key], bool):
            bad.append("%s (must be true or false)" % key)
    if not _is_num(cfg["poll_seconds"]) or cfg["poll_seconds"] <= 0:
        bad.append("poll_seconds (must be a number > 0)")
    if not _is_num(cfg["stable_seconds"]) or cfg["stable_seconds"] < 0:
        bad.append("stable_seconds (must be a number >= 0)")
    if bad:
        raise ConfigError("agent.json: bad " + "; ".join(bad))
    cfg["hub_url"] = cfg["hub_url"].rstrip("/")
    cfg["lan_url"] = cfg["lan_url"].strip().rstrip("/")
    cfg["token"] = cfg["token"].strip()
    if cfg["watch_dir"].strip():
        cfg["watch_dir"] = os.path.normpath(cfg["watch_dir"].strip())
    cs = cfg.get("chemstation")
    if cs is None:
        cfg["chemstation"] = dict(CS_DEFAULTS)
    elif isinstance(cs, dict):
        try:
            cfg["chemstation"] = chemstation(cfg)
        except ConfigError:
            pass        # kept as written: chemstation() names it and the bridge stays off
    return cfg


def read_raw(path):
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError("agent.json not found at %s" % path)
    except OSError as exc:
        raise ConfigError("cannot read %s: %s" % (path, exc))
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ConfigError("agent.json is not valid JSON: %s" % exc)


def load(path):
    return validate(read_raw(path))


def save(path, cfg):
    util.atomic_write_text(path, json.dumps(cfg, indent=2, sort_keys=True) + "\n")


def set_key(path, key, value):
    """Update one key in the file, keeping everything else as written."""
    raw = read_raw(path)
    raw[key] = value
    save(path, raw)


def chemstation(cfg):
    """The validated ``chemstation`` block of *cfg* (defaults filled; unknown
    keys kept). Raises ConfigError naming every bad field. A bad block never
    fails validate(): the agent keeps uploading and the bridge stays off."""
    raw = cfg.get("chemstation") if isinstance(cfg, dict) else None
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("agent.json: bad chemstation (must be an object)")
    cs = dict(CS_DEFAULTS)
    cs.update(raw)
    bad = []
    for key in ("enabled", "control_enabled", "log_enabled", "macro_cp_guard",
                "macro_install_allowed"):
        if not isinstance(cs[key], bool):
            bad.append("chemstation.%s (must be true or false)" % key)
    if cs["macro_mode"] not in MACRO_MODES:
        bad.append("chemstation.macro_mode (must be cp or direct)")
    if cs["macro_cmd_encoding"] not in MACRO_ENCODINGS:
        bad.append("chemstation.macro_cmd_encoding (must be utf-16-le or ansi)")
    if not rules.valid_instrument_number(cs["instrument"]):
        bad.append("chemstation.instrument (must be a whole number 1-8)")
    if not rules.valid_dde_service(cs["dde_service"]):
        bad.append("chemstation.dde_service (null, or up to 64 letters, digits, space, _ . -)")
    if not _is_num(cs["poll_seconds"]) or not 1 <= cs["poll_seconds"] <= 60:
        bad.append("chemstation.poll_seconds (must be a number 1-60)")
    if bad:
        raise ConfigError("agent.json: bad " + "; ".join(bad))
    return cs


def _same(a, b):
    return type(a) is type(b) and a == b


def apply_cs_config(path, cs_config):
    """Write the hub's cs_config into agent.json: enabled, instrument,
    dde_service and (v9.1) log_enabled, missing = false (never
    control_enabled or poll_seconds; other keys ignored). Raises ConfigError
    (file untouched) unless the first three are present and all are valid.
    Returns True when the file changed."""
    if not isinstance(cs_config, dict):
        raise ConfigError("cs_config must be an object")
    missing = [k for k in CS_FROM_HUB if k not in cs_config]
    if missing:
        raise ConfigError("cs_config lacks %s" % ", ".join(missing))
    new = {k: cs_config[k] for k in CS_FROM_HUB}
    new[CS_LOG_KEY] = cs_config.get(CS_LOG_KEY, False)
    for key in CS_MACRO_KEYS:            # v9.5: missing (an older hub) = the safe default
        new[key] = cs_config.get(key, CS_DEFAULTS[key])
    if new["macro_mode"] not in MACRO_MODES or not isinstance(new["macro_cp_guard"], bool) or \
            new["macro_cmd_encoding"] not in MACRO_ENCODINGS or \
            not isinstance(new["macro_install_allowed"], bool):
        raise ConfigError("cs_config has a bad macro setting: %r" % (
            {k: new[k] for k in CS_MACRO_KEYS},))
    if (not isinstance(new["enabled"], bool) or not rules.valid_instrument_number(new["instrument"])
            or not rules.valid_dde_service(new["dde_service"])
            or not isinstance(new[CS_LOG_KEY], bool)):
        raise ConfigError("cs_config has a bad value: %r" % (new,))
    raw = read_raw(path)
    cur = raw.get("chemstation")
    cur = dict(cur) if isinstance(cur, dict) else {}
    if all(k in cur and _same(cur[k], new[k]) for k in new) and set(CS_DEFAULTS) <= set(cur):
        return False
    merged = dict(CS_DEFAULTS)
    merged.update(cur)
    merged.update(new)
    raw["chemstation"] = merged
    save(path, raw)
    return True


def lock_chemstation(path):
    """v9.0.1's bridge lock, kept in agent.json: chemstation.enabled false and
    dde_service null in one atomic write (other keys kept), so an older agent
    started on this file (a launcher revert) starts with the bridge off.
    Returns True when the file changed."""
    raw = read_raw(path)
    cs = raw.get("chemstation")
    cs = dict(cs) if isinstance(cs, dict) else {}
    if cs.get("enabled", False) is False and cs.get("dde_service") is None:
        return False
    cs["enabled"] = False
    cs["dde_service"] = None
    raw["chemstation"] = cs
    save(path, raw)
    return True


def set_chemstation_key(path, key, value):
    """Set one chemstation key (the tray's Allow remote control), keeping the rest."""
    if key not in CS_DEFAULTS:
        raise ConfigError("unknown chemstation key %r" % (key,))
    raw = read_raw(path)
    cs = raw.get("chemstation")
    cs = dict(cs) if isinstance(cs, dict) else dict(CS_DEFAULTS)
    cs[key] = value
    raw["chemstation"] = cs
    save(path, raw)
