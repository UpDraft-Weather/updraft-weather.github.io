"""Live storm tracking: when a warned storm is headed for one of our towns, tell the people there.

Every National Weather Service storm warning carries the storm's latest position, direction and speed
("eventMotionDescription", updated each time forecasters re-issue it). From that this projects the storm
forward and works out when it reaches each town. Then:

  * phones:   one notification per storm per town, about 45 minutes or less before it arrives
              ("🌪️ Tornado-warned storm reaching Angleton about 3:20 PM")
  * Facebook: a comment with the new arrival times on the warning's own post (no new posts, so the page
              isn't flooded), each time the Weather Service updates the storm's track
  * Discord / Telegram: the same update, if a webhook (DISCORD_WEBHOOK_URL) or bot
              (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID) is set up as a repository secret

Runs on every check of the storm watch (alerts.yml). Nothing is sent with --no-facebook.
    python -m weather_post.stormtrack [--no-facebook]
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import notify

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "status" / "stormtrack.json"
EVENTS = ["Tornado Warning", "Severe Thunderstorm Warning", "Special Weather Statement"]
PUSH_EVENTS = {"Tornado Warning", "Severe Thunderstorm Warning"}
LEAD_MIN = 45          # notify a town when the storm is this close (minutes) or closer
WIDTH_KM = 12          # how far either side of a storm's track still counts as "headed for" a town
NEAR_KM = 200          # storms farther than this from home are ignored
MOTION_RE = re.compile(r"^(\S+)\.\.\.\w+\.\.\.(\d+)DEG\.\.\.(\d+)KT\.\.\.(.+)$")
VTEC_RE = re.compile(r"/[OTEX]\.[A-Z]{3}\.([A-Z]{4})\.([A-Z]{2})\.([A-Z])\.(\d{4})\.")


def parse_motion(s: str | None) -> dict | None:
    m = MOTION_RE.match((s or "").strip())
    if not m:
        return None
    pts = []
    for p in m.group(4).split():
        try:
            a, b = (float(x) for x in p.split(","))
            pts.append((a, b))
        except ValueError:
            pass
    if not pts:
        return None
    t = datetime.fromisoformat(m.group(1).replace("-00:00", "+00:00"))
    return {"t": t, "from": int(m.group(2)), "kt": int(m.group(3)), "pts": pts}


def arrival_minutes(mo: dict, lat: float, lon: float, width: float = WIDTH_KM) -> float | None:
    """Minutes after the motion time until the storm (a point, or a line of points) reaches lat/lon,
    or None if its track passes more than `width` km to the side. Same math as the tracker page."""
    lat0, lon0 = mo["pts"][0]
    kx, ky = 111.32 * math.cos(math.radians(lat0)), 110.57
    xy = lambda a, b: ((b - lon0) * kx, (a - lat0) * ky)
    h = math.radians((mo["from"] + 180) % 360)
    u, n = (math.sin(h), math.cos(h)), (math.cos(h), -math.sin(h))
    kmh = mo["kt"] * 1.852
    if kmh < 2:
        return None
    dot = lambda p, q: p[0] * q[0] + p[1] * q[1]
    T = xy(lat, lon)
    P = [xy(a, b) for a, b in mo["pts"]]
    best = None
    if len(P) == 1:
        r = (T[0] - P[0][0], T[1] - P[0][1])
        along, cross = dot(r, u), abs(dot(r, n))
        if cross <= width and along > -width:
            best = along / kmh * 60
    else:
        for A, B in zip(P, P[1:]):
            ca, cb, ct = dot(A, n), dot(B, n), dot(T, n)
            if not (min(ca, cb) - width / 2 <= ct <= max(ca, cb) + width / 2):
                continue
            f = 0 if cb == ca else max(0.0, min(1.0, (ct - ca) / (cb - ca)))
            S = (A[0] + (B[0] - A[0]) * f, A[1] + (B[1] - A[1]) * f)
            along = dot((T[0] - S[0], T[1] - S[1]), u)
            if along > -width and (best is None or along / kmh * 60 < best):
                best = along / kmh * 60
    return best


def _dist_km(a, b, c, d) -> float:
    return math.hypot((d - b) * 111.32 * math.cos(math.radians(a)), (c - a) * 110.57)


def _compass(deg: float) -> str:
    return ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"][round(deg / 22.5) % 16]


def storm_key(p: dict) -> str:
    for v in (p.get("parameters") or {}).get("VTEC", []):
        m = VTEC_RE.search(v)
        if m:
            return ".".join(m.groups())
    return p.get("id", "")


def tracked(cfg: dict, now: datetime, ua: str) -> list[dict]:
    """Warned storms near home with their arrival time at each town."""
    r = requests.get("https://api.weather.gov/alerts/active", params={"area": "TX,LA"},
                     headers={"User-Agent": ua, "Accept": "application/geo+json"}, timeout=30)
    r.raise_for_status()
    feats = r.json().get("features", [])
    try:
        write_mirror(feats, now)
    except Exception as e:  # the backup copy is a bonus; never let it stop tracking
        print(f"Alert mirror failed: {e}")
    home = next((t for t in cfg["towns"] if t["name"] == cfg.get("outlook_town")), cfg["towns"][0])
    out = []
    for f in feats:
        p = f["properties"]
        if p.get("event") not in EVENTS:
            continue
        if p.get("status") != "Actual" or p.get("messageType") == "Cancel":
            continue
        mo = parse_motion(((p.get("parameters") or {}).get("eventMotionDescription") or [None])[0])
        if not mo:
            continue
        near = min(_dist_km(home["lat"], home["lon"], a, b) for a, b in mo["pts"])
        if near > NEAR_KM:
            continue
        etas = {}
        for t in cfg["towns"]:
            m = arrival_minutes(mo, t["lat"], t["lon"])
            if m is None:
                continue
            at = mo["t"] + timedelta(minutes=m)
            left = (at - now).total_seconds() / 60
            if -10 < left < 120:
                etas[t["name"]] = {"at": at, "left": left}
        out.append({"key": storm_key(p), "event": p["event"], "p": p, "mo": mo, "near_km": near, "etas": etas})
    return out


MIRROR = ROOT / "status" / "live_alerts.json"
MIRROR_PARAMS = ("eventMotionDescription", "VTEC", "NWSheadline", "tornadoDetection", "tornadoDamageThreat", "maxWindGust",
                 "maxHailSize", "thunderstormDamageThreat", "flashFloodDetection", "flashFloodDamageThreat")
MIRROR_CHANGED = False
NWS_CHANGED = False
NAT_CHANGED = False
HIST_CHANGED = False


def _round_geom(g):
    if not g:
        return None
    r = lambda c: [round(c[0], 3), round(c[1], 3)] if isinstance(c[0], (int, float)) else [r(x) for x in c]
    return {"type": g["type"], "coordinates": r(g["coordinates"])}


def write_mirror(feats: list[dict], now: datetime) -> None:
    """Keep a copy of every active Texas/Louisiana alert in the repo. The Weather Service sometimes refuses
    requests from web browsers for a while; the website and app then read this copy instead."""
    global MIRROR_CHANGED
    keep = ("id", "event", "status", "messageType", "severity", "certainty", "urgency", "areaDesc", "affectedZones",
            "sent", "effective", "onset", "ends", "expires", "headline", "description", "instruction", "senderName")
    out = []
    for f in feats:
        p = f.get("properties") or {}
        if p.get("status") != "Actual":
            continue
        q = {k: p.get(k) for k in keep if p.get(k) is not None}
        q["parameters"] = {k: v for k, v in (p.get("parameters") or {}).items() if k in MIRROR_PARAMS}
        out.append({"type": "Feature", "id": f.get("id"), "geometry": _round_geom(f.get("geometry")), "properties": q})
    out.sort(key=lambda f: f["id"] or "")
    body = json.dumps(out, separators=(",", ":"), sort_keys=True)
    try:
        old = json.loads(MIRROR.read_text())
        if json.dumps(old.get("features"), separators=(",", ":"), sort_keys=True) == body:
            return  # nothing changed: no commit
    except (FileNotFoundError, ValueError):
        pass
    MIRROR.parent.mkdir(exist_ok=True)
    MIRROR.write_text('{"type":"FeatureCollection","updated":"' + now.isoformat(timespec="seconds") + '","area":"TX,LA","features":' + body + "}\n")
    MIRROR_CHANGED = True
    print(f"Alert mirror updated: {len(out)} active alerts ({MIRROR.stat().st_size // 1024} KB)")


def _threats(p: dict) -> str:
    P = p.get("parameters") or {}
    bits = []
    if P.get("tornadoDetection"):
        bits.append(f"tornado {P['tornadoDetection'][0].lower()}")
    if P.get("maxWindGust") and P["maxWindGust"][0] not in ("0 MPH", ""):
        bits.append(f"gusts to {P['maxWindGust'][0].lower()}")
    try:
        hail = float((P.get("maxHailSize") or ["0"])[0])
    except ValueError:
        hail = 0
    if hail > 0:
        bits.append(f'{hail:g}" hail')
    return ", ".join(bits)


def _clock(dt: datetime, tz) -> str:
    return dt.astimezone(tz).strftime("%-I:%M %p")


def summary(s: dict, tz) -> str:
    mo = s["mo"]
    kind = "Line of storms" if len(mo["pts"]) > 1 else "Storm"
    head = f"{'🌪️' if 'Tornado' in s['event'] else '⛈️'} {s['event']}: {kind} moving {_compass((mo['from'] + 180) % 360)} at {round(mo['kt'] * 1.15078)} mph"
    th = _threats(s["p"])
    lines = [head + (f" ({th})" if th else "")]
    if s["etas"]:
        lines.append("Arrival: " + " · ".join(f"{n} ~{_clock(e['at'], tz)}" for n, e in sorted(s["etas"].items(), key=lambda kv: kv[1]["left"])))
    else:
        lines.append("Not headed for our towns on its current track.")
    return "\n".join(lines)


def load_state() -> dict:
    try:
        s = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        s = {}
    for k in ("pushed", "updates", "town_last"):
        s.setdefault(k, {})
    return s


def save_state(s: dict, now: datetime) -> None:
    cut = now - timedelta(hours=12)
    keep = lambda d: {k: v for k, v in d.items() if datetime.fromisoformat(v if isinstance(v, str) else v["t"]) > cut}
    s["pushed"], s["updates"], s["town_last"] = keep(s["pushed"]), keep(s["updates"]), keep(s["town_last"])
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2, sort_keys=True) + "\n")


def chat(text: str) -> list[str]:
    """Send to Discord and/or Telegram if they're set up. Returns where it went."""
    sent = []
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if hook:
        try:
            r = requests.post(hook, json={"content": text[:1900], "username": "Updraft Storm Tracker"}, timeout=20)
            if r.status_code < 300:
                sent.append("discord")
            else:
                print(f"Discord: HTTP {r.status_code} {r.text[:200]}")
        except Exception as e:
            print(f"Discord failed: {e}")
    tok, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if tok and chat_id:
        try:
            r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                              json={"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}, timeout=20)
            if r.status_code < 300:
                sent.append("telegram")
            else:
                print(f"Telegram: HTTP {r.status_code} {r.text[:200]}")
        except Exception as e:
            print(f"Telegram failed: {e}")
    return sent


def fb_comment(cfg: dict, post_id: str, text: str) -> str | None:
    tok = os.environ.get("FB_PAGE_TOKEN")
    if not tok or not post_id:
        return None
    v = cfg.get("graph_api_version", "v25.0")
    r = requests.post(f"https://graph.facebook.com/{v}/{post_id}/comments", data={"message": text, "access_token": tok}, timeout=30)
    if r.status_code != 200:
        print(f"Facebook comment failed (the page token may need pages_manage_engagement): HTTP {r.status_code} {r.text[:200]}")
        return None
    return r.json().get("id")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    live = "--no-facebook" not in argv
    cfg = json.loads((ROOT / "config.json").read_text())
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(timezone.utc)
    ua = f"({cfg['brand']} storm tracker, {cfg.get('contact_email', 'contact@example.com')})"
    global NWS_CHANGED, NAT_CHANGED, HIST_CHANGED
    try:  # storm alerts for Updraft users anywhere in the US
        from . import national
        NAT_CHANGED = national.run(cfg, ua, now, live)
    except Exception as e:
        print(f"National alerts failed: {e}")
    try:  # hail & rotation tracks for the website's radar (last 24 hours, whole country)
        from . import storm_history
        HIST_CHANGED = storm_history.update(ua, now, save=live)
    except Exception as e:
        print(f"Storm history failed: {e}")
    try:  # backup copy of the towns' forecasts for the website (every 30 minutes)
        from . import nws_mirror
        NWS_CHANGED = nws_mirror.update(cfg, ua, now)
    except Exception as e:
        print(f"NWS mirror failed: {e}")
    try:
        storms = tracked(cfg, now, ua)
    except Exception as e:
        print(f"Storm tracker: Weather Service feed failed: {e}")
        return _finish(live, False)
    from .main import site_url
    link = site_url(cfg).rstrip("/") + "/app/tracker.html"
    print(f"Storm tracker {now:%H:%MZ}: {len(storms)} warned storm(s) within {NEAR_KM} km"
          + "".join(f"\n  {s['event']} {s['key']}: " + (", ".join(f"{n} in {e['left']:.0f} min" for n, e in s['etas'].items()) or "no town in path") for s in storms))
    if not storms:
        return _finish(live, False)
    state = load_state()
    try:
        alert_posts = json.loads((ROOT / "status" / "alerts.json").read_text()).get("posted", {})
    except (FileNotFoundError, ValueError):
        alert_posts = {}
    sent_any = False
    for s in storms:
        # 1) phones in the storm's path
        if s["event"] in PUSH_EVENTS:
            tor = "Tornado" in s["event"]
            for town, e in sorted(s["etas"].items(), key=lambda kv: kv[1]["left"]):
                k = f"{s['key']}|{town}"
                if k in state["pushed"] or not (-5 < e["left"] <= LEAD_MIN):
                    continue
                last = state["town_last"].get(town)
                # one heads-up per town per 20 minutes, unless this one is a tornado and the last one wasn't
                if last and now - datetime.fromisoformat(last["t"]) < timedelta(minutes=20) and not (tor and not last.get("tor")):
                    state["pushed"][k] = now.isoformat()
                    continue
                mins = max(0, round(e["left"]))
                when = "arriving now" if mins <= 2 else f"in about {mins} min"
                if tor:
                    title = f"🌪️ Tornado-warned storm: {town} ~{_clock(e['at'], tz)}"
                    body = f"Reaching {town} {when}. Take shelter now: lowest floor, small interior room, away from windows."
                else:
                    title = f"⛈️ Severe storm: {town} ~{_clock(e['at'], tz)}"
                    th = _threats(s["p"])
                    body = f"Reaching {town} {when}{' with ' + th if th else ''}. Get inside, away from windows."
                print(f"  push → {town}: {title} | {body}")
                if live and notify.ready(cfg):
                    try:
                        res = notify.send(cfg, title, body + " Tap to track it live.", towns=[town], url=link, ttl_minutes=60)
                        print(f"    sent: {res.get('id') or res}")
                    except Exception as ex:
                        print(f"    push failed: {ex}")
                        continue
                state["pushed"][k] = now.isoformat()
                state["town_last"][town] = {"t": now.isoformat(), "tor": tor}
                sent_any = True
        # 2) a track update (new motion from the Weather Service) → Facebook comment + Discord/Telegram
        mt = s["mo"]["t"].isoformat()
        if state["updates"].get(s["key"], {}).get("motion") == mt:
            continue
        if not s["etas"] and s["near_km"] > 120:
            state["updates"][s["key"]] = {"t": now.isoformat(), "motion": mt}
            continue
        text = f"Update {_clock(now, tz)}: " + summary(s, tz) + f"\nTrack it live: {link}"
        print("  update:\n    " + text.replace("\n", "\n    "))
        where = []
        if live:
            rec = alert_posts.get(s["key"])
            if rec and rec.get("post_id") and s["etas"] and fb_comment(cfg, rec["post_id"], text):
                where.append("facebook comment")
            where += chat(text)
        print(f"    → {', '.join(where) or 'nowhere (dry run or no channels set up)'}")
        state["updates"][s["key"]] = {"t": now.isoformat(), "motion": mt}
        sent_any = sent_any or bool(where)
    if live:
        save_state(state, now)
    return _finish(live, sent_any)


def _finish(live: bool, sent_any: bool) -> int:
    changed = sent_any
    if live and (MIRROR_CHANGED or NWS_CHANGED or NAT_CHANGED or HIST_CHANGED):
        import subprocess
        # stage the backup copies so the watch's commit carries them (and status/stormtrack.json must exist to be added)
        if not STATE.exists():
            save_state(load_state(), datetime.now(timezone.utc))
        from .nws_mirror import FILE as NWS_FILE
        from .national import STATE as NAT_FILE
        from .storm_history import FILE as HIST_FILE
        subprocess.run(["git", "add"] + [str(f) for f, c in ((MIRROR, MIRROR_CHANGED), (NWS_FILE, NWS_CHANGED), (NAT_FILE, NAT_CHANGED), (HIST_FILE, HIST_CHANGED)) if c], cwd=ROOT, check=False)
        changed = True
    print(f"sent={1 if sent_any else 0} mirror={'changed' if MIRROR_CHANGED else 'same'} nws={'changed' if NWS_CHANGED else 'same'}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as fh:
            fh.write(f"sent={'true' if changed else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
