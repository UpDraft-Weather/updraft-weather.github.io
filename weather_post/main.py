"""Daily Brazoria County weather graphic: fetch NWS forecast, render PNG, build the site, post to Facebook.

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
from datetime import datetime, date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from jinja2 import Environment, FileSystemLoader

from . import control, icons, notify, nws, reportcard, sponsors

ROOT = Path(__file__).resolve().parent.parent
PKG = Path(__file__).resolve().parent
SITE = ROOT / "site"
STATUS = ROOT / "status" / "last_post.json"
FONT_CDN = os.environ.get("FONT_DIR", "https://cdn.jsdelivr.net/npm/@fontsource/inter@5/files")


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


def fmt_in(x: float | None) -> str:
    """Rain amount for display: 0.42", a trace, or none."""
    if x is None:
        return "—"
    if x < 0.005:
        return '0.00"'
    return f'{x:.2f}"'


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
        "rain": _pop(day) if day else _pop(night),
        "wind": _wind(lead),
        "kind": kind,
        "icon_svg": icons.svg(kind),
        "accent": _accent(high),
        "detailed": lead.get("detailedForecast", ""),
        "qpf": None,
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
        out.append({**s, "rain": s["pop"], "qpf": None, "label": "Today" if d == today else d.strftime("%a"),
                    "icon_svg": icons.svg(kind)})
    return out[:n]


def add_grid_details(town: dict, grid: dict | None, days: list[dict] | None, now: datetime, tz) -> dict:
    """Expected rain (inches) for the rest of today, plus per-day totals for the outlook strip."""
    if not grid:
        return {}
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tz)
    town["qpf"] = nws.mm_to_in(nws.layer_sum(grid, "quantitativePrecipitation", now, midnight))
    for d in days or []:
        start = datetime.combine(d["date"], datetime.min.time(), tz)
        d["qpf"] = nws.mm_to_in(nws.layer_sum(grid, "quantitativePrecipitation",
                                              max(start, now), start + timedelta(days=1)))
    gust = nws.layer_range(grid, "windGust", now, midnight)
    feels = nws.layer_range(grid, "apparentTemperature", now, midnight)
    return {
        "gust": round(nws.kmh_to_mph(gust[1])) if gust else None,
        "feels": (round(nws.c_to_f(feels[0])), round(nws.c_to_f(feels[1]))) if feels else None,
    }


def alert_banner(alerts: list[dict], cfg: dict, tz, now: datetime) -> list[dict]:
    from .alerts import color_for, ink_for, _when
    acfg = cfg.get("alerts", {})
    order = acfg.get("post_events", []) + acfg.get("banner_extra_events", [])
    shown = [a for a in alerts if a["props"]["event"] in order]
    shown.sort(key=lambda a: order.index(a["props"]["event"]))
    out = []
    for a in shown[:2]:
        p = a["props"]
        c = color_for(p["event"])
        out.append({"event": p["event"], "until": _when(p.get("ends") or p.get("expires"), tz, now),
                    "color": c, "ink": ink_for(c)})
    return out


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
    return "https://updraft-weather.github.io"


def display_url(url: str) -> str:
    return url.removeprefix("https://")


# ---------------------------------------------------------------- render
def render_html(html: str, out_png: Path, name: str, size=(1080, 1350)) -> Path:
    work = ROOT / "build"
    work.mkdir(exist_ok=True)
    page_file = work / name
    page_file.write_text(html, encoding="utf-8")

    from playwright.sync_api import sync_playwright
    launch = {}
    if os.environ.get("CHROME_PATH"):
        launch["executable_path"] = os.environ["CHROME_PATH"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch)
        page = browser.new_page(viewport={"width": size[0], "height": size[1]}, device_scale_factor=1)
        try:
            page.goto(page_file.as_uri(), wait_until="networkidle", timeout=45000)
        except Exception as e:  # a slow font or radar image should not stop the post
            print(f"Page load warning: {e}")
        page.evaluate("document.fonts.ready")
        out_png.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out_png), full_page=False)
        browser.close()
    return out_png


