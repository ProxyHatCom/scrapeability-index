"""The README chart: share of the top sites each method could not open, for the latest run.

A static SVG (GitHub shows it as an image), one series, so one hue and no legend; the value
sits at the end of every bar. It follows the viewer's light or dark theme through
prefers-color-scheme. The day-by-day trend lives on the Pages site, which is interactive.
"""

from __future__ import annotations

from html import escape

ROWS = [
    ("curl", "curl, Chrome headers", "datacenter IP"),
    ("curl_cffi", "curl_cffi, Chrome TLS", "datacenter IP"),
    ("chromium", "Headless Chromium", "datacenter IP"),
    ("patchright", "Stealth Chrome", "datacenter IP"),
    ("residential", "Stealth Chrome", "residential IP"),
]

W, LABEL_W, BAR_H, ROW_H, TOP, RIGHT = 720, 210, 22, 40, 58, 70


def _bar(x: float, y: float, w: float, h: float, r: float = 4) -> str:
    """Square at the baseline (left), 4px rounded at the data end (right)."""
    if w <= 0:
        return ""
    r = min(r, w, h / 2)
    return (f'<path class="bar" d="M{x:.1f},{y:.1f} h{w - r:.1f} a{r},{r} 0 0 1 {r},{r} '
            f'v{h - 2 * r:.1f} a{r},{r} 0 0 1 -{r},{r} h-{w - r:.1f} z"/>')


def render(h: dict, date: str) -> str:
    n = h["reached"]
    values = {m: h["refused"][m] for m in ("curl", "curl_cffi", "chromium", "patchright")}
    base = {m: h["judged"][m] for m in values}
    # Residential runs only where the datacenter stealth browser failed: what is still
    # refused with a residential IP is what it did not open (untested ones count as refused).
    values["residential"] = h["dc_refused"] - h["residential_ok"]
    base["residential"] = h["judged"]["patchright"] if h["residential_tested"] else 0
    plot_w = W - LABEL_W - RIGHT
    height = TOP + ROW_H * len(ROWS) + 34
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" viewBox="0 0 {W} {height}" '
        f'role="img" aria-labelledby="t d" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">',
        f'<title id="t">Share of the top {h["sites"]} websites that refused each method</title>',
        '<desc id="d">' + escape("; ".join(
            f"{a} ({b}): {values[m]} of {base[m]}" for m, a, b in ROWS)) + "</desc>",
        "<style>",
        ".bg{fill:#ffffff}.t1{fill:#191919}.t2{fill:#666666}.bar{fill:#257de0}.grid{stroke:#e5e5e5}",
        "@media (prefers-color-scheme: dark){.bg{fill:#0d1117}.t1{fill:#efefef}.t2{fill:#9c9c9c}"
        ".bar{fill:#338ced}.grid{stroke:#30363d}}",
        "</style>",
        f'<rect class="bg" width="{W}" height="{height}" rx="6"/>',
        f'<text class="t1" x="16" y="26" font-size="15" font-weight="600">Refused by the site (challenge or block)</text>',
        f'<text class="t2" x="16" y="44" font-size="12">Share of the {n} top websites that answered · run of {date}</text>',
    ]
    for pct in (0, 25, 50, 75, 100):
        x = LABEL_W + plot_w * pct / 100
        out.append(f'<line class="grid" x1="{x:.1f}" y1="{TOP - 4}" x2="{x:.1f}" '
                   f'y2="{TOP + ROW_H * len(ROWS) - 8}" stroke-width="1"/>')
        out.append(f'<text class="t2" x="{x:.1f}" y="{TOP + ROW_H * len(ROWS) + 8}" font-size="11" '
                   f'text-anchor="middle">{pct}%</text>')
    for i, (m, name, ip) in enumerate(ROWS):
        y = TOP + i * ROW_H
        share = values[m] / base[m] if base[m] else 0
        w = plot_w * share
        out.append(f'<text class="t1" x="16" y="{y + 11}" font-size="13">{escape(name)}</text>')
        out.append(f'<text class="t2" x="16" y="{y + 25}" font-size="11">{ip}</text>')
        out.append(_bar(LABEL_W, y, w, BAR_H))
        label = f"{share * 100:.0f}%" if base[m] else "no data"
        out.append(f'<text class="t1" x="{LABEL_W + w + 6:.1f}" y="{y + 15}" font-size="12">'
                   f'{label}</text>')
    out.append(f'<text class="t2" x="16" y="{height - 10}" font-size="11">'
               "Residential: stealth Chrome through a ProxyHat residential IP, retried on the sites "
               "the datacenter run could not open.</text>")
    out.append("</svg>")
    return "\n".join(x for x in out if x)
