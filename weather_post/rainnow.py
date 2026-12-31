"""Rain-is-coming alerts for each phone's own location (radar nowcast).

Phones that turn on "Rain near me" are tagged rain=1 and rcell=<grid square> (0.05°, about 5 km;
id = round(lat*20)_round(-lon*20)). Every few minutes this module:
  1. reads three radar pictures over the area, about 10 minutes apart: NOAA's quality-controlled reflectivity
     (MRMS, with ground clutter, sea return, birds and other non-rain echoes removed), or IEM's NEXRAD
     composite when NOAA is down,
  2. turns colors back into reflectivity with the radar's real 256-color table and drops lone speckles,
  3. works out which way and how fast the rain is moving, and only trusts a motion that clearly beats
     "nothing moved" and agrees with the 10 minutes before,
  4. slides the radar forward 10-45 minutes and finds the dry squares that rain is about to reach, keeping
     only rain that was also there 10 minutes earlier (real rain persists; flickering echoes don't) and
     only short lead times for small showers,
  5. where the air near the ground is dry (rain can evaporate before it lands), asks for stronger rain,
  6. sends one notification per lead time to the phones in those squares.

Each square is alerted at most once every 3 hours, never while it is already raining there, and
not between 10 PM and 6 AM unless the rain is heavy. State lives in status/rain_now.json.

Run:  python -m weather_post.rainnow            (check and send)
      python -m weather_post.rainnow --dry      (check and print what would be sent)
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import requests
from PIL import Image
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "status" / "rain_now.json"
IEM = "https://mesonet.agron.iastate.edu"
NOAA_WMS = "https://opengeo.ncep.noaa.gov/geoserver/conus/conus_bref_qcd/ows"
UA = {"User-Agent": "Updraft Weather (updraft-weather.github.io)"}

# radar servers sometimes drop a connection: retry quietly instead of losing the whole check
HTTP = requests.Session()
HTTP.mount("https://", HTTPAdapter(max_retries=Retry(total=3, connect=3, read=3, backoff_factor=1.5,
                                                     status_forcelist=(429, 500, 502, 503, 504),
                                                     allowed_methods=("GET",))))
HTTP.headers.update(UA)

Z = 8                                   # grid: web-mercator zoom 8 pixels, about 0.5 km here
AREA = (28.25, 30.75, -97.0, -94.0)     # radar read for this box (lat S, lat N, lon W, lon E)
CORE = (28.70, 30.30, -96.50, -94.50)   # squares that can get alerts (rest of the box is look-ahead room)
RAIN_DBZ = 22                           # light rain and up (drizzle and clutter below)
DRY_AIR_DBZ = 30                        # with dry air near the ground, light echoes evaporate: ask for this much
DRY_SPREAD_F = 8                        # temperature minus dew point at or above this counts as dry air
HEAVY_DBZ = 45
LEADS = list(range(10, 50, 5))          # minutes ahead
SMALL_PX = 250                          # a shower smaller than this (rain pixels in a 31x31 box, ~60 km2)...
SMALL_MAX_LEAD = 20                     # ...is only trusted this far ahead
COOLDOWN = timedelta(hours=3)
DRY_BEFORE = timedelta(minutes=90)      # don't alert a square that was wet this recently
EMPTY_RETRY = timedelta(minutes=20)     # squares where no phone has rain alerts: ask again only this often
QUIET = (22, 6)                         # local hours with no alerts unless heavy
STATIONS = ["KLBX", "KBYY", "KSGR", "KHOU", "KGLS", "KLVJ", "KAXH", "KARM", "KEFD", "KIAH", "KBPT", "KVCT"]


# ---------------------------------------------------------------- geometry (web mercator)
def _x(lon: float) -> float:
    return (lon + 180) / 360 * 256 * 2 ** Z


def _y(lat: float) -> float:
    r = math.radians(lat)
    return (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * 256 * 2 ** Z


def _tiles() -> tuple[int, int, int, int]:
    return int(_x(AREA[2]) // 256), int(_x(AREA[3]) // 256), int(_y(AREA[1]) // 256), int(_y(AREA[0]) // 256)


def cell_id(i: int, j: int) -> str:
    return f"{i}_{j}"


def cells() -> list[tuple[str, float, float]]:
    out = []
    for i in range(math.ceil(CORE[0] * 20), math.floor(CORE[1] * 20) + 1):
        for j in range(math.ceil(-CORE[3] * 20), math.floor(-CORE[2] * 20) + 1):
            out.append((cell_id(i, j), i / 20, -j / 20))
    return out


# ---------------------------------------------------------------- colors -> reflectivity
def _palette() -> tuple[np.ndarray, np.ndarray]:
    """The radar's 256-color tables (NOAA's and IEM's), shared with the website (web/assets/ud.js).
    Color number i means -32.5 + 0.5*i dBZ."""
    src = (ROOT / "web" / "assets" / "ud.js").read_text()
    tables = re.findall(r"'([0-9a-f]{1536})'", src.split("UD.RADAR_PAL_HEX", 1)[1][:5000])
    if not tables:
        raise RuntimeError("radar color table not found in web/assets/ud.js")
    rgb, dbz = [], []
    for t in tables:
        for i in range(1, 256):
            rgb.append([int(t[i * 6 + k:i * 6 + k + 2], 16) for k in (0, 2, 4)])
            dbz.append(-32.5 + 0.5 * i)
    return np.array(rgb, dtype=np.int32), np.array(dbz, dtype=np.float32)


_PAL = None


def to_dbz(rgba: np.ndarray) -> np.ndarray:
    """Pixels -> reflectivity by the nearest color in the real table (-99 where there's no echo or no radar color)."""
    global _PAL
    if _PAL is None:
        _PAL = _palette()
    rgb, dbz = _PAL
    out = np.full(rgba.shape[:2], -99.0, dtype=np.float32)
    a = rgba[..., 3] > 0
    if not a.any():
        return out
    px = rgba[a][:, :3].astype(np.int32)
    keys, inv = np.unique(px[:, 0] << 16 | px[:, 1] << 8 | px[:, 2], return_inverse=True)
    u = np.stack([keys >> 16, (keys >> 8) & 255, keys & 255], 1)
    d = ((u[:, None, :] - rgb[None, :, :]) ** 2).sum(-1)
    best = d.argmin(1)
    val = np.where(d[np.arange(len(u)), best] <= 45 * 45, dbz[best], -99.0)
    out[a] = val[inv.ravel()]
    return out


def despeckle(f: np.ndarray, th: float = RAIN_DBZ) -> np.ndarray:
    """Drop rain pixels with fewer than 3 rainy neighbours: real rain is a patch, clutter is speckle."""
    m = f >= th
    p = np.pad(m, 1)
    n = sum(p[1 + dy:p.shape[0] - 1 + dy, 1 + dx:p.shape[1] - 1 + dx].astype(np.int8)
            for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx)
    out = f.copy()
    out[m & (n < 3)] = th - 1
    return out


# ---------------------------------------------------------------- radar sources
def _noaa_times() -> list[datetime]:
    cap = HTTP.get(NOAA_WMS, params={"service": "WMS", "version": "1.3.0", "request": "GetCapabilities"}, timeout=30).text
    m = re.search(r'<Dimension[^>]*name="time"[^>]*>([^<]+)</Dimension>', cap)
    if not m:
        raise RuntimeError("no times listed")
    return sorted(datetime.fromisoformat(t.strip().replace("Z", "+00:00")) for t in m.group(1).split(",") if t.strip())


def _noaa_frame(t: datetime) -> np.ndarray:
    tx0, tx1, ty0, ty1 = _tiles()
    world = 2 * math.pi * 6378137.0
    m = lambda px: px / (256 * 2 ** Z) * world - world / 2          # noqa: E731  grid pixel -> mercator metres
    bbox = f"{m(tx0 * 256)},{-m(ty1 * 256 + 256)},{m(tx1 * 256 + 256)},{-m(ty0 * 256)}"
    w, h = (tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256
    r = HTTP.get(NOAA_WMS, params={"SERVICE": "WMS", "REQUEST": "GetMap", "VERSION": "1.1.1", "LAYERS": "conus_bref_qcd",
                                   "STYLES": "", "FORMAT": "image/png", "TRANSPARENT": "true", "SRS": "EPSG:3857",
                                   "BBOX": bbox, "WIDTH": w, "HEIGHT": h,
                                   "TIME": t.strftime("%Y-%m-%dT%H:%M:%S.000Z")}, timeout=40)
    r.raise_for_status()
    if not r.headers.get("content-type", "").startswith("image/"):
        raise RuntimeError(r.text[:120])
    return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))