def render(cfg: dict, ctx: dict, now: datetime, out_png: Path) -> Path:
    lead_kind = ctx["towns"][0]["kind"] if ctx["towns"] else "sun"
    bg = ("linear-gradient(165deg, #222E45 0%, #141C2E 55%, #0A0F1C 100%)"
          if lead_kind in ("rain", "storm", "fog", "snow", "cloud")
          else "linear-gradient(165deg, #13265A 0%, #0D1A3F 50%, #070D22 100%)")
    env = Environment(loader=FileSystemLoader(PKG), autoescape=True)
    env.filters["inch"] = fmt_in
    html = env.get_template("template.html").render(
        brand=cfg["brand"], tagline=cfg.get("tagline", ""), title=cfg["title"], website=display_url(site_url(cfg)),
        date_label=now.strftime("%A, %B %-d"), updated=now.strftime("%-I:%M %p"),
        outlook_town=cfg["outlook_town"], background=bg,
        drop=icons.DROP_GLYPH, wind=icons.WIND_GLYPH, font_dir=FONT_CDN, **ctx,
    )
    return render_html(html, out_png, "graphic.html")


def build_site(cfg: dict, ctx: dict, now: datetime) -> None:
    env = Environment(loader=FileSystemLoader(PKG), autoescape=True)
    env.filters["inch"] = fmt_in
    towns = ctx["towns"]
    lead = towns[0]
    desc = "; ".join(
        f"{t['name']} {t['high']}°/{t['low']}° {t['cond']}" if t["high"] is not None else f"{t['name']} low {t['low']}°"
        for t in towns[:3])
    html = env.get_template("site_template.html").render(
        brand=cfg["brand"], tagline=cfg.get("tagline", ""), title=cfg["title"],
        date_label=now.strftime("%A, %B %-d"), iso_date=now.date().isoformat(), year=now.year,
        updated=now.strftime("%-I:%M %p"), outlook_town=cfg["outlook_town"],
        detailed=lead.get("detailed", ""), description=f"{cfg['title']}: {desc}.",
        site_url=site_url(cfg), facebook_url=cfg.get("facebook_url", ""),
        logo=icons.LOGO, drop=icons.DROP_GLYPH, wind=icons.WIND_GLYPH,
        alert_points=[[t["lat"], t["lon"], t["name"]] for t in cfg["towns"]],
        alert_events=cfg.get("alerts", {}).get("post_events", []) + cfg.get("alerts", {}).get("banner_extra_events", []),
        radar_station=cfg.get("alerts", {}).get("radar_station", "KHGX"), alert_colors=_alert_colors(), **ctx,
    )
    (SITE / "index.html").write_text(html, encoding="utf-8")
    (SITE / "privacy.html").write_text(env.get_template("privacy_template.html").render(
        brand=cfg["brand"], site_url=site_url(cfg), logo=icons.LOGO, year=now.year), encoding="utf-8")
    (SITE / "favicon.svg").write_text(icons.LOGO, encoding="utf-8")
    (SITE / ".nojekyll").write_text("")
    build_app(cfg)
    build_web(cfg)


WEB_PAGES = ["index.html", "radar.html", "tracker.html", "severe.html", "hurricane.html", "fishing.html", "discussion.html", "climate.html",
             "report.html", "rain.html", "status.html", "advertise.html"]


def _web_version(src: Path) -> str:
    """Short fingerprint of the shared files, added to their links so a new deploy is picked up right away."""
    import hashlib
    h = hashlib.sha1()
    for f in sorted((src / "assets").glob("*")):
        h.update(f.read_bytes())
    return h.hexdigest()[:8]


