"""Draw the sign-in page's splash: a stack of chromatograms, as the Samples
page's Stacked view draws them, receding in depth over a floor grid, with the
front run's distillation curve (its cumulative area, the hub's
`_cumulative_percent`) rising over it. entry.css draws it larger than the
window, so the runs leave the frame at the top and both sides. Writes ``templates/_entry_art.html``, an inline SVG that
``templates/login.html`` includes and ``static/css/entry.css`` colours from
the tokens (``--chart-*``), so the art is the hub's own chart look.

Every trace is SYNTHETIC: a sum of Gaussian peaks on an n-alkane ladder
under a made-up carbon envelope, from a fixed seed. Nothing here comes from a
run, a sample, a standard or a customer (the page is public, before sign-in).

    python tools/render_entry_art.py            # rewrite the template
    python tools/render_entry_art.py --check    # exit 1 if it is out of date

Stdlib only; deterministic (``tests/test_entry_pages.py`` runs ``--check``).
"""
from __future__ import annotations

import argparse
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "templates" / "_entry_art.html"

W, H = 1600, 1000                 # the viewBox
C_LO, C_HI = 5.0, 40.0            # the carbon axis of the front run
X0, X1 = 110.0, 1480.0            # where that axis is drawn
BASE = 650.0                      # the front run's baseline
DX, DY = 34.0, -58.0              # each run behind is this far up and right
STEP = 0.5                        # sampling step (viewBox units)
TOL = 0.45                        # simplification tolerance (viewBox units)
LABELS = (12, 16, 20)             # carbon labels: inside the window, where the art is fully opaque
FRONT = 6                         # floor rows in front of the front run (toward the viewer)

# Front to back. mu/sd: the n-alkane envelope (carbons); ucm: the unresolved
# hump under it; iso: small isomer peaks per carbon; extra: (carbon, height
# relative to the envelope) for named-looking peaks; scale: the run's height.
# Lighter runs in front, so the runs that leave the top of the window do it
# right of the mark (top left).
RUNS = [
    dict(mu=15.5, sd=4.0, ucm=0.55, iso=5, extra=[(17.1, 0.62), (18.1, 0.5)], scale=300),   # a diesel
    dict(mu=7.8, sd=1.7, ucm=0.12, iso=6, extra=[], scale=230),                             # a light naphtha
    dict(mu=11.6, sd=2.1, ucm=0.30, iso=3, extra=[], scale=250),                            # a jet fuel
    dict(mu=15.0, sd=3.8, ucm=0.50, iso=3, extra=[(16.62, 1.5), (18.42, 2.1), (18.6, 0.9)],
         scale=260),                                                                         # a biodiesel blend
    dict(mu=22.0, sd=6.0, ucm=1.10, iso=3, extra=[], scale=220),                            # a marine gas oil
    dict(mu=29.0, sd=4.2, ucm=1.70, iso=0, extra=[], scale=190, alk=0.12),                  # a base oil
]
OPACITY = [1.0, 0.5, 0.38, 0.29, 0.22, 0.17]
PCTS = (0.5, 10, 30, 50, 70, 90, 99.5)       # the curve's dots: IBP, 10 … 90, FBP
CURVE_H = 500.0                              # 0 → 100 % recovered, in viewBox units


def xc(c: float) -> float:
    return X0 + (c - C_LO) * (X1 - X0) / (C_HI - C_LO)


def run_signal(spec: dict, rng: random.Random):
    """(carbons, heights, heights less the column bleed): one synthetic
    chromatogram, its tallest point 1.0. The curve is drawn from the second, as
    the hub integrates a run after its blank is taken off."""
    env = lambda c: math.exp(-((c - spec["mu"]) ** 2) / (2 * spec["sd"] ** 2))
    alk = spec.get("alk", 1.0)
    peaks = []                                    # (centre, height, width) in carbons
    for n in range(int(C_LO) + 1, int(C_HI) + 1):
        peaks.append((n + 0.0, alk * env(n), 0.05))
        for _ in range(spec["iso"]):
            u = rng.uniform(0.12, 0.9)
            peaks.append((n + u, alk * env(n + u) * rng.uniform(0.06, 0.38), rng.uniform(0.035, 0.06)))
    for c, h in spec["extra"]:
        peaks.append((c, h * max(env(c), 0.25), 0.055))
    ucm_sd = spec["sd"] * 1.25
    xs, ys, bleed = [], [], []
    n_pts = int((xc(C_HI) - xc(C_LO)) / STEP) + 1
    for i in range(n_pts):
        c = C_LO + i * STEP * (C_HI - C_LO) / (X1 - X0)
        y = spec["ucm"] * 0.42 * math.exp(-((c - spec["mu"] - 0.8) ** 2) / (2 * ucm_sd ** 2))
        b = 0.012 * ((c - C_LO) / (C_HI - C_LO)) ** 3           # column bleed at the hot end
        y += b
        for pc, ph, pw in peaks:
            d = c - pc
            if abs(d) < 6 * pw:
                y += ph * math.exp(-(d * d) / (2 * pw * pw))
        xs.append(c)
        ys.append(y)
        bleed.append(b)
    top = max(ys)
    return xs, [v / top for v in ys], [(v - b) / top for v, b in zip(ys, bleed)]


