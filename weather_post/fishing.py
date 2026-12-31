"""Updraft Fishing: a 5-day fishing outlook for Brazoria County waters.

Rates four kinds of fishing each day (bay/jetty, surf, offshore, rivers) from the NWS forecasts, NOAA tides and
water temperature, USGS river gauges, and the moon (solunar feeding times, computed here). The result is written to
status/fishing.json, which the app's Fishing tab reads, and it feeds the daily fishing report, the Thursday weekend
outlook and the "good fishing" notifications.

  python -m weather_post.fishing --sample      # print a report from made-up data (no network)
"""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import nws
from .main import ROOT

OUT = ROOT / "status" / "fishing.json"
COOPS = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
USGS = "https://waterservices.usgs.gov/nwis/iv/"
USGS_STATS = "https://waterservices.usgs.gov/nwis/stat/"

DEFAULTS = {
    "spot": {"name": "Freeport", "lat": 28.9541, "lon": -95.3597},
    "coast_point": {"name": "Surfside", "lat": 28.9465, "lon": -95.2877},
    "tide_station": "8772471",
    "tide_name": "Freeport Harbor",
    "nearshore_zones": ["GMZ355", "GMZ350"],
    "offshore_zones": ["GMZ375", "GMZ370"],
    "rivers": [
        {"name": "Brazos River", "site": "08116650", "place": "near Rosharon", "high_cfs": 12000, "low_cfs": 250},
        {"name": "San Bernard River", "site": "08117500", "place": "near Boling", "high_cfs": 2500, "low_cfs": 25},
    ],
}

LABELS = [(80, "Excellent", "#34D399"), (62, "Good", "#7DD3FC"), (45, "Fair", "#FBBF24"), (25, "Poor", "#FB923C"),
          (-999, "Stay in", "#F87171")]
WATERS = [("bay", "Bay & jetty"), ("surf", "Surf"), ("offshore", "Offshore"), ("rivers", "Rivers")]


def settings(cfg: dict) -> dict:
    c = {**DEFAULTS, **cfg.get("fishing", {})}
    return c


def label(score: float) -> tuple[str, str]:
    for cut, word, color in LABELS:
        if score >= cut:
            return word, color
    return LABELS[-1][1], LABELS[-1][2]


def fish(score: float) -> int:
    """Fish icons follow the label: Excellent 5, Good 4, Fair 3, Poor 2, Stay in 1."""
    for n, (cut, _, _) in zip((5, 4, 3, 2, 1), LABELS):
        if score >= cut:
            return n
    return 1


# ================================================================ moon & solunar
RAD = math.pi / 180
E = RAD * 23.4397