def _prep_page(html: str, name: str, ver: str, base: str, in_app: bool) -> str:
    """Version the shared files and add share-preview tags (Facebook, iMessage, X) to one page."""
    html = re.sub(r'(assets/[\w-]+\.(?:css|js))(?=")', rf"\1?v={ver}", html)
    title = re.search(r"<title>(.*?)</title>", html, re.S)
    desc = re.search(r'<meta name="description" content="([^"]*)"', html)
    page = "" if name in ("index.html", "forecast.html") else name
    url = f"{base}/{page}"
    tags = [f'<link rel="canonical" href="{url}">',
            '<meta property="og:type" content="website">', '<meta property="og:site_name" content="Updraft Weather">',
            f'<meta property="og:url" content="{url}">',
            f'<meta property="og:image" content="{base}/today.png">', '<meta property="og:image:width" content="1080">',
            '<meta property="og:image:height" content="1080">', '<meta name="twitter:card" content="summary_large_image">']
    if title:
        tags.append(f'<meta property="og:title" content="{title.group(1).strip()}">')
    if desc:
        tags.append(f'<meta property="og:description" content="{desc.group(1)}">')
    if in_app:
        tags.append('<meta name="robots" content="noindex">')  # the app repeats the website; search engines should list the website
    tags += ['<link rel="preconnect" href="https://api.weather.gov" crossorigin>',
             '<link rel="dns-prefetch" href="https://api.open-meteo.com">']
    if "leaflet" in html:
        tags.append('<link rel="preconnect" href="https://server.arcgisonline.com">')
    return html.replace("</head>", "\n".join(tags) + "\n</head>", 1)


def _tide_stations() -> None:
    """Compact list of NOAA tide-prediction stations ([id, name, lat, lon, state]) so the fishing page can find the
    nearest one anywhere in the country without downloading NOAA's 2 MB list. Refreshed with each build; on failure
    the last copy stays."""
    try:
        r = requests.get("https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json",
                         params={"type": "tidepredictions"}, timeout=60)
        r.raise_for_status()
        rows = [[s["id"], s.get("name", ""), round(float(s["lat"]), 3), round(float(s["lng"]), 3), s.get("state") or ""]
                for s in r.json().get("stations", []) if s.get("lat") is not None and s.get("lng") is not None]
        if len(rows) < 1000:
            raise ValueError(f"only {len(rows)} stations")
        body = json.dumps(rows, separators=(",", ":"))
        for d in (SITE / "assets", SITE / "app" / "assets"):
            d.mkdir(parents=True, exist_ok=True)
            (d / "tides.json").write_text(body, encoding="utf-8")
        print(f"Tide stations: {len(rows)} ({len(body) // 1024} KB)")
    except Exception as e:  # never let this stop a deploy
        print("Tide station list skipped:", e)


