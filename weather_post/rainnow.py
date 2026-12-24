"""Rain-is-coming alerts for each phone's own location (radar nowcast).

Phones that turn on "Rain near me" are tagged rain=1 and rcell=<grid square> (0.05°, about 5 km;
id = round(lat*20)_round(-lon*20)). Every few minutes this module:
  1. reads the two newest NWS radar composites (IEM NEXRAD tiles, 5-minute steps) over the area,
  2. works out which way and how fast the rain is moving (phase correlation between the two),
  3. slides today's radar forward 10-45 minutes and finds the dry squares that rain is about to reach,
  4. sends one notification per lead time to the phones in those squares.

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
UA = {"User-Agent": "Updraft Weather (updraft-weather.github.io)"}

# IEM sometimes drops a connection: retry quietly instead of losing the whole check
HTTP = requests.Session()
HTTP.mount("https://", HTTPAdapter(max_retries=Retry(total=3, connect=3, read=3, backoff_factor=1.5,
                                                     status_forcelist=(429, 500, 502, 503, 504),
                                                     allowed_methods=("GET",))))
HTTP.headers.update(UA)

Z = 8                                   # tile zoom: about 0.5 km per pixel here
AREA = (28.25, 30.75, -97.0, -94.0)     # radar read for this box (lat S, lat N, lon W, lon E)
CORE = (28.70, 30.30, -96.50, -94.50)   # squares that can get alerts (rest of the box is look-ahead room)
RAIN_DBZ = 22                           # light rain and up (drizzle and clutter below)
HEAVY_DBZ = 45
LEADS = list(range(10, 50, 5))          # minutes ahead
COOLDOWN = timedelta(hours=3)
DRY_BEFORE = timedelta(minutes=90)      # don't alert a square that was wet this recently
EMPTY_RETRY = timedelta(minutes=20)     # squares where no phone has rain alerts: ask again only this often
QUIET = (22, 6)                         # local hours with no alerts unless heavy

# NWS reflectivity colors (5 dBZ steps) used by IEM's NEXRAD tiles
STOPS = [(5, "04e9e7"), (10, "019ff4"), (15, "0300f4"), (20, "02fd02"), (25, "01c501"), (30, "008e00"), (35, "fdf802"),
         (40, "e5bc00"), (45, "fd9500"), (50, "fd0000"), (55, "d40000"), (60, "bc0000"), (65, "f800fd"), (70, "9854c6"), (75, "fdfdfd")]
_SD = np.array([d for d, _ in STOPS], dtype=np.float32)
_SC = np.array([[int(h[i:i + 2], 16) for i in (0, 2, 4)] for _, h in STOPS], dtype=np.float32)


# ---------------------------------------------------------------- geometry (web mercator)
def _x(lon: float) -> float:
    return (lon + 180) / 360 * 256 * 2 ** Z


def _y(lat: float) -> float:
    r = math.radians(lat)
    return (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * 256 * 2 ** Z


def cell_id(i: int, j: int) -> str:
    return f"{i}_{j}"


def cells() -> list[tuple[str, float, float]]:
    out = []
    for i in range(math.ceil(CORE[0] * 20), math.floor(CORE[1] * 20) + 1):
        for j in range(math.ceil(-CORE[3] * 20), math.floor(-CORE[2] * 20) + 1):
            out.append((cell_id(i, j), i / 20, -j / 20))
    return out


# ---------------------------------------------------------------- radar
def _to_dbz(rgba: np.ndarray) -> np.ndarray:
    """Map tile colors back to reflectivity (nearest NWS color)."""
    a = rgba[..., 3] > 0
    out = np.zeros(rgba.shape[:2], dtype=np.float32)
    if a.any():
        px = rgba[a][:, :3].astype(np.float32)
        d = ((px[:, None, :] - _SC[None, :, :]) ** 2).sum(-1)
        out[a] = _SD[d.argmin(1)]
    return out


def mosaic(layer: str) -> tuple[np.ndarray, tuple[int, int]]:
    """Reflectivity over AREA from IEM tiles; returns (dbz array, (x0, y0) pixel origin)."""
    tx0, tx1 = int(_x(AREA[2]) // 256), int(_x(AREA[3]) // 256)
    ty0, ty1 = int(_y(AREA[1]) // 256), int(_y(AREA[0]) // 256)
    img = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256), dtype=np.float32)
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            r = HTTP.get(f"{IEM}/cache/tile.py/1.0.0/{layer}/{Z}/{tx}/{ty}.png", timeout=30)
            r.raise_for_status()
            t = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))
            img[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = _to_dbz(t)
    return img, (tx0 * 256, ty0 * 256)


def latest_valid() -> datetime:
    j = HTTP.get(f"{IEM}/data/gis/images/4326/USCOMP/n0q_0.json", timeout=20).json()
    return datetime.fromisoformat(j["meta"]["valid"].replace("Z", "+00:00"))


def motion(prev: np.ndarray, now: np.ndarray, max_px: int = 44) -> tuple[float, float] | None:
    """Pixel shift (dy, dx) of the rain field over the 10 minutes between prev and now.
    Block matching: try every shift up to max_px on a 4x smaller grid, keep the one where the shifted old
    radar best matches the new one, then refine to the nearest pixel at full size."""
    if (prev >= RAIN_DBZ).sum() < 400 or (now >= RAIN_DBZ).sum() < 400:
        return None

    def small(f: np.ndarray) -> np.ndarray:
        h, w = f.shape[0] // 4 * 4, f.shape[1] // 4 * 4
        return np.clip(f[:h, :w] - 15, 0, 40).reshape(h // 4, 4, w // 4, 4).mean((1, 3))

    def score(a: np.ndarray, b: np.ndarray, dy: int, dx: int, m: int) -> float:
        # mean abs difference between b and a moved by (dy, dx), inside a margin m that both cover
        H, W = a.shape
        A = a[m - dy:H - m - dy, m - dx:W - m - dx]
        Bb = b[m:H - m, m:W - m]
        wet = (A > 2) | (Bb > 2)
        return float(np.abs(A - Bb)[wet].mean()) if wet.sum() > 50 else 1e9

    a, b = small(prev), small(now)
    r = max_px // 4
    best = min(((score(a, b, dy, dx, r + 1), dy, dx) for dy in range(-r, r + 1) for dx in range(-r, r + 1)))
    _, dy4, dx4 = best
    A, B = np.clip(prev - 15, 0, 40), np.clip(now - 15, 0, 40)
    m = max_px + 4
    fine = min(((score(A, B, dy4 * 4 + j, dx4 * 4 + i, m), dy4 * 4 + j, dx4 * 4 + i) for j in range(-3, 4) for i in range(-3, 4)))
    still = score(A, B, 0, 0, m)
    print(f"  motion: {fine[1]:+d},{fine[2]:+d} px per 10 min (match {fine[0]:.2f} vs {still:.2f} if still)")
    return float(fine[1]), float(fine[2])


def window(f: np.ndarray, y: float, x: float, h: int) -> np.ndarray:
    yi, xi = int(round(y)), int(round(x))
    if yi - h < 0 or xi - h < 0 or yi + h >= f.shape[0] or xi + h >= f.shape[1]:
        return np.zeros((0,), dtype=f.dtype)
    return f[yi - h:yi + h + 1, xi - h:xi + h + 1]


def nowcast(prev: np.ndarray, now: np.ndarray, origin: tuple[int, int]) -> dict:
    """For each square: is it raining now, and when (if at all) does rain arrive in the next 45 minutes."""
    mv = motion(prev, now)
    res = {"motion": mv, "wet": [], "coming": {}}
    for cid, lat, lon in cells():
        y, x = _y(lat) - origin[1], _x(lon) - origin[0]
        w = window(now, y, x, 3)
        if w.size and (w >= RAIN_DBZ).sum() >= 3:
            res["wet"].append(cid)
            continue
        if not mv:
            continue
        dy, dx = mv
        for L in LEADS:
            k = L / 10
            w = window(now, y - dy * k, x - dx * k, 2)        # where the rain that will be here in L minutes is now
            w2 = window(now, y - dy * (k + .5), x - dx * (k + .5), 2)
            if w.size and (w >= RAIN_DBZ).sum() >= 5 and w2.size and (w2 >= RAIN_DBZ).sum() >= 3:
                # heavy only when a real core is coming (several pixels at 45+ dBZ), not one bright speck
                heavy_px = int((w >= HEAVY_DBZ).sum() + (w2 >= HEAVY_DBZ).sum())
                res["coming"][cid] = (L, float(HEAVY_DBZ if heavy_px >= 10 else min(float(w.max()), HEAVY_DBZ - 1)))
                break
    return res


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
    try:      # a network blip skips this pass quietly; the next one (minutes away) tries again
        valid = latest_valid()
        if state.get("last_valid") == valid.isoformat() and not args.dry:
            print(f"Rain nowcast: no new radar since {valid:%H:%M}Z")
            return 0
        now_img, origin = mosaic("nexrad-n0q-900913")
        prev_img, _ = mosaic("nexrad-n0q-900913-m10m")
    except Exception as e:
        print(f"Rain nowcast: radar data unavailable this pass ({type(e).__name__}: {str(e)[:120]})")
        return 0
    res = nowcast(prev_img, now_img, origin)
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
    print(f"Rain nowcast {valid:%H:%M}Z: {len(res['wet'])} squares wet, {len(res['coming'])} with rain coming"
          f"{', ' + speed if speed else ', no clear motion'}; {len(msgs)} notification(s)")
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
