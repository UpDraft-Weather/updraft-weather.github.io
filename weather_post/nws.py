"""National Weather Service API helpers shared by the daily graphic and the alert checker."""
from __future__ import annotations

import math
import re
import time
from datetime import datetime, date, timedelta, timezone

import requests

API = "https://api.weather.gov"
_points_cache: dict[str, dict] = {}


def get(url: str, ua: str, tries: int = 5, params: dict | None = None) -> dict:
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=30,
                             headers={"User-Agent": ua, "Accept": "application/geo+json"})
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}: {r.text[:200]}"
        except requests.RequestException as e:
            last = str(e)
        time.sleep(3 * (i + 1))  # NWS returns sporadic 500s; back off and retry
    raise RuntimeError(f"NWS request failed for {url}: {last}")


def points(town: dict, ua: str) -> dict:
    key = f"{town['lat']:.4f},{town['lon']:.4f}"
    if key not in _points_cache:
        _points_cache[key] = get(f"{API}/points/{key}", ua)["properties"]
    return _points_cache[key]


def forecast_periods(town: dict, ua: str) -> list[dict]:
    return get(points(town, ua)["forecast"], ua)["properties"]["periods"]


def gridpoint(town: dict, ua: str) -> dict:
    return get(points(town, ua)["forecastGridData"], ua)["properties"]


# ------------------------------------------------------------ gridpoint layers
_DUR = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?")


def _span(valid_time: str) -> tuple[datetime, datetime]:
    start_s, dur_s = valid_time.split("/")
    start = datetime.fromisoformat(start_s)
    d, h, m = (int(x or 0) for x in _DUR.fullmatch(dur_s).groups())
    return start, start + timedelta(days=d, hours=h, minutes=m)


def layer_sum(grid: dict, name: str, start: datetime, end: datetime) -> float | None:
    """Sum a gridpoint layer (e.g. quantitativePrecipitation, mm) over [start, end),
    splitting values whose time span only partly overlaps the window."""
    layer = grid.get(name) or {}
    total, seen = 0.0, False
    for v in layer.get("values", []):
        if v.get("value") is None:
            continue
        s, e = _span(v["validTime"])
        overlap = (min(e, end) - max(s, start)).total_seconds()
        if overlap > 0:
            total += v["value"] * overlap / (e - s).total_seconds()
            seen = True
    return total if seen else None


def layer_range(grid: dict, name: str, start: datetime, end: datetime) -> tuple[float, float] | None:
    vals = []
    for v in (grid.get(name) or {}).get("values", []):
        if v.get("value") is None:
            continue
        s, e = _span(v["validTime"])
        if e > start and s < end:
            vals.append(v["value"])
    return (min(vals), max(vals)) if vals else None


def mm_to_in(mm: float | None) -> float | None:
    return None if mm is None else mm / 25.4


def c_to_f(c: float) -> float:
    return c * 9 / 5 + 32


def kmh_to_mph(k: float) -> float:
    return k / 1.609344


