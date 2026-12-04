"""Review (v9.3): http-ece is vendored, so installing a release never builds
anything (its PyPI release is an sdist only). ``http_ece.py`` at the repo root
is upstream's single module (http-ece 1.2.1, ``http_ece/__init__.py``, MIT)
byte for byte below a header that keeps its licence and says where it came
from; requirements.txt no longer names it (py-vapid stays pinned: it ships a
wheel). The encryption is still checked against RFC 8291's example
(tests/test_push_crypto.py)."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDORED = ROOT / "http_ece.py"
MARKER = "# --- upstream http_ece/__init__.py (http-ece 1.2.1), unchanged below this line ---\n"
UPSTREAM_SHA256 = "2ddd0f18e1b0c287fe6bea53be7fbab1d950fe15b7184bb80ffabd98c40433f9"


def test_the_module_is_upstreams_byte_for_byte_under_its_licence():
    text = VENDORED.read_text(encoding="utf-8")
    head, sep, body = text.partition(MARKER)
    assert sep, "the marker line is missing"
    assert hashlib.sha256(body.encode("utf-8")).hexdigest() == UPSTREAM_SHA256
    for line in ("The MIT License (MIT)", "Copyright (c) 2015 Martin Thomson",
                 "Permission is hereby granted, free of charge",
                 "THE SOFTWARE IS PROVIDED \"AS IS\"", "http-ece 1.2.1",
                 "https://github.com/web-push-libs/encrypted-content-encoding"):
        assert line in head, line
    assert all(ln.startswith("#") or not ln.strip() for ln in head.splitlines())


def test_the_hub_imports_the_vendored_copy():
    import http_ece
    assert Path(http_ece.__file__).resolve() == VENDORED


def test_requirements_no_longer_build_anything_for_push():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    lines = [ln.split("#")[0].strip() for ln in text.splitlines()]
    assert not any(re.match(r"http[-_]ece\b", ln, re.I) for ln in lines)
    assert "py-vapid==1.9.6" in lines and "cryptography==50.0.1" in lines
