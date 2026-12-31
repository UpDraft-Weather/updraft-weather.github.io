"""Sea state off Freeport from many sources, checked against what's actually out there.

Forecast sources (wave height = significant wave height, in feet):
  - NWS marine text forecast (the official zone forecast; parsed in fishing.py)
  - NWS gridded wave forecast (hourly, api.weather.gov gridpoints over the water)
  - four independent wave models via Open-Meteo: ECMWF WAM, NOAA WAVEWATCH III, DWD GWAM, Meteo-France MFWAM

Checks against reality:
  - NDBC buoys that measure waves (42035 off Galveston; 42019 off Freeport when it's working): each model's
    last 48 hours is compared with the buoy and its forecast is corrected by its recent bias (fading out over 4 days)
  - when no wave buoy is reporting, measured offshore wind (TABS buoy B) against the model wind stands in:
    waves grow with wind speed to about the 1.5 power, so a model running windy runs rough too
  - a few more wind stations (oil platform weather stations) are shown for context, not used to correct

The result for each day and water (nearshore out 20 NM, offshore 20-60 NM): every source's value, the consensus
(median of all of them) and how well they agree. fishing.py rates the day from the consensus.

Run:  python -m weather_post.seastate        (print today's sea check)
"""
from __future__ import annotations

import json
import math
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "Updraft Weather (updraft-weather.github.io)", "Accept": "application/geo+json"}
FT = 3.28084

WATERS = {   # where each water is sampled: a point in the nearshore zone and one in the offshore zone
    "near": {"name": "Nearshore (out 20 NM)", "lat": 28.85, "lon": -95.25},
    "off": {"name": "Offshore (20-60 NM)", "lat": 28.55, "lon": -95.00},
}
MODELS = {"ecmwf_wam": "ECMWF", "ncep_gfswave016": "NOAA WaveWatch", "gwam": "DWD (German)", "meteofrance_wave": "Météo-France"}
WAVE_BUOYS = {"42035": ("Galveston buoy, 22 NM E of Galveston", 29.232, -94.413), "42019": ("Freeport buoy, 60 NM S", 27.910, -95.345)}
WIND_CHECK = {"42043": ("TABS buoy B, 24 mi SE of Freeport", 28.982, -94.899)}
WIND_CONTEXT = {"KBQX": ("Brazos 538 platform", 28.43, -95.12), "KGVW": ("Galveston 209A platform", 28.79, -94.73),
                "FPST2": ("Freeport jetty", 28.936, -95.294)}
CAL_HOURS = 48          # how far back a model is compared with the buoy
CAL_FADE_H = 96         # the correction fades to nothing by this far ahead
CAL_LIMITS = (0.7, 1.4)


def _get(url: str, params: dict | None = None, timeout: int = 30):
    last = None
    for _ in range(3):
        try:
            r = requests.get(url, params=params, timeout=timeout, headers=UA)
            if r.status_code == 200:
                return r
            last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = str(e)
    raise RuntimeError(f"{url}: {last}")


# ---------------------------------------------------------------- observations
def ndbc(station: str) -> list[dict]:
    """NDBC realtime observations, newest first: {t (UTC datetime), wspd (m/s), wvht (m)}."""
    rows = []
    for ln in _get(f"https://www.ndbc.noaa.gov/data/realtime2/{station}.txt").text.splitlines()[2:]:
        c = ln.split()
        if len(c) < 10:
            continue
        try:
            t = datetime(int(c[0]), int(c[1]), int(c[2]), int(c[3]), int(c[4]), tzinfo=timezone.utc)
        except ValueError:
            continue
        num = lambda v: None if v == "MM" else float(v)          # noqa: E731
        rows.append({"t": t, "wspd": num(c[6]), "wvht": num(c[8])})
    return rows


def hourly(rows: list[dict], key: str, hours: int, now: datetime) -> dict[datetime, float]:
    """Hourly means of one observation over the last `hours`."""
    acc: dict[datetime, list[float]] = {}
    for r in rows:
        if r[key] is None or now - r["t"] > timedelta(hours=hours):
            continue
        acc.setdefault(r["t"].replace(minute=0, second=0), []).append(r[key])
    return {h: sum(v) / len(v) for h, v in acc.items()}


# ---------------------------------------------------------------- models
def models_at(lat: float, lon: float, past_days: int = 3, forecast_days: int = 8) -> dict[str, dict[datetime, float]]:
    """Wave height (m) by UTC hour for each model at one point."""
    j = _get("https://marine-api.open-meteo.com/v1/marine",
             {"latitude": lat, "longitude": lon, "hourly": "wave_height", "past_days": past_days,
              "forecast_days": forecast_days, "timezone": "GMT", "models": ",".join(MODELS)}).json()
    times = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in j["hourly"]["time"]]
    out = {}
    for m in MODELS:
        v = j["hourly"].get(f"wave_height_{m}")
        if v and any(x is not None for x in v):
            out[m] = {t: x for t, x in zip(times, v) if x is not None}
    return out


