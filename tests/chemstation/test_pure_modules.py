"""Lane P's modules stay pure (master plan §3): stdlib only, no Flask, store,
SQLite or network, no clock reads and no file I/O, so the gate, the QC judge
and the rest are decided only by what their callers pass in."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MODULES = ("cs_rules", "cs_settings", "sequence_rules", "gate", "qc_gate", "eta",
           "alerts_text", "run_setup_rules")
ALLOWED_IMPORTS = {"__future__", "collections.abc", "copy", "csv", "dataclasses", "datetime",
                   "io", "json", "math", "re", "statistics", "typing",
                   "cs_rules", "cs_settings"}
CLOCK_ATTRS = {"now", "utcnow", "today", "time", "monotonic", "perf_counter", "time_ns"}
FORBIDDEN_CALLS = {"open", "print", "input", "exec", "eval", "compile", "__import__"}


@pytest.mark.parametrize("name", MODULES)
def test_module_is_pure(name):
    tree = ast.parse((REPO / f"{name}.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in ALLOWED_IMPORTS, (name, alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module in ALLOWED_IMPORTS, (name, node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                assert node.func.attr not in CLOCK_ATTRS, (name, node.func.attr)
            if isinstance(node.func, ast.Name):
                assert node.func.id not in FORBIDDEN_CALLS, (name, node.func.id)



@pytest.mark.parametrize("name", MODULES)
def test_module_imports_nothing_heavy(name):
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import " + name + "; "
            "bad = sorted({'flask', 'store', 'distill', 'numpy', 'sqlite3', 'urllib.request', "
            "'socket', 'threading'} & set(sys.modules)); print(','.join(bad))")
    out = subprocess.run([sys.executable, "-I", "-c", code, str(REPO)], capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == ""
