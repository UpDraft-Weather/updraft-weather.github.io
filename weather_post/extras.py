"""Extra automatic posts, on top of the 6 AM graphic and storm alerts.

  evening     every evening      Tomorrow's forecast for each town
  rainrecap   evenings after rain  Ranked 24-hour rain totals from airport gauges
  marine      Friday afternoon   Weekend wind, seas, tides and water temperature off Freeport
  weekly      Sunday evening     The past 7 days and the week ahead
  tropical    when the Gulf is active   National Hurricane Center outlook and storms in the Gulf

Runs every hour from .github/workflows/extras.yml and posts whatever is due.
Times and settings are in config.json under "extras".

  python -m weather_post.extras --check            # which posts are due now (writes due=... for the workflow)
  python -m weather_post.extras                    # post everything that is due
  python -m weather_post.extras --kind marine      # build one kind now, due or not
  python -m weather_post.extras --no-post          # render only: no Facebook, no notifications, nothing marked done
  python -m weather_post.extras --sample --kind all   # render every kind from built-in sample data (no network)
"""
from __future__ import annotations

import argparse
import html as htmllib
import json
import os
import re
import sys
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from jinja2 import Environment, FileSystemLoader

from . import icons, notify, nws, sponsors, timing
from .alerts import _sentences
from .main import (ROOT, PKG, FONT_CDN, _accent, _pop, _short, _wind, display_url, fmt_in, outlook,
                   post_facebook, render_html, site_url)

STATE = ROOT / "status" / "extras.json"
OUT = ROOT / "build"
KINDS = ("fishing", "reel", "evening", "rainrecap", "marine", "weekly", "tropical", "fishweekend")
COOPS = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
NHC_TWO = "https://www.nhc.noaa.gov/xml/TWOAT.xml"
NHC_STORMS = "https://www.nhc.noaa.gov/CurrentStorms.json"
NHC_OUTLOOK_MAP = "https://www.nhc.noaa.gov/xgtwo/two_atl_7d0.png"

DEFAULTS = {
    "fishing": {"enabled": True, "at": "05:00"},
    "fishweekend": {"enabled": True, "day": "Thursday", "at": "18:00"},
    "fishalerts": {"enabled": True, "morning": ["05:00", "08:00"], "evening": ["17:00", "20:00"]},
    "reel": {"enabled": True, "at": "07:30"},
    "evening": {"enabled": True, "at": "19:30"},
    "rainrecap": {"enabled": True, "at": "19:00", "min_inches": 0.25, "stations": [
        {"station": "KLBX", "name": "Angleton / Lake Jackson", "sub": "Brazoria County Airport", "local": True},
        {"station": "KLVJ", "name": "Pearland", "sub": "Pearland Regional Airport", "local": True},
        {"station": "KBYY", "name": "Bay City", "sub": "Bay City Municipal Airport", "local": False},
        {"station": "KGLS", "name": "Galveston", "sub": "Scholes Field", "local": False},
        {"station": "KEFD", "name": "Ellington", "sub": "Ellington Airport", "local": False},
        {"station": "KHOU", "name": "Houston Hobby", "sub": "Hobby Airport", "local": False},
        {"station": "KSGR", "name": "Sugar Land", "sub": "Sugar Land Regional Airport", "local": False},
    ]},
    "marine": {"enabled": True, "day": "Friday", "at": "15:00", "zones": ["GMZ355", "GMZ350"],
               "tide_station": "8772471", "tide_name": "Freeport Harbor", "town": "Freeport"},
    "weekly": {"enabled": True, "day": "Sunday", "at": "17:30", "station": "KLBX",
               "station_name": "Brazoria County Airport (Angleton)"},
    "tropical": {"enabled": True, "at": "09:00", "until": "21:00", "box": [18.0, 31.0, -98.0, -80.0], "min_chance": 20},
}
WINDOW_HOURS = 4  # a post is due from its time until this many hours later (GitHub's schedule can start runs late)


# ---------------------------------------------------------------- setup
def settings(cfg: dict) -> dict:
    user = cfg.get("extras", {})
    out = {"enabled": user.get("enabled", True), "smart_timing": user.get("smart_timing", True)}
    for k, d in DEFAULTS.items():
        out[k] = {**d, **(user.get(k) or {})}
    return out


def load_state() -> dict:
    try:
        s = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        s = {}
    s.setdefault("done", {})
    s.setdefault("tropical", {})
    return s


def save_state(s: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2, sort_keys=True) + "\n")


def _at(now: datetime, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.combine(now.date(), dtime(h, m), now.tzinfo)


def in_window(now: datetime, conf: dict) -> bool:
    if conf.get("day") and now.strftime("%A") != conf["day"]:
        return False
    start = _at(now, conf["at"])
    end = _at(now, conf["until"]) if conf.get("until") else start + timedelta(hours=WINDOW_HOURS)
    return start <= now < end


def env() -> Environment:
    e = Environment(loader=FileSystemLoader(PKG), autoescape=True)
    e.filters["inch"] = fmt_in
    return e


def base_ctx(cfg: dict, now: datetime, **kw) -> dict:
    return {"brand": cfg["brand"], "website": display_url(site_url(cfg)), "font_dir": FONT_CDN,
            "updated": now.strftime("%-I:%M %p"), "drop": icons.DROP_GLYPH, "wind": icons.WIND_GLYPH,
            "sponsor": sponsors.active(sponsors.CURRENT["kind"], now.date()), **kw}


def render(template: str, ctx: dict, name: str) -> Path:
    html = env().get_template(template).render(**ctx)
    return render_html(html, OUT / f"{name}.png", f"{name}.html")


def tags_line(cfg: dict) -> str:
    return cfg.get("hashtags", "#Updraft #txwx #BrazoriaCounty")


def app_line(cfg: dict) -> str:
    return f"📲 Free Updraft app + alerts: {display_url(site_url(cfg))}/app"


def clock(t: datetime) -> str:
    return t.strftime("%-I:%M %p")


def _get_json(url: str, params: dict | None = None, tries: int = 3) -> dict:
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=30, headers={"User-Agent": "Updraft weather (github.io)"})
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}"
        except (requests.RequestException, ValueError) as e:
            last = str(e)
    raise RuntimeError(f"{url}: {last}")