def noaa_frames() -> tuple[datetime, list[tuple[datetime, np.ndarray]]]:
    """Newest NOAA quality-controlled frame plus the ones nearest 10 and 20 minutes earlier."""
    ts = _noaa_times()
    now = ts[-1]
    if datetime.now(timezone.utc) - now > timedelta(minutes=20):
        raise RuntimeError(f"stale ({now:%H:%M}Z)")
    pick = lambda back: min(ts, key=lambda t: abs((now - t) - timedelta(minutes=back)))   # noqa: E731
    return now, [(t, to_dbz(_noaa_frame(t))) for t in (pick(20), pick(10), now)]


def _iem_mosaic(layer: str) -> np.ndarray:
    tx0, tx1, ty0, ty1 = _tiles()
    img = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256, 4), dtype=np.uint8)
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            r = HTTP.get(f"{IEM}/cache/tile.py/1.0.0/{layer}/{Z}/{tx}/{ty}.png", timeout=30)
            r.raise_for_status()
            img[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = \
                np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))
    return to_dbz(img)


def iem_frames() -> tuple[datetime, list[tuple[datetime, np.ndarray]]]:
    j = HTTP.get(f"{IEM}/data/gis/images/4326/USCOMP/n0q_0.json", timeout=20).json()
    now = datetime.fromisoformat(j["meta"]["valid"].replace("Z", "+00:00"))
    return now, [(now - timedelta(minutes=20), _iem_mosaic("nexrad-n0q-900913-m20m")),
                 (now - timedelta(minutes=10), _iem_mosaic("nexrad-n0q-900913-m10m")),
                 (now, _iem_mosaic("nexrad-n0q-900913"))]