# ------------------------------------------------------------ observed rain
def rain_last_24h(station: str, ua: str, now: datetime) -> float | None:
    """Inches of rain in the 24 hours before `now` at an ASOS station.

    ASOS routine reports (about :53 past each hour) carry the total since the
    previous routine report; special reports in between carry partial totals for
    the same window. So group reports into routine-to-routine windows and take
    the largest value in each window, then add the windows up."""
    end = now.astimezone(timezone.utc)
    start = end - timedelta(hours=24)
    data = get(f"{API}/stations/{station}/observations", ua,
               params={"start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end.strftime("%Y-%m-%dT%H:%M:%SZ")})
    windows: dict[datetime, float] = {}
    # A working ASOS leaves out the rain group when nothing fell, so a station that kept reporting
    # but never logged rain had 0.00"; only a station with no reports at all counts as missing.
    reported = any(f["properties"].get("temperature", {}).get("value") is not None for f in data.get("features", []))
    for f in data.get("features", []):
        p = f["properties"]
        val = (p.get("precipitationLastHour") or {}).get("value")
        if val is None:
            continue
        reported = True
        t = datetime.fromisoformat(p["timestamp"]).astimezone(timezone.utc)
        key = (t - timedelta(minutes=54)).replace(minute=0, second=0, microsecond=0)
        windows[key] = max(windows.get(key, 0.0), float(val))
    if not reported:
        return None
    return sum(windows.values()) / 25.4


# ------------------------------------------------------------ alerts
VTEC_RE = re.compile(r"/([OTEX])\.([A-Z]{3})\.([A-Z]{4})\.([A-Z]{2})\.([A-Z])\.(\d{4})\.")


def alert_key(props: dict) -> tuple[str, str | None]:
    """Stable id for one hazard event across its updates, plus its VTEC action.

    VTEC (office.phenomenon.significance.event-number) stays the same while the
    NWS continues, extends or updates an alert, so it is used to avoid reposting."""
    for v in (props.get("parameters") or {}).get("VTEC", []):
        m = VTEC_RE.search(v)
        if m:
            _, action, office, phen, sig, etn = m.groups()
            return f"{office}.{phen}.{sig}.{etn}", action
    return props.get("id", ""), None


def active_alerts(towns: list[dict], ua: str) -> list[dict]:
    """Active alerts touching any town, merged by event key, each with the towns it covers."""
    merged: dict[str, dict] = {}
    for town in towns:
        data = get(f"{API}/alerts/active", ua, params={"point": f"{town['lat']:.4f},{town['lon']:.4f}"})
        for f in data.get("features", []):
            p = f["properties"]
            if p.get("status") != "Actual" or p.get("messageType") == "Cancel":
                continue
            key, action = alert_key(p)
            if action in ("CAN", "EXP", "UPG"):
                continue
            a = merged.setdefault(key, {"key": key, "action": action, "props": p, "towns": []})
            if town["name"] not in a["towns"]:
                a["towns"].append(town["name"])
            # keep the newest message for the event
            if p.get("sent", "") > a["props"].get("sent", ""):
                a["props"], a["action"] = p, action
    return list(merged.values())


# ------------------------------------------------------------ sun
def sun_times(d: date, lat: float, lon: float, tz) -> tuple[datetime, datetime]:
    """Sunrise and sunset from the NOAA solar calculator equations (Meeus), worked out at the moment of each event and
    rounded to the nearest minute. Matches the US Naval Observatory to the minute."""
    day0 = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)

    def event(sign: int) -> datetime:
        mins = 720.0
        for _ in range(3):
            T = (2440587.5 + (day0 - datetime(1970, 1, 1, tzinfo=timezone.utc)).days + mins / 1440 - 2451545) / 36525
            L0 = (280.46646 + T * (36000.76983 + T * 0.0003032)) % 360
            M = math.radians(357.52911 + T * (35999.05029 - 0.0001537 * T))
            e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T)
            C = math.sin(M) * (1.914602 - T * (0.004817 + 0.000014 * T)) + math.sin(2 * M) * (0.019993 - 0.000101 * T) + math.sin(3 * M) * 0.000289
            om = math.radians(125.04 - 1934.136 * T)
            lam = math.radians(L0 + C - 0.00569 - 0.00478 * math.sin(om))
            eps = math.radians(23 + (26 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60) / 60 + 0.00256 * math.cos(om))
            dec = math.asin(math.sin(eps) * math.sin(lam))
            y, l0 = math.tan(eps / 2) ** 2, math.radians(L0)
            eqt = 4 * math.degrees(y * math.sin(2 * l0) - 2 * e * math.sin(M) + 4 * e * y * math.sin(M) * math.cos(2 * l0)
                                   - 0.5 * y * y * math.sin(4 * l0) - 1.25 * e * e * math.sin(2 * M))
            la = math.radians(lat)
            cos_h = math.cos(math.radians(90.833)) / (math.cos(la) * math.cos(dec)) - math.tan(la) * math.tan(dec)
            ha = math.degrees(math.acos(max(-1.0, min(1.0, cos_h))))
            mins = 720 - 4 * (lon + sign * ha) - eqt
        t = day0 + timedelta(minutes=mins, seconds=30)
        return t.replace(second=0, microsecond=0).astimezone(tz)

    return event(1), event(-1)