# ================================================================ evening: tomorrow's forecast
def evening_data(cfg: dict, ua: str, now: datetime, sample: bool = False) -> dict:
    tz = now.tzinfo
    tomorrow = now.date() + timedelta(days=1)
    towns, gust = [], None
    for i, town in enumerate(cfg["towns"]):
        periods = _sample_periods(i, now) if sample else nws.forecast_periods(town, ua)
        day = next((p for p in periods if p["isDaytime"] and _pdate(p) == tomorrow), None)
        night = next((p for p in periods if not p["isDaytime"]), None)  # tonight
        if not day:
            continue
        t = {"name": town["name"], "high": day["temperature"], "low": night["temperature"] if night else None,
             "cond": _short(day["shortForecast"]), "rain": _pop(day), "wind": _wind(day),
             "icon_svg": icons.svg(icons.classify(day["shortForecast"], True)), "accent": _accent(day["temperature"]),
             "detail": _sentences(day.get("detailedForecast", ""), 260), "qpf": None}
        grid = None if sample else _safe(nws.gridpoint, town, ua)
        if grid:
            start = datetime.combine(tomorrow, dtime(0), tz)
            t["qpf"] = nws.mm_to_in(nws.layer_sum(grid, "quantitativePrecipitation", start, start + timedelta(days=1)))
            if town["name"] == cfg["outlook_town"]:
                g = nws.layer_range(grid, "windGust", start + timedelta(hours=6), start + timedelta(hours=21))
                gust = round(nws.kmh_to_mph(g[1])) if g else None
        towns.append(t)
    if not towns:
        raise RuntimeError("No forecast for tomorrow yet")
    lead = next((t for t in towns if t["name"] == cfg["outlook_town"]), towns[0])
    lc = next(t for t in cfg["towns"] if t["name"] == lead["name"])
    rise, sett = nws.sun_times(tomorrow, lc["lat"], lc["lon"], tz)
    lows = [t for t in towns if t["low"] is not None]
    cool = min(lows, key=lambda t: t["low"]) if lows else None
    return {"towns": towns, "lead": lead, "tomorrow": tomorrow, "sunrise": clock(rise), "sunset": clock(sett),
            "coolest": f"{cool['name']} {cool['low']}°" if cool else "—", "gust": gust}


def evening_post(cfg: dict, d: dict, now: datetime) -> tuple[Path, str, tuple[str, str] | None, str]:
    day = d["tomorrow"]
    ctx = base_ctx(cfg, now, tag="Tomorrow", title=f"Tomorrow · {day.strftime('%A')}",
                   subtitle=f"Forecast for {day.strftime('%B %-d')}", date_label="Evening update",
                   background="linear-gradient(165deg, #1B1F4D 0%, #101538 50%, #070A1E 100%)",
                   glow="rgba(150,120,255,.20)", **d)
    png = render("evening.html", ctx, "evening")
    lines = [f"🌙 TOMORROW | {day.strftime('%A, %B %-d')}", ""]
    for t in d["towns"]:
        q = f" ({fmt_in(t['qpf'])})" if t["qpf"] and t["qpf"] >= 0.01 else ""
        low = f", low tonight {t['low']}°" if t["low"] is not None else ""
        lines.append(f"{t['name']}: {t['high']}° {t['cond']}, rain {t['rain']}%{q}{low}")
    lines += ["", d["lead"]["detail"], "", f"🌅 Sunrise {d['sunrise']} · Sunset {d['sunset']}", "", app_line(cfg), tags_line(cfg)]
    L = d["lead"]
    push = (f"⬆️ Tomorrow: {day.strftime('%A')}",
            f"{L['name']}: {L['high']}°, {L['cond']}. Rain {L['rain']}%." + (f" Low tonight {L['low']}°." if L["low"] is not None else ""))
    return png, "\n".join(lines), push, "evening"


# ================================================================ rain recap
def rain_data(cfg: dict, conf: dict, ua: str, now: datetime, sample: bool = False) -> dict:
    gauges = []
    for i, s in enumerate(conf["stations"]):
        inches = _sample_rain(i) if sample else _safe(nws.rain_last_24h, s["station"], ua, now)
        gauges.append({**s, "inches": None if inches is None else round(inches, 2)})
    return {"gauges": gauges}


def rain_qualifies(d: dict, conf: dict) -> bool:
    local = [g["inches"] for g in d["gauges"] if g.get("local") and g["inches"] is not None]
    return bool(local) and max(local) >= conf["min_inches"]


def rain_post(cfg: dict, d: dict, now: datetime) -> tuple[Path, str, None, str]:
    have = sorted([g for g in d["gauges"] if g["inches"] is not None], key=lambda g: -g["inches"])
    missing = [g for g in d["gauges"] if g["inches"] is None]
    top = have[0]
    mx = max(top["inches"], 0.01)
    for g in have:
        g["pct"] = max(2, round(g["inches"] / mx * 100))
    for g in missing:
        g["pct"] = 0
    local = [g["inches"] for g in have if g.get("local")]
    ctx = base_ctx(cfg, now, tag="Rain totals", title="How much rain fell", date_label=now.strftime("%A, %B %-d"),
                   subtitle=f"24 hours ending {clock(now)}", gauges=have + missing, top=top,
                   local_total=sum(local) / len(local) if local else None,
                   note=("Totals come from official National Weather Service airport gauges. "
                         "Rain can vary a lot over a few miles, so your backyard may have gotten more or less."))
    png = render("rain.html", ctx, "rainrecap")
    lines = [f"🌧️ RAIN TOTALS | 24 hours ending {clock(now)}", ""]
    lines += [f"{g['name']}: {g['inches']:.2f}\"" for g in have]
    lines += ["", "From NWS airport gauges. How much did you get? Tell us in the comments 👇", "", app_line(cfg), tags_line(cfg)]
    return png, "\n".join(lines), None, "rainrecap"


# ================================================================ marine (weekend boating & fishing)
_DIRS = {"north": "N", "northeast": "NE", "east": "E", "southeast": "SE", "south": "S", "southwest": "SW",
         "west": "W", "northwest": "NW", "variable": "Variable"}


def _sentence_with(text: str, word: str) -> str:
    for s in re.split(r"(?<=\.)\s+", text or ""):
        if word.lower() in s.lower() and not s.lower().startswith("wave detail"):
            return s.strip().rstrip(".")
    return ""