def simplify(pts, tol):
    """Ramer-Douglas-Peucker, iterative."""
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = pts[a], pts[b]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy) or 1.0
        far, idx = 0.0, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            d = abs(dy * (px - ax) - dx * (py - ay)) / norm
            if d > far:
                far, idx = d, i
        if far > tol and idx > 0:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(pts, keep) if k]


def fmt(v: float) -> str:
    s = f"{v:.1f}"
    return s[:-2] if s.endswith(".0") else s


def path_of(pts, close_to=None) -> str:
    out = [f"M{fmt(pts[0][0])} {fmt(pts[0][1])}"]
    px, py = pts[0]
    for x, y in pts[1:]:
        out.append(f"l{fmt(x - px)} {fmt(y - py)}")
        px, py = round(px + float(fmt(x - px)), 1), round(py + float(fmt(y - py)), 1)
    d = "".join(out)
    if close_to is not None:
        d += f"V{fmt(close_to)}H{fmt(pts[0][0])}Z"
    return d


def render() -> str:
    rng = random.Random(2887)
    layers = []
    front = None
    for k, spec in enumerate(RUNS):
        cs, ys, net = run_signal(spec, rng)
        ox, oy = k * DX, k * DY
        pts = [(xc(c) + ox, BASE + oy - y * spec["scale"]) for c, y in zip(cs, ys)]
        pts = simplify(pts, TOL)
        layers.append((k, path_of(pts, close_to=BASE + oy + 0.5), OPACITY[k]))
        if k == 0:
            front = (cs, net)

    # the front run's distillation curve: its cumulative area, 0 → 100 %
    cs, ys = front
    cum = [0.0]
    for i in range(1, len(ys)):
        cum.append(cum[-1] + (ys[i] + ys[i - 1]) / 2)
    total = cum[-1]
    pct = [100.0 * v / total for v in cum]
    lo = next(i for i, p in enumerate(pct) if p >= PCTS[0])
    hi = next(i for i, p in enumerate(pct) if p >= PCTS[-1])
    curve = simplify([(xc(cs[i]), BASE - pct[i] / 100 * CURVE_H) for i in range(lo, hi + 1)], 0.3)
    dots = []
    for p in PCTS:
        i = next(j for j, v in enumerate(pct) if v >= p)
        dots.append((xc(cs[i]), BASE - p / 100 * CURVE_H, p in (PCTS[0], PCTS[-1])))

    # the floor: a line per even carbon from the nearest row to the last run,
    # and a row line per step toward the viewer (the runs' own baselines are
    # the rows behind)
    n = len(RUNS) - 1
    floor = "".join(f"M{fmt(xc(c) - FRONT * DX)} {fmt(BASE + 0.5 - FRONT * DY)}"
                    f"l{fmt((n + FRONT) * DX)} {fmt((n + FRONT) * DY)}"
                    for c in range(6, int(C_HI) + 1, 2))
    floor += "".join(f"M{fmt(xc(C_LO) - j * DX)} {fmt(BASE + 0.5 - j * DY)}H{fmt(xc(C_HI) - j * DX)}"
                     for j in range(1, FRONT + 1))
    lines = [
        '{#- Generated by tools/render_entry_art.py: SYNTHETIC chromatograms (a fixed seed),',
        '    never a run, sample or customer (the sign-in page is public). Coloured by',
        '    static/css/entry.css from the tokens. Edit the tool, not this file. -#}',
        f'<svg class="entry-art-svg" viewBox="0 0 {W} {H}" preserveAspectRatio="xMinYMid slice"'
        ' focusable="false" aria-hidden="true">',
        f'<path class="art-floor" d="{floor}"/>',
    ]
    for k, d, op in reversed(layers):
        cls = "art-run art-front" if k == 0 else ("art-run art-far" if k >= 3 else "art-run")
        extra = '' if k == 0 else f' stroke-opacity="{op}"'
        lines.append(f'<path class="{cls}"{extra} d="{d}"/>')
    lines.append(f'<path class="art-curve" d="{path_of(curve)}"/>')
    lines.append('<g class="art-dots">' + "".join(
        f'<circle class="art-dot{" art-end" if end else ""}" cx="{fmt(x)}" cy="{fmt(y)}" r="5"/>'
        for x, y, end in dots) + "</g>")
    lines.append('<g class="art-axis">'
                 + f'<path class="art-ticks" d="'
                 + "".join(f"M{fmt(xc(c))} {fmt(BASE + 6)}v8" for c in range(6, int(C_HI) + 1, 2))
                 + '"/>'
                 + "".join(f'<text x="{fmt(xc(c))}" y="{fmt(BASE + 38)}">C{c}</text>' for c in LABELS)
                 + "</g>")
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 if the template is out of date")
    args = ap.parse_args(argv)
    art = render()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != art:
            print(f"{OUT.relative_to(ROOT)} is out of date: run python tools/render_entry_art.py",
                  file=sys.stderr)
            return 1
        return 0
    OUT.write_text(art, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(art.encode()):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