def _days(t: datetime) -> float:
    return (t.astimezone(timezone.utc) - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400


def moon_radec(d: float) -> tuple[float, float]:
    L = RAD * (218.316 + 13.176396 * d)
    M = RAD * (134.963 + 13.064993 * d)
    F = RAD * (93.272 + 13.229350 * d)
    lon = L + RAD * 6.289 * math.sin(M)
    lat = RAD * 5.128 * math.sin(F)
    ra = math.atan2(math.sin(lon) * math.cos(E) - math.tan(lat) * math.sin(E), math.cos(lon))
    dec = math.asin(math.sin(lat) * math.cos(E) + math.cos(lat) * math.sin(E) * math.sin(lon))
    return ra, dec


def moon_hour_angle_alt(t: datetime, lat: float, lon: float) -> tuple[float, float]:
    d = _days(t)
    ra, dec = moon_radec(d)
    sidereal = RAD * (280.16 + 360.9856235 * d) + RAD * lon
    H = sidereal - ra
    phi = RAD * lat
    alt = math.asin(math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(H))
    return H, alt


def moon_phase(t: datetime) -> dict:
    """Illuminated fraction, age in days and a name (mean elongation; within a few percent)."""
    d = _days(t)
    D = (297.8502 + 12.19074912 * d) % 360
    M = RAD * ((357.5291 + 0.98560028 * d) % 360)
    Mm = RAD * ((134.963 + 13.064993 * d) % 360)
    # phase angle with the largest periodic terms
    i = 180 - D - 6.289 * math.sin(Mm) + 2.1 * math.sin(M) - 1.274 * math.sin(2 * RAD * D - Mm) \
        - 0.658 * math.sin(2 * RAD * D) - 0.214 * math.sin(2 * Mm) - 0.11 * math.sin(RAD * D)
    illum = (1 + math.cos(RAD * i)) / 2
    age = D / 360 * 29.530589
    waxing = D < 180
    p = illum * 100
    if p < 3:
        name, emoji = "New moon", "🌑"
    elif p > 97:
        name, emoji = "Full moon", "🌕"
    elif 42 <= p <= 58:
        name, emoji = ("First quarter", "🌓") if waxing else ("Last quarter", "🌗")
    elif p < 42:
        name, emoji = ("Waxing crescent", "🌒") if waxing else ("Waning crescent", "🌘")
    else:
        name, emoji = ("Waxing gibbous", "🌔") if waxing else ("Waning gibbous", "🌖")
    # days to the nearest new or full moon (solunar peak days)
    to_peak = min(age, abs(age - 14.77), 29.53 - age)
    return {"name": name, "emoji": emoji, "illum": round(illum * 100), "age": round(age, 1), "days_from_peak": round(to_peak, 1)}


def solunar(day: date, lat: float, lon: float, tz) -> dict:
    """Major periods (2 h around moon overhead / underfoot) and minor periods (1 h around moonrise / moonset)."""
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    step = timedelta(minutes=4)
    prev = None
    majors, minors = [], []
    t = start - step
    while t <= start + timedelta(days=1):
        H, alt = moon_hour_angle_alt(t, lat, lon)
        cur = (math.sin(H), math.cos(H), alt)
        if prev:
            (ps, pc, pa), (cs, cc, ca) = prev, cur
            if ps < 0 <= cs:  # hour angle crosses 0: moon overhead
                majors.append(("overhead", _interp(t - step, step, ps, cs)))
            if ps > 0 >= cs and cc < 0:  # crosses 180 deg: moon underfoot
                majors.append(("underfoot", _interp(t - step, step, ps, cs)))
            h0 = 0.133 * RAD
            if (pa - h0) < 0 <= (ca - h0):
                minors.append(("moonrise", _interp(t - step, step, pa - h0, ca - h0)))
            if (pa - h0) > 0 >= (ca - h0):
                minors.append(("moonset", _interp(t - step, step, pa - h0, ca - h0)))
        prev = cur
        t += step

    def win(kind, c, half):
        a, b = c - timedelta(minutes=half), c + timedelta(minutes=half)
        return {"kind": kind, "center": c.isoformat(), "start": a.isoformat(), "end": b.isoformat(),
                "label": f"{_hm(a)}–{_hm(b)}"}
    keep = lambda c: c.date() == day
    return {"major": [win(k, c, 60) for k, c in majors if keep(c)], "minor": [win(k, c, 30) for k, c in minors if keep(c)]}


def _interp(t0: datetime, step: timedelta, a: float, b: float) -> datetime:
    f = a / (a - b) if a != b else 0.5
    return (t0 + step * f).replace(second=0, microsecond=0)


def _hm(t: datetime) -> str:
    return t.strftime("%-I:%M%p").lower().replace("am", "a").replace("pm", "p")


# ================================================================ fetchers
def _get(url: str, params: dict | None = None) -> dict:
    import requests
    last = None
    for _ in range(3):
        try:
            r = requests.get(url, params=params, timeout=30, headers={"User-Agent": "Updraft weather (github.io)"})
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}"
        except Exception as e:
            last = str(e)
    raise RuntimeError(f"{url}: {last}")


def _safe(fn, *a, default=None):
    try:
        return fn(*a)
    except Exception as e:
        print(f"  {getattr(fn, '__name__', fn)} failed: {e}")
        return default


