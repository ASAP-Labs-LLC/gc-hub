"""Render the hub's app icons from its own favicon (v9.3, spec §26).

Web Push on an iPhone needs the hub added to the Home Screen, and a web app
manifest wants PNG icons; the hub has only ``static/favicon.svg``. This draws
that same SVG in headless Chrome at each size and writes:

* ``static/icons/gc-hub-192.png``, ``gc-hub-512.png``: the manifest's icons
  and the notification icon (the favicon as it is, rounded corners);
* ``static/icons/apple-touch-icon-180.png``: iOS's Home Screen icon (square:
  iOS rounds it itself, and would show transparent corners as black);
* ``static/icons/gc-hub-badge-96.png``: Android's status-bar badge (the trace
  alone, white on transparent: only its alpha is used).

Run it again only if favicon.svg changes:  python tools/render_icons.py
"""
from __future__ import annotations

import base64
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SVG = ROOT / "static" / "favicon.svg"
OUT = ROOT / "static" / "icons"


def _variants(svg: str) -> dict:
    square = svg.replace(' rx="6"', "")
    trace = re.search(r'<path d="M3 25\.5[^"]*"[^>]*/>', svg).group(0)
    badge = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
             + trace.replace('stroke="#58a6ff"', 'stroke="#ffffff"').replace(
                 'stroke-width="2"', 'stroke-width="2.6"') + "</svg>")
    return {"gc-hub-192.png": (svg, 192), "gc-hub-512.png": (svg, 512),
            "apple-touch-icon-180.png": (square, 180), "gc-hub-badge-96.png": (badge, 96)}


def main() -> int:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    opts = Options()
    for arg in ("--headless=new", "--no-sandbox", "--disable-gpu", "--force-device-scale-factor=1",
                "--hide-scrollbars"):
        opts.add_argument(arg)
    drv = webdriver.Chrome(options=opts)
    try:
        OUT.mkdir(parents=True, exist_ok=True)
        drv.execute_cdp_cmd("Emulation.setDefaultBackgroundColorOverride",
                            {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})
        for name, (svg, size) in _variants(SVG.read_text(encoding="utf-8")).items():
            uri = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
            drv.set_window_size(size + 200, size + 300)
            drv.get("data:text/html;charset=utf-8,<html><body style='margin:0;background:transparent'>"
                    f"<img id='i' src='{uri}' width='{size}' height='{size}' style='display:block'>"
                    "</body></html>")
            el = drv.find_element("id", "i")
            png = el.screenshot_as_png
            (OUT / name).write_bytes(png)
            print(f"wrote static/icons/{name} ({size}x{size}, {len(png)} bytes)")
    finally:
        drv.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