def origin() -> tuple[int, int]:
    tx0, _, ty0, _ = _tiles()
    return tx0 * 256, ty0 * 256


# ---------------------------------------------------------------- motion + nowcast
def motion(prev: np.ndarray, now: np.ndarray, max_px: int = 44) -> tuple[float, float, float, float] | None:
    """Pixel shift (dy, dx) of the rain field from prev to now, with its match score and the score for "nothing
    moved". Block matching on a 4x smaller grid, then refined to the nearest pixel at full size."""
    if (prev >= RAIN_DBZ).sum() < 400 or (now >= RAIN_DBZ).sum() < 400:
        return None

    def small(f: np.ndarray) -> np.ndarray:
        h, w = f.shape[0] // 4 * 4, f.shape[1] // 4 * 4
        return np.clip(f[:h, :w] - 15, 0, 40).reshape(h // 4, 4, w // 4, 4).mean((1, 3))

    def score(a: np.ndarray, b: np.ndarray, dy: int, dx: int, m: int) -> float:
        H, W = a.shape
        A = a[m - dy:H - m - dy, m - dx:W - m - dx]
        Bb = b[m:H - m, m:W - m]
        wet = (A > 2) | (Bb > 2)
        return float(np.abs(A - Bb)[wet].mean()) if wet.sum() > 50 else 1e9

    a, b = small(prev), small(now)
    r = max_px // 4
    _, dy4, dx4 = min(((score(a, b, dy, dx, r + 1), dy, dx) for dy in range(-r, r + 1) for dx in range(-r, r + 1)))
    A, B = np.clip(prev - 15, 0, 40), np.clip(now - 15, 0, 40)
    m = max_px + 4
    fine = min(((score(A, B, dy4 * 4 + j, dx4 * 4 + i, m), dy4 * 4 + j, dx4 * 4 + i) for j in range(-3, 4) for i in range(-3, 4)))
    return float(fine[1]), float(fine[2]), fine[0], score(A, B, 0, 0, m)


def window(f: np.ndarray, y: float, x: float, h: int) -> np.ndarray:
    yi, xi = int(round(y)), int(round(x))
    if yi - h < 0 or xi - h < 0 or yi + h >= f.shape[0] or xi + h >= f.shape[1]:
        return np.zeros((0,), dtype=f.dtype)
    return f[yi - h:yi + h + 1, xi - h:xi + h + 1]


def steady_motion(frames: list[tuple[datetime, np.ndarray]]) -> tuple[tuple[float, float] | None, str]:
    """Motion in pixels per 10 minutes, or None with the reason it isn't trusted."""
    (t2, f2), (t1, f1), (t0, f0) = frames
    mv = motion(f1, f0)
    if not mv:
        return None, "too little rain to track"
    dy, dx, q, still = mv
    if q > 0.85 * still:
        return None, f"no clear movement (match {q:.2f} vs {still:.2f} if still)"
    k = 10 / max(1.0, (t0 - t1).total_seconds() / 60)
    dy, dx = dy * k, dx * k
    mv0 = motion(f2, f1)
    if not mv0:
        return None, "rain only just appeared (nothing earlier to compare)"
    k0 = 10 / max(1.0, (t1 - t2).total_seconds() / 60)
    if math.hypot(dy - mv0[0] * k0, dx - mv0[1] * k0) > max(6.0, 0.35 * math.hypot(dy, dx)):
        return None, "movement not steady between the last two radar steps"
    return (dy, dx), ""


def nowcast(frames: list[tuple[datetime, np.ndarray]], org: tuple[int, int], dry: dict | None = None) -> dict:
    """For each square: is it raining now, and when (if at all) does rain arrive in the next 45 minutes.
    dry: cell id -> True where the air near the ground is dry (light echoes may not reach the ground)."""
    frames = [(t, despeckle(f)) for t, f in frames]
    prev, now = frames[1][1], frames[2][1]
    mv, why = steady_motion(frames)
    if mv:
        print(f"  motion: {mv[0]:+.0f},{mv[1]:+.0f} px per 10 min")
    else:
        print(f"  no rain alerts this pass: {why}")
    res = {"motion": mv, "why": why, "wet": [], "coming": {}}
    for cid, lat, lon in cells():
        y, x = _y(lat) - org[1], _x(lon) - org[0]
        w = window(now, y, x, 3)
        if w.size and (w >= RAIN_DBZ).sum() >= 3:
            res["wet"].append(cid)
            continue
        if not mv:
            continue
        dy, dx = mv
        need = DRY_AIR_DBZ if dry and dry.get(cid) else RAIN_DBZ
        for L in LEADS:
            k = L / 10
            sy, sx = y - dy * k, x - dx * k                     # where the rain that will be here in L minutes is now
            a = window(now, sy, sx, 2)
            b = window(now, y - dy * (k + .5), x - dx * (k + .5), 2)
            if not a.size or (a >= need).sum() < 12 or not b.size or (b >= need).sum() < 8:
                continue
            back = window(prev, sy - dy, sx - dx, 2)            # the same rain one step further back, 10 minutes ago
            if not back.size or (back >= need).sum() < 8:
                continue
            if (window(now, sy, sx, 15) >= RAIN_DBZ).sum() < SMALL_PX and L > SMALL_MAX_LEAD:
                continue                                        # a small shower: too likely to fade or slide past
            heavy = int((a >= HEAVY_DBZ).sum() + (b >= HEAVY_DBZ).sum()) >= 10 and int((back >= HEAVY_DBZ).sum()) >= 4
            res["coming"][cid] = (L, float(HEAVY_DBZ if heavy else min(float(a.max()), HEAVY_DBZ - 1)))
            break
    return res


# ---------------------------------------------------------------- dry air near the ground
def dry_air(ids: list[str]) -> dict[str, bool]:
    """Per square: is the nearest weather station's air dry (temperature - dew point >= DRY_SPREAD_F) with no
    rain reported there? Squares with no recent report within 45 km are left as not dry."""
    obs = []
    for s in STATIONS:
        try:
            p = HTTP.get(f"https://api.weather.gov/stations/{s}/observations/latest", timeout=15,
                         headers={"Accept": "application/geo+json"}).json()
            pr, c = p["properties"], p["geometry"]["coordinates"]
            t, d = (pr.get("temperature") or {}).get("value"), (pr.get("dewpoint") or {}).get("value")
            if t is None or d is None or datetime.now(timezone.utc) - datetime.fromisoformat(pr["timestamp"]) > timedelta(hours=2):
                continue
            wet = any(re.search(r"rain|drizzle|shower|thunder", w.get("weather") or "", re.I) for w in pr.get("presentWeather") or [])
            obs.append((c[1], c[0], (t - d) * 9 / 5, wet))
        except Exception:  # noqa: BLE001  one station missing is fine
            continue
    out = {}
    for cid in ids:
        i, j = map(int, cid.split("_"))
        la, lo = i / 20, -j / 20
        dist = lambda o: math.hypot(o[0] - la, (o[1] - lo) * math.cos(math.radians(la))) * 111   # noqa: E731
        near = min(obs, key=dist, default=None)
        if near and dist(near) < 45:
            out[cid] = near[2] >= DRY_SPREAD_F and not near[3]
    return out


# ---------------------------------------------------------------- state + sending
def load_state() -> dict:
    try:
        s = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        s = {}
    s.setdefault("alerted", {})
    s.setdefault("wet", {})
    s.setdefault("empty", {})
    return s


def save_state(s: dict, now: datetime) -> None:
    keep = now - timedelta(hours=6)
    s["alerted"] = {k: v for k, v in s["alerted"].items() if datetime.fromisoformat(v) > keep}
    s["wet"] = {k: v for k, v in s["wet"].items() if datetime.fromisoformat(v) > keep}
    s["empty"] = {k: v for k, v in s.get("empty", {}).items() if now - datetime.fromisoformat(v) < EMPTY_RETRY}
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=1, sort_keys=True) + "\n")


