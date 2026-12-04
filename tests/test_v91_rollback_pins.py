"""v9.1 rollback pins (spec §24 "Settings and rollback").

v9.1 adds ``log_bridge`` to a GC's stored ``cs_settings`` and
``chemstation.log_enabled`` to the agent's ``agent.json`` / the hub's
``cs_config``. A rollback to v9.0.1 must ignore both, so it can never start
DDE: these tests run v9.0.1's own ``cs_settings.from_row`` and the agent's
``config`` (read with ``git show v9.0.1:<file>``, else the frozen copy in
``tests/fixtures/rollback_v9_0_1``, which must equal the tag when the tag is
here), each exec'd in isolation in a subprocess."""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FROZEN = ROOT / "tests" / "fixtures" / "rollback_v9_0_1"
FILES = {"cs_settings.py": "cs_settings.py", "cs_rules.py": "cs_rules.py",
         "agent/gc_agent/config.py": "agent/gc_agent/config.py",
         "agent/gc_agent/util.py": "agent/gc_agent/util.py",
         "agent/gc_agent/chemstation/rules.py": "agent/gc_agent/chemstation/rules.py"}


def _tagged(name):
    try:
        return subprocess.run(["git", "show", f"v9.0.1:{name}"], cwd=ROOT,
                              capture_output=True, check=True, timeout=30).stdout
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None


def _source(name):
    return _tagged(name) or (FROZEN / FILES[name]).read_bytes()


@pytest.fixture()
def old_tree(tmp_path):
    """v9.0.1's files in a folder of their own (nothing from this checkout)."""
    root = tmp_path / "v9_0_1"
    for name in FILES:
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(_source(name))
    for pkg in ("agent/gc_agent", "agent/gc_agent/chemstation"):
        (root / pkg / "__init__.py").write_text("", encoding="utf-8")
    return root


def _run(paths, body, args):
    script = ("import json, sys\n"
              f"sys.path[:0] = {[str(p) for p in paths]!r}\n"
              "ARGS = json.loads(sys.argv[1])\n" + textwrap.dedent(body))
    out = subprocess.run([sys.executable, "-I", "-c", script, json.dumps(args)],
                         capture_output=True, text=True, timeout=60, cwd=str(paths[0]))
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_frozen_copies_match_the_tag():
    for name, rel in FILES.items():
        tagged = _tagged(name)
        if tagged is None:
            pytest.skip("tag v9.0.1 is not available in this checkout")
        assert (FROZEN / rel).read_bytes() == tagged, name


def test_v9_0_1_from_row_ignores_log_bridge(old_tree):
    row = {"log_bridge": True, "bridge_enabled": False, "tray_size": 90, "qc_vial": 3, "cal_vial": 80,
           "stuck_minutes": 12, "dde_service": None}
    got = _run([old_tree], """
        import cs_settings, cs_rules
        assert cs_settings.__file__.startswith(sys.path[0]), cs_settings.__file__
        s = cs_settings.from_row(json.dumps(ARGS["row"]))
        base = cs_settings.clean({"cal_name": "CAL1"}, base=s)    # v9.0.1's next save
        print(json.dumps({"s": s, "saved": base, "locked": cs_rules.BRIDGE_LOCKED}))
    """, {"row": row})
    s = got["s"]
    assert "log_bridge" not in s and "log_bridge" not in got["saved"]
    assert s["bridge_enabled"] is False and s["dde_service"] is None
    assert (s["tray_size"], s["qc_vial"], s["stuck_minutes"]) == (90, 3, 12)    # kept, not defaults
    assert got["locked"] is True


def test_v9_0_1_agent_config_ignores_log_enabled(old_tree, tmp_path):
    cfg = {"hub_url": "https://gc.example", "token": "t", "watch_dir": "",
           "chemstation": {"enabled": False, "instrument": 1, "dde_service": None,
                           "control_enabled": False, "poll_seconds": 5, "log_enabled": True}}
    path = tmp_path / "agent.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    got = _run([old_tree / "agent"], """
        from gc_agent import config
        assert config.__file__.startswith(sys.path[0]), config.__file__
        p = ARGS["path"]
        cs = config.chemstation(config.load(p))
        hub = {"enabled": False, "instrument": 1, "dde_service": None, "stuck_minutes": 10,
               "log_enabled": True}
        changed = config.apply_cs_config(p, hub)
        after = json.loads(open(p, encoding="utf-8").read())["chemstation"]
        hub_on = dict(hub, log_enabled=False)
        config.apply_cs_config(p, hub_on)
        after_off = json.loads(open(p, encoding="utf-8").read())["chemstation"]
        print(json.dumps({"cs": cs, "changed": changed, "after": after, "after_off": after_off}))
    """, {"path": str(path)})
    assert got["cs"]["enabled"] is False          # the bridge stays off on v9.0.1
    assert got["changed"] is False                # log_enabled from the hub writes nothing
    assert got["after"]["enabled"] is False and got["after"]["dde_service"] is None
    # v9.0.1 neither reads nor rewrites log_enabled: it keeps whatever v9.1 wrote
    assert got["after"]["log_enabled"] is True and got["after_off"]["log_enabled"] is True
