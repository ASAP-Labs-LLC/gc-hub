"""The pages outside the shell (/login, /admin/setup, a sendable link's "No GC
result") share one stylesheet and the shell's tokens, and /login's splash is
synthetic and self-hosted. Source only (no browser); the rendered pages are
checked in ``test_ui_entry_smoke.py``.

/login is public (before sign-in, on the internet): nothing on it may name a
customer, a lab ID, a sample or a result, and nothing on it is fetched from
another host (fonts, CDNs, stock images)."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
T = ROOT / "templates"
CSS = ROOT / "static" / "css"
ENTRY_PAGES = ("login.html", "admin_setup.html", "sample_link_missing.html")
SHARED_CSS = ("css/tokens.css", "css/shell.css", "css/badge.css", "css/entry.css")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _assets(html: str) -> list:
    return re.findall(r"filename='([^']+)'", html)


def test_the_three_pages_share_the_shell_tokens_and_one_stylesheet():
    for name in ENTRY_PAGES:
        html = _read(T / name)
        css = [a for a in _assets(html) if a.endswith(".css")]
        assert css == list(SHARED_CSS), (name, css)
        assert "<style" not in html, name                       # no page-local look any more
        assert re.search(r'<html lang="en" data-theme="dark">', html), name
        assert 'class="gc entry' in html, name
        assert '{% include "_entry_brand.html" %}' in html, name  # the mark, as in the sidebar


def test_session_js_first_and_no_inline_script_or_style():
    for name in ENTRY_PAGES:
        html = _read(T / name)
        scripts = [a for a in _assets(html) if a.endswith(".js")]
        assert scripts[0] == "js/session.js", (name, scripts)
        assert re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html) is None, name
        assert not re.search(r"\son[a-z]+=", html), name
        assert not re.search(r"\sstyle=", html), name
    assert _assets(_read(T / "login.html"))[-2:] == ["js/card_scan.js", "js/login.js"]
    assert "js/admin_setup.js" in _assets(_read(T / "admin_setup.html"))


def test_nothing_is_loaded_from_another_host():
    texts = [_read(T / n) for n in ENTRY_PAGES + ("_entry_brand.html", "_entry_art.html")]
    texts.append(_read(CSS / "entry.css"))
    for text in texts:
        assert not re.search(r"""(?:src|href)\s*=\s*["']?(?:https?:)?//""", text), text[:80]
        assert not re.search(r"url\(\s*['\"]?(?:https?:)?//", text)
        assert "@import" not in text and "@font-face" not in text


def test_the_login_form_keeps_its_contract():
    """login.js and the tests drive these ids; the break-glass is rendered
    only when the route allows it (not through Cloudflare)."""
    html = _read(T / "login.html")
    assert re.search(r'id="login" data-next="\{\{ next_url \}\}"', html)
    for elem_id in ("card", "password-form", "username", "password", "password-go",
                    "msg", "app-version"):
        assert f'id="{elem_id}"' in html, elem_id
    assert re.search(r'<div id="msg" role="status">', html)
    admin = re.search(r"\{% if allow_admin %\}(.*?)\{% endif %\}", html, re.S).group(1)
    for elem_id in ("admin-details", "admin-form", "admin-password", "admin-go"):
        assert f'id="{elem_id}"' in admin, elem_id
    assert "signed-in" not in html                     # nobody is signed in on this page
    # the card reader's area is a button, focused by default: no text box,
    # caret or placeholder, and the number never lands in the page
    assert re.search(r'<button type="button" id="card"[^>]*autofocus>', html)
    assert not re.search(r'<input[^>]*id="card"', html) and "placeholder" not in html
    card = html[html.index('id="card"'):html.index("</button>", html.index('id="card"'))]
    assert "Ready for your card" in card and "Click here, then tap your card" in card
    assert "aria-label" not in card                   # its words are its name (label in name)


def test_the_tagline_lives_in_one_place():
    """The splash's words are two Jinja sets at the top of login.html and
    nowhere else, so they are one edit to change: a one-line headline and a
    subline under it (Ryan, 2026-12-07)."""
    html = _read(T / "login.html")
    head = re.search(r'\{%-? set tagline = "([^"]*)" -?%\}', html)
    sub = re.search(r'\{%-? set tagline_sub = "([^"]*)" -?%\}', html)
    assert head and sub
    assert head.group(1) == "Run the GC. Watch the GC. Export the results."
    assert sub.group(1) == "All in one place."
    for word in (head.group(1), sub.group(1)):
        hits = [p.name for d in (T, ROOT / "static") for p in d.rglob("*") if p.is_file()
                and p.suffix in (".html", ".js", ".css") and word in _read(p)]
        assert hits == ["login.html"], (word, hits)
    assert '<p class="entry-head">{{ tagline }}</p>' in html and "{{ tagline_sub }}" in html


