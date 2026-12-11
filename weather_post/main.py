"""Daily Brazoria County weather graphic: fetch NWS forecast, render PNG, post to Facebook.

Usage:
  python -m weather_post.main                 # fetch, render, post (if FB secrets set)
  python -m weather_post.main --no-facebook   # fetch + render only
  python -m weather_post.main --sample        # use sample data (no network), render only
  python -m weather_post.main --force         # post even if already posted today
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, date
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from jinja2 import Environment, FileSystemLoader

from . import icons

ROOT = Path(__file__).resolve().parent.parent
PKG = Path(__file__).resolve().parent
SITE = ROOT / "site"
STATUS = ROOT / "status" / "last_post.json"
FONT_CDN = "https://cdn.jsdelivr.net/npm/@fontsource/inter@5/files"


# ---------------------------------------------------------------- fetching
def _get(url: str, ua: str, tries: int = 5) -> dict:
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers={"User-Agent": ua, "Accept": "application/geo+json"}, timeout=30)
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}: {r.text[:200]}"
        except requests.RequestException as e:  # network blip
            last = str(e)
        time.sleep(4 * (i + 1))  # NWS returns sporadic 500s; back off and retry
    raise RuntimeError(f"NWS request failed for {url}: {last}")


def fetch_periods(town: dict, ua: str) -> list[dict]:
    pts = _get(f"https://api.weather.gov/points/{town['lat']:.4f},{town['lon']:.4f}", ua)
    fc = _get(pts["properties"]["forecast"], ua)
    return fc["properties"]["periods"]


# ---------------------------------------------------------------- shaping
def _d(p: dict) -> date:
    return datetime.fromisoformat(p["startTime"]).date()


def _pop(p: dict | None) -> int:
    if not p:
        return 0
    v = (p.get("probabilityOfPrecipitation") or {}).get("value")
    return int(v or 0)


def _wind(p: dict) -> str:
    spd = (p.get("windSpeed") or "").replace(" to ", "–")
    return f"{p.get('windDirection', '')} {spd}".strip()


def _short(text: str) -> str:
    t = re.split(r"\s+then\s+", text or "", flags=re.I)[0]
    return t.replace("Slight Chance", "Sl. Chance").replace("Thunderstorms", "T-storms")


def _accent(t: int | None) -> str:
    if t is None:
        return "#7FB2FF"
    if t < 50:
        return "#6FB7FF"
    if t < 70:
        return "#3FD3B6"
    if t < 85:
        return "#FFC53D"
    return "#FF7A45"


def summarize_today(periods: list[dict], today: date) -> dict:
    day = next((p for p in periods if p["isDaytime"] and _d(p) == today), None)
    # "Tonight" = the evening period; skip a pre-dawn "Overnight" period that also starts today.
    night = next((p for p in periods if not p["isDaytime"] and _d(p) == today
                  and datetime.fromisoformat(p["startTime"]).hour >= 12), None)
    lead = day or night or periods[0]
    kind = icons.classify(lead["shortForecast"], is_day=bool(day))
    high = day["temperature"] if day else None
    return {
        "high": high,
        "low": night["temperature"] if night else None,
        "cond": _short(lead["shortForecast"]),
        "rain": max(_pop(day), _pop(night)) if day else _pop(night),
        "wind": _wind(lead),
        "kind": kind,
        "icon_svg": icons.svg(kind),
        "accent": _accent(high),
        "detailed": lead.get("detailedForecast", ""),
    }


def outlook(periods: list[dict], today: date, n: int = 7) -> list[dict]:
    days: dict[date, dict] = {}
    for p in periods:
        d = _d(p)
        slot = days.setdefault(d, {"date": d, "high": None, "low": None, "pop": 0, "sf": None, "day": False})
        if p["isDaytime"]:
            slot["high"], slot["sf"], slot["day"] = p["temperature"], p["shortForecast"], True
        elif datetime.fromisoformat(p["startTime"]).hour >= 12:
            slot["low"] = p["temperature"]
            slot["sf"] = slot["sf"] or p["shortForecast"]
        slot["pop"] = max(slot["pop"], _pop(p))
    out = []
    for d in sorted(days):
        if d < today:
            continue
        s = days[d]
        kind = icons.classify(s["sf"], is_day=s["day"])
        out.append({**s, "rain": s["pop"], "label": "Today" if d == today else d.strftime("%a"),
                    "icon_svg": icons.svg(kind)})
    return out[:n]


# ---------------------------------------------------------------- site address
def site_url(cfg: dict) -> str:
    """Full https address of the site. "auto" works it out from the GitHub repository."""
    w = (cfg.get("website") or "auto").strip()
    if w != "auto":
        return "https://" + w.removeprefix("https://").removeprefix("http://").rstrip("/")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.lower().split("/", 1)
        base = f"https://{owner}.github.io"
        return base if name == f"{owner}.github.io" else f"{base}/{repo.split('/', 1)[1]}"
    return "https://your-name.github.io/updraft"


def display_url(url: str) -> str:
    return url.removeprefix("https://")


# ---------------------------------------------------------------- render
def render(cfg: dict, towns: list[dict], days: list[dict], now: datetime, out_png: Path) -> Path:
    lead_kind = towns[0]["kind"] if towns else "sun"
    bg = ("linear-gradient(165deg, #222E45 0%, #141C2E 55%, #0A0F1C 100%)"
          if lead_kind in ("rain", "storm", "fog", "snow", "cloud")
          else "linear-gradient(165deg, #13265A 0%, #0D1A3F 50%, #070D22 100%)")
    env = Environment(loader=FileSystemLoader(PKG), autoescape=True)
    html = env.get_template("template.html").render(
        brand=cfg["brand"], tagline=cfg.get("tagline", ""), title=cfg["title"], website=display_url(site_url(cfg)),
        date_label=now.strftime("%A, %B %-d"), updated=now.strftime("%-I:%M %p"),
        towns=towns, outlook=days, outlook_town=cfg["outlook_town"], background=bg,
        drop=icons.DROP_GLYPH, wind=icons.WIND_GLYPH, font_dir=FONT_CDN,
    )
    work = ROOT / "build"
    work.mkdir(exist_ok=True)
    page_file = work / "graphic.html"
    page_file.write_text(html, encoding="utf-8")

    from playwright.sync_api import sync_playwright
    launch = {}
    if os.environ.get("CHROME_PATH"):
        launch["executable_path"] = os.environ["CHROME_PATH"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch)
        page = browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=1)
        page.goto(page_file.as_uri(), wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        out_png.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out_png), full_page=False)
        browser.close()
    return out_png


def build_site(cfg: dict, towns: list[dict], days: list[dict], now: datetime) -> None:
    env = Environment(loader=FileSystemLoader(PKG), autoescape=True)
    lead = towns[0]
    desc = "; ".join(
        f"{t['name']} {t['high']}°/{t['low']}° {t['cond']}" if t["high"] is not None else f"{t['name']} low {t['low']}°"
        for t in towns[:3])
    html = env.get_template("site_template.html").render(
        brand=cfg["brand"], tagline=cfg.get("tagline", ""), title=cfg["title"],
        date_label=now.strftime("%A, %B %-d"), iso_date=now.date().isoformat(), year=now.year,
        updated=now.strftime("%-I:%M %p"), towns=towns, outlook=days, outlook_town=cfg["outlook_town"],
        detailed=lead.get("detailed", ""), description=f"{cfg['title']}: {desc}.",
        site_url=site_url(cfg), facebook_url=cfg.get("facebook_url", ""),
        logo=icons.LOGO, drop=icons.DROP_GLYPH, wind=icons.WIND_GLYPH,
    )
    (SITE / "index.html").write_text(html, encoding="utf-8")
    (SITE / "privacy.html").write_text(env.get_template("privacy_template.html").render(
        brand=cfg["brand"], site_url=site_url(cfg), logo=icons.LOGO, year=now.year), encoding="utf-8")
    (SITE / "favicon.svg").write_text(icons.LOGO, encoding="utf-8")
    (SITE / ".nojekyll").write_text("")


def caption(cfg: dict, towns: list[dict], now: datetime) -> str:
    lead = towns[0]
    lines = [f"⬆️ {cfg['brand'].upper()} | {cfg['title']} — {now.strftime('%A, %B %-d')}", ""]
    for t in towns:
        temps = " / ".join(f"{v}°" for v in (t["high"], t["low"]) if v is not None)
        lines.append(f"{icons.EMOJI.get(t['kind'], '')} {t['name']}: {temps} · {t['cond']} · Rain {t['rain']}%")
    if lead.get("detailed"):
        lines += ["", f"{cfg['outlook_town']}: {lead['detailed']}"]
    lines += ["", f"Full forecast: {site_url(cfg)}", cfg.get("hashtags", "")]
    return "\n".join(lines).strip()


# ---------------------------------------------------------------- facebook
def post_facebook(cfg: dict, png: Path, message: str) -> dict:
    page_id = os.environ["FB_PAGE_ID"]
    token = os.environ["FB_PAGE_TOKEN"]
    url = f"https://graph.facebook.com/{cfg.get('graph_api_version', 'v26.0')}/{page_id}/photos"
    with png.open("rb") as fh:
        r = requests.post(url, data={"message": message, "published": "true", "access_token": token},
                          files={"source": (png.name, fh, "image/png")}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"Facebook post failed: HTTP {r.status_code}: {r.text[:500]}")
    return r.json()


# ---------------------------------------------------------------- sample data
def sample_periods(town_idx: int, today: date) -> list[dict]:
    import random
    rnd = random.Random(town_idx)
    base_hi, base_lo = 72 + rnd.randint(-2, 3), 55 + rnd.randint(-2, 3)
    pattern = ["Partly Sunny", "Mostly Sunny", "Chance Showers And Thunderstorms", "Showers Likely",
               "Mostly Cloudy", "Sunny", "Patchy Fog then Mostly Sunny", "Sunny"]
    pops = [10, 0, 40, 70, 20, 0, 10, 0]
    out = []
    for i in range(8):
        d = date.fromordinal(today.toordinal() + i)
        sf = pattern[(i + (town_idx % 2)) % 8] if i else ["Partly Sunny", "Mostly Sunny"][town_idx % 2]
        common = {"windDirection": "SE", "detailedForecast":
                  "Partly sunny, with a high near 73. Southeast wind 5 to 10 mph."}
        out.append({**common, "isDaytime": True, "startTime": f"{d}T06:00:00-06:00",
                    "temperature": base_hi + (i % 4) - 1, "shortForecast": sf, "windSpeed": "5 to 10 mph",
                    "probabilityOfPrecipitation": {"value": pops[i]}})
        out.append({**common, "isDaytime": False, "startTime": f"{d}T18:00:00-06:00",
                    "temperature": base_lo + (i % 3), "shortForecast": "Mostly Clear", "windSpeed": "5 mph",
                    "probabilityOfPrecipitation": {"value": max(0, pops[i] - 10)}})
    return out


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true", help="use built-in sample data; never posts")
    ap.add_argument("--no-facebook", action="store_true")
    ap.add_argument("--force", action="store_true", help="post even if already posted today")
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text())
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(tz)
    today = now.date()
    ua = f"({cfg['brand']} daily graphic, {cfg.get('contact_email', 'contact@example.com')})"

    towns, outlook_days = [], []
    for i, town in enumerate(cfg["towns"]):
        periods = sample_periods(i, today) if args.sample else fetch_periods(town, ua)
        towns.append({"name": town["name"], **summarize_today(periods, today)})
        if town["name"] == cfg["outlook_town"]:
            outlook_days = outlook(periods, today)
        print(f"  {town['name']}: {towns[-1]['high']}/{towns[-1]['low']} {towns[-1]['cond']}")

    SITE.mkdir(exist_ok=True)
    png = render(cfg, towns, outlook_days, now, SITE / "today.png")
    text = caption(cfg, towns, now)
    (SITE / "caption.txt").write_text(text, encoding="utf-8")
    (SITE / "today.json").write_text(json.dumps({
        "date": today.isoformat(), "generated": now.isoformat(timespec="seconds"),
        "towns": [{k: t[k] for k in ("name", "high", "low", "cond", "rain", "wind")} for t in towns],
    }, indent=2))
    build_site(cfg, towns, outlook_days, now)
    print(f"Rendered {png}")

    if args.sample or args.no_facebook:
        print("Skipping Facebook.")
        return 0
    if not (os.environ.get("FB_PAGE_ID") and os.environ.get("FB_PAGE_TOKEN")):
        print("FB_PAGE_ID / FB_PAGE_TOKEN not set; skipping Facebook.")
        return 0

    last = json.loads(STATUS.read_text()) if STATUS.exists() else {}
    if last.get("date") == today.isoformat() and not args.force:
        print(f"Already posted today (post {last.get('post_id')}); use --force to post again.")
        return 0
    res = post_facebook(cfg, png, text)
    STATUS.parent.mkdir(exist_ok=True)
    STATUS.write_text(json.dumps({"date": today.isoformat(), "post_id": res.get("post_id") or res.get("id"),
                                  "posted_at": datetime.now(tz).isoformat(timespec="seconds")}, indent=2))
    print(f"Posted to Facebook: {res}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