def _nums(s: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", s)]


def marine_wind(text: str) -> tuple[str, int, int]:
    """'Southeast winds 10 to 15 knots with gusts up to 25 knots' -> ('SE 10–15 kt, gusts 25', 15, 25)."""
    s = _sentence_with(text, "wind")
    if not s:
        return "—", 0, 0
    gust = re.search(r"gusts? (?:up )?to (\d+)", s)
    g = int(gust.group(1)) if gust else 0
    main = re.split(r"\s+with gusts", s)[0]
    short = main
    for k, v in sorted(_DIRS.items(), key=lambda kv: -len(kv[0])):
        short = re.sub(rf"\b{k}\b", v, short, flags=re.I)
    short = re.sub(r"\bwinds?\b\s*", "", short, flags=re.I)
    short = re.sub(r"(\d+) to (\d+) knots", r"\1–\2 kt", short)
    short = re.sub(r"around (\d+) knots", r"~\1 kt", short)
    short = re.sub(r"(\d+) knots", r"\1 kt", short)
    short = re.sub(r"\s+", " ", short).strip(" ,")
    if g:
        short += f", gusts {g}"
    nums = _nums(main)
    return short, (max(nums) if nums else 0), g


def biggest_wave(seas: str | None) -> int | None:
    """The biggest single waves to expect over a few hours, from a seas forecast ('2–4 ft', '~2 ft', '5–7 ft (to 9)').
    Forecast seas are the significant wave height: the average of the highest third of the waves. Over a few hours the
    largest single wave is usually about 1.9 times that (Rayleigh wave statistics), so we use the top of the main range x 1.9."""
    if not seas or seas == "—":
        return None
    if re.search(r"1 (ft|foot) or less|less than 1 (ft|foot)", seas, re.I):
        return 2
    s = re.sub(r"(at times|occasionally) to \d+ (ft|feet)|\(to \d+\)", "", seas)
    hs = [int(b) for _, b in re.findall(r"(\d+)\s*[–-]\s*(\d+)", s)] + [int(x) for x in re.findall(r"(\d+)(?=\s*(?:ft|feet|foot)\b)", s)]
    return max(2, round(1.9 * max(hs))) if hs else None


def marine_seas(text: str) -> tuple[str, int]:
    s = _sentence_with(text, "seas") or _sentence_with(text, "waves")
    if not s:
        return "—", 0
    if re.search(r"1 (foot|ft) or less|less than 1 (foot|ft)", s, re.I):
        return "1 ft or less", 1
    short = re.sub(r"^(Combined )?(Seas|Waves)\s*", "", s, flags=re.I)
    short = re.sub(r"(\d+) to (\d+) (feet|ft)\b", r"\1–\2 ft", short)
    short = re.sub(r"around (\d+) (feet|ft)\b", r"~\1 ft", short)
    short = re.sub(r"(\d+) feet", r"\1 ft", short).replace("occasionally", "at times")
    heights = [int(x) for x in re.findall(r"(\d+)(?= (?:feet|foot|ft)\b)", s)]   # wave heights only, never the period
    return short, (max(heights) if heights else max(_nums(s) or [0]))


def _pick_days(periods: list[dict]) -> list[tuple[dict, dict | None]]:
    """(day period, following night period) for Saturday and Sunday, or the next two days."""
    def pair(i):
        nxt = periods[i + 1] if i + 1 < len(periods) and "night" in periods[i + 1]["name"].lower() else None
        return periods[i], nxt
    idx = [i for i, p in enumerate(periods) if p["name"] in ("Saturday", "Sunday")]
    if len(idx) < 2:
        idx = [i for i, p in enumerate(periods) if "night" not in p["name"].lower() and p["name"] not in ("Rest Of Today",)][:2]
    return [pair(i) for i in idx[:2]]


def _day_date(name: str, now: datetime) -> date:
    names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    if name in names:
        return now.date() + timedelta(days=(names.index(name) - now.weekday()) % 7)
    return now.date() + timedelta(days=1 if name.lower() not in ("today", "this afternoon") else 0)


def marine_data(cfg: dict, conf: dict, ua: str, now: datetime, sample: bool = False) -> dict:
    tz = now.tzinfo
    zones = {}
    for z in conf["zones"]:
        zones[z] = _sample_marine(z) if sample else nws.get(f"{nws.API}/zones/coastal/{z}/forecast", ua)["properties"]["periods"]
    primary = zones[conf["zones"][0]]
    town = next(t for t in cfg["towns"] if t["name"] == conf["town"])
    land = _sample_periods(2, now) if sample else _safe(nws.forecast_periods, town, ua, default=[])
    advisories = []
    if not sample:
        for z in conf["zones"]:
            for f in (_safe(nws.get, f"{nws.API}/alerts/active/zone/{z}", ua, default={}) or {}).get("features", []):
                p = f["properties"]
                until = p.get("ends") or p.get("expires")
                txt = f"{p['event']} until {datetime.fromisoformat(until).astimezone(tz).strftime('%a %-I %p')}" if until else p["event"]
                if txt not in advisories:
                    advisories.append(txt)

    days, worst_wind, worst_seas, scores = [], 0, 0, []
    for dp, np_ in _pick_days(primary):
        name = dp["name"]
        dd = _day_date(name, now)
        wind, w, g = marine_wind(dp["detailedForecast"])
        seas, s = marine_seas(dp["detailedForecast"])
        # rougher of the zones for the verdict
        for z in conf["zones"][1:]:
            other = next((p for p in zones[z] if p["name"] == name), None)
            if other:
                w = max(w, marine_wind(other["detailedForecast"])[1])
                s = max(s, marine_seas(other["detailedForecast"])[1])
        night = "—"
        if np_:
            nw, _, _ = marine_wind(np_["detailedForecast"])
            ns, _ = marine_seas(np_["detailedForecast"])
            night = f"{nw}; seas {ns}"
        lp = next((p for p in land if p["isDaytime"] and _pdate(p) == dd), None)
        land_txt = f"{lp['temperature']}° · {_short(lp['shortForecast'])} · rain {_pop(lp)}%" if lp else "—"
        tides = [] if sample else _tides(conf["tide_station"], dd)
        if sample:
            tides = [{"kind": "Low", "time": "5:12a", "ft": "0.2 ft"}, {"kind": "High", "time": "1:40p", "ft": "1.1 ft"},
                     {"kind": "Low", "time": "6:05p", "ft": "0.7 ft"}, {"kind": "High", "time": "10:20p", "ft": "0.9 ft"}]
        days.append({"name": name, "date": dd.strftime("%b %-d"), "wind": wind, "seas": seas, "big": biggest_wave(seas), "night": night,
                     "land": land_txt, "tides": tides})
        worst_wind, worst_seas = max(worst_wind, w), max(worst_seas, s)
        scores.append((max(w, g * 0.7) + s * 3, name))
    if not days:
        raise RuntimeError("No marine forecast periods found")

    rough_adv = any(re.search(r"Gale|Storm|Hurricane|Tropical|Small Craft", a) for a in advisories)
    if rough_adv or worst_wind > 17 or worst_seas > 4:
        verdict = {"word": "Rough", "color": "#F87171"}
    elif worst_wind > 12 or worst_seas > 2:
        verdict = {"word": "Fair", "color": "#FBBF24"}
    else:
        verdict = {"word": "Good", "color": "#34D399"}
    why = f"Winds up to {worst_wind} kt and seas up to {worst_seas} ft nearshore."
    if len(scores) == 2 and abs(scores[0][0] - scores[1][0]) >= 4:
        why += f" {min(scores)[1]} looks like the better day."
    verdict["why"] = why

    rise, sett = nws.sun_times(_day_date(days[0]["name"], now), town["lat"], town["lon"], tz)
    water = None
    if sample:
        water = "62°F"
    else:
        wt = _safe(_get_json, COOPS, {"station": conf["tide_station"], "product": "water_temperature", "date": "latest",
                                      "units": "english", "time_zone": "lst_ldt", "format": "json", "application": "updraft"})
        try:
            water = f"{float(wt['data'][0]['v']):.0f}°F"
        except (TypeError, KeyError, IndexError, ValueError):
            water = None
    tonight = next((p for p in primary if "tonight" in p["name"].lower()), primary[0])
    tw, _, _ = marine_wind(tonight["detailedForecast"])
    ts, _ = marine_seas(tonight["detailedForecast"])
    return {"days": days, "verdict": verdict, "advisories": advisories, "water": water,
            "sunrise": clock(rise), "sunset": clock(sett), "tonight": f"{tw}; {ts}"}


def _tides(station: str, d: date) -> list[dict]:
    data = _safe(_get_json, COOPS, {"station": station, "product": "predictions", "datum": "MLLW", "interval": "hilo",
                                    "begin_date": d.strftime("%Y%m%d"), "end_date": d.strftime("%Y%m%d"),
                                    "units": "english", "time_zone": "lst_ldt", "format": "json", "application": "updraft"})
    out = []
    for p in (data or {}).get("predictions", []):
        t = datetime.strptime(p["t"], "%Y-%m-%d %H:%M")
        out.append({"kind": "High" if p["type"] == "H" else "Low",
                    "time": t.strftime("%-I:%M%p").lower().replace("am", "a").replace("pm", "p"),
                    "ft": f"{float(p['v']):.1f} ft"})
    return out


def marine_post(cfg: dict, conf: dict, d: dict, now: datetime) -> tuple[Path, str, tuple[str, str], str]:
    ctx = base_ctx(cfg, now, tag="Marine", title="Weekend on the Water", date_label=now.strftime("%A, %B %-d"),
                   subtitle="Freeport · Surfside · San Luis Pass · nearshore out 20 NM",
                   background="linear-gradient(165deg, #0B3A5B 0%, #0A2643 50%, #061325 100%)",
                   glow="rgba(61,220,255,.25)", source="Data: NWS marine forecast · NOAA tides", **d)
    png = render("marine.html", ctx, "marine")
    lines = [f"🎣 WEEKEND ON THE WATER | {d['verdict']['word'].upper()}", "", d["verdict"]["why"]]
    lines += [f"⚠️ {a}" for a in d["advisories"]]
    for x in d["days"]:
        tides = ", ".join(f"{t['kind'].lower()} {t['time']}" for t in x["tides"])
        lines += ["", f"{x['name'].upper()} ({x['date']})", f"🌬️ Wind: {x['wind']}", f"🌊 Seas: {x['seas']}" + (f" (biggest waves ~{x['big']} ft)" if x.get("big") else ""),
                  f"🌙 Night: {x['night']}", f"🏖️ Land: {x['land']}"]
        if tides:
            lines.append(f"⏱️ Tides ({conf['tide_name']}): {tides}")
    if d["water"]:
        lines += ["", f"🌡️ Water temp at {conf['tide_name']}: {d['water']}"]
    lines += ["", "Seas are the NWS forecast of typical wave heights; the biggest waves over a few hours run about twice that.",
              "Our quick read of the NWS coastal waters forecast for small boats. Always check conditions before you go.",
              "", app_line(cfg), tags_line(cfg) + " #TexasFishing"]
    first = d["days"][0]
    push = (f"🎣 Weekend on the water: {d['verdict']['word']}",
            f"{first['name']}: {first['wind']}, seas {first['seas']}." + (f" Water {d['water']}." if d["water"] else ""))
    return png, "\n".join(lines), push, "marine"


# ================================================================ weekly recap
def weekly_data(cfg: dict, conf: dict, ua: str, now: datetime, sample: bool = False) -> dict:
    tz = now.tzinfo
    days = [now.date() - timedelta(days=i) for i in range(6, -1, -1)]
    stats = {d: {"temps": [], "gust": 0.0, "rain": {}, "reported": False} for d in days}
    feats = _sample_obs(now) if sample else _observations(conf["station"], ua,
                                                         datetime.combine(days[0], dtime(0), tz), now)
    for p in feats:
        t = datetime.fromisoformat(p["timestamp"]).astimezone(tz)
        d = t.date()
        if d not in stats:
            continue
        v = (p.get("temperature") or {}).get("value")
        if v is not None:
            stats[d]["temps"].append(nws.c_to_f(v))
        for k in ("windGust", "windSpeed"):
            w = (p.get(k) or {}).get("value")
            if w is not None:
                stats[d]["gust"] = max(stats[d]["gust"], nws.kmh_to_mph(w))
        r = (p.get("precipitationLastHour") or {}).get("value")
        if r is not None:
            stats[d]["reported"] = True
            key = (t.astimezone(timezone.utc) - timedelta(minutes=54)).replace(minute=0, second=0, microsecond=0)
            stats[d]["rain"][key] = max(stats[d]["rain"].get(key, 0.0), float(r))
    past = []
    for d in days:
        s = stats[d]
        past.append({"date": d, "label": "Today" if d == now.date() else d.strftime("%a"),
                     "hi": round(max(s["temps"])) if s["temps"] else None,
                     "lo": round(min(s["temps"])) if s["temps"] else None,
                     "rain": sum(s["rain"].values()) / 25.4 if s["reported"] else (0.0 if s["temps"] else None),
                     "gust": round(s["gust"]) if s["gust"] else None})
    have = [x for x in past if x["hi"] is not None]
    if len(have) < 4:
        raise RuntimeError("Not enough observations for a weekly recap")
    gmin, gmax = min(x["lo"] for x in have), max(x["hi"] for x in have)
    span = max(gmax - gmin, 1)
    for x in have:
        x["top"] = round(14 + (gmax - x["hi"]) / span * 62)
        x["bottom"] = round(14 + (x["lo"] - gmin) / span * 62)
    warm = max(have, key=lambda x: x["hi"])
    cool = min(have, key=lambda x: x["lo"])
    rains = [x for x in past if x["rain"] is not None]
    total = sum(x["rain"] for x in rains)
    wet = max(rains, key=lambda x: x["rain"]) if rains else None
    gusts = [x for x in have if x["gust"]]
    windy = max(gusts, key=lambda x: x["gust"]) if gusts else None
    dn = lambda x: x["date"].strftime("%A")
    hl = {"warm": {"v": f"{warm['hi']}°", "s": dn(warm)}, "cool": {"v": f"{cool['lo']}°", "s": dn(cool)},
          "rain": {"v": f'{total:.2f}"', "s": f"Most on {dn(wet)}" if wet and wet["rain"] >= 0.01 else "A dry week"},
          "wind": {"v": f"{windy['gust']} mph" if windy else "—", "s": dn(windy) if windy else ""}}
    lead = next(t for t in cfg["towns"] if t["name"] == cfg["outlook_town"])
    periods = _sample_periods(0, now) if sample else nws.forecast_periods(lead, ua)
    ahead = outlook(periods, now.date() + timedelta(days=1), 7)
    for x in ahead:
        x["label"] = x["date"].strftime("%a")
    return {"past": past, "hl": hl, "outlook": ahead, "station_name": conf["station_name"],
            "outlook_town": cfg["outlook_town"], "total": total}


def _observations(station: str, ua: str, start: datetime, end: datetime) -> list[dict]:
    url = f"{nws.API}/stations/{station}/observations"
    params = {"start": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "end": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    out = []
    for _ in range(8):  # NWS pages at 500 reports
        data = nws.get(url, ua, params=params)
        out += [f["properties"] for f in data.get("features", [])]
        nxt = (data.get("pagination") or {}).get("next")
        if not nxt or not data.get("features"):
            break
        url, params = nxt, None
    return out


def weekly_post(cfg: dict, d: dict, now: datetime) -> tuple[Path, str, None, str]:
    start = d["past"][0]["date"]
    ctx = base_ctx(cfg, now, tag="Weekly", title="Week in Review",
                   subtitle=f"{start.strftime('%b %-d')} – {now.strftime('%b %-d')} · and what's next",
                   date_label=now.strftime("%A, %B %-d"), **d)
    png = render("weekly.html", ctx, "weekly")
    hl = d["hl"]
    lines = [f"📅 WEEK IN REVIEW | {start.strftime('%b %-d')} – {now.strftime('%b %-d')}", "",
             f"🔥 Warmest: {hl['warm']['v']} ({hl['warm']['s']})", f"🥶 Coolest: {hl['cool']['v']} ({hl['cool']['s']})",
             f"🌧️ Rain: {hl['rain']['v']} ({hl['rain']['s'].lower()})"]
    if hl["wind"]["v"] != "—":
        lines.append(f"💨 Top gust: {hl['wind']['v']} ({hl['wind']['s']})")
    lines += ["", f"THE WEEK AHEAD ({d['outlook_town']})"]
    for x in d["outlook"]:
        r = f", {x['rain']}% rain" if x["rain"] >= 20 else ""
        lines.append(f"{x['date'].strftime('%a')}: {x['high'] if x['high'] is not None else '—'}°/"
                     f"{x['low'] if x['low'] is not None else '—'}°{r}")
    lines += ["", f"Past week from NWS observations at {d['station_name']}.", "", app_line(cfg), tags_line(cfg)]
    return png, "\n".join(lines), None, "weekly"


# ================================================================ tropical
GULF_WORDS = re.compile(r"\bGulf\b|Bay of Campeche|Yucat[aá]n|northwestern Caribbean|western Caribbean", re.I)
CLASS = {"HU": "Hurricane", "TS": "Tropical Storm", "TD": "Tropical Depression", "STS": "Subtropical Storm",
         "SD": "Subtropical Depression", "PTC": "Potential Tropical Cyclone", "PC": "Post-Tropical Cyclone",
         "MH": "Major Hurricane"}


def parse_two(text: str) -> list[dict]:
    """Numbered areas from the NHC Tropical Weather Outlook with their 2- and 7-day formation chances."""
    text = htmllib.unescape(re.sub(r"<br\s*/?>", "\n", text or "", flags=re.I))
    text = re.sub(r"<[^>]+>", "", text)
    areas = []
    for m in re.finditer(r"(?ms)^\s*(\d)\.\s*(.+?)(?=^\s*\d\.\s|^\s*\$\$|\Z)", text):
        body = re.sub(r"\s+", " ", m.group(2)).strip()
        c2 = re.search(r"48 hours\W+(low|medium|high)\W+(\d+) percent", body, re.I)
        c7 = re.search(r"7 days\W+(low|medium|high)\W+(\d+) percent", body, re.I)
        if not (c2 or c7):
            continue
        head = body.split(":", 1)[0] if ":" in body[:120] else ""
        desc = body.split(":", 1)[1] if head else body
        desc = re.split(r"\* Formation chance", desc)[0].strip()
        areas.append({"head": head.strip(), "desc": desc, "gulf": bool(GULF_WORDS.search(body)),
                      "c2": int(c2.group(2)) if c2 else 0, "c7": int(c7.group(2)) if c7 else 0})
    return areas


def _level(p: int) -> str:
    return "high" if p >= 60 else "medium" if p >= 40 else "low"


def tropical_data(cfg: dict, conf: dict, now: datetime, sample: bool = False) -> dict:
    if sample:
        rss, storms_raw = _SAMPLE_TWO, [{"id": "al052027", "binNumber": "AT5", "name": "Ernesto", "classification": "TS",
                                         "intensity": "50", "pressure": "998", "latitudeNumeric": 24.1, "longitudeNumeric": -91.3,
                                         "latitude": "24.1N", "longitude": "91.3W"}]
    else:
        r = requests.get(NHC_TWO, timeout=30, headers={"User-Agent": "Updraft weather"})
        r.raise_for_status()
        m = re.search(r"<item>.*?<description>(.*?)</description>", r.text, re.S)
        rss = (m.group(1) if m else r.text).replace("<![CDATA[", "").replace("]]>", "")
        storms_raw = (_safe(_get_json, NHC_STORMS) or {}).get("activeStorms", []) or []
    lat0, lat1, lon0, lon1 = conf["box"]
    storms = []
    for s in storms_raw:
        try:
            lat, lon = float(s.get("latitudeNumeric")), float(s.get("longitudeNumeric"))
        except (TypeError, ValueError):
            continue
        if not (lat0 <= lat <= lat1 and lon0 <= lon <= lon1):
            continue
        cls = CLASS.get(s.get("classification", ""), "Tropical system")
        facts = []
        try:
            facts.append(f"Winds {round(int(s['intensity']) * 1.15078 / 5) * 5} mph")
        except (KeyError, TypeError, ValueError):
            pass
        if s.get("pressure"):
            facts.append(f"{s['pressure']} mb")
        facts.append(f"near {s.get('latitude', f'{lat}N')}, {s.get('longitude', f'{-lon}W')}")
        b = s.get("binNumber", "")
        bin2 = f"{b[:2]}{int(b[2:]):02d}" if len(b) > 2 and b[2:].isdigit() else ""
        storms.append({"id": s.get("id", ""), "name": s.get("name", ""), "cls": cls,
                       "title": f"{cls} {s.get('name', '')}".strip(), "facts": " · ".join(facts),
                       "cone": f"https://www.nhc.noaa.gov/storm_graphics/{bin2}/{s.get('id', '').upper()}_5day_cone_with_line_and_wind.png" if bin2 else None})
    areas = [a for a in parse_two(rss) if a["gulf"] and a["c7"] >= conf["min_chance"]]
    for a in areas:
        a["text"] = (a["head"] + ": " if a["head"] else "") + _sentences(a["desc"], 150 if len(areas) > 1 else 220)
        a["c2_level"], a["c7_level"] = _level(a["c2"]), _level(a["c7"])
    top = max([a["c7"] for a in areas] + [0])
    level = 3 if storms else 2 if top >= 60 else 1 if top >= 40 else 0 if areas else -1
    return {"storms": storms, "areas": areas, "level": level, "relevant": bool(storms or areas), "top7": top}


def tropical_post(cfg: dict, d: dict, now: datetime, state: dict) -> tuple[Path, str, tuple[str, str] | None, str]:
    storms, areas = d["storms"], d["areas"]
    accent = "#FF5A5F" if storms else "#FF9F0A"
    title = storms[0]["title"] if len(storms) == 1 else "Tropical Update"
    sub = "In the Gulf" if storms else "Gulf development chances · National Hurricane Center"
    map_url = (storms[0]["cone"] if storms and storms[0]["cone"] else NHC_OUTLOOK_MAP) + f"?t={int(now.timestamp())}"
    ctx = base_ctx(cfg, now, tag="Tropics", title=title, subtitle=sub, date_label=now.strftime("%A, %B %-d"),
                   background="linear-gradient(165deg, #3A1430 0%, #1E0F2E 50%, #0B0716 100%)", glow="rgba(255,90,95,.22)",
                   accent=accent, map_url=map_url, source="Source: National Hurricane Center",
                   calm_text="", **d)
    png = render("tropical.html", ctx, "tropical")
    lines = [f"🌀 TROPICAL UPDATE | {now.strftime('%A, %B %-d')}", ""]
    for s in storms:
        lines += [f"{s['title'].upper()} is in the Gulf. {s['facts']}.", ""]
    for a in areas:
        lines += [f"• {a['text']}", f"  Chance of development: {a['c2']}% in 2 days, {a['c7']}% in 7 days.", ""]
    lines += ["Nothing here is a forecast for our towns by itself. Follow the National Hurricane Center (nhc.noaa.gov) "
              "and NWS Houston/Galveston for official information. We'll post updates as things change.",
              "", app_line(cfg), tags_line(cfg) + " #HurricaneSeason"]
    prev = state.get("tropical", {})
    new_storms = [s for s in storms if s["id"] not in prev.get("storms", [])]
    push = None
    if new_storms:
        s = new_storms[0]
        push = (f"🌀 {s['title']} in the Gulf", f"{s['facts']}. Tap for the latest from Updraft.")
    elif d["level"] > prev.get("level", -1) and d["level"] >= 1:
        push = ("🌀 Tropical update", f"The hurricane center gives an area in the Gulf a {d['top7']}% chance of development in 7 days.")
    return png, "\n".join(lines), push, "tropical"


# ================================================================ helpers + samples
def _pdate(p: dict) -> date:
    return datetime.fromisoformat(p["startTime"]).date()


def _safe(fn, *a, default=None):
    try:
        return fn(*a)
    except Exception as e:  # one missing source should not stop the post
        print(f"  {getattr(fn, '__name__', fn)} failed: {e}")
        return default


def _sample_periods(i: int, now: datetime) -> list[dict]:
    from .main import sample_periods
    return sample_periods(i, now.date())


def _sample_rain(i: int) -> float | None:
    return [1.84, 0.62, 2.31, 0.18, 0.95, 1.12, None][i % 7]


_SAMPLE_Z = {
    "GMZ355": ["Southeast winds 10 to 15 knots. Seas 2 to 3 feet.",
               "Southeast winds 10 to 15 knots. Seas 2 to 4 feet. Wave Detail: Southeast 3 feet at 5 seconds.",
               "South winds 15 to 20 knots with gusts up to 25 knots. Seas 3 to 5 feet.",
               "South winds 10 to 15 knots. Seas 2 to 4 feet.",
               "Southwest winds 5 to 10 knots. Seas 1 to 2 feet.",
               "West winds around 10 knots. Seas 1 foot or less."],
}


def _sample_marine(zone: str) -> list[dict]:
    texts = _SAMPLE_Z.get(zone, _SAMPLE_Z["GMZ355"])
    names = ["This Afternoon", "Tonight", "Saturday", "Saturday Night", "Sunday", "Sunday Night"]
    return [{"name": n, "detailedForecast": t} for n, t in zip(names, texts)]


def _sample_obs(now: datetime) -> list[dict]:
    import math
    out = []
    for h in range(7 * 24):
        t = now - timedelta(hours=h)
        base = 15 + 3 * math.sin(h / 40)
        temp = base + 6 * math.sin((t.hour - 9) / 24 * 2 * math.pi)
        rain = 4.0 if 30 <= h <= 34 else (1.5 if 100 <= h <= 101 else 0.0)
        out.append({"timestamp": t.astimezone(timezone.utc).isoformat(), "temperature": {"value": temp},
                    "windGust": {"value": 40.0 if h == 31 else None}, "windSpeed": {"value": 15.0},
                    "precipitationLastHour": {"value": rain}})
    return out


_SAMPLE_TWO = """Tropical Weather Outlook<br>
NWS National Hurricane Center Miami FL<br>
For the North Atlantic...Caribbean Sea and the Gulf of America:<br>
<br>
1. Southwestern Gulf (AL94):<br>
Showers and thunderstorms associated with a broad area of low pressure over the Bay of Campeche have become better organized.
Environmental conditions are conducive for development, and a tropical depression is likely to form during the next couple of days
while it moves northwestward toward the western Gulf coast.<br>
* Formation chance through 48 hours...medium...50 percent.<br>
* Formation chance through 7 days...high...70 percent.<br>
<br>
2. Central Tropical Atlantic:<br>
A tropical wave is producing disorganized showers.<br>
* Formation chance through 48 hours...low...near 0 percent.<br>
* Formation chance through 7 days...low...10 percent.<br>
$$
"""


# ================================================================ fishing
def _fishing_data(cfg: dict, now: datetime, sample: bool, fresh: bool = False) -> dict:
    from . import fishing
    data = None if fresh else fishing.load()
    if sample or fresh or fishing.stale(data, now):
        data = fishing.build(cfg, now, sample=sample)
        if not sample:
            fishing.save(data)
    return data


def _river_line(data: dict) -> dict:
    r = next((x for x in data.get("rivers", []) if x.get("cfs") is not None), None)
    if not r:
        return {"name": "Brazos River", "flow": "—"}
    short = {"lowest on record for the date": "record low", "much below normal": "very low", "below normal": "low",
             "normal": "normal", "above normal": "high", "much above normal": "very high",
             "highest on record for the date": "record high"}.get(r.get("status") or "")
    trend = r["trend"] if r["trend"] != "steady" else ""
    word = " & ".join(x for x in (short, trend) if x) or r["trend"]
    return {"name": r["name"], "flow": f"{r['cfs']:,} cfs · {word}",
            "detail": f"{r['cfs']:,} cfs, {r['status']}" + (f" (normal is about {r['normal_cfs']:,})" if r.get("normal_cfs") else "") + (f", {trend}" if trend else "")
            if r.get("status") else f"{r['cfs']:,} cfs · {r['trend']}"}


def _adv_lines(data: dict, tz) -> list[str]:
    out = []
    for a in data.get("advisories", []):
        if a.get("ends"):
            out.append(f"{a['event']} until {datetime.fromisoformat(a['ends']).astimezone(tz).strftime('%a %-I %p')}")
        else:
            out.append(a["event"])
    return out


def fishing_post(cfg: dict, data: dict, now: datetime) -> tuple[Path, str, tuple[str, str], str]:
    from . import fishing
    day = data["days"][0]
    wt = f"{data['water_temp_f']:.0f}°F" if data.get("water_temp_f") is not None else "—"
    ctx = base_ctx(cfg, now, tag="Fishing", title="Fishing Report", date_label=now.strftime("%A, %B %-d"),
                   subtitle="Christmas Bay · Freeport jetties · Surfside · Brazos & San Bernard",
                   background="linear-gradient(165deg, #0B4A4A 0%, #0A2A43 52%, #061325 100%)",
                   glow="rgba(52,211,153,.22)", source="Data: NWS · NOAA tides · USGS rivers",
                   day=day, waters=fishing.WATERS, water_temp=wt, river=_river_line(data),
                   advisories=_adv_lines(data, now.tzinfo), tide_name=data["tide_station"])
    day.setdefault("seas_near_big", biggest_wave(day.get("seas_near")))
    day.setdefault("seas_off_big", biggest_wave(day.get("seas_off")))
    png = render("fishing.html", ctx, "fishing")
    r = day["ratings"]
    lines = [f"🎣 FISHING REPORT | {now.strftime('%a %b %-d')}", ""]
    if day.get("best"):
        lines.append(f"⏰ Best bite: {day['best']['label']} ({day['best']['why']})")
    lines.append(f"{day['moon']['emoji']} {day['moon']['name']}, {day['moon']['illum']}% lit")
    lines += [f"⚠️ {a}" for a in _adv_lines(data, now.tzinfo)]
    lines.append("")
    for key, name in fishing.WATERS:
        lines.append(f"{('🐟' * r[key]['fish']) or '➖'} {name}: {r[key]['label']} ({r[key]['why']})")
    tides = ", ".join(f"{t['kind'].lower()} {t['time']}" for t in day["tides"])
    majors = ", ".join(w["label"] for w in day["solunar"]["major"])
    minors = ", ".join(w["label"] for w in day["solunar"]["minor"])
    lines += ["", f"🌊 Tides ({data['tide_station']}): {tides or 'n/a'}", f"🌙 Major: {majors or '—'} · Minor: {minors or '—'}",
              f"🌬️ Wind {day['wind']} · Seas {day['seas_near']} nearshore, {day['seas_off']} offshore"
              + (f" (biggest waves ~{day['seas_near_big']} ft nearshore)" if day.get("seas_near_big") else ""),
              f"🌡️ Water {wt} · {_river_line(data)['name']} {_river_line(data).get('detail', _river_line(data)['flow'])}",
              "", "Updraft's read of NWS, NOAA and USGS data. Check conditions and TPWD regulations before you go.",
              "", app_line(cfg) + " (Fishing tab: 5-day outlook)", tags_line(cfg) + " #TexasFishing #FreeportTX #Surfside"]
    top = sorted(fishing.WATERS, key=lambda w: -r[w[0]]["score"])[:2]
    push = ("🎣 Today's fishing report",
            " · ".join(f"{n}: {r[k]['label']}" for k, n in top) + (f". Best bite {day['best']['label']}." if day.get("best") else "."))
    return png, "\n".join(lines), push, "fishing"


def fishweekend_post(cfg: dict, data: dict, now: datetime) -> tuple[Path, str, tuple[str, str], str]:
    from . import fishing
    days = [d for d in data["days"] if d["name"] in ("Saturday", "Sunday")] or data["days"][1:3]
    if not days:
        raise RuntimeError("Weekend days are not in the forecast yet")
    best = max(((d, k) for d in days for k, _ in fishing.WATERS), key=lambda dk: dk[0]["ratings"][dk[1]]["score"])
    bd, bk = best
    bname = dict(fishing.WATERS)[bk]
    r = bd["ratings"][bk]
    pick = {"emoji": "🎣", "title": f"{bd['name']}: {bname} ({r['label']})", "why": r["why"] + (f" · best bite {bd['best']['label']}" if bd.get("best") else "")}
    ctx = base_ctx(cfg, now, tag="Fishing", title="Weekend Fishing Outlook", date_label=now.strftime("%A, %B %-d"),
                   subtitle="Bay & jetty · Surf · Offshore · Rivers",
                   background="linear-gradient(165deg, #0B4A4A 0%, #0A2A43 52%, #061325 100%)",
                   glow="rgba(52,211,153,.22)", source="Data: NWS · NOAA tides · USGS rivers",
                   days=days[:2], waters=fishing.WATERS, pick=pick)
    for d in days[:2]:
        d.setdefault("seas_near_big", biggest_wave(d.get("seas_near")))
    png = render("fishweekend.html", ctx, "fishweekend")
    lines = ["🎣 WEEKEND FISHING OUTLOOK", "", f"⭐ Our pick: {pick['title']}, {r['why']}", ""]
    for d in days[:2]:
        lines.append(f"{d['name'].upper()} ({d['label'].split(' ', 1)[1]}) {d['moon']['emoji']}")
        for key, name in fishing.WATERS:
            lines.append(f"{('🐟' * d['ratings'][key]['fish']) or '➖'} {name}: {d['ratings'][key]['label']}")
        lines.append(f"🌬️ {d['wind']} · 🌊 seas {d['seas_near']}" + (f" (biggest ~{d['seas_near_big']} ft)" if d.get("seas_near_big") else "") + (f" · ⏰ best bite {d['best']['label']}" if d.get("best") else ""))
        lines.append("")
    lines += ["The outlook updates daily in the app. Check conditions and TPWD regulations before you go.", "",
              app_line(cfg) + " (Fishing tab)", tags_line(cfg) + " #TexasFishing #WeekendFishing"]
    push = ("🎣 Weekend fishing outlook", f"Our pick: {pick['title']}.")
    return png, "\n".join(lines), push, "fishing"


def fishing_alerts(cfg: dict, conf: dict, state: dict, data: dict, now: datetime, send: bool) -> None:
    """Heads-up notifications for standout days (sent at most once per day and type of fishing)."""
    from . import fishing
    c = conf["fishalerts"]
    if not c.get("enabled", True):
        return
    in_m = _at(now, c["morning"][0]) <= now < _at(now, c["morning"][1])
    in_e = _at(now, c["evening"][0]) <= now < _at(now, c["evening"][1])
    if not (in_m or in_e):
        return
    sent = state.setdefault("fishalerts", {})
    for k in [k for k in sent if k < (now.date() - timedelta(days=3)).isoformat()]:
        sent.pop(k)
    for cand in fishing.alert_candidates(data, now):
        key = cand["date"]
        if cand["water"] in sent.get(key, []):
            continue
        title, body = fishing.alert_text(cand)
        print(f"fishing alert: {title} | {body}")
        if send:
            try:
                print(notify.send(cfg, title, body, tag="fishgood", ttl_minutes=360,
                                  url=cfg.get("push", {}).get("open_url", "") + "#fishing"))
            except Exception as e:
                print(f"fishing alert failed: {e}")
                continue
            sent.setdefault(key, []).append(cand["water"])
        break  # one alert per run at most


# ================================================================ run
def _day_ok(c: dict, now: datetime) -> bool:
    return not c.get("day") or now.strftime("%A") == c["day"]


def smart(conf: dict) -> bool:
    return conf.get("smart_timing", True)


def make_plan(cfg: dict, conf: dict, state: dict, now: datetime, sample: bool = False) -> dict:
    """Today's smart schedule for the posts that haven't gone out yet (see timing.py)."""
    today = now.date().isoformat()
    wanted = [k for k in timing.WINDOWS
              if conf[k].get("enabled", True) and _day_ok(conf[k], now) and state["done"].get(k) != today]
    sig = None
    if any(k in wanted for k in ("reel", "evening", "rainrecap")):
        try:
            sig = timing.weather_signals(cfg, now, sample)
        except Exception as e:
            print(f"timing: weather check failed ({e}); using audience and usual times")
    if sig and "rainrecap" in wanted and sig["rain_today_in"] < 0.1 and not sig["raining_now"]:
        wanted.remove("rainrecap")  # dry so far today: don't hold a time for it
    best = None
    if "fishing" in wanted:
        try:
            from . import fishing
            data = fishing.load() or {}
            day = next((x for x in data.get("days", []) if x.get("date", "")[:10] == today), (data.get("days") or [{}])[0])
            best = day.get("best")
        except Exception:
            pass
    picks = timing.plan_day(cfg, conf, now, wanted, sig, timing.load_audience(), best)
    if picks:
        print(f"Today's plan ({now:%a %b %-d}):")
        timing.print_plan(picks)
    return {"picks": picks, "sig": sig}


def due_kinds(cfg: dict, conf: dict, state: dict, now: datetime, plan: dict | None = None) -> list[str]:
    today = now.date().isoformat()
    out = []
    for k in KINDS:
        c = conf[k]
        if not c.get("enabled", True):
            continue
        if smart(conf) and plan is not None and k in timing.WINDOWS:
            p = plan["picks"].get(k)
            if p and timing.is_due(p, now):
                out.append(k)
            continue
        if not in_window(now, c):
            continue
        if k == "tropical":
            out.append(k)  # decided after looking at the NHC data (posts at most once a day unless a new storm appears)
        elif state["done"].get(k) != today:
            out.append(k)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--kind", default="auto", help="auto, all, or one of: " + ", ".join(KINDS))
    ap.add_argument("--no-post", action="store_true")
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--fishdata", action="store_true", help="refresh the fishing outlook (if stale) and send good-fishing alerts")
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text())
    conf = settings(cfg)
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(tz)
    ua = f"({cfg['brand']} extras, {cfg.get('contact_email', 'contact@example.com')})"
    state = load_state()
    forced = args.kind not in ("auto", "")
    if args.fishdata:
        try:
            data = _fishing_data(cfg, now, args.sample)
            print(f"fishing data: {data['generated']} ({len(data['days'])} days)")
            fishing_alerts(cfg, conf, state, data, now, send=not (args.no_post or args.sample) and notify.ready(cfg))
            if not (args.no_post or args.sample):
                save_state(state)
        except Exception as e:
            print(f"fishing data failed: {e}")
        return 0
    if not conf["enabled"] and not forced:
        print("Extra posts are turned off in config.json.")
        return 0
    plan = None
    if smart(conf) and not forced:
        if args.check and not args.sample:
            timing.refresh_audience(cfg, now)
        plan = make_plan(cfg, conf, state, now, args.sample)
        if args.check and not args.sample:
            timing.save_plan(now, plan["picks"], plan["sig"])
    kinds = list(KINDS) if args.kind == "all" else [args.kind] if forced else due_kinds(cfg, conf, state, now, plan)
    unknown = [k for k in kinds if k not in KINDS]
    if unknown:
        sys.exit(f"Unknown kind: {unknown}")

    # Cheap look-before-render for posts that depend on the weather itself.
    cache: dict = {}
    ready = []
    for k in kinds:
        try:
            if k == "rainrecap":
                cache[k] = rain_data(cfg, conf[k], ua, now, args.sample)
                if not forced and not rain_qualifies(cache[k], conf[k]):
                    print("rainrecap: not enough rain today; skipping")
                    continue
            if k == "tropical":
                cache[k] = tropical_data(cfg, conf[k], now, args.sample)
                prev = state["tropical"]
                new_storm = any(s["id"] not in prev.get("storms", []) for s in cache[k]["storms"])
                if not forced and not (cache[k]["relevant"] and (prev.get("date") != now.date().isoformat() or new_storm)):
                    if not cache[k]["relevant"] and prev.get("level", -1) != -1 and not args.check and not args.no_post:
                        state["tropical"] = {"date": prev.get("date"), "level": -1, "storms": []}  # quiet again
                        save_state(state)
                    print("tropical: nothing new in the Gulf; skipping")
                    continue
            ready.append(k)
        except Exception as e:
            print(f"{k}: data check failed: {e}")
    print(f"Due now ({now:%a %-I:%M %p}): {ready or 'nothing'}")
    if args.check:
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a") as fh:
                fh.write(f"due={' '.join(ready)}\n")
        return 0

    publish = not (args.no_post or args.sample)
    can_fb = publish and bool(os.environ.get("FB_PAGE_ID") and os.environ.get("FB_PAGE_TOKEN"))
    can_push = publish and notify.ready(cfg)
    failed = False
    for k in ready:
        key = f"{now.date().isoformat()} {k}"
        if publish and plan and k in plan["picks"]:
            import time as _time
            wait = (plan["picks"][k]["at"] - datetime.now(tz)).total_seconds()
            if 0 < wait <= timing.LOOKAHEAD * 60:
                print(f"{k}: waiting {wait / 60:.0f} min for its planned time ({timing._hm(plan['picks'][k]['at'])})")
                _time.sleep(wait)
            now = datetime.now(tz)
        if publish and k != "tropical" and not timing.claim(key):
            print(f"{k}: another run already posted it today; skipping")
            continue
        sponsors.CURRENT["kind"] = k
        try:
            if k == "reel":
                from . import reel
                mp4, text = reel.build_video(cfg, now, args.sample)
                text = sponsors.add_to_caption(text, sponsors.active("reel", now.date()))
                print(f"reel: rendered {mp4} ({mp4.stat().st_size // 1024} KB)")
                if not publish:
                    if args.no_post:
                        prev = ROOT / "preview"
                        prev.mkdir(exist_ok=True)
                        (prev / "reel.mp4").write_bytes(mp4.read_bytes())
                        (prev / "reel.txt").write_text(text, encoding="utf-8")
                    continue
                if can_fb:
                    print(f"reel: posted {reel.publish(cfg, mp4, text)}")
                state["done"][k] = now.date().isoformat()
                save_state(state)
                continue
            if k == "evening":
                png, text, push, tag = evening_post(cfg, evening_data(cfg, ua, now, args.sample), now)
            elif k == "rainrecap":
                png, text, push, tag = rain_post(cfg, cache[k], now)
            elif k == "marine":
                png, text, push, tag = marine_post(cfg, conf[k], marine_data(cfg, conf[k], ua, now, args.sample), now)
            elif k == "weekly":
                png, text, push, tag = weekly_post(cfg, weekly_data(cfg, conf[k], ua, now, args.sample), now)
            elif k == "fishing":
                png, text, push, tag = fishing_post(cfg, _fishing_data(cfg, now, args.sample, fresh=True), now)
            elif k == "fishweekend":
                png, text, push, tag = fishweekend_post(cfg, _fishing_data(cfg, now, args.sample, fresh=True), now)
            else:
                png, text, push, tag = tropical_post(cfg, cache[k], now, state)
            text = sponsors.add_to_caption(text, sponsors.active(k, now.date()))
            png.with_suffix(".txt").write_text(text, encoding="utf-8")
            print(f"{k}: rendered {png}")
            if not publish:
                if args.no_post:  # test run: keep a copy where it can be looked at on GitHub
                    prev = ROOT / "preview"
                    prev.mkdir(exist_ok=True)
                    (prev / png.name).write_bytes(png.read_bytes())
                    (prev / png.with_suffix(".txt").name).write_text(text, encoding="utf-8")
                continue
            if can_push and push:
                try:
                    res = notify.send(cfg, push[0], push[1], tag=tag, ttl_minutes=720)
                    print(f"{k}: notification {res}")
                except Exception as e:
                    print(f"{k}: notification failed: {e}")
            if can_fb:
                print(f"{k}: posted {post_facebook(cfg, png, text)}")
            state["done"][k] = now.date().isoformat()
            if k == "tropical":
                d = cache[k]
                prev = state["tropical"]
                state["tropical"] = {"date": now.date().isoformat(), "level": max(d["level"], prev.get("level", -1)),
                                     "storms": sorted(set(prev.get("storms", [])) | {s["id"] for s in d["storms"]})}
            save_state(state)
        except Exception as e:
            failed = True
            print(f"{k}: FAILED: {e}")
            if publish and k != "tropical":
                timing.release(key)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