def bucket(L: int) -> int:
    return 15 if L <= 15 else 20 if L <= 20 else 30 if L <= 35 else 45


def messages(coming: dict, state: dict, now: datetime, tz) -> list[dict]:
    local = now.astimezone(tz)
    quiet = local.hour >= QUIET[0] or local.hour < QUIET[1]
    groups: dict[tuple[int, bool], list[str]] = {}
    for cid, (L, dbz) in coming.items():
        last = state["alerted"].get(cid)
        if last and now - datetime.fromisoformat(last) < COOLDOWN:
            continue
        empty = state.get("empty", {}).get(cid)
        if empty and now - datetime.fromisoformat(empty) < EMPTY_RETRY:
            continue
        wet = state["wet"].get(cid)
        if wet and now - datetime.fromisoformat(wet) < DRY_BEFORE:
            continue
        heavy = dbz >= HEAVY_DBZ
        if quiet and not heavy:
            continue
        groups.setdefault((bucket(L), heavy), []).append(cid)
    out = []
    for (mins, heavy), ids in sorted(groups.items()):
        title = "⛈️ Heavy rain headed your way" if heavy else "🌧️ Rain headed your way"
        body = (f"Radar shows {'heavy rain' if heavy else 'rain'} reaching your area in about {mins} minutes. "
                + ("Expect downpours and poor visibility." if heavy else "Good time to grab an umbrella or bring things inside."))
        for i in range(0, len(ids), 60):                   # OneSignal allows 200 filter entries per message
            out.append({"title": title, "body": body, "cells": ids[i:i + 60], "mins": mins, "heavy": heavy})
    return out