def model_wind(lat: float, lon: float) -> dict[datetime, float]:
    j = _get("https://api.open-meteo.com/v1/forecast",
             {"latitude": lat, "longitude": lon, "hourly": "wind_speed_10m", "past_days": 2, "forecast_days": 1,
              "timezone": "GMT", "wind_speed_unit": "ms"}).json()
    return {datetime.fromisoformat(t).replace(tzinfo=timezone.utc): v
            for t, v in zip(j["hourly"]["time"], j["hourly"]["wind_speed_10m"]) if v is not None}


def nws_grid(lat: float, lon: float) -> dict[datetime, float]:
    """NWS gridded wave height (m) by UTC hour."""
    p = _get(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}").json()
    g = _get(p["properties"]["forecastGridData"]).json()
    out = {}
    for v in (g["properties"].get("waveHeight") or {}).get("values", []):
        if v["value"] is None:
            continue
        start, dur = v["validTime"].split("/")
        t0 = datetime.fromisoformat(start).astimezone(timezone.utc)
        h = 0
        for part, unit in ((dur.split("T")[0].lstrip("P"), "D"), (dur.split("T")[1] if "T" in dur else "", "H")):
            if unit in part:
                h += int(part.split(unit)[0]) * (24 if unit == "D" else 1)
        for k in range(max(1, h)):
            out[t0 + timedelta(hours=k)] = v["value"]
    return out


# ---------------------------------------------------------------- calibration
def ratio(obs: dict[datetime, float], mod: dict[datetime, float], min_hours: int = 12) -> tuple[float, int] | None:
    both = [h for h in obs if h in mod and mod[h] > 0.05]
    if len(both) < min_hours:
        return None
    r = sum(obs[h] for h in both) / sum(mod[h] for h in both)
    return max(CAL_LIMITS[0], min(CAL_LIMITS[1], r)), len(both)


def calibrate(now: datetime, report: list) -> tuple[dict[str, float], dict]:
    """A correction factor per model from the wave buoys (or, failing that, from measured offshore wind)."""
    factors: dict[str, list[float]] = {m: [] for m in MODELS}
    info = {"buoys": [], "wind": None, "method": "none"}
    for sid, (name, la, lo) in WAVE_BUOYS.items():
        try:
            rows = ndbc(sid)
        except Exception as e:  # noqa: BLE001
            report.append(f"{sid}: {e}")
            continue
        obs = hourly(rows, "wvht", CAL_HOURS, now)
        latest = next((r for r in rows if r["wvht"] is not None), None)
        b = {"id": sid, "name": name, "hours": len(obs)}
        if latest and now - latest["t"] < timedelta(hours=3):
            b.update(now_ft=round(latest["wvht"] * FT, 1), at=latest["t"].isoformat())
        if len(obs) < 12:
            b["note"] = "not reporting waves"
            info["buoys"].append(b)
            continue
        try:
            mods = models_at(la, lo, past_days=3, forecast_days=1)
        except Exception as e:  # noqa: BLE001
            report.append(f"models at {sid}: {e}")
            info["buoys"].append(b)
            continue
        b["models"] = {}
        for m, series in mods.items():
            r = ratio(obs, series)
            if r:
                factors[m].append(r[0])
                b["models"][m] = round(r[0], 2)
        info["buoys"].append(b)
    out = {m: (sum(v) / len(v) if v else None) for m, v in factors.items()}
    if any(v is not None for v in out.values()):
        info["method"] = "buoy"
    # wind check: always shown; used for the correction only when no wave buoy could be used
    for sid, (name, la, lo) in WIND_CHECK.items():
        try:
            obs = hourly(ndbc(sid), "wspd", 24, now)
            r = ratio(obs, model_wind(la, lo))
        except Exception as e:  # noqa: BLE001
            report.append(f"wind {sid}: {e}")
            continue
        if r:
            info["wind"] = {"id": sid, "name": name, "obs_over_model": round(r[0], 2), "hours": r[1]}
            if info["method"] == "none":
                f = max(0.75, min(1.3, r[0] ** 1.5))
                out = {m: f for m in MODELS}
                info["method"] = "wind"
            break
    return {m: (v if v is not None else 1.0) for m, v in out.items()}, info


def faded(f: float, t: datetime, now: datetime) -> float:
    lead = max(0.0, (t - now).total_seconds() / 3600)
    w = 1.0 if lead <= 24 else max(0.0, 1 - (lead - 24) / (CAL_FADE_H - 24))
    return 1 + (f - 1) * w


