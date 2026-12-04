import importlib.util
import subprocess
import sys
import zipfile
from pathlib import Path

from gc_agent import updater

REPO = Path(__file__).resolve().parents[2]
CS_FILES = ["gc_agent/chemstation/%s.py" % m for m in
            ("__init__", "rules", "transport", "dde", "poller", "probe", "ops", "outbox",
             "runner", "executor", "bridge", "control", "corelog", "logrules", "logbridge")]
MACRO = "gc_agent/chemstation/hooks/asap_hooks.mac"


def _builder():
    spec = importlib.util.spec_from_file_location("bp_cs", str(REPO / "agent" / "build_package.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_real_package_ships_the_bridge_and_the_macro(tmp_path):
    out = tmp_path / "agent.zip"
    _builder().build(REPO / "agent", "v9.0.0", out)
    names = set(zipfile.ZipFile(str(out)).namelist())
    for n in CS_FILES + [MACRO]:
        assert n in names, n
    assert zipfile.ZipFile(str(out)).read(MACRO).startswith(b"! ASAP Labs GC agent")


def test_only_py_and_mac_files(tmp_path):
    src = tmp_path / "src"
    hooks = src / "gc_agent" / "chemstation" / "hooks"
    hooks.mkdir(parents=True)
    (src / "gc_agent" / "__init__.py").write_text("", encoding="utf-8")
    (src / "gc_agent" / "chemstation" / "__init__.py").write_text("", encoding="utf-8")
    (hooks / "x.mac").write_text("! m\n", encoding="ascii")
    (hooks / "notes.txt").write_text("no", encoding="ascii")
    (src / "agent_main.py").write_text("", encoding="utf-8")
    (src / "requirements-agent.txt").write_text("", encoding="utf-8")
    out = tmp_path / "a.zip"
    _builder().build(src, "v1.0.0", out)
    assert sorted(zipfile.ZipFile(str(out)).namelist()) == [
        "VERSION", "agent_main.py", "gc_agent/__init__.py", "gc_agent/chemstation/__init__.py",
        "gc_agent/chemstation/hooks/x.mac", "requirements-agent.txt"]


def test_the_update_smoke_test_imports_the_bridge(tmp_path):
    out = tmp_path / "agent.zip"
    _builder().build(REPO / "agent", "v9.0.0", out)
    dest = tmp_path / "v9"
    updater.safe_extract(out.read_bytes(), dest)
    r = subprocess.run([sys.executable, "-c", updater.SMOKE_IMPORTS
                        + "; import gc_agent.chemstation.bridge, gc_agent.chemstation.probe"],
                       cwd=str(dest), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