def build_web(cfg: dict | None = None) -> None:
    """Publish the full website at the site root, and the same pages inside the app (/app/) so they open in-app on iPhone."""
    src = ROOT / "web"
    if not src.exists():
        return
    base = site_url(cfg) if cfg else "https://updraft-weather.github.io"
    ver = _web_version(src)
    app = SITE / "app"
    for f in src.rglob("*"):
        if f.is_dir():
            continue
        rel = f.relative_to(src)
        for dest, in_app in ((SITE / rel, False), (app / ("forecast.html" if rel.as_posix() == "index.html" else rel), True)):
            dest.parent.mkdir(parents=True, exist_ok=True)
            if f.suffix == ".html":
                dest.write_text(_prep_page(f.read_text(encoding="utf-8"), dest.name, ver, base, in_app), encoding="utf-8")
            else:
                shutil.copy2(f, dest)
    # the app's own pages load the shared files too: version those links the same way
    for page in (app / "index.html", app / "sw.js"):
        if page.exists():
            page.write_text(page.read_text(encoding="utf-8").replace("__WEB_VERSION__", ver), encoding="utf-8")
    _tide_stations()
    # small web copy of the morning graphic (the PNG stays for Facebook)
    png = SITE / "today.png"
    if png.exists():
        try:
            from PIL import Image
            with Image.open(png) as im:
                im.convert("RGB").save(SITE / "today.webp", "WEBP", quality=82, method=5)
        except Exception as e:  # never let this stop a deploy
            print("webp copy skipped:", e)
    # sponsor spots for the website and app (empty when there is none today)
    tz = ZoneInfo(cfg["timezone"]) if cfg else ZoneInfo("America/Chicago")
    (SITE / "sponsor.json").write_text(json.dumps(sponsors.public(datetime.now(tz).date())), encoding="utf-8")
    # search engines
    pages = "".join(f"<url><loc>{base}/{'' if p == 'index.html' else p}</loc></url>" for p in WEB_PAGES)
    (SITE / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                      f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{pages}</urlset>\n', encoding="utf-8")
    (SITE / "robots.txt").write_text(f"User-agent: *\nAllow: /\nDisallow: /beta/\nSitemap: {base}/sitemap.xml\n", encoding="utf-8")
    # old /beta/ links keep working
    (SITE / "beta").mkdir(exist_ok=True)
    (SITE / "beta" / "index.html").write_text(
        '<!DOCTYPE html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=../">'
        '<link rel="canonical" href="../"><title>Updraft</title><a href="../">Updraft Weather</a>', encoding="utf-8")


APP_ICON = """<!DOCTYPE html><html><head><style>*{{margin:0}}html,body{{width:{s}px;height:{s}px}}
body{{display:grid;place-items:center;background:radial-gradient(circle at 70% 18%,#1E3A7A 0%,#0D1A3F 48%,#070D22 100%)}}
svg{{width:{m}px;height:{m}px;filter:drop-shadow(0 {d}px {b}px rgba(61,220,255,.45))}}</style></head>
<body>{logo}</body></html>"""


def build_app(cfg: dict | None = None) -> None:
    """Copy the iPhone web app into the site and draw its home-screen icons."""
    src = ROOT / "app"
    if not src.exists():
        return
    dest = SITE / "app"
    shutil.copytree(src, dest, dirs_exist_ok=True)
    app_id = cfg.get("push", {}).get("onesignal_app_id", "") if cfg else ""
    page = dest / "index.html"
    page.write_text(page.read_text(encoding="utf-8").replace("__ONESIGNAL_APP_ID__", app_id), encoding="utf-8")
    for name, size in (("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
        html = APP_ICON.format(s=size, m=round(size * 0.62), d=round(size * 0.03), b=round(size * 0.08), logo=icons.LOGO)
        render_html(html, dest / name, f"icon-{size}.html", size=(size, size))


def _alert_colors() -> dict:
    from .alerts import COLORS
    return COLORS


def caption(cfg: dict, ctx: dict, now: datetime) -> str:
    towns = ctx["towns"]
    lead = towns[0]
    lines = [f"⬆️ {cfg['brand'].upper()} | {cfg['title']} — {now.strftime('%A, %B %-d')}"]
    lines += [f"⚠️ {b['event']} in effect until {b['until']}" for b in ctx.get("banner", [])]
    lines.append("")
    for t in towns:
        temps = " / ".join(f"{v}°" for v in (t["high"], t["low"]) if v is not None)
        rain = f"Rain {t['rain']}%"
        if t.get("qpf") is not None and t["qpf"] >= 0.01:
            rain += f" ({fmt_in(t['qpf'])})"
        lines.append(f"{icons.EMOJI.get(t['kind'], '')} {t['name']}: {temps} · {t['cond']} · {rain}")
    gauges = [g for g in ctx.get("gauges", []) if g["inches"] is not None]
    if gauges:
        lines += ["", "🌧️ Rain last 24 hrs: " + " · ".join(f"{g['name']} {fmt_in(g['inches'])}" for g in gauges)]
    if lead.get("detailed"):
        lines += ["", f"{cfg['outlook_town']}: {lead['detailed']}"]
    lines += ["", f"Full forecast: {site_url(cfg)}", cfg.get("hashtags", "")]
    return "\n".join(lines).strip()


# ---------------------------------------------------------------- facebook
def post_facebook(cfg: dict, png: Path, message: str) -> dict:
    if control.paused(cfg):
        print("Paused: not posting to Facebook or Instagram.")
        return {"paused": True}
    page_id = os.environ["FB_PAGE_ID"]
    token = os.environ["FB_PAGE_TOKEN"]
    url = f"https://graph.facebook.com/{cfg.get('graph_api_version', 'v25.0')}/{page_id}/photos"
    with png.open("rb") as fh:
        r = requests.post(url, data={"message": message, "published": "true", "access_token": token},
                          files={"source": (png.name, fh, "image/png")}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"Facebook post failed: HTTP {r.status_code}: {r.text[:500]}")
    res = r.json()
    if cfg.get("instagram", {}).get("enabled") and res.get("id"):
        try:  # Instagram is a bonus: a problem there never stops the Facebook post or the rest of the run
            print(f"Posted to Instagram: {post_instagram(cfg, res['id'], message)}")
        except Exception as e:
            print(f"Instagram post failed (Facebook post is fine): {e}")
    return res


_IG_USER: dict = {}


def post_instagram(cfg: dict, fb_photo_id: str, caption: str) -> dict:
    """Post the same graphic to the Instagram account linked to the Facebook page.

    Instagram only accepts a public JPEG link, so this reuses the copy Facebook just made of the photo.
    Needs the page token to include instagram_basic and instagram_content_publish."""
    import time
    api = f"https://graph.facebook.com/{cfg.get('graph_api_version', 'v25.0')}"
    token = os.environ["FB_PAGE_TOKEN"]

    def call(method: str, path: str, **params) -> dict:
        r = requests.request(method, f"{api}/{path}", params={**params, "access_token": token}, timeout=60)
        data = r.json() if r.content else {}
        if r.status_code != 200 or "error" in data:
            raise RuntimeError(f"{path}: HTTP {r.status_code}: {str(data)[:300]}")
        return data

    if "id" not in _IG_USER:
        acct = call("GET", os.environ["FB_PAGE_ID"], fields="instagram_business_account").get("instagram_business_account")
        if not acct:
            raise RuntimeError("No Instagram professional account is linked to the Facebook page")
        _IG_USER["id"] = acct["id"]
    ig = _IG_USER["id"]
    images = call("GET", fb_photo_id, fields="images").get("images") or []
    if not images:
        raise RuntimeError("Facebook did not return the photo's image link")
    image_url = max(images, key=lambda i: i.get("width", 0))["source"]
    container = call("POST", f"{ig}/media", image_url=image_url, caption=caption[:2150])["id"]
    for _ in range(20):  # Instagram fetches the image first; wait until it is ready
        status = call("GET", container, fields="status_code").get("status_code")
        if status == "FINISHED":
            break
        if status == "ERROR":
            raise RuntimeError("Instagram could not process the image")
        time.sleep(3)
    return call("POST", f"{ig}/media_publish", creation_id=container)


# ---------------------------------------------------------------- sample data
def post_story(cfg: dict, png: Path) -> dict:
    """Post a 1080x1920 graphic as a Facebook Page story and (if Instagram is on) an Instagram story.
    Each one is tried on its own: a problem with one never stops the other. Returns what went out."""
    import time
    if control.paused(cfg):
        print("Paused: not posting stories.")
        return {"paused": True}
    api = f"https://graph.facebook.com/{cfg.get('graph_api_version', 'v25.0')}"
    page_id, token = os.environ["FB_PAGE_ID"], os.environ["FB_PAGE_TOKEN"]
    out: dict = {}
    # the photo is uploaded once, unpublished (it doesn't appear on the page's feed), then used for both stories
    with png.open("rb") as fh:
        r = requests.post(f"{api}/{page_id}/photos", data={"published": "false", "access_token": token},
                          files={"source": (png.name, fh, "image/png")}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"Story photo upload failed: HTTP {r.status_code}: {r.text[:300]}")
    photo_id = r.json()["id"]
    try:
        r = requests.post(f"{api}/{page_id}/photo_stories", data={"photo_id": photo_id, "access_token": token}, timeout=60)
        data = r.json() if r.content else {}
        if r.status_code != 200 or "error" in data:
            raise RuntimeError(f"HTTP {r.status_code}: {str(data)[:300]}")
        out["facebook_story"] = data.get("post_id") or data.get("id") or True
        print(f"Posted Facebook story: {data}")
    except Exception as e:
        print(f"Facebook story failed: {e}")
    if cfg.get("instagram", {}).get("enabled"):
        try:
            def call(method: str, path: str, **params) -> dict:
                r = requests.request(method, f"{api}/{path}", params={**params, "access_token": token}, timeout=60)
                data = r.json() if r.content else {}
                if r.status_code != 200 or "error" in data:
                    raise RuntimeError(f"{path}: HTTP {r.status_code}: {str(data)[:300]}")
                return data
            if "id" not in _IG_USER:
                acct = call("GET", page_id, fields="instagram_business_account").get("instagram_business_account")
                if not acct:
                    raise RuntimeError("No Instagram professional account is linked to the Facebook page")
                _IG_USER["id"] = acct["id"]
            images = call("GET", photo_id, fields="images").get("images") or []
            if not images:
                raise RuntimeError("Facebook did not return the photo's image link")
            image_url = max(images, key=lambda i: i.get("width", 0))["source"]
            container = call("POST", f"{_IG_USER['id']}/media", media_type="STORIES", image_url=image_url)["id"]
            for _ in range(20):
                status = call("GET", container, fields="status_code").get("status_code")
                if status == "FINISHED":
                    break
                if status == "ERROR":
                    raise RuntimeError("Instagram could not process the story image")
                time.sleep(3)
            data = call("POST", f"{_IG_USER['id']}/media_publish", creation_id=container)
            out["instagram_story"] = data.get("id") or True
            print(f"Posted Instagram story: {data}")
        except Exception as e:
            print(f"Instagram story failed: {e}")
    return out


def sample_periods(town_idx: int, today: date) -> list[dict]:
    import random
    rnd = random.Random(town_idx)
    base_hi, base_lo = 72 + rnd.randint(-2, 3), 55 + rnd.randint(-2, 3)
    pattern = ["Partly Sunny", "Mostly Sunny", "Chance Showers And Thunderstorms", "Showers Likely",
               "Mostly Cloudy", "Sunny", "Patchy Fog then Mostly Sunny", "Sunny"]
    pops = [30, 0, 40, 70, 20, 0, 10, 0]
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


def sample_grid(town_idx: int, now: datetime) -> dict:
    start = now.replace(minute=0, second=0, microsecond=0)
    qpf = [0.8, 2.5, 0, 0, 6.1, 3.0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1.2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    return {
        "quantitativePrecipitation": {"values": [
            {"validTime": f"{(start + timedelta(hours=6 * i)).isoformat()}/PT6H", "value": v * (1 + town_idx / 10)}
            for i, v in enumerate(qpf)]},
        "windGust": {"values": [{"validTime": f"{start.isoformat()}/PT12H", "value": 38.0 + town_idx}]},
        "apparentTemperature": {"values": [{"validTime": f"{start.isoformat()}/PT6H", "value": 12.0},
                                           {"validTime": f"{(start + timedelta(hours=6)).isoformat()}/PT6H", "value": 22.5}]},
    }


# ---------------------------------------------------------------- main
def safe(fn, *a, default=None):
    try:
        return fn(*a)
    except Exception as e:  # extras must never block the daily post
        print(f"  warning: {getattr(fn, '__name__', fn)} failed: {e}")
        return default


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true", help="use built-in sample data; never posts")
    ap.add_argument("--sample-alerts", action="store_true", help="with --sample, show the alert banner")
    ap.add_argument("--no-facebook", action="store_true")
    ap.add_argument("--force", action="store_true", help="post even if already posted today")
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text())
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(tz)
    today = now.date()
    ua = f"({cfg['brand']} daily graphic, {cfg.get('contact_email', 'contact@example.com')})"

    towns, outlook_days, extras = [], [], {}
    for i, town in enumerate(cfg["towns"]):
        periods = sample_periods(i, today) if args.sample else nws.forecast_periods(town, ua)
        t = {"name": town["name"], **summarize_today(periods, today)}
        is_lead = town["name"] == cfg["outlook_town"]
        if is_lead:
            outlook_days = outlook(periods, today)
        grid = sample_grid(i, now) if args.sample else safe(nws.gridpoint, town, ua)
        ex = add_grid_details(t, grid, outlook_days if is_lead else None, now, tz)
        if is_lead:
            extras = ex
        towns.append(t)
        print(f"  {town['name']}: {t['high']}/{t['low']} {t['cond']} rain {t['rain']}% {fmt_in(t['qpf'])}")

    gauges = []
    for g in cfg.get("rain_gauges", []):
        inches = (0.42 if g["station"] == "KLBX" else 0.0) if args.sample else safe(nws.rain_last_24h, g["station"], ua, now)
        gauges.append({"name": g["name"], "inches": inches})

    lead_cfg = next(t for t in cfg["towns"] if t["name"] == cfg["outlook_town"])
    rise, sett = nws.sun_times(today, lead_cfg["lat"], lead_cfg["lon"], tz)

    if args.sample:
        from .alerts import sample_alerts
        active = sample_alerts() if args.sample_alerts else []
    else:
        active = safe(nws.active_alerts, cfg["towns"], ua, default=[])
    ctx = {
        "towns": towns, "outlook": outlook_days, "gauges": gauges,
        "sunrise": rise.strftime("%-I:%M %p"), "sunset": sett.strftime("%-I:%M %p"),
        "gust": extras.get("gust"), "feels": extras.get("feels"),
        "banner": alert_banner(active, cfg, tz, now),
        "sponsor": sponsors.active("daily", today),
    }

    SITE.mkdir(exist_ok=True)
    png = render(cfg, ctx, now, SITE / "today.png")
    text = sponsors.add_to_caption(caption(cfg, ctx, now), ctx["sponsor"])
    (SITE / "caption.txt").write_text(text, encoding="utf-8")
    (SITE / "today.json").write_text(json.dumps({
        "date": today.isoformat(), "generated": now.isoformat(timespec="seconds"),
        "towns": [{k: t[k] for k in ("name", "high", "low", "cond", "rain", "qpf", "wind")} for t in towns],
        "rain_last_24h": gauges, "sunrise": ctx["sunrise"], "sunset": ctx["sunset"],
    }, indent=2))
    build_site(cfg, ctx, now)
    print(f"Rendered {png}")
    if not args.sample:
        try:  # forecast report card: keep this morning's forecast, grade the finished days
            if not args.no_facebook:  # only the real morning forecast gets graded
                reportcard.record(today, towns[0])
            print(f"Report card: verified {reportcard.verify(ua, tz, now)} day(s).")
        except Exception as e:
            print(f"Report card skipped: {e}")

    if args.sample or args.no_facebook:
        print("Skipping Facebook and phone notifications.")
        return 0
    can_fb = bool(os.environ.get("FB_PAGE_ID") and os.environ.get("FB_PAGE_TOKEN"))
    can_push = notify.ready(cfg)
    if not (can_fb or can_push):
        print("No Facebook or OneSignal secrets set; nothing to post.")
        return 0

    last = json.loads(STATUS.read_text()) if STATUS.exists() else {}
    if last.get("date") == today.isoformat() and not args.force:
        print(f"Already posted today (post {last.get('post_id')}); use --force to post again.")
        return 0
    pushed = {}
    if can_push:
        try:
            title, body = daily_push_text(cfg, ctx, now)
            pushed = notify.send(cfg, title, body, daily=True, ttl_minutes=360)
            print(f"Sent daily notification: {pushed}")
        except Exception as e:
            print(f"Daily notification failed: {e}")
    res = post_facebook(cfg, png, text) if can_fb else {}
    STATUS.parent.mkdir(exist_ok=True)
    STATUS.write_text(json.dumps({"date": today.isoformat(), "post_id": res.get("post_id") or res.get("id"),
                                  "push_id": pushed.get("id"), "paused": bool(res.get("paused")) or None,
                                  "posted_at": datetime.now(tz).isoformat(timespec="seconds")}, indent=2))
    if res:
        print(f"Posted to Facebook: {res}")
    return 0


def daily_push_text(cfg: dict, ctx: dict, now: datetime) -> tuple[str, str]:
    lead = next((t for t in ctx["towns"] if t["name"] == cfg["outlook_town"]), ctx["towns"][0])
    temps = " / ".join(f"{v}°" for v in (lead["high"], lead["low"]) if v is not None)
    body = f"{lead['name']}: {temps}, {lead['cond']}. Rain {lead['rain']}%"
    if lead.get("qpf"):
        body += f" ({fmt_in(lead['qpf'])})"
    body += f", wind {lead['wind']}." if lead.get("wind") else "."
    for b in ctx.get("banner", [])[:1]:
        body = f"⚠️ {b['event']} until {b['until']}. " + body
    return f"⬆️ {now.strftime('%A')} forecast", body


if __name__ == "__main__":
    sys.exit(main())
