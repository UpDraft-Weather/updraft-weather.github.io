"""Small hand-drawn SVG weather icons (64x64 viewBox) and a mapper from NWS text."""

SUN_COLOR = "#FFC53D"
CLOUD = "#E9EEF6"
CLOUD_DARK = "#B9C4D6"
DROP = "#5EC8FF"
BOLT = "#FFD233"
MOON = "#F1E7C4"


def _rays(cx, cy, r1, r2, color, width=3.5):
    import math
    out = []
    for i in range(8):
        a = math.radians(i * 45)
        x1, y1 = cx + r1 * math.cos(a), cy + r1 * math.sin(a)
        x2, y2 = cx + r2 * math.cos(a), cy + r2 * math.sin(a)
        out.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                   f'stroke="{color}" stroke-width="{width}" stroke-linecap="round"/>')
    return "".join(out)


def _cloud(dx=0, dy=0, color=CLOUD, scale=1.0):
    s = scale
    return (f'<g transform="translate({dx},{dy}) scale({s})" fill="{color}">'
            '<circle cx="24" cy="34" r="10"/><circle cx="36" cy="28" r="13"/>'
            '<circle cx="47" cy="36" r="9"/><rect x="14" y="34" width="42" height="12" rx="6"/></g>')


def _sun(cx=32, cy=32, r=12):
    return (_rays(cx, cy, r + 5, r + 11, SUN_COLOR) +
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{SUN_COLOR}"/>')


def _moon(cx=30, cy=30, r=14):
    return (f'<path d="M{cx + 6} {cy - r} A{r} {r} 0 1 0 {cx + r + 2} {cy + 8} '
            f'A{r - 3} {r - 3} 0 0 1 {cx + 6} {cy - r} Z" fill="{MOON}"/>')


def svg(kind: str) -> str:
    body = {
        "sun": _sun(),
        "moon": _moon(),
        "partly": _sun(23, 22, 9) + _cloud(4, 6),
        "partly-night": _moon(22, 20, 11) + _cloud(4, 6),
        "cloud": _cloud(-6, -10, CLOUD_DARK, 1.0) + _cloud(2, 2),
        "rain": _cloud(0, -8) + "".join(
            f'<line x1="{x}" y1="46" x2="{x - 4}" y2="58" stroke="{DROP}" stroke-width="4" stroke-linecap="round"/>'
            for x in (22, 33, 44)),
        "storm": _cloud(0, -8, CLOUD_DARK) +
                 f'<polygon points="34,36 24,52 32,52 28,63 42,45 34,45 38,36" fill="{BOLT}"/>' +
                 f'<line x1="18" y1="44" x2="15" y2="53" stroke="{DROP}" stroke-width="3.5" stroke-linecap="round"/>' +
                 f'<line x1="50" y1="44" x2="47" y2="53" stroke="{DROP}" stroke-width="3.5" stroke-linecap="round"/>',
        "snow": _cloud(0, -8) + "".join(
            f'<circle cx="{x}" cy="{y}" r="3" fill="#FFFFFF"/>'
            for x, y in ((22, 50), (33, 56), (44, 50), (27, 60), (40, 61))),
        "fog": _cloud(0, -10, CLOUD_DARK) + "".join(
            f'<line x1="{a}" y1="{y}" x2="{b}" y2="{y}" stroke="{CLOUD}" stroke-width="4" stroke-linecap="round"/>'
            for a, b, y in ((12, 52, 44), (16, 56, 52), (12, 46, 60))),
        "wind": "".join(
            f'<path d="{d}" fill="none" stroke="{CLOUD}" stroke-width="4" stroke-linecap="round"/>'
            for d in ("M8 24 H40 a7 7 0 1 0 -7 -7", "M8 34 H50 a7 7 0 1 1 -7 7", "M8 44 H32")),
    }.get(kind) or _sun()
    return f'<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg">{body}</svg>'


def classify(short_forecast: str, is_day: bool = True) -> str:
    t = (short_forecast or "").lower()
    if "thunder" in t or "t-storm" in t:
        return "storm"
    if any(w in t for w in ("snow", "sleet", "freezing", "flurr", "ice")):
        return "snow"
    if any(w in t for w in ("rain", "shower", "drizzle")):
        return "rain"
    if "fog" in t or "haze" in t or "smoke" in t:
        return "fog"
    if "partly" in t or "mostly sunny" in t or "mostly clear" in t:
        return "partly" if is_day else "partly-night"
    if "cloud" in t or "overcast" in t:
        return "cloud"
    if "wind" in t or "breezy" in t or "blustery" in t:
        return "wind"
    return "sun" if is_day else "moon"


EMOJI = {"sun": "☀️", "moon": "🌙", "partly": "⛅", "partly-night": "☁️", "cloud": "☁️",
         "rain": "🌧️", "storm": "⛈️", "snow": "❄️", "fog": "🌫️", "wind": "💨"}

# Small inline glyphs used next to rain % and wind.
DROP_GLYPH = ('<svg viewBox="0 0 24 24"><path d="M12 3 C12 3 5 11 5 15 a7 7 0 0 0 14 0 '
              'C19 11 12 3 12 3Z" fill="#5EC8FF"/></svg>')
WIND_GLYPH = ('<svg viewBox="0 0 24 24" fill="none" stroke="#CFE3FF" stroke-width="2.2" '
              'stroke-linecap="round"><path d="M3 9h11a3 3 0 1 0-3-3"/><path d="M3 15h15a3 3 0 1 1-3 3"/></svg>')

LOGO = ('<svg viewBox="0 0 48 48" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
        '<rect width="48" height="48" rx="13" fill="#3DDCFF"/>'
        '<g fill="none" stroke="#0A1430" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M13 31 L24 20 L35 31" stroke-width="5"/>'
        '<path d="M16 39 L24 31 L32 39" stroke-width="5" opacity=".55"/>'
        '<path d="M18 14 L24 8 L30 14" stroke-width="4" opacity=".8"/></g></svg>')