def test_the_splash_is_synthetic_and_up_to_date():
    """The art is drawn by tools/render_entry_art.py from a fixed seed (no run,
    sample or customer); the template is exactly what it draws."""
    out = subprocess.run([sys.executable, str(ROOT / "tools" / "render_entry_art.py"), "--check"],
                         capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    art = _read(T / "_entry_art.html")
    assert 'aria-hidden="true"' in art and 'focusable="false"' in art
    # its only words are carbon numbers; no pictures, links or scripts inside
    assert re.findall(r"<text[^>]*>([^<]*)</text>", art) == ["C12", "C16", "C20"]
    assert not re.search(r"<(image|a|script|foreignObject|use|style)\b", art)
    assert '{% include "_entry_art.html" %}' in _read(T / "login.html")


def test_the_splash_uses_the_chart_tokens():
    css = re.sub(r"/\*.*?\*/", "", _read(CSS / "entry.css"), flags=re.S)
    for cls, token in ((".art-run", "--chart-ink"), (".art-floor", "--chart-tick"),
                       (".art-curve", "--chart-ink"), (".art-axis text", "--chart-axis")):
        rule = re.search(re.escape(cls) + r"\s*\{([^}]*)\}", css)
        assert rule and f"var({token})" in rule.group(1), cls
    # the traces hide what is behind them with the page's own black
    assert re.search(r"\.art-run\s*\{[^}]*fill:\s*var\(--bg\)", css)


def _without_blocks(css: str, head: str) -> str:
    """css less every block that starts with ``head`` (braces balanced)."""
    while head in css:
        i = css.index(head)
        j, depth = css.index("{", i), 0
        for k in range(j, len(css)):
            depth += {"{": 1, "}": -1}.get(css[k], 0)
            if depth == 0:
                break
        css = css[:i] + css[k + 1:]
    return css


def test_motion_only_without_reduced_motion():
    css = re.sub(r"/\*.*?\*/", "", _read(CSS / "entry.css"), flags=re.S)
    assert "@media (prefers-reduced-motion: no-preference)" in css
    rest = _without_blocks(_without_blocks(css, "@media (prefers-reduced-motion: no-preference)"),
                           "@keyframes")
    assert "animation" not in rest and "transition" not in rest
    # v10.1.1: the picture fades in, and the draws are unhurried and eased in and
    # out (Ryan: the chart's 1.2 s front-loaded draw was "way too fast")
    motion = css[css.index("@media (prefers-reduced-motion: no-preference)"):]
    assert re.search(r"\.entry-art \{[^}]*animation: entry-fade", motion)
    for cls in (r"\.art-run\.art-front", r"\.art-curve"):
        rule = re.search(cls + r" \{ animation: entry-draw ([\d.]+)s var\(--ease-draw\)[^}]*entry-fade", motion)
        assert rule and float(rule.group(1)) >= 2.5, cls
    # the card area's pulse is there, and only while it is ready
    assert re.search(r"\.entry-cardtap:focus \.cardtap-waves \{ animation: cardtap-pulse", css)


def test_the_page_stays_light():
    """What the redesign adds to a sign-in: the art, the brand, the stylesheet
    (tokens/shell/badge are the shell's, cached once signed in). Well under 150 KB."""
    added = sum((p.stat().st_size for p in (T / "_entry_art.html", T / "_entry_brand.html",
                                            CSS / "entry.css", T / "login.html")))
    assert added < 60_000, added


def test_phones_get_16px_fields_and_44px_targets():
    css = _read(CSS / "entry.css")
    phone = css[css.index("@media (max-width: 759.98px)"):]
    assert re.search(r"\.entry-panel input\s*\{[^}]*height:\s*44px;[^}]*font-size:\s*16px", phone)
    assert re.search(r"\.entry-panel \.btn\s*\{[^}]*height:\s*44px", phone)
    assert re.search(r"summary\s*\{[^}]*min-height:\s*44px", phone)
    assert "env(safe-area-inset-top)" in css and "env(safe-area-inset-bottom)" in css
    for name in ENTRY_PAGES:
        assert "viewport-fit=cover" in _read(T / name), name
