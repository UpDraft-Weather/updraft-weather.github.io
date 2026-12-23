"""Storm and hazard alerts: post a graphic when the NWS issues a new alert for our towns.

Runs every 10 minutes from .github/workflows/alerts.yml.

  python -m weather_post.alerts --check    # say whether there is anything new to post (no browser needed)
  python -m weather_post.alerts            # render and post new alerts
  python -m weather_post.alerts --no-facebook   # render only, mark nothing as posted
  python -m weather_post.alerts --sample   # render sample alert graphics (no network, never posts)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader

from . import icons, notify, nws
from .main import ROOT, PKG, FONT_CDN, post_facebook, post_story, render_html, site_url, display_url

STATE = ROOT / "status" / "alerts.json"

# NWS standard hazard colors (weather.gov/help-map), so the graphic matches what people see on NWS maps.
COLORS = {
    "Tornado Warning": "#FF0000", "Extreme Wind Warning": "#FF8C00", "Severe Thunderstorm Warning": "#FFA500",
    "Flash Flood Warning": "#8B0000", "Flood Warning": "#00C800", "Hurricane Warning": "#DC143C",
    "Tropical Storm Warning": "#B22222", "Storm Surge Warning": "#B524F7", "Hurricane Watch": "#FF00FF",
    "Tropical Storm Watch": "#F08080", "Storm Surge Watch": "#DB7FF7", "Tornado Watch": "#FFFF00",
    "Severe Thunderstorm Watch": "#DB7093", "Flash Flood Watch": "#2E8B57", "Flood Watch": "#2E8B57",
    "Winter Storm Warning": "#FF69B4", "Winter Storm Watch": "#4682B4", "Ice Storm Warning": "#8B008B",
    "Freeze Warning": "#483D8B", "Hard Freeze Warning": "#9400D3", "Freeze Watch": "#00FFFF",
    "Hard Freeze Watch": "#4169E1", "Extreme Heat Warning": "#C71585", "Extreme Heat Watch": "#800000",
    "Heat Advisory": "#FF7F50", "High Wind Warning": "#DAA520", "Wind Advisory": "#D2B48C",
    "Dense Fog Advisory": "#708090", "Coastal Flood Warning": "#228B22", "Coastal Flood Advisory": "#7CFC00",
    "Coastal Flood Watch": "#66CDAA", "Special Weather Statement": "#FFE4B5", "Beach Hazards Statement": "#40E0D0",
    "Rip Current Statement": "#40E0D0", "Cold Weather Advisory": "#AFEEEE", "Extreme Cold Warning": "#0000FF",
}
# urgent alerts also go out as a Facebook + Instagram story (config.json alerts.story_events overrides this list)
STORY_EVENTS = ["Tornado Warning", "Extreme Wind Warning", "Severe Thunderstorm Warning", "Flash Flood Warning",
                "Hurricane Warning", "Tropical Storm Warning", "Storm Surge Warning", "Tornado Watch",
                "Severe Thunderstorm Watch", "Hurricane Watch", "Tropical Storm Watch", "Storm Surge Watch",
                "Flash Flood Watch", "Ice Storm Warning", "Hard Freeze Warning", "Extreme Cold Warning", "Extreme Heat Warning"]
RADAR_WORDS = ("Tornado", "Thunderstorm", "Flood", "Hurricane", "Tropical", "Storm Surge", "Wind", "Special Weather")


def color_for(event: str) -> str:
    if event in COLORS:
        return COLORS[event]
    return "#FF3B30" if event.endswith("Warning") else "#FFD60A" if event.endswith("Watch") else "#FF9F0A"


def ink_for(hex_color: str) -> str:
    """Dark or white text, whichever reads better on the alert color."""
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lum = 0.2126 * r ** 2.2 + 0.7152 * g ** 2.2 + 0.0722 * b ** 2.2
    return "#0A1430" if lum > 0.36 else "#FFFFFF"


def tier(event: str) -> str:
    return "warning" if event.endswith(("Warning", "Emergency")) else "watch" if event.endswith("Watch") else "advisory"


# ---------------------------------------------------------------- text helpers
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february",
        "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")


def _clean(s: str) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    # "At 254 PM CST" -> "At 2:54 PM"
    return re.sub(r"\b(\d{1,2})(\d{2}) (AM|PM) C[SD]T\b", lambda m: f"{int(m.group(1))}:{m.group(2)} {m.group(3)}", s)


def parse_description(desc: str) -> dict:
    """Pull the labelled parts (WHAT/WHERE/WHEN/IMPACTS or HAZARD/SOURCE/IMPACT) out of an NWS description."""
    out = {}
    for m in re.finditer(r"\*?\s*(WHAT|WHERE|WHEN|IMPACTS?|HAZARD|SOURCE|ADDITIONAL DETAILS)\.\.\.(.+?)(?=\n\s*\n|\n\s*\*|\Z)",
                         desc or "", flags=re.S):
        out[m.group(1)] = _clean(m.group(2))
    lead = next((p for p in re.split(r"\n\s*\n", desc or "") if _clean(p).startswith("At ")), "")
    if lead:
        out["LEAD"] = _clean(lead)
    return out


def _sentences(text: str, limit: int) -> str:
    text = _clean(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "))
    return cut[:end + 1] if end > limit * 0.5 else cut.rsplit(" ", 1)[0] + "…"


def _sentence_case(s: str) -> str:
    s = _clean(s)
    if s.isupper():
        s = s.capitalize()
        for w in ("cst", "cdt", "am", "pm"):
            s = re.sub(rf"\b{w}\b", w.upper(), s)
        for w in DAYS:
            s = re.sub(rf"\b{w}\b", w.capitalize(), s)
    return s


def _when(iso: str | None, tz, now: datetime) -> str:
    if not iso:
        return ""
    t = datetime.fromisoformat(iso).astimezone(tz)
    clock = t.strftime("%-I:%M %p").replace(":00 ", " ")
    if t.date() == now.date():
        return clock
    if t.date() == (now + timedelta(days=1)).date():
        return f"tomorrow {clock}"
    return f"{t.strftime('%a')} {clock}"


def hazards(p: dict, parts: dict) -> list[dict]:
    prm = p.get("parameters") or {}
    first = lambda k: (prm.get(k) or [None])[0]
    tiles = []
    if first("tornadoDetection"):
        tiles.append({"label": "Tornado", "value": first("tornadoDetection").title()})
    if first("maxWindGust"):
        tiles.append({"label": "Wind gusts", "value": first("maxWindGust").lower()})
    if first("maxHailSize") and first("maxHailSize") not in ("0.00", "Up to .75"):
        tiles.append({"label": "Hail", "value": f'{first("maxHailSize")} in'})
    for k, label in (("tornadoDamageThreat", "Damage threat"), ("thunderstormDamageThreat", "Damage threat"),
                     ("flashFloodDamageThreat", "Flood threat"), ("flashFloodDetection", "Flooding")):
        if first(k) and len(tiles) < 3:
            tiles.append({"label": label, "value": first(k).title()})
    if not tiles and parts.get("SOURCE"):
        tiles.append({"label": "Source", "value": parts["SOURCE"].rstrip(".")})
    return tiles[:3]


def view(alert: dict, cfg: dict, tz, now: datetime) -> dict:
    p = alert["props"]
    event = p["event"]
    parts = parse_description(p.get("description", ""))
    color = color_for(event)
    until = p.get("ends") or p.get("expires")
    starts = p.get("onset") or p.get("effective")
    starts_later = starts and datetime.fromisoformat(starts) > now + timedelta(minutes=30)
    headline = (p.get("parameters") or {}).get("NWSheadline", [""])[0] or parts.get("WHAT") or p.get("headline", "")
    show_radar = any(w in event for w in RADAR_WORDS)
    details = []
    if parts.get("LEAD"):
        details.append(_sentences(parts["LEAD"], 230))
    else:
        for k in ("WHAT", "WHEN", "IMPACTS", "IMPACT"):
            if parts.get(k):
                details.append(f"{k.title()}: {_sentences(parts[k], 200)}")
    return {
        "event": event, "tier": tier(event), "color": color, "ink": ink_for(color),
        "until": _when(until, tz, now), "starts": _when(starts, tz, now) if starts_later else "",
        "towns": alert["towns"], "area": _clean(p.get("areaDesc", "")),
        "headline": _sentences(_sentence_case(headline), 160),
        "hazards": hazards(p, parts), "details": details[: (1 if show_radar else 3)],
        "instruction": _sentences(p.get("instruction") or "", 240 if show_radar else 300),
        "instruction_full": _clean(p.get("instruction") or ""),
        "show_radar": show_radar, "sender": p.get("senderName", "National Weather Service"),
    }


def caption(v: dict, cfg: dict) -> str:
    mark = {"warning": "🚨", "watch": "⚠️", "advisory": "ℹ️"}[v["tier"]]
    towns = ", ".join(v["towns"])
    when = f"from {v['starts']} " if v["starts"] else ""
    lines = [f"{mark} {v['event'].upper()} for {towns} {when}until {v['until']}".strip(), ""]
    if v["headline"]:
        lines.append(v["headline"])
    for d in v["details"]:
        lines.append(d)
    if v["instruction_full"]:
        lines += ["", f"What to do: {v['instruction_full']}"]
    lines += ["", f"Official alerts: weather.gov/hgx · Updates: {site_url(cfg)}",
              "#Updraft #txwx #BrazoriaCounty"]
    return "\n".join(lines).strip()


def render_alert(v: dict, cfg: dict, now: datetime, out_png: Path) -> Path:
    radar = cfg.get("alerts", {}).get("radar_station", "KHGX")
    env = Environment(loader=FileSystemLoader(PKG), autoescape=True)
    html = env.get_template("alert_template.html").render(
        a=v, brand=cfg["brand"], website=display_url(site_url(cfg)), logo=icons.LOGO,
        radar_url=os.environ.get("RADAR_URL") or f"https://radar.weather.gov/ridge/standard/{radar}_0.gif?t={int(now.timestamp())}",
        issued=now.strftime("%-I:%M %p"), font_dir=FONT_CDN,
    )
    return render_html(html, out_png, "alert.html")


def story_wanted(event: str, cfg: dict) -> bool:
    a = cfg.get("alerts", {})
    return a.get("stories", True) and event in a.get("story_events", STORY_EVENTS)


def story_todo_text(v: dict) -> str:
    """One short 'what to do' line for the story (the full instructions are on the regular post)."""
    e = v["event"]
    if "Tornado Warning" in e:
        return "Take shelter now: lowest floor, small interior room, away from windows."
    if "Tornado Watch" in e:
        return "Tornadoes are possible. Know where you'd shelter and keep alerts on your phone."
    if "Thunderstorm Warning" in e or "Extreme Wind" in e:
        return "Get inside a sturdy building and stay away from windows until it passes."
    if "Thunderstorm Watch" in e:
        return "Severe storms are possible. Have a way to get warnings and a place to go."
    if "Flash Flood" in e:
        return ("Move to higher ground. Never drive through flooded roads." if e.endswith("Warning")
                else "Flooding is possible. Never drive through flooded roads.")
    if any(w in e for w in ("Hurricane", "Tropical", "Storm Surge")):
        return "Follow local officials' instructions and finish storm preparations now."
    if any(w in e for w in ("Freeze", "Cold", "Ice")):
        return "Protect people, pets, plants and exposed pipes. Check on neighbors."
    if "Heat" in e:
        return "Stay hydrated, limit time outside, and check on neighbors."
    return _sentences(v.get("instruction") or "Stay alert and follow official instructions.", 120)


def render_story(v: dict, cfg: dict, now: datetime, out_png: Path) -> Path:
    radar = cfg.get("alerts", {}).get("radar_station", "KHGX")
    env = Environment(loader=FileSystemLoader(PKG), autoescape=True)
    html = env.get_template("story_alert.html").render(
        a=v, brand=cfg["brand"], website=display_url(site_url(cfg)), logo=icons.LOGO, todo=story_todo_text(v),
        radar_url=os.environ.get("RADAR_URL") or f"https://radar.weather.gov/ridge/standard/{radar}_0.gif?t={int(now.timestamp())}",
        issued=now.strftime("%-I:%M %p"), font_dir=FONT_CDN,
    )
    return render_html(html, out_png, "story.html", size=(1080, 1920))


def stories_due(alerts: list[dict], cfg: dict, state: dict) -> list[dict]:
    """Urgent alerts already posted that are still in effect but have no story yet (a story failed, or
    stories were switched on after the alert was posted)."""
    return [a for a in alerts if a["key"] in state["posted"] and story_wanted(a["props"]["event"], cfg)
            and not state["posted"][a["key"]].get("story") and not state["posted"][a["key"]].get("cleared")
            and state["posted"][a["key"]].get("story_tries", 0) < 3]


# ---------------------------------------------------------------- state
def load_state() -> dict:
    try:
        s = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        s = {}
    s.setdefault("posted", {})
    s.setdefault("post_times", [])
    return s


def save_state(s: dict, now: datetime) -> None:
    cutoff = now - timedelta(days=3)
    s["posted"] = {k: v for k, v in s["posted"].items()
                   if datetime.fromisoformat(v.get("until_iso") or v["posted_at"]) > cutoff}
    s["post_times"] = [t for t in s["post_times"] if datetime.fromisoformat(t) > now - timedelta(hours=1)]
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2, sort_keys=True) + "\n")


def new_alerts(alerts: list[dict], cfg: dict, state: dict) -> list[dict]:
    wanted = cfg.get("alerts", {}).get("post_events", [])
    fresh = [a for a in alerts if a["props"]["event"] in wanted and a["key"] not in state["posted"]]
    return sorted(fresh, key=lambda a: wanted.index(a["props"]["event"]))


# ---------------------------------------------------------------- all clear
def _phen(key: str) -> str | None:
    parts = key.split(".")
    return parts[1] if len(parts) == 4 and len(parts[1]) == 2 else None


def ended_alerts(state: dict, alerts: list[dict], now: datetime) -> list[tuple[str, dict, datetime]]:
    """Alerts we posted that are no longer in effect. An alert replaced by a related one (a watch upgraded
    to a warning, a warning reissued for the same towns) is marked done quietly instead."""
    active = {a["key"] for a in alerts}
    hazards = [(_phen(a["key"]) or a["props"]["event"], set(a["towns"])) for a in alerts]
    out = []
    for key, rec in state["posted"].items():
        if rec.get("cleared") or key in active:
            continue
        ph = _phen(key) or rec.get("event")
        if any(p == ph and towns & set(rec.get("towns", [])) for p, towns in hazards):
            rec["cleared"] = "replaced"
            continue
        until = datetime.fromisoformat(rec["until_iso"]) if rec.get("until_iso") else now
        ended_at = min(now, until)
        if now - ended_at > timedelta(hours=3):  # missed it (e.g. GitHub paused); too late to be useful
            rec["cleared"] = "stale"
            continue
        out.append((key, rec, ended_at))
    return out


def render_all_clear(ended: list, alerts: list[dict], cfg: dict, tz, now: datetime) -> tuple[Path, str, tuple[str, str], list[str]]:
    from .extras import base_ctx, render
    towns = []
    for _, rec, _ in ended:
        towns += [t for t in rec.get("towns", []) if t not in towns]
    events = [rec["event"] for _, rec, _ in ended]
    wanted = cfg.get("alerts", {}).get("post_events", [])
    still = [{"event": a["props"]["event"], "towns": ", ".join(a["towns"]),
              "until": _when(a["props"].get("ends") or a["props"].get("expires"), tz, now)}
             for a in alerts if a["props"]["event"] in wanted]
    one = len(events) == 1
    headline = f"The {events[0]} is over" if one else f"{len(events)} alerts are over"
    msg = (f"The National Weather Service {'alert is' if one else 'alerts are'} no longer in effect. "
           + ("Other alerts are still active, so stay weather-aware. " if still else "")
           + ("Watch for flooded roads and downed power lines. " if any(w in " ".join(events) for w in RADAR_WORDS) else "")
           + "Keep the Updraft app handy for the next one.")
    ctx = base_ctx(cfg, now, tag="All clear", title=headline, date_label=now.strftime("%A, %B %-d"), headline=headline,
                   for_towns="No longer in effect for " + ", ".join(towns),
                   ended=[{"event": rec["event"], "towns": ", ".join(rec.get("towns", [])), "color": color_for(rec["event"]),
                           "at": "Ended " + ended_at.astimezone(tz).strftime("%-I:%M %p")} for _, rec, ended_at in ended],
                   still=still, message=msg, background="linear-gradient(165deg, #0E3B34 0%, #0B2430 50%, #061320 100%)",
                   glow="rgba(52,211,153,.22)", accent="#34D399")
    png = render("allclear.html", ctx, "allclear")
    lines = [f"✅ ALL CLEAR | {headline}", ""]
    lines += [f"{rec['event']} for {', '.join(rec.get('towns', []))}: ended {e.astimezone(tz).strftime('%-I:%M %p')}"
              for _, rec, e in ended]
    if still:
        lines += ["", "Still in effect:"] + [f"⚠️ {s['event']} for {s['towns']} until {s['until']}" for s in still]
    lines += ["", msg, "", f"Official alerts: weather.gov/hgx · Updates: {site_url(cfg)}", cfg.get("hashtags", "#Updraft #txwx")]
    push = ("✅ All clear", f"{' and '.join(events) if len(events) <= 2 else 'Alerts'} no longer in effect for {', '.join(towns)}.")
    return png, "\n".join(lines), push, towns


# ---------------------------------------------------------------- sample data
def sample_alerts() -> list[dict]:
    return [
        {"key": "KHGX.TO.W.0012", "action": "NEW", "towns": ["Angleton", "Lake Jackson", "West Columbia"], "props": {
            "event": "Tornado Warning", "status": "Actual", "messageType": "Alert",
            "effective": "2026-12-14T14:54:00-06:00", "expires": "2026-12-14T15:45:00-06:00",
            "areaDesc": "Brazoria, TX", "senderName": "NWS Houston/Galveston TX",
            "parameters": {"tornadoDetection": ["RADAR INDICATED"], "maxHailSize": ["1.00"], "maxWindGust": ["60 MPH"],
                           "NWSheadline": [""]},
            "description": "At 254 PM CST, a severe thunderstorm capable of producing a tornado was located near West Columbia, moving east at 30 mph.\n\nHAZARD...Tornado and quarter size hail.\n\nSOURCE...Radar indicated rotation.\n\nIMPACT...Flying debris will be dangerous to those caught without shelter. Mobile homes will be damaged or destroyed.",
            "instruction": "TAKE COVER NOW! Move to a basement or an interior room on the lowest floor of a sturdy building. Avoid windows. If you are outdoors, in a mobile home, or in a vehicle, move to the closest substantial shelter and protect yourself from flying debris."}},
        {"key": "KHGX.FZ.A.0006", "action": "NEW", "towns": ["Angleton", "Lake Jackson", "Freeport", "West Columbia", "Alvin", "Pearland"], "props": {
            "event": "Freeze Watch", "status": "Actual", "messageType": "Alert",
            "effective": "2026-12-14T13:58:00-06:00", "onset": "2026-12-15T03:00:00-06:00",
            "expires": "2026-12-15T04:00:00-06:00", "ends": "2026-12-15T09:00:00-06:00",
            "areaDesc": "Brazoria Islands; Coastal Brazoria; Northern Brazoria", "senderName": "NWS Houston/Galveston TX",
            "parameters": {"NWSheadline": ["FREEZE WATCH IN EFFECT FROM LATE TONIGHT THROUGH TUESDAY MORNING"]},
            "description": "* WHAT...Sub-freezing temperatures as low as 29 possible.\n\n* WHERE...Brazoria County.\n\n* WHEN...From late tonight through Tuesday morning.\n\n* IMPACTS...Frost and freeze conditions could kill crops, other sensitive vegetation and possibly damage unprotected outdoor plumbing.",
            "instruction": "Take steps now to protect tender plants from the cold. To prevent freezing and possible bursting of outdoor water pipes they should be wrapped, drained, or allowed to drip slowly."}},
    ]


def push_alert(v: dict, cfg: dict, p: dict, now: datetime) -> dict:
    mark = {"warning": "🚨", "watch": "⚠️", "advisory": "ℹ️"}[v["tier"]]
    when = f"from {v['starts']} " if v["starts"] else ""
    body = f"{', '.join(v['towns'])} {when}until {v['until']}."
    if v["headline"]:
        body += " " + v["headline"]
    ttl = 180
    until = p.get("ends") or p.get("expires")
    if until:  # no point delivering a warning after it has ended
        ttl = max(15, min(1440, int((datetime.fromisoformat(until) - now).total_seconds() // 60)))
    # storm warnings open the live storm tracker (path + arrival times); everything else opens the app
    url = site_url(cfg).rstrip("/") + "/app/tracker.html" if re.search(r"Tornado|Thunderstorm|Extreme Wind", v["event"]) else None
    return notify.send(cfg, f"{mark} {v['event']}", body, towns=v["towns"], ttl_minutes=ttl, url=url)


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="only report whether there are new alerts to post")
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--no-facebook", action="store_true")
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text())
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(tz)
    ua = f"({cfg['brand']} alerts, {cfg.get('contact_email', 'contact@example.com')})"
    acfg = cfg.get("alerts", {})
    if not acfg.get("enabled", True) and not args.sample:
        print("Alerts are turned off in config.json.")
        return 0

    nws_ok = True
    try:
        alerts = sample_alerts() if args.sample else nws.active_alerts(cfg["towns"], ua)
    except Exception as e:  # a brief NWS outage should not fail the run (and email) every 10 minutes
        print(f"Could not reach the NWS alerts service this time: {e}")
        alerts, nws_ok = [], False
    state = {"posted": {}, "post_times": []} if args.sample else load_state()
    todo = new_alerts(alerts, cfg, state)
    print(f"{len(alerts)} active alert(s); {len(todo)} new to post: {[a['props']['event'] for a in todo]}")
    late = stories_due(alerts, cfg, state)
    if late:
        print(f"{len(late)} posted alert(s) still need a story: {[a['props']['event'] for a in late]}")

    ended = []
    if nws_ok and not args.sample and acfg.get("all_clear", True):
        ended = ended_alerts(state, alerts, now)
        if ended:  # the NWS feed occasionally drops an alert for a minute; look again before calling it over
            import time
            time.sleep(60)
            try:
                again = nws.active_alerts(cfg["towns"], ua)
                still_active = {a["key"] for a in again}
                ended = [e for e in ended if e[0] not in still_active]
                alerts = again
            except Exception as e:
                print(f"Recheck failed, holding the all-clear: {e}")
                ended = []
        print(f"{len(ended)} posted alert(s) have ended: {[e[1]['event'] for e in ended]}")

    if args.check:
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a") as fh:
                fh.write(f"new={'true' if (todo or ended or late) else 'false'}\n")
        return 0

    room = acfg.get("max_posts_per_hour", 6) - len(
        [t for t in state["post_times"] if datetime.fromisoformat(t) > now - timedelta(hours=1)])
    todo = todo[: max(0, min(room, acfg.get("max_posts_per_run", 3)))]
    publish = not (args.sample or args.no_facebook)
    can_fb = publish and bool(os.environ.get("FB_PAGE_ID") and os.environ.get("FB_PAGE_TOKEN"))
    can_push = publish and notify.ready(cfg)
    can_post = can_fb or can_push

    for i, a in enumerate(todo):
        v = view(a, cfg, tz, now)
        png = render_alert(v, cfg, now, ROOT / "build" / f"alert-{i + 1}.png")
        text = caption(v, cfg)
        (ROOT / "build" / f"alert-{i + 1}.txt").write_text(text, encoding="utf-8")
        print(f"Rendered {png} for {v['event']} ({a['key']})")
        if not can_post:
            continue
        p = a["props"]
        res, pushed = {}, None
        if can_push:  # phones first: it's the fastest way to reach people
            try:
                pushed = push_alert(v, cfg, p, now)
                print(f"Sent notification for {v['event']}: {pushed}")
            except Exception as e:
                print(f"Notification failed for {v['event']}: {e}")
        if can_fb:
            res = post_facebook(cfg, png, text)
        state["posted"][a["key"]] = {"event": p["event"], "posted_at": now.isoformat(timespec="seconds"),
                                     "until_iso": p.get("ends") or p.get("expires"),
                                     "post_id": res.get("post_id") or res.get("id"), "towns": a["towns"],
                                     "push_id": (pushed or {}).get("id")}
        state["post_times"].append(now.isoformat(timespec="seconds"))
        print(f"Posted {p['event']}: {res}")
        if story_wanted(p["event"], cfg):
            late.append(a)
        # a short radar video Reel for warnings (off unless alerts.storm_reel.enabled)
        if can_fb and cfg.get("alerts", {}).get("storm_reel", {}).get("enabled") and not state["posted"][a["key"]].get("reel"):
            try:
                from . import reel, stormreel   # loaded only when a Reel is wanted
                if not stormreel.wanted(p["event"], cfg):
                    raise LookupError("not a Reel event")
                # one storm Reel per 45 minutes at most (tornado warnings always get theirs)
                gap = cfg["alerts"]["storm_reel"].get("min_gap_minutes", 45)
                last = state.get("last_storm_reel")
                if p["event"] != "Tornado Warning" and last and now - datetime.fromisoformat(last) < timedelta(minutes=gap):
                    raise LookupError("a storm Reel went out recently")
                mp4, rtext = stormreel.build(cfg, v, now)
                got = reel.publish(cfg, mp4, rtext)
                state["posted"][a["key"]]["reel"] = now.isoformat(timespec="seconds")
                state["last_storm_reel"] = now.isoformat(timespec="seconds")
                print(f"Storm reel for {p['event']}: {got}")
            except LookupError:
                pass
            except Exception as e:
                print(f"Storm reel failed for {p['event']}: {e}")

    # urgent alerts also go out as a Facebook + Instagram story (new ones above, plus any that are still missing one)
    if args.sample:
        late = [a for a in todo if story_wanted(a["props"]["event"], cfg)]
    for i, a in enumerate(late[:3]):
        v = view(a, cfg, tz, now)
        png = render_story(v, cfg, now, ROOT / "build" / f"story-{i + 1}.png")
        print(f"Rendered {png} (story) for {v['event']} ({a['key']})")
        if not can_fb:
            continue
        rec = state["posted"][a["key"]]
        rec["story_tries"] = rec.get("story_tries", 0) + 1
        try:
            got = post_story(cfg, png)
        except Exception as e:
            print(f"Story failed for {v['event']}: {e}")
            continue
        if got.get("facebook_story") or got.get("instagram_story"):
            state["posted"][a["key"]]["story"] = now.isoformat(timespec="seconds")

    if ended:
        png, text, push, towns = render_all_clear(ended, alerts, cfg, tz, now)
        (ROOT / "build" / "allclear.txt").write_text(text, encoding="utf-8")
        print(f"Rendered {png} (all clear)")
        if can_post:
            if can_push:
                try:
                    print(f"Sent all-clear notification: {notify.send(cfg, push[0], push[1], towns=towns, ttl_minutes=120)}")
                except Exception as e:
                    print(f"All-clear notification failed: {e}")
            if can_fb:
                print(f"Posted all clear: {post_facebook(cfg, png, text)}")
            for key, rec, _ in ended:
                state["posted"][key]["cleared"] = now.isoformat(timespec="seconds")
            state["post_times"].append(now.isoformat(timespec="seconds"))

    if can_post:
        save_state(state, now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
