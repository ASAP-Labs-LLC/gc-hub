"""Lane U review: Settings → Alerts draws its QR code from a vendored copy of
qrcode-generator 1.4.4 (MIT, Kazuhiko Arase), never from a CDN: the hub's
pages work without the internet. The copy is byte for byte npm's (its sha512
is the registry's ``dist.integrity``) and keeps its licence header."""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "static" / "js" / "vendor" / "qrcode-generator-1.4.4.js"
# qrcode.js from registry.npmjs.org/qrcode-generator/-/qrcode-generator-1.4.4.tgz (the tarball's
# sha512-HM7yY8O2ilqhmULxGMpcHSF1EhJJ9yBj8gvDEuZ6M+KGJ0YY2hKpnXvRD+hZPLrDVck3ExIGhmPtSdcjC+guuw==
# is the registry's dist.integrity); the file's own sha512:
FILE_SHA512 = "6WOG76AXc8rlgtGYLGhDg7lIzZG2Cc+VrSamvgpeBYgxauGuoMua6uKll4OsZ0JvVSt12lRX/9uCmXzkt3/wfg=="


def test_the_qr_library_is_vendored_with_its_licence():
    text = VENDOR.read_text(encoding="utf-8")
    assert "Copyright (c) 2009 Kazuhiko Arase" in text[:600]
    assert "Licensed under the MIT license" in text[:600]
    digest = base64.b64encode(hashlib.sha512(VENDOR.read_bytes()).digest()).decode()
    assert digest == FILE_SHA512


def test_settings_loads_no_script_from_a_cdn():
    html = (ROOT / "templates" / "settings.html").read_text(encoding="utf-8")
    assert not re.search(r"<script[^>]+src=\"https?://", html)
    assert "js/vendor/qrcode-generator-1.4.4.js" in html
