"""Forecast report card: log each morning's posted forecast and grade it against what happened.

status/forecast_log.json keeps one entry per day for the lead town (Angleton):
  fc_high / fc_low / fc_rain  — what the 6 AM graphic said (high today, low tonight, rain chance)
  obs_high / obs_low / obs_rain — what the airport station (KLBX) measured
  high_err / low_err, rain_hit, score, grade — filled in once the day (and the night after) is over

Run by hand:  python -m weather_post.reportcard   (verifies any days still waiting)
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import nws

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "status" / "forecast_log.json"
STATION = "KLBX"
KEEP_DAYS = 400


def load() -> dict:
    try:
        return json.loads(LOG.read_text())
    except Exception:
        return {"town": "Angleton", "station": STATION, "days": []}


def save(data: dict) -> None:
    data["days"] = sorted(data["days"], key=lambda d: d["date"])[-KEEP_DAYS:]
    data["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    LOG.parent.mkdir(exist_ok=True)
    LOG.write_text(json.dumps(data, indent=1))


def record(today: date, lead: dict) -> None:
    """Keep the first forecast posted for `today` (later site refreshes don't overwrite it)."""
    data = load()
    if any(d["date"] == today.isoformat() for d in data["days"]):
        return
    data["town"] = lead.get("name", data.get("town"))
    data["days"].append({"date": today.isoformat(), "fc_high": lead.get("high"), "fc_low": lead.get("low"),
                         "fc_rain": lead.get("rain"), "fc_cond": lead.get("cond")})
    save(data)


def _temps(ua: str, start: datetime, end: datetime) -> list[float]:
    j = nws.get(f"{nws.API}/stations/{STATION}/observations", ua,
                params={"start": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "end": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    out = []
    for f in j.get("features", []):
        v = (f["properties"].get("temperature") or {}).get("value")
        if v is not None:
            out.append(nws.c_to_f(v))
    return out


def grade(e: dict) -> None:
    hi, lo = e.get("high_err"), e.get("low_err")
    score = 100.0
    if hi is not None:
        score -= 6 * max(0, abs(hi) - 1)
    if lo is not None:
        score -= 4 * max(0, abs(lo) - 1)
    if e.get("rain_hit") is False:
        score -= 12
    score = max(0, round(score))
    e["score"] = score
    e["grade"] = "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 60 else "F"


def verify(ua: str, tz, now: datetime | None = None) -> int:
    """Fill in observations for finished days. The low needs the night after, so wait until 10 AM the next day."""
    now = now or datetime.now(tz)
    data = load()
    done = 0
    for e in data["days"]:
        if e.get("grade"):
            continue
        d = date.fromisoformat(e["date"])
        if now < datetime.combine(d + timedelta(days=1), time(10), tz):
            continue
        if now - datetime.combine(d, time(0), tz) > timedelta(days=6):
            e["grade"] = None
            e["missing"] = True  # NWS only keeps about a week of observations
            continue
        try:
            day = _temps(ua, datetime.combine(d, time(6), tz), datetime.combine(d, time(20), tz))
            night = _temps(ua, datetime.combine(d, time(18), tz), datetime.combine(d + timedelta(days=1), time(10), tz))
            rain = nws.rain_last_24h(STATION, ua, datetime.combine(d + timedelta(days=1), time(0), tz))
        except Exception as ex:  # try again on the next run
            print(f"Report card: could not verify {d}: {ex}")
            continue
        if len(day) < 6 or len(night) < 6:
            continue
        e["obs_high"] = round(max(day))
        e["obs_low"] = round(min(night))
        e["obs_rain"] = None if rain is None else round(rain, 2)
        if e.get("fc_high") is not None:
            e["high_err"] = e["fc_high"] - e["obs_high"]
        if e.get("fc_low") is not None:
            e["low_err"] = e["fc_low"] - e["obs_low"]
        pop = e.get("fc_rain")
        if rain is not None and pop is not None:
            wet = rain >= 0.01
            e["rain_hit"] = None if 30 <= pop <= 50 else (wet == (pop > 50))
        grade(e)
        done += 1
    if done:
        save(data)
    return done


if __name__ == "__main__":
    cfg = json.loads((ROOT / "config.json").read_text())
    tz = ZoneInfo(cfg.get("timezone", "America/Chicago"))
    ua = f"({cfg.get('brand', 'Updraft')}, {cfg.get('contact_email', 'weather@example.com')})"
    print(f"Verified {verify(ua, tz)} day(s).")
