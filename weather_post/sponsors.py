"""Sponsors: "Presented by" spots that run themselves.

Add a sponsor to sponsors.json (repo root) with start and end dates and where it should appear.
From its start date it shows on the graphics, in the post text, on the website and in the app;
the day after its end date it disappears on its own. The health check reminds you two weeks before
a sponsorship ends so you can renew it.

    {
      "name": "Gulf Coast Bait & Tackle",          shown as "Presented by Gulf Coast Bait & Tackle"
      "line": "Live shrimp daily · open 5 AM",       optional short line (keep it under ~40 characters)
      "url": "https://example.com",                  optional link (post text, website and app)
      "start": "2027-03-01", "end": "2027-08-31",    dates are inclusive, Central time
      "placements": ["daily", "fishing", "extras", "reel", "web", "app"]
    }

Placements:
  daily    the 6 AM forecast graphic and its post
  fishing  fishing report, weekend fishing outlook, Friday marine forecast
  extras   evening "tomorrow" forecast, rain recap, week in review
  reel     the morning forecast Reel (post text)
  web      the website (home and fishing pages)
  app      the iPhone app (Today and Fishing tabs)
Storm alerts, all-clears and tropical updates never carry a sponsor.

If two sponsors share a placement on the same day, they take turns day by day.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "sponsors.json"

KIND_PLACEMENT = {
    "daily": "daily", "fishing": "fishing", "fishweekend": "fishing", "marine": "fishing",
    "evening": "extras", "rainrecap": "extras", "weekly": "extras", "reel": "reel",
    "web": "web", "app": "app",
}

# set by the extras runner before it builds each post, so the shared graphic template knows the kind
CURRENT: dict = {"kind": None}


def load() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {"sponsors": []}
    data.setdefault("sponsors", [])
    return data


def _day(s: str) -> date:
    return date.fromisoformat(s[:10])


def valid(s: dict) -> bool:
    try:
        return bool(s.get("name")) and _day(s["start"]) <= _day(s["end"])
    except (KeyError, ValueError):
        return False


def active(kind: str | None, today: date) -> dict | None:
    """The sponsor for this kind of post today, or None."""
    place = KIND_PLACEMENT.get(kind or "")
    if not place:
        return None
    live = [s for s in load()["sponsors"]
            if valid(s) and place in s.get("placements", []) and _day(s["start"]) <= today <= _day(s["end"])]
    if not live:
        return None
    live.sort(key=lambda s: s["name"])
    return live[today.toordinal() % len(live)]


def caption_line(s: dict | None) -> str:
    if not s:
        return ""
    line = f"🤝 Presented by {s['name']}"
    if s.get("line"):
        line += f" · {s['line']}"
    if s.get("url"):
        line += f" {s['url']}"
    return line


def add_to_caption(text: str, s: dict | None) -> str:
    """Put the sponsor line just above the hashtags at the end of a post."""
    line = caption_line(s)
    if not line:
        return text
    lines = text.rstrip().split("\n")
    if lines and lines[-1].lstrip().startswith("#"):
        return "\n".join(lines[:-1] + [line, lines[-1]])
    return text.rstrip() + "\n\n" + line


def public(today: date) -> dict:
    """What the website and app show (written to sponsor.json on the site)."""
    out = {"date": today.isoformat()}
    for place in ("web", "app"):
        s = active(place, today)
        if s:
            out[place] = {k: s[k] for k in ("name", "line", "url") if s.get(k)}
    return out


def ending_soon(today: date, days: int = 14) -> list[tuple[dict, int]]:
    """Sponsors whose run ends within `days` (for renewal reminders)."""
    out = []
    for s in load()["sponsors"]:
        if valid(s) and _day(s["start"]) <= today <= _day(s["end"]):
            left = (_day(s["end"]) - today).days
            if left <= days:
                out.append((s, left))
    return out


def problems() -> list[str]:
    """Entries in sponsors.json that can't be used (so the health check can point them out)."""
    out = []
    try:
        json.loads(FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        pass
    except ValueError as e:
        return [f"sponsors.json has a typo, so no sponsors are showing ({e}). Check the brackets and commas near there."]
    for i, s in enumerate(load()["sponsors"]):
        if not valid(s):
            out.append(f"sponsors.json entry {i + 1} ({s.get('name') or 'no name'}) needs a name and start/end dates (YYYY-MM-DD)")
        bad = [p for p in s.get("placements", []) if p not in set(KIND_PLACEMENT.values())]
        if bad:
            out.append(f"sponsors.json: {s.get('name')} has unknown placements {bad}")
    return out
