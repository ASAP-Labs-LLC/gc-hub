"""v9.3 (spec §26 "Service worker", "Where it works"): ``/sw.js`` is served
from the root (scope ``/``, ``Service-Worker-Allowed: /``), revalidated on
every check, with no fetch handler and no caching; ``/manifest.webmanifest``
lets an iPhone add the hub to its Home Screen (Web Push works there only
then). Both are open: a browser fetches them without the session cookie
(the manifest) or keeps checking for updates after a session ends (the
worker), and neither holds anything secret."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

import web_auth  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SW = ROOT / "static" / "js" / "sw.js"


def test_the_worker_never_intercepts_or_caches():
    text = SW.read_text(encoding="utf-8")
    code = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    assert "addEventListener('fetch'" not in code and 'addEventListener("fetch"' not in code
    assert "caches." not in code and "importScripts" not in code
    for event in ("push", "notificationclick"):
        assert f"addEventListener('{event}'" in code, event


def test_both_are_open_routes():
    assert web_auth.route_class("/sw.js") == "open"
    assert web_auth.route_class("/manifest.webmanifest") == "open"


def test_the_layout_links_the_manifest_and_the_touch_icon():
    head = (ROOT / "templates" / "_layout.html").read_text(encoding="utf-8").split("</head>")[0]
    assert '<link rel="manifest" href="/manifest.webmanifest">' in head
    assert re.search(r'<link rel="apple-touch-icon" href="\{\{ url_for\(\'static\', '
                     r'filename=\'icons/apple-touch-icon-180.png\'\) \}\}">', head)
    assert '<meta name="apple-mobile-web-app-capable" content="yes">' in head
    assert '<meta name="mobile-web-app-capable" content="yes">' in head


@pytest.mark.parametrize("name,size", [("gc-hub-192.png", 192), ("gc-hub-512.png", 512),
                                       ("apple-touch-icon-180.png", 180),
                                       ("gc-hub-badge-96.png", 96)])
def test_the_icons_are_pngs_of_their_size(name, size):
    raw = (ROOT / "static" / "icons" / name).read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert int.from_bytes(raw[16:20], "big") == size == int.from_bytes(raw[20:24], "big")


def test_booted_hub_serves_both_without_a_session(tmp_path):
    from bootapp import booted
    import urllib.request
    with booted(tmp_path) as (port, _proc, _data, _home):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/sw.js", timeout=5) as r:
            body = r.read().decode("utf-8")
            assert r.status == 200
            assert r.headers["Content-Type"].startswith("text/javascript")
            assert r.headers["Service-Worker-Allowed"] == "/"
            assert r.headers["Cache-Control"] == "no-cache"
        assert body == SW.read_text(encoding="utf-8")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/manifest.webmanifest",
                                    timeout=5) as r:
            assert r.status == 200
            assert r.headers["Content-Type"].startswith("application/manifest+json")
            m = json.loads(r.read())
        assert m["name"] == "GC Hub" and m["short_name"] == "GC Hub"
        assert (m["start_url"], m["scope"], m["display"]) == ("/", "/", "standalone")
        assert {i["sizes"] for i in m["icons"]} >= {"192x192", "512x512"}
        for icon in m["icons"]:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{icon['src']}", timeout=5) as r:
                assert r.status == 200