# ---------------------------------------------------------------- build
def agreement(vals: list[float]) -> str:
    spread = max(vals) - min(vals)
    return "high" if spread <= 1.5 else "medium" if spread <= 3 else "low"


def wind_context(now: datetime) -> list[dict]:
    out = []
    for sid, (name, _, _) in {**WIND_CHECK, **WIND_CONTEXT}.items():
        try:
            r = next((x for x in ndbc(sid) if x["wspd"] is not None), None)
        except Exception:  # noqa: BLE001
            continue
        if r and now - r["t"] < timedelta(hours=3):
            out.append({"id": sid, "name": name, "kt": round(r["wspd"] * 1.944), "at": r["t"].isoformat()})
    return out


def build(tz, days: list[date], nws_text: dict | None = None, now: datetime | None = None) -> dict:
    """nws_text: {date: {"near": ft, "off": ft}} top of the NWS text forecast's main range, where there is one."""
    now = now or datetime.now(timezone.utc)
    report: list[str] = []
    factors, cal = calibrate(now, report)
    out = {"generated": now.isoformat(timespec="seconds"), "calibration": cal,
           "factors": {MODELS[m]: round(f, 2) for m, f in factors.items()},
           "sources": ["NWS marine text forecast", "NWS gridded wave forecast"] + [MODELS[m] for m in MODELS],
           "wind_obs": wind_context(now), "waters": {}, "problems": report}
    for key, w in WATERS.items():
        try:
            mods = models_at(w["lat"], w["lon"], past_days=0, forecast_days=8)
        except Exception as e:  # noqa: BLE001
            report.append(f"models {key}: {e}")
            mods = {}
        try:
            grid = nws_grid(w["lat"], w["lon"])
        except Exception as e:  # noqa: BLE001
            report.append(f"NWS grid {key}: {e}")
            grid = {}
        cal_mods = {m: {t: v * faded(factors[m], t, now) for t, v in s.items()} for m, s in mods.items()}
        now_vals = [s[min(s, key=lambda t: abs(t - now))] for s in cal_mods.values() if s]
        water = {"name": w["name"], "now_ft": round(statistics.median(now_vals) * FT, 1) if now_vals else None, "days": []}
        for d in days:
            a = datetime(d.year, d.month, d.day, 6, tzinfo=tz).astimezone(timezone.utc)
            b = a + timedelta(hours=13)                       # 6 AM - 7 PM: the fishing day
            dmax = lambda s: max([v for t, v in s.items() if a <= t <= b], default=None)   # noqa: E731
            members = {MODELS[m]: round(dmax(s) * FT, 1) for m, s in cal_mods.items() if dmax(s) is not None}
            g = dmax(grid)
            if g is not None:
                members["NWS grid"] = round(g * FT, 1)
            t = (nws_text or {}).get(d, {}).get(key)
            if t is not None:
                members["NWS forecast"] = float(t)
            if not members:
                continue
            vals = list(members.values())
            mod_vals = [members[MODELS[m]] for m in cal_mods if MODELS[m] in members]
            water["days"].append({"date": d.isoformat(), "members": members,
                                  "consensus": round(statistics.median(vals) * 2) / 2,
                                  "models_lo": min(mod_vals) if mod_vals else None, "models_hi": max(mod_vals) if mod_vals else None,
                                  "agree": agreement(vals), "n": len(vals)})
        out["waters"][key] = water
    return out


def day(sea: dict | None, water: str, d: date) -> dict | None:
    if not sea:
        return None
    return next((x for x in sea.get("waters", {}).get(water, {}).get("days", []) if x["date"] == d.isoformat()), None)


def main() -> int:
    cfg = json.loads((ROOT / "config.json").read_text())
    tz = ZoneInfo(cfg.get("timezone", "America/Chicago"))
    today = datetime.now(tz).date()
    s = build(tz, [today + timedelta(days=i) for i in range(7)])
    c = s["calibration"]
    print(f"Calibration: {c['method']}; factors {s['factors']}")
    for b in c["buoys"]:
        print(f"  {b['id']} {b['name']}: {b.get('now_ft', '—')} ft now, {b['hours']} h of waves, model ratios {b.get('models', {})} {b.get('note', '')}")
    if c["wind"]:
        print(f"  wind check {c['wind']['name']}: measured/model {c['wind']['obs_over_model']} over {c['wind']['hours']} h")
    print("  winds now: " + ", ".join(f"{w['name']} {w['kt']} kt" for w in s["wind_obs"]))
    for k, w in s["waters"].items():
        print(f"{w['name']}: about {w['now_ft']} ft now")
        for x in w["days"]:
            print(f"  {x['date']}: consensus {x['consensus']} ft ({x['agree']} agreement, {x['n']} sources) {x['members']}")
    for p in s["problems"]:
        print("  problem:", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