def send(cfg: dict, msg: dict) -> dict:
    from . import control
    if control.paused(cfg):
        return {"paused": True}
    filters: list[dict] = []
    for c in msg["cells"]:
        if filters:
            filters.append({"operator": "OR"})
        # the app only keeps an rcell tag while "Rain near me" is on, so the square alone is enough
        filters.append({"field": "tag", "key": "rcell", "relation": "=", "value": c})
    key = os.environ["ONESIGNAL_REST_API_KEY"]
    auth = key if key.lower().startswith(("key ", "basic ")) else f"Key {key}"
    payload = {"app_id": cfg["push"]["onesignal_app_id"], "target_channel": "push", "filters": filters,
               "headings": {"en": msg["title"]}, "contents": {"en": msg["body"]},
               "url": cfg["push"].get("open_url", "https://updraft-weather.github.io/app/") + "radar.html",
               "ttl": 30 * 60}
    r = requests.post("https://api.onesignal.com/notifications", json=payload,
                      headers={"Authorization": auth, "Content-Type": "application/json"}, timeout=30)
    try:
        data = r.json()
    except ValueError:
        data = {"text": r.text}
    if r.status_code >= 400:
        raise RuntimeError(f"OneSignal {r.status_code}: {data}")
    return data


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", "--no-facebook", dest="dry", action="store_true", help="print, don't send")
    args = ap.parse_args()
    cfg = json.loads((ROOT / "config.json").read_text())
    tz = ZoneInfo(cfg.get("timezone", "America/Chicago"))
    state = load_state()
    src = "NOAA quality-controlled"
    try:      # a network blip skips this pass quietly; the next one (minutes away) tries again
        try:
            valid, frames = noaa_frames()
        except Exception as e:  # noqa: BLE001
            print(f"Rain nowcast: NOAA radar unavailable ({type(e).__name__}: {str(e)[:100]}); using IEM")
            src = "IEM"
            valid, frames = iem_frames()
        if state.get("last_valid") == valid.isoformat() and not args.dry:
            print(f"Rain nowcast: no new radar since {valid:%H:%M}Z")
            return 0
    except Exception as e:  # noqa: BLE001
        print(f"Rain nowcast: radar data unavailable this pass ({type(e).__name__}: {str(e)[:120]})")
        return 0
    org = origin()
    res = nowcast(frames, org)
    if res["coming"]:              # look at the air near the ground only when there's something to send
        dry = dry_air(list(res["coming"]))
        if any(dry.values()):
            print(f"  dry air near the ground at {sum(dry.values())} square(s): asking for {DRY_AIR_DBZ}+ dBZ there")
            res = nowcast(frames, org, dry)
    nowt = datetime.now(timezone.utc)
    for c in res["wet"]:
        state["wet"][c] = nowt.isoformat(timespec="seconds")
    mv = res["motion"]
    speed = ""
    if mv:
        km10 = math.hypot(*mv) * 40075 * math.cos(math.radians(29.2)) / (256 * 2 ** Z)
        speed = f"rain moving {km10 * 6 * 0.621:.0f} mph toward {['N','NE','E','SE','S','SW','W','NW'][round((math.degrees(math.atan2(mv[1], -mv[0])) % 360) / 45) % 8]}"
    msgs = messages(res["coming"], state, nowt, tz)
    sent = 0
    print(f"Rain nowcast {valid:%H:%M}Z ({src}): {len(res['wet'])} squares wet, {len(res['coming'])} with rain coming"
          f"{', ' + speed if speed else ''}; {len(msgs)} notification(s)")
    for m in msgs:
        print(f"  {m['title']} · {m['mins']} min · {len(m['cells'])} squares")
        if args.dry or not cfg.get("push", {}).get("enabled", True) or not os.environ.get("ONESIGNAL_REST_API_KEY"):
            continue
        try:
            r = send(cfg, m)
            if r.get("paused"):
                print("    paused: not sent")
                continue
            if not r.get("id"):
                # no phone in these squares has rain alerts on: nothing went out, so don't start their cooldown
                print(f"    no phones in these squares ({r.get('errors') or 'no recipients'})")
                for c in m["cells"]:
                    state["empty"][c] = nowt.isoformat(timespec="seconds")
                continue
            print(f"    sent: {r['id']}")
            sent += 1
            for c in m["cells"]:
                state["alerted"][c] = nowt.isoformat(timespec="seconds")
        except Exception as e:  # noqa: BLE001
            print(f"    send failed: {e}")
    if args.dry:
        print("Dry run: nothing sent, state not saved.")
        return 0
    state["last_valid"] = valid.isoformat()
    save_state(state, nowt)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"sent={sent}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