def tides(station: str, start: date, days: int, tz) -> list[dict]:
    data = _get(COOPS, {"station": station, "product": "predictions", "datum": "MLLW", "interval": "hilo",
                        "begin_date": start.strftime("%Y%m%d"), "end_date": (start + timedelta(days=days - 1)).strftime("%Y%m%d"),
                        "units": "english", "time_zone": "lst_ldt", "format": "json", "application": "updraft"})
    out = []
    for p in data.get("predictions", []):
        t = datetime.strptime(p["t"], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        out.append({"kind": "High" if p["type"] == "H" else "Low", "t": t.isoformat(), "time": _hm(t), "ft": round(float(p["v"]), 1)})
    return out


def water_temp(station: str, tz=None) -> float | None:
    """The station's latest water temperature, or None when the sensor hasn't reported in the last 6 hours."""
    d = _get(COOPS, {"station": station, "product": "water_temperature", "date": "latest", "units": "english",
                     "time_zone": "gmt", "format": "json", "application": "updraft"})
    row = d["data"][0]
    at = datetime.strptime(row["t"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - at > timedelta(hours=6):
        print(f"  water temperature at {station} is stale ({row['t']} UTC); leaving it out")
        return None
    return round(float(row["v"]), 1)


PCT_COLS = [("min_va", 0), ("p05_va", 5), ("p10_va", 10), ("p20_va", 20), ("p25_va", 25), ("p50_va", 50), ("p75_va", 75),
            ("p80_va", 80), ("p90_va", 90), ("p95_va", 95), ("max_va", 100)]


def flow_stats(sites: list[str], day: date) -> dict[str, list[tuple[float, int]]]:
    """USGS daily flow percentiles for this calendar date, per site: [(cfs, percentile)], from the record minimum
    to the record maximum (the same statistics USGS WaterWatch uses to call a river below or above normal)."""
    txt = _get_text(USGS_STATS, {"format": "rdb", "sites": ",".join(sites), "statReportType": "daily", "statTypeCd": "all",
                                 "parameterCd": "00060"})
    return parse_stats(txt, day)


def parse_stats(txt: str, day: date) -> dict[str, list[tuple[float, int]]]:
    rows = [ln.split("\t") for ln in txt.splitlines() if ln and not ln.startswith("#")]
    if len(rows) < 3:
        return {}
    head, out = rows[0], {}
    for r in rows[2:]:
        row = dict(zip(head, r))
        if row.get("parameter_cd") != "00060" or row.get("month_nu") != str(day.month) or row.get("day_nu") != str(day.day):
            continue
        pts = []
        for col, p in PCT_COLS:
            try:
                pts.append((float(row[col]), p))
            except (KeyError, ValueError):
                pass
        if len(pts) >= 4:
            out[row["site_no"]] = sorted(pts)
    return out


def percentile(cfs: float, pts: list[tuple[float, int]]) -> float:
    """Where today's flow sits among past years on this date (0 = record low, 100 = record high)."""
    if cfs <= pts[0][0]:
        return 0.0
    if cfs >= pts[-1][0]:
        return 100.0
    for (v0, p0), (v1, p1) in zip(pts, pts[1:]):
        if v0 <= cfs <= v1:
            return p0 + (p1 - p0) * ((cfs - v0) / (v1 - v0) if v1 > v0 else 0)
    return 50.0


def flow_status(pct: float, cfs: float, pts: list[tuple[float, int]]) -> str:
    if cfs <= pts[0][0] and pts[0][1] == 0:
        return "lowest on record for the date"
    if cfs >= pts[-1][0] and pts[-1][1] == 100:
        return "highest on record for the date"
    return ("much below normal" if pct < 10 else "below normal" if pct < 25 else "normal" if pct <= 75
            else "above normal" if pct <= 90 else "much above normal")


def rivers(conf: dict, day: date | None = None) -> list[dict]:
    sites = ",".join(r["site"] for r in conf["rivers"])
    d = _get(USGS, {"format": "json", "sites": sites, "parameterCd": "00060,00065", "period": "P2D", "siteStatus": "active"})
    by = {}
    for ts in d["value"]["timeSeries"]:
        site = ts["sourceInfo"]["siteCode"][0]["value"]
        code = ts["variable"]["variableCode"][0]["value"]
        vals = [(datetime.fromisoformat(v["dateTime"]), float(v["value"])) for v in ts["values"][0]["value"]
                if v["value"] not in ("", "-999999")]
        if vals:
            by.setdefault(site, {})[code] = vals
    out = []
    for r in conf["rivers"]:
        s = by.get(r["site"], {})
        flow = s.get("00060")
        stage = s.get("00065")
        item = {"name": r["name"], "place": r["place"], "site": r["site"], "cfs": None, "stage_ft": None, "trend": "steady",
                "change_pct": 0}
        if flow:
            now_v = flow[-1][1]
            ago = [v for t, v in flow if t <= flow[-1][0] - timedelta(hours=24)]
            before = ago[-1] if ago else flow[0][1]
            pct = (now_v - before) / before * 100 if before > 0 else 0
            item.update(cfs=round(now_v), change_pct=round(pct))
            item["trend"] = "rising" if pct > 25 else "falling" if pct < -20 else "steady"
        if stage:
            item["stage_ft"] = round(stage[-1][1], 2)
        out.append(item)
    stats = _safe(flow_stats, [r["site"] for r in conf["rivers"]], day or date.today(), default={}) or {}
    for item in out:
        pts = stats.get(item["site"])
        if pts and item["cfs"] is not None:
            pct = percentile(item["cfs"], pts)
            item.update(pctile=round(pct), status=flow_status(pct, item["cfs"], pts),
                        normal_cfs=round(next(v for v, p in pts if p == 50)) if any(p == 50 for _, p in pts) else None)
    return out


def _get_text(url: str, params: dict) -> str:
    import requests
    last = None
    for _ in range(3):
        try:
            r = requests.get(url, params=params, timeout=30, headers={"User-Agent": "Updraft weather (github.io)"})
            if r.status_code == 200:
                return r.text
            last = f"HTTP {r.status_code}"
        except Exception as e:
            last = str(e)
    raise RuntimeError(f"{url}: {last}")


def zone_days(zone: str, ua: str, now: datetime) -> dict[date, dict]:
    """Daytime marine-forecast text by date for a coastal zone, plus 'adv' (advisory words in the headline)."""
    from .extras import _day_date
    periods = nws.get(f"{nws.API}/zones/coastal/{zone}/forecast", ua)["properties"]["periods"]
    day, night = {}, {}
    for p in periods:
        name, txt = p["name"], p["detailedForecast"]
        low = name.lower()
        if low in ("tonight", "this evening", "overnight", "late tonight", "rest of tonight"):
            night.setdefault(now.date(), txt)          # today's evening period (the marine forecast's first after ~4 PM)
        elif low.startswith("rest of today"):
            day.setdefault(now.date(), txt)
        elif low.endswith(" night"):
            night.setdefault(_day_date(name[:-6], now), txt)
        else:
            day.setdefault(_day_date(name, now), txt)
    # a day with no daytime period left (evening runs) uses its night period, so it never shows "not out yet"
    for d, txt in night.items():
        day.setdefault(d, txt)
    return day


# ================================================================ scoring
def _mph(s: str) -> tuple[int, int]:
    nums = [int(x) for x in re.findall(r"\d+", s or "")]
    return (min(nums), max(nums)) if nums else (0, 0)


def _onshore(direction: str) -> bool:
    return direction in ("E", "ESE", "SE", "SSE", "S")


def _offshore_wind(direction: str) -> bool:
    return direction in ("N", "NNW", "NW", "NNE", "NE", "WNW")


def _short_seas(t: str) -> str:
    """'5–8 ft, at times to 10 ft, subsiding to 3–5 ft this afternoon' -> '5–8 ft (to 10)'."""
    if not t or t == "—":
        return "—"
    first = t.split(",")[0].strip()
    m = re.search(r"at times to (\d+) ft", t)
    return f"{first} (to {m.group(1)})" if m else first


def tide_range(day_tides: list[dict]) -> float:
    hs = [t["ft"] for t in day_tides]
    return round(max(hs) - min(hs), 1) if len(hs) >= 2 else 0.0


def score_day(d: dict, water_f: float | None, river_info: list[dict], is_today: bool) -> dict:
    """d has wind_lo/hi (mph), wind_dir, rain, seas_near, seas_off, adv (bool), tide_range, moon (dict)."""
    hi, lo, wd = d["wind_hi"], d["wind_lo"], d["wind_dir"]
    moon_bonus = 8 if d["moon"]["days_from_peak"] <= 1.5 else 4 if d["moon"]["days_from_peak"] <= 3.5 else 0
    rain_pen = 15 if d["rain"] >= 70 else 8 if d["rain"] >= 50 else 0
    storms = "thunder" in d.get("short", "").lower()

    # bay & jetty: wind is king, then tide movement and the moon
    s = 78
    s -= max(0, hi - 10) * 3.2
    s += min(10, d["tide_range"] * 9) - 4
    s += moon_bonus - rain_pen - (12 if storms else 0)
    if water_f is not None and water_f < 52:
        s -= 8  # very cold water: fish go deep and slow down
    why = [f"{wd} {lo}–{hi} mph" if lo != hi else f"{wd} {hi} mph"]
    if d["tide_range"]:
        why.append(f"{d['tide_range']} ft tide swing")
    bay = (s, why)

    # surf: needs light or offshore winds and small seas
    s = 76 - max(0, d["seas_near"] - 2) * 12 - max(0, hi - 12) * 2.5
    if _onshore(wd) and hi >= 15:
        s -= 6
    if _offshore_wind(wd) and hi <= 15:
        s += 6  # north winds flatten the surf
    s += moon_bonus - rain_pen - (12 if storms else 0)
    surf = (s, [f"seas {d['seas_near_txt']}", f"{wd} wind"])

    # offshore (20-60 nm): seas first; advisories mean stay in
    so = max(d["seas_off"], d["seas_near"])
    s = 90 - max(0, so - 2) * 17 - max(0, d["wind_kt_off"] - 12) * 3
    if d["adv"]:
        s = min(s, 15)
    s += moon_bonus / 2 - (15 if storms else 0)
    off = (s, [f"seas {d['seas_off_txt']} offshore"] + (["advisory out"] if d["adv"] else []))

    # rivers: flow level and trend, then wind/rain
    s, rwhy = 66, []
    for r in river_info[:1]:
        if r.get("cfs") is not None:
            cfs, high, low, pct = r["cfs"], r.get("high_cfs", 12000), r.get("low_cfs", 250), r.get("pctile")
            if cfs >= high or (pct is not None and pct > 90):
                s -= 35
                rwhy.append("high & muddy")
            elif (pct is not None and pct > 75) or (pct is None and cfs >= high / 3):
                s -= 12
                rwhy.append("up & stained")
            elif (pct is not None and pct < 10) or (pct is None and cfs <= low):
                s -= 8
                rwhy.append("very low & clear" if pct is not None else "low & clear")
            elif pct is not None and pct < 25:
                s -= 3
                rwhy.append("low & clear")
            else:
                s += 8
                rwhy.append("normal flow")
            if r["trend"] == "rising":
                s -= 12
                rwhy.append("rising")
            elif r["trend"] == "falling" and cfs < high:
                s += 4
                rwhy.append("falling")
    s -= max(0, hi - 18) * 2 + rain_pen + (8 if storms else 0)
    s += moon_bonus
    riv = (s, rwhy or ["river data unavailable"])

    out = {}
    for key, (sc, w) in zip(("bay", "surf", "offshore", "rivers"), (bay, surf, off, riv)):
        if key in ("surf", "offshore") and not d.get("has_marine", True):
            out[key] = {"score": 0, "fish": 0, "label": "No forecast", "color": "#94A3B8",
                        "why": "marine forecast not out yet"}
            continue
        sc = max(5, min(98, round(sc)))
        word, color = label(sc)
        out[key] = {"score": sc, "fish": fish(sc), "label": word, "color": color, "why": ", ".join(w)}
    return out


def best_window(sol: dict, day_tides: list[dict], sunrise: datetime, sunset: datetime) -> dict | None:
    """Daylight solunar period closest to a tide change (moving water + feeding period)."""
    cands = []
    changes = [datetime.fromisoformat(t["t"]) for t in day_tides]
    for kind, items in (("major", sol["major"]), ("minor", sol["minor"])):
        for w in items:
            c = datetime.fromisoformat(w["center"])
            if not (sunrise - timedelta(minutes=45) <= c <= sunset + timedelta(minutes=45)):
                continue
            gap = min((abs((c - x).total_seconds()) / 3600 for x in changes), default=6)
            # moving water is best 1-3 h either side of a change; dead slack right at the change is worse
            tide_fit = 1 - min(1, abs(gap - 1.5) / 3)
            cands.append((tide_fit + (0.4 if kind == "major" else 0), kind, w))
    for edge, label_, t in (("dawn", "Sunrise", sunrise), ("dusk", "Sunset", sunset)):
        cands.append((0.35, edge, {"kind": edge, "center": t.isoformat(), "label": f"{_hm(t - timedelta(minutes=30))}–{_hm(t + timedelta(minutes=60))}" if edge == "dawn" else f"{_hm(t - timedelta(minutes=60))}–{_hm(t + timedelta(minutes=30))}"}))
    if not cands:
        return None
    _, kind, w = max(cands, key=lambda x: x[0])
    why = {"major": "major solunar period", "minor": "minor solunar period", "dawn": "first light", "dusk": "last light"}[kind]
    c = datetime.fromisoformat(w["center"])
    gap = min((abs((c - x).total_seconds()) / 3600 for x in changes), default=None)
    moving = gap is not None and 0.75 <= gap <= 4   # well clear of slack water at a high or low
    return {"label": w["label"], "why": why, "center": w["center"], "moving_tide": moving}


# ================================================================ build
def build(cfg: dict, now: datetime | None = None, sample: bool = False, days: int = 6) -> dict:
    conf = settings(cfg)
    tz = ZoneInfo(cfg["timezone"])
    now = now or datetime.now(tz)
    ua = f"({cfg['brand']} fishing, {cfg.get('contact_email', 'contact@example.com')})"
    spot, coast = conf["spot"], conf["coast_point"]
    start = now.date()

    if sample:
        tide_list = _sample_tides(start, days, tz)
        wt = 61.5
        river_info = [{"name": "Brazos River", "place": "near Rosharon", "cfs": 540, "stage_ft": 4.7, "trend": "steady", "change_pct": -4},
                      {"name": "San Bernard River", "place": "near Boling", "cfs": 111, "stage_ft": 4.3, "trend": "steady", "change_pct": 2}]
        land = _sample_land(start, tz)
        near = {start + timedelta(days=i): t for i, t in enumerate(_SAMPLE_NEAR)}
        off = {start + timedelta(days=i): t for i, t in enumerate(_SAMPLE_OFF)}
        advisories = []
    else:
        tide_list = _safe(tides, conf["tide_station"], start, days + 1, tz, default=[]) or []
        wt = _safe(water_temp, conf["tide_station"])
        river_info = _safe(rivers, conf, start, default=[]) or []
        land = _safe(nws.forecast_periods, coast, ua, default=[]) or []
        near, off = {}, {}
        for z in conf["nearshore_zones"]:
            for d, txt in (_safe(zone_days, z, ua, now, default={}) or {}).items():
                near[d] = near.get(d, "") + " " + txt
        for z in conf["offshore_zones"]:
            for d, txt in (_safe(zone_days, z, ua, now, default={}) or {}).items():
                off[d] = off.get(d, "") + " " + txt
        advisories = []
        for z in conf["nearshore_zones"] + conf["offshore_zones"]:
            for f in (_safe(nws.get, f"{nws.API}/alerts/active/zone/{z}", ua, default={}) or {}).get("features", []):
                ev = f["properties"]["event"]
                ends = f["properties"].get("ends") or f["properties"].get("expires")
                if ev not in [a["event"] for a in advisories]:
                    advisories.append({"event": ev, "ends": ends})
    for r in river_info:
        rc = next((x for x in conf["rivers"] if x["name"] == r["name"]), {})
        r.setdefault("high_cfs", rc.get("high_cfs", 12000))
        r.setdefault("low_cfs", rc.get("low_cfs", 250))

    from .extras import marine_seas, marine_wind, biggest_wave
    from . import seastate

    def _top(short: str) -> float | None:
        """Top of the main range of a seas forecast ('2–4 ft (to 5)' -> 4, '~2 ft' -> 2, '1 ft or less' -> 1)."""
        if not short or short == "—":
            return None
        if "or less" in short:
            return 1.0
        m = re.search(r"(\d+)\s*[–-]\s*(\d+)", short) or re.search(r"(\d+)", short)
        return float(m.group(m.lastindex)) if m else None

    # many sources for the sea state, checked against buoys and measured offshore wind (see seastate.py)
    sea = None
    if not sample:
        tops = {}
        for i in range(days):
            d = start + timedelta(days=i)
            t = {"near": _top(_short_seas(marine_seas(near[d])[0])) if near.get(d, "").strip() else None,
                 "off": _top(_short_seas(marine_seas(off[d])[0])) if off.get(d, "").strip() else None}
            tops[d] = {k: v for k, v in t.items() if v is not None}
        sea = _safe(seastate.build, tz, [start + timedelta(days=i) for i in range(days)], tops)

    out_days = []
    for i in range(days):
        d = start + timedelta(days=i)
        dp = next((p for p in land if p.get("isDaytime") and datetime.fromisoformat(p["startTime"]).date() == d), None)
        if dp is None and i == 0:
            dp = next((p for p in land if datetime.fromisoformat(p["startTime"]).date() == d), None)
        if dp is None:
            continue
        lo, hi = _mph(dp.get("windSpeed", ""))
        rain = (dp.get("probabilityOfPrecipitation") or {}).get("value") or 0
        nt, ot = near.get(d, ""), off.get(d, "")
        sn_txt, sn = marine_seas(nt) if nt else ("—", 2)
        so_txt, so = marine_seas(ot) if ot else (sn_txt, sn)
        sn_txt, so_txt = _short_seas(sn_txt), _short_seas(so_txt)
        # rate from the consensus of all sources, but never far below the official NWS forecast
        cn, co = seastate.day(sea, "near", d), seastate.day(sea, "off", d)
        fmt = lambda v: f"{v:g}"                                   # noqa: E731
        if cn:
            sn = max(cn["consensus"], (_top(sn_txt) or 0) - 1)
            if not nt.strip():
                sn_txt = f"~{fmt(cn['consensus'])} ft (models)"
        if co:
            so = max(co["consensus"], (_top(so_txt) or 0) - 1)
            if not ot.strip():
                so_txt = f"~{fmt(co['consensus'])} ft (models)"
        _, kt_off, _ = marine_wind(ot or nt) if (ot or nt) else ("", int(hi * 0.87), 0)
        adv_today = bool(re.search(r"small craft|gale|storm warning|hurricane|tropical storm", (nt + ot), re.I)) or \
            (i == 0 and any(re.search(r"Small Craft|Gale|Storm|Hurricane|Tropical", a["event"]) for a in advisories))
        day_tides = [t for t in tide_list if datetime.fromisoformat(t["t"]).date() == d]
        noon = datetime(d.year, d.month, d.day, 12, tzinfo=tz)
        moon = moon_phase(noon)
        sol = solunar(d, spot["lat"], spot["lon"], tz)
        rise, sett = nws.sun_times(d, spot["lat"], spot["lon"], tz)
        info = {"wind_lo": lo, "wind_hi": hi, "wind_dir": dp.get("windDirection", ""), "rain": rain,
                "short": dp.get("shortForecast", ""), "seas_near": sn, "seas_off": so,
                # the explanation quotes the number the rating used: the all-source consensus when there is one
                "seas_near_txt": f"~{fmt(sn)} ft" if cn else sn_txt, "seas_off_txt": f"~{fmt(so)} ft" if co else so_txt, "wind_kt_off": kt_off, "adv": adv_today, "has_marine": bool(nt.strip()) or cn is not None, "tide_range": tide_range(day_tides),
                "moon": moon}
        ratings = score_day(info, wt, river_info, i == 0)
        out_days.append({
            "date": d.isoformat(), "name": "Today" if i == 0 else d.strftime("%A"), "short_name": "Today" if i == 0 else d.strftime("%a"),
            "label": d.strftime("%a %b %-d"), "air_high": dp.get("temperature"), "cond": dp.get("shortForecast", ""),
            "wind": f"{info['wind_dir']} {lo}–{hi} mph" if lo != hi else f"{info['wind_dir']} {hi} mph", "rain": rain,
            "seas_near": sn_txt, "seas_off": so_txt, "seas_near_big": biggest_wave(sn_txt), "seas_off_big": biggest_wave(so_txt),
            "sea_near": cn, "sea_off": co,
            "advisory": adv_today, "moon": moon,
            "sunrise": _hm(rise), "sunset": _hm(sett), "tides": day_tides, "tide_range": info["tide_range"],
            "solunar": sol, "best": best_window(sol, day_tides, rise, sett), "ratings": ratings,
            "top": max(ratings.items(), key=lambda kv: kv[1]["score"])[0],
        })
    if not out_days:
        raise RuntimeError("No forecast days available for the fishing outlook")
    data = {"generated": now.isoformat(), "date": start.isoformat(), "spot": spot["name"], "tide_station": conf["tide_name"],
            "water_temp_f": wt, "rivers": river_info, "advisories": advisories, "days": out_days,
            "waters": [{"key": k, "name": n} for k, n in WATERS],
            "sea": ({k: v for k, v in sea.items() if k != "waters"} | {"now": {k: w["now_ft"] for k, w in sea["waters"].items()}}) if sea else None,
            "note": "Updraft's read of NWS, NOAA and USGS data. Always check conditions and regulations before you go."}
    return data


def save(data: dict) -> Path:
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1))
    return OUT


def load() -> dict | None:
    try:
        return json.loads(OUT.read_text())
    except Exception:
        return None


def stale(data: dict | None, now: datetime, hours: float = 3) -> bool:
    if not data:
        return True
    try:
        return now - datetime.fromisoformat(data["generated"]) > timedelta(hours=hours) or data["date"] != now.date().isoformat()
    except Exception:
        return True


# ================================================================ good-fishing alerts
def alert_candidates(data: dict, now: datetime) -> list[dict]:
    """Days worth a heads-up: Excellent bay/surf/rivers, or a calm offshore window (Good or better)."""
    out = []
    for i, d in enumerate(data["days"][:3]):
        r = d["ratings"]
        if now.hour < 12 and i != 0:  # morning alerts are about today
            continue
        if now.hour >= 12 and i != 1:  # evening alerts are about tomorrow
            continue
        if r["offshore"]["score"] >= 70 and not d["advisory"]:
            out.append({"date": d["date"], "water": "offshore", "day": d, "why": f"seas {d['seas_off']}"})
        for k in ("bay", "surf", "rivers"):
            if r[k]["score"] >= 80:
                out.append({"date": d["date"], "water": k, "day": d, "why": r[k]["why"]})
    return out


def alert_text(c: dict) -> tuple[str, str]:
    d, name = c["day"], dict(WATERS)[c["water"]]
    when = "today" if d["name"] == "Today" else "tomorrow"
    best = f" Best bite {d['best']['label']}." if d.get("best") else ""
    if c["water"] == "offshore":
        return (f"🎣 Offshore window {when}!", f"{d['label']}: seas {d['seas_off']}, wind {d['wind']}.{best}")
    return (f"🎣 {name} fishing looks excellent {when}", f"{d['label']}: {c['why']}. {d['moon']['emoji']} {d['moon']['name']}.{best}")


# ================================================================ samples
_SAMPLE_NEAR = ["Southeast winds 5 to 10 knots. Seas 1 to 2 feet.", "East winds 10 to 15 knots. Seas 2 to 3 feet.",
                "Southeast winds 15 to 20 knots. Seas 3 to 5 feet.", "North winds 10 to 15 knots. Seas 2 to 3 feet.",
                "Northeast winds 5 to 10 knots. Seas 1 to 2 feet.", "East winds 10 to 15 knots. Seas 2 to 3 feet."]
_SAMPLE_OFF = ["Southeast winds 10 knots. Seas 2 to 3 feet.", "East winds 10 to 15 knots. Seas 3 to 4 feet.",
               "Southeast winds 20 to 25 knots. Seas 5 to 7 feet.", "North winds 15 knots. Seas 3 to 4 feet.",
               "Northeast winds around 10 knots. Seas 2 feet.", "East winds 10 to 15 knots. Seas 3 to 4 feet."]


def _sample_tides(start: date, days: int, tz) -> list[dict]:
    out = []
    t = datetime(start.year, start.month, start.day, 3, 40, tzinfo=tz)
    k = 0
    while t < datetime(start.year, start.month, start.day, tzinfo=tz) + timedelta(days=days):
        hi = k % 2 == 0
        out.append({"kind": "High" if hi else "Low", "t": t.isoformat(), "time": _hm(t), "ft": 1.4 if hi else 0.2})
        t += timedelta(hours=6, minutes=12 + (k % 3) * 20)
        k += 1
    return out


def _sample_land(start: date, tz) -> list[dict]:
    winds = [("SE", "5 to 10 mph"), ("E", "10 to 15 mph"), ("SE", "15 to 25 mph"), ("N", "10 to 15 mph"), ("NE", "5 to 10 mph"), ("E", "10 to 15 mph")]
    out = []
    for i, (wd, ws) in enumerate(winds):
        d = start + timedelta(days=i)
        out.append({"startTime": datetime(d.year, d.month, d.day, 6, tzinfo=tz).isoformat(), "isDaytime": True,
                    "temperature": [66, 70, 74, 61, 63, 66][i], "windSpeed": ws, "windDirection": wd,
                    "shortForecast": ["Sunny", "Mostly Sunny", "Chance Showers And Thunderstorms", "Sunny", "Sunny", "Partly Sunny"][i],
                    "probabilityOfPrecipitation": {"value": [0, 10, 60, 0, 0, 20][i]}})
    return out


if __name__ == "__main__":
    cfg = json.loads((ROOT / "config.json").read_text())
    data = build(cfg, sample="--sample" in sys.argv)
    for d in data["days"]:
        r = d["ratings"]
        print(d["label"], d["moon"]["emoji"], d["moon"]["name"], "| best:", d["best"], "| majors:",
              [w["label"] for w in d["solunar"]["major"]], "minors:", [w["label"] for w in d["solunar"]["minor"]])
        print("   ", {k: (v["label"], v["fish"], v["why"]) for k, v in r.items()})
