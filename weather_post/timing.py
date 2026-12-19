"""Smart timing: decides when each extra post goes out, every day.

Three things decide a post's time, in this order:

1. The weather. Some posts are worth more at a particular moment:
   - the fishing report goes out early when the best bite is at dawn
   - the morning Reel moves up to 7:00 when rain is coming before noon (people see it before they leave)
   - "Tomorrow" goes out at 6 PM instead of later when tomorrow is notable (rain, a big temperature
     swing, a freeze or strong wind)
   - the rain recap waits until the rain has actually stopped, then posts about an hour later
2. The audience. Once a day it reads how well each recent post did (Facebook views when the page token
   allows it, otherwise Facebook reactions/comments/shares, otherwise Instagram likes and comments),
   compares each post with others of its own kind, and learns which half-hours the page's followers
   respond to. Each post then picks the best slot inside its window. About one day in four it may try
   a time it has little data on, so it keeps learning.
3. Spacing. Posts are kept at least an hour apart (the 6 AM graphic included), so they don't bury
   each other in people's feeds.

The 6 AM graphic and storm alerts are not moved: 6 AM is the page's promise, and alerts go out right away.
Today's plan, with the reason for every time, is written to status/plan.json and printed in each run's log.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import subprocess
import zlib
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
AUDIENCE = ROOT / "status" / "audience.json"
PLAN = ROOT / "status" / "plan.json"
CLAIMS = ROOT / "status" / "claims.json"

SLOT_MIN = 30          # the audience model works in half-hour slots
MIN_GAP = 60           # minutes between any two scheduled posts
LOOKAHEAD = 55         # a run starts a post this many minutes ahead and waits for the exact time
GRACE_HOURS = 3        # GitHub can start scheduled runs late; a post can still go out this long after its window
DAILY_AT = dtime(6, 0)

# Window each post may move within, and the time it uses until the audience model has an opinion.
WINDOWS = {
    "fishing":     {"window": ("04:45", "05:30"), "at": "05:00"},
    "reel":        {"window": ("07:00", "09:00"), "at": "07:30"},
    "rainrecap":   {"window": ("12:00", "21:30"), "at": "19:00"},
    "evening":     {"window": ("18:00", "21:00"), "at": "19:30"},
    "marine":      {"window": ("13:00", "17:00"), "at": "15:00"},
    "fishweekend": {"window": ("17:00", "20:00"), "at": "18:00"},
    "weekly":      {"window": ("16:00", "19:30"), "at": "17:30"},
}
# Who gets first pick when two posts want the same hour.
PRIORITY = ["fishing", "reel", "evening", "rainrecap", "marine", "fishweekend", "weekly"]

KIND_PREFIX = [  # how to tell a Facebook post's kind from the first line of its text
    ("🎣 FISHING REPORT", "fishing"), ("🎣 WEEKEND FISHING", "fishweekend"), ("🎣 WEEKEND ON THE WATER", "marine"),
    ("⬆️ Your morning forecast", "reel"), ("⬆️ Today in 15 seconds", "reel"), ("🌙 TOMORROW", "evening"),
    ("🌧️ RAIN TOTALS", "rainrecap"), ("📅 WEEK IN REVIEW", "weekly"), ("🌀 TROPICAL", "tropical"),
    ("⬆️ UPDRAFT |", "daily"),
]


def _t(s: str) -> dtime:
    h, m = (int(x) for x in s.split(":"))
    return dtime(h, m)


def _on(d: date, t: dtime, tz) -> datetime:
    return datetime.combine(d, t, tz)


def _hm(t: datetime) -> str:
    return t.strftime("%-I:%M %p")


def windows(conf: dict) -> dict:
    """WINDOWS, with any "window"/"at" overrides from config.json extras.<kind>."""
    out = {}
    for k, w in WINDOWS.items():
        c = conf.get(k, {})
        out[k] = {"window": tuple(c.get("window", w["window"])), "at": c.get("at", w["at"])}
    return out


# ================================================================ weather signals
def weather_signals(cfg: dict, now: datetime, sample: bool = False) -> dict:
    """Hourly rain/temperature/wind for the lead town, today and tomorrow (one Open-Meteo request)."""
    town = next((t for t in cfg["towns"] if t["name"] == cfg.get("outlook_town")), cfg["towns"][0])
    if sample:
        hours = [now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=i) for i in range(48)]
        h = {"time": [x.strftime("%Y-%m-%dT%H:%M") for x in hours],
             "precipitation": [0.0] * 48, "precipitation_probability": [10] * 48,
             "temperature_2m": [60 + 8 * math.sin((i % 24 - 9) / 24 * 2 * math.pi) for i in range(48)],
             "wind_gusts_10m": [15] * 48}
    else:
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=30, params={
            "latitude": town["lat"], "longitude": town["lon"], "timezone": cfg["timezone"],
            "hourly": "precipitation,precipitation_probability,temperature_2m,wind_gusts_10m",
            "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
            "past_days": 1, "forecast_days": 3})
        r.raise_for_status()
        h = r.json()["hourly"]
    rows = []
    for i, ts in enumerate(h["time"]):
        t = datetime.fromisoformat(ts).replace(tzinfo=now.tzinfo)
        rows.append({"t": t, "rain": h["precipitation"][i] or 0, "pop": h["precipitation_probability"][i] or 0,
                     "temp": h["temperature_2m"][i], "gust": h["wind_gusts_10m"][i] or 0})
    today, tomorrow = now.date(), now.date() + timedelta(days=1)
    td = [r for r in rows if r["t"].date() == today]
    tm = [r for r in rows if r["t"].date() == tomorrow]
    wet = [r["t"] for r in td if r["rain"] >= 0.01 and r["t"] <= now]
    hour_now = now.replace(minute=0, second=0, microsecond=0)
    raining = any(r["rain"] >= 0.01 for r in td if hour_now <= r["t"] <= hour_now + timedelta(hours=1))
    temps = lambda xs: [r["temp"] for r in xs if r["temp"] is not None]
    has_tm = bool(temps(tm)) and bool(temps(td))
    sig = {
        "morning_rain_chance": max([r["pop"] for r in td if 6 <= r["t"].hour < 12] or [0]),
        "rain_today_in": round(sum(r["rain"] for r in td), 2),
        "rain_ended": (max(wet) + timedelta(hours=1)) if wet else None,  # end of the last wet hour so far
        "raining_now": raining,
        "tomorrow_rain_chance": max([r["pop"] for r in tm] or [0]),
        "tomorrow_high": round(max(temps(tm))) if has_tm else None,
        "today_high": round(max(temps(td))) if temps(td) else None,
        "tomorrow_low": round(min(temps([r for r in tm if r["t"].hour <= 9]) or temps(tm))) if has_tm else None,
        "tomorrow_gust": round(max([r["gust"] for r in tm] or [0])),
    }
    why = []
    if sig["tomorrow_rain_chance"] >= 50:
        why.append(f"{sig['tomorrow_rain_chance']}% rain chance")
    if has_tm and abs(sig["tomorrow_high"] - sig["today_high"]) >= 10:
        why.append(f"high {sig['today_high']}° → {sig['tomorrow_high']}°")
    if has_tm and sig["tomorrow_low"] <= 32:
        why.append(f"freeze ({sig['tomorrow_low']}°)")
    if sig["tomorrow_gust"] >= 35:
        why.append(f"gusts to {sig['tomorrow_gust']} mph")
    sig["tomorrow_notable"] = ", ".join(why)
    return sig


# ================================================================ audience model
def _kind_of(text: str) -> str | None:
    first = (text or "").strip().splitlines()[0] if text else ""
    return next((k for p, k in KIND_PREFIX if first.startswith(p)), None)


def _graph(cfg: dict, path: str, **params) -> dict:
    v = cfg.get("graph_api_version", "v25.0")
    r = requests.get(f"https://graph.facebook.com/{v}/{path}",
                     params={**params, "access_token": os.environ["FB_PAGE_TOKEN"]}, timeout=60)
    j = r.json()
    if r.status_code != 200 or "error" in j:
        raise RuntimeError(j.get("error", {}).get("message", f"HTTP {r.status_code}"))
    return j


def _all_pages(j: dict) -> list:
    items, nxt = j.get("data", []), j.get("paging", {}).get("next")
    for _ in range(5):
        if not nxt:
            break
        r = requests.get(nxt, timeout=60).json()
        items += r.get("data", [])
        nxt = r.get("paging", {}).get("next")
    return items


def fetch_posts(cfg: dict, since: datetime) -> list[dict]:
    """Recent posts with a performance number. Prefers Facebook views; then Facebook reactions, comments
    and shares; then Instagram likes and comments (the page token can always read those)."""
    page = os.environ["FB_PAGE_ID"]
    base = "created_time,message,reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0),shares"
    for fields in (base + ",insights.metric(post_impressions_unique)", base):
        try:
            items = _all_pages(_graph(cfg, f"{page}/posts", fields=fields, since=int(since.timestamp()), limit=100))
        except Exception as e:
            print(f"audience: Facebook post stats unavailable ({str(e)[:120]})")
            break
        out = []
        for p in items:
            kind = _kind_of(p.get("message", ""))
            if not kind:
                continue
            views = None
            for m in p.get("insights", {}).get("data", []):
                views = (m.get("values") or [{}])[0].get("value")
            eng = (p.get("reactions", {}).get("summary", {}).get("total_count", 0)
                   + 2 * p.get("comments", {}).get("summary", {}).get("total_count", 0)
                   + 3 * p.get("shares", {}).get("count", 0))
            out.append({"t": p["created_time"], "kind": kind, "views": views, "eng": eng, "src": "facebook"})
        if out:
            return out
    try:
        ig = _graph(cfg, page, fields="instagram_business_account").get("instagram_business_account", {}).get("id")
        if not ig:
            return []
        items = _all_pages(_graph(cfg, f"{ig}/media", fields="timestamp,caption,like_count,comments_count", limit=100))
    except Exception as e:
        print(f"audience: Instagram stats unavailable too ({str(e)[:120]})")
        return []
    out = []
    for p in items:
        kind = _kind_of(p.get("caption", ""))
        t = p.get("timestamp", "")
        if not kind or t < since.astimezone().isoformat()[:10]:
            continue
        out.append({"t": t, "kind": kind, "views": None,
                    "eng": p.get("like_count", 0) + 2 * p.get("comments_count", 0), "src": "instagram"})
    return out


def build_model(posts: list[dict], tz) -> dict:
    """Half-hour slot → how much better (or worse) than usual posts there do, as a log ratio.

    Each post is compared with the median of its own kind, so a fishing report is only compared with
    other fishing reports. Kinds are then pooled: an audience that is online at 7 PM is online at 7 PM
    for every kind of post."""
    use_views = sum(1 for p in posts if p["views"]) >= max(5, len(posts) // 2)
    by_kind: dict[str, list] = {}
    for p in posts:
        val = (p["views"] or 0) if use_views else p["eng"]
        by_kind.setdefault(p["kind"], []).append((p, val))
    slots: dict[str, list[float]] = {}
    for kind, items in by_kind.items():
        if len(items) < 3:
            continue
        med = statistics.median(v for _, v in items) or 1
        for p, v in items:
            t = datetime.fromisoformat(p["t"].replace("+0000", "+00:00")).astimezone(tz)
            slot = f"{t.hour:02d}:{(t.minute // SLOT_MIN) * SLOT_MIN:02d}"
            slots.setdefault(slot, []).append(math.log((v + 1) / (med + 1)))
    src = sorted({p.get("src", "facebook") for p in posts}) or ["none"]
    return {"metric": ("views" if use_views else "engagement") + " from " + "+".join(src), "posts": len(posts),
            "slots": {s: {"n": len(v), "lift": round(sum(v) / len(v), 4)} for s, v in sorted(slots.items())}}


def load_audience() -> dict:
    try:
        return json.loads(AUDIENCE.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def refresh_audience(cfg: dict, now: datetime, force: bool = False) -> dict:
    """Re-learn the audience at most once a day (needs FB_PAGE_ID and FB_PAGE_TOKEN)."""
    aud = load_audience()
    if not (os.environ.get("FB_PAGE_ID") and os.environ.get("FB_PAGE_TOKEN")):
        return aud
    if not force and aud.get("updated", "")[:10] == now.date().isoformat() and aud.get("posts"):
        return aud
    try:
        posts = fetch_posts(cfg, now - timedelta(days=60))
        aud = {**build_model(posts, now.tzinfo), "updated": now.isoformat(timespec="minutes")}
        AUDIENCE.parent.mkdir(exist_ok=True)
        AUDIENCE.write_text(json.dumps(aud, indent=2) + "\n")
        print(f"audience: learned from {aud['posts']} posts ({aud['metric']}), {len(aud['slots'])} time slots")
    except Exception as e:
        print(f"audience: could not refresh ({e}); using the last model")
    return aud


def test_day(d: date, kind: str) -> bool:
    """About one day in four, each kind of post may try a time it has little data on."""
    return zlib.crc32(f"{d.isoformat()} {kind}".encode()) % 4 == 0


def score_slot(aud: dict, slot: str, default: str, explore: bool = False) -> tuple[float, str]:
    """Expected lift for a slot, shrunk toward zero when there is little data. On test days, slots
    with little data get a bonus (so the page keeps learning); other days use the best-proven time."""
    s = aud.get("slots", {}).get(slot, {"n": 0, "lift": 0})
    total = sum(x["n"] for x in aud.get("slots", {}).values()) or 1
    shrunk = s["lift"] * s["n"] / (s["n"] + 4)
    bonus = 0.15 * math.sqrt(math.log(total + 1) / (s["n"] + 1)) if explore else 0
    home = 0.08 if slot == default else 0  # stay put unless another slot looks clearly better
    note = f"{s['n']} past posts, {math.expm1(s['lift']) * 100:+.0f}%" if s["n"] else "untested"
    return shrunk + bonus + home, note


def _slot_key(t: datetime) -> str:
    return f"{t.hour:02d}:{(t.minute // SLOT_MIN) * SLOT_MIN:02d}"


def _slots(d: date, start: str, end: str, tz, extra: datetime | None = None) -> list[datetime]:
    """Times a post may use: the window's edges, every :00 and :30 between them, and its usual time."""
    a, b = _on(d, _t(start), tz), _on(d, _t(end), tz)
    out = {a, b}
    t = a.replace(minute=(a.minute // SLOT_MIN) * SLOT_MIN)
    while t <= b:
        if t >= a:
            out.add(t)
        t += timedelta(minutes=SLOT_MIN)
    if extra and a <= extra <= b:
        out.add(extra)
    return sorted(out)


# ================================================================ the plan
def plan_day(cfg: dict, conf: dict, now: datetime, wanted: list[str], sig: dict | None,
             aud: dict, fishing_best: dict | None = None) -> dict:
    """{kind: {"at": datetime, "end": datetime, "why": str}} for today's posts in `wanted`."""
    tz, d = now.tzinfo, now.date()
    win = windows(conf)
    picks: dict[str, dict] = {}
    for k in [k for k in PRIORITY if k in wanted]:
        w = win[k]
        start, end = w["window"]
        default = _on(d, _t(w["at"]), tz)
        cands = _slots(d, start, end, tz, default)
        fixed, why = None, ""
        if sig:
            if k == "reel" and sig["morning_rain_chance"] >= 40:
                fixed, why = _on(d, _t(start), tz), f"rain chance {sig['morning_rain_chance']}% this morning: out before people leave"
            elif k == "evening" and sig["tomorrow_notable"]:
                fixed, why = _on(d, _t(start), tz), f"tomorrow is notable ({sig['tomorrow_notable']}): early heads-up"
            elif k == "rainrecap":
                if sig["raining_now"]:
                    fixed, why = _on(d, _t(end), tz), "still raining: holding the totals until it stops"
                    if now >= fixed - timedelta(minutes=LOOKAHEAD):
                        why = "rain is lasting into the night: posting the totals so far"
                elif sig["rain_ended"]:
                    t = max(sig["rain_ended"] + timedelta(minutes=60), _on(d, _t(start), tz))
                    fixed, why = min(t, _on(d, _t(end), tz)), f"rain ended about {_hm(sig['rain_ended'])}: totals an hour later"
        if k == "fishing" and fishing_best and fishing_best.get("center"):
            c = datetime.fromisoformat(fishing_best["center"]).astimezone(tz)
            if c.hour < 9:
                fixed, why = _on(d, _t(start), tz), f"best bite is early ({fishing_best.get('label')}): out first"
        if fixed is None:
            explore = test_day(d, k) and bool(aud.get("slots"))
            scored = [(score_slot(aud, _slot_key(t), _slot_key(default), explore), t) for t in cands]
            (best, note), t = max(scored, key=lambda x: (x[0][0], -abs((x[1] - default).total_seconds())))
            fixed = t
            if t == default:
                why = f"usual time ({note})"
            elif note == "untested":
                why = f"testing a different time to learn ({note})"
            else:
                why = f"followers respond better then ({note})"
            if not aud.get("slots"):
                why = "usual time (no audience data yet)"
        picks[k] = {"at": fixed, "end": _on(d, _t(end), tz), "start": _on(d, _t(start), tz), "why": why,
                    "weather": bool(why) and not why.startswith(("usual time", "followers"))}

    # Spacing: keep posts an hour apart, the 6 AM graphic included. Weather-driven times go first,
    # then the rest in priority order; a post that collides moves to the nearest free time in its window.
    taken = [_on(d, DAILY_AT, tz)]
    order = [k for k in PRIORITY if k in picks and picks[k]["weather"]] + [k for k in PRIORITY if k in picks and not picks[k]["weather"]]
    for k in order:
        p = picks[k]
        options = sorted(_slots(d, p["start"].strftime("%H:%M"), p["end"].strftime("%H:%M"), tz, p["at"]),
                         key=lambda t: (abs((t - p["at"]).total_seconds()), t < p["at"]))
        ok = next((t for t in options if all(abs((t - x).total_seconds()) >= MIN_GAP * 60 for x in taken)), None)
        if ok and ok != p["at"]:
            p["why"] += f"; moved {_hm(p['at'])} → {_hm(ok)} to keep posts an hour apart"
            p["at"] = ok
        taken.append(p["at"])
    return picks


def save_plan(now: datetime, picks: dict, sig: dict | None) -> None:
    PLAN.parent.mkdir(exist_ok=True)
    PLAN.write_text(json.dumps({
        "date": now.date().isoformat(), "made": now.isoformat(timespec="minutes"),
        "weather": {k: (v.isoformat(timespec="minutes") if isinstance(v, datetime) else v) for k, v in (sig or {}).items()},
        "posts": {k: {"at": _hm(v["at"]), "why": v["why"]} for k, v in sorted(picks.items(), key=lambda x: x[1]["at"])},
    }, indent=2, ensure_ascii=False) + "\n")


def print_plan(picks: dict) -> None:
    for k, v in sorted(picks.items(), key=lambda x: x[1]["at"]):
        print(f"  {_hm(v['at']):>8}  {k:<12} {v['why']}")


def is_due(p: dict, now: datetime) -> bool:
    return p["at"] - timedelta(minutes=LOOKAHEAD) <= now <= p["end"] + timedelta(hours=GRACE_HOURS)


# ================================================================ one post per kind per day, even if runs overlap
def _git(*a: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)


def _rel() -> str:
    return str(CLAIMS.relative_to(ROOT))


def _committed_claims() -> dict:
    """The claims as they are in the last commit (what GitHub has), not the working copy."""
    r = _git("show", f"HEAD:{_rel()}")
    try:
        return json.loads(r.stdout) if r.returncode == 0 else {}
    except ValueError:
        return {}


def _undo_local_claim() -> None:
    _git("reset", "-q", "--mixed", "HEAD~1")
    if _git("cat-file", "-e", f"HEAD:{_rel()}").returncode == 0:
        _git("checkout", "HEAD", "--", _rel())
    else:
        CLAIMS.unlink(missing_ok=True)


def claim(key: str) -> bool:
    """Claim `key` (e.g. "2026-12-19 evening") by pushing it to the repo. Only one run can win a claim:
    GitHub rejects the second of two pushes made from the same commit. Off GitHub Actions this always succeeds."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return True
    import random
    import time
    run = os.environ.get("GITHUB_RUN_ID", "local")
    _git("config", "user.name", "weather-bot")
    _git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    for _ in range(8):
        if _git("pull", "--rebase", "--autostash", "-q").returncode != 0:
            _git("rebase", "--abort")
            time.sleep(2 + random.random() * 4)
            continue
        claims = _committed_claims()
        if key in claims:
            if claims[key] != run:
                print(f"claim: {key} already taken by run {claims[key]}")
            return claims[key] == run
        cutoff = (date.fromisoformat(key[:10]) - timedelta(days=3)).isoformat()
        claims = {k: v for k, v in claims.items() if k[:10] >= cutoff}
        claims[key] = run
        CLAIMS.parent.mkdir(exist_ok=True)
        CLAIMS.write_text(json.dumps(claims, indent=1, sort_keys=True) + "\n")
        _git("add", _rel())
        if _git("commit", "-q", "-m", f"Claim {key} (run {run})", "--", _rel()).returncode != 0:
            continue
        if _git("push", "-q").returncode == 0:
            return True
        _undo_local_claim()
        time.sleep(2 + random.random() * 5)
    print(f"claim: could not claim {key}; skipping to be safe")
    return False


def release(key: str) -> None:
    """Give a claim back after a failed post so a later run can try again."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    for _ in range(3):
        if _git("pull", "--rebase", "--autostash", "-q").returncode != 0:
            _git("rebase", "--abort")
            continue
        claims = _committed_claims()
        if claims.pop(key, None) is None:
            return
        CLAIMS.write_text(json.dumps(claims, indent=1, sort_keys=True) + "\n")
        _git("add", _rel())
        _git("commit", "-q", "-m", f"Release {key}", "--", _rel())
        if _git("push", "-q").returncode == 0:
            return
        _undo_local_claim()
