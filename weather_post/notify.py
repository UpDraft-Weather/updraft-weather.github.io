"""Phone notifications through OneSignal web push (free plan).

People turn notifications on inside the Updraft app. OneSignal's free plan keeps only 6 tags per phone
(an update with more is rejected whole), so the app packs its choices into 3 tags:
  tw    = towns picked, as a number: bit i set for TOWN_BITS[i]       (e.g. Angleton + Freeport = 1 + 4 = "5")
  tp    = topics picked, as a number: bit i set for TOPIC_BITS[i]
  rcell = the ~5 km square the phone is in (only while "Rain near me" is on), used by rainnow.py
  ac/az = the NWS county and forecast-zone codes of the phone's chosen place anywhere in the US (national.py)
OneSignal filters can only match whole values, so to reach "everyone who picked Freeport" this module lists
every number that has Freeport's bit set (32 values) in one OR filter. Phones still on the old one-tag-per-choice
format (town_angleton = 1, daily = 1, ...) are matched too until they update.

Needs:
  config.json  -> "push": {"onesignal_app_id": "...", "enabled": true}
  secret       -> ONESIGNAL_REST_API_KEY  (from OneSignal: Settings > Keys & IDs)
"""
from __future__ import annotations

import os
import re

import requests

API = "https://api.onesignal.com/notifications"


TOWN_BITS = ["Angleton", "Lake Jackson", "Freeport", "West Columbia", "Alvin", "Pearland"]   # same order as the app
TOPIC_BITS = ["rain", "daily", "evening", "marine", "tropical", "fishing", "fishgood"]         # same order as the app


def town_tag(name: str) -> str:
    return "town_" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _masks(bits: list[int], n: int) -> list[int]:
    """Every n-bit number (1 .. 2^n - 1) that has at least one of `bits` set."""
    want = sum(1 << b for b in bits)
    return [m for m in range(1, 1 << n) if m & want]


def town_filters(towns: list[str]) -> list[dict]:
    bits = [TOWN_BITS.index(t) for t in towns if t in TOWN_BITS]
    new = [{"field": "tag", "key": "tw", "relation": "=", "value": str(m)} for m in _masks(bits, len(TOWN_BITS))] if bits else []
    old = [{"field": "tag", "key": town_tag(t), "relation": "=", "value": "1"} for t in towns]
    return new + old


def topic_filters(topic: str) -> list[dict]:
    new = ([{"field": "tag", "key": "tp", "relation": "=", "value": str(m)}
            for m in _masks([TOPIC_BITS.index(topic)], len(TOPIC_BITS))] if topic in TOPIC_BITS else [])
    return new + [{"field": "tag", "key": topic, "relation": "=", "value": "1"}]


def ready(cfg: dict) -> bool:
    p = cfg.get("push", {})
    return bool(p.get("enabled", True) and p.get("onesignal_app_id") and os.environ.get("ONESIGNAL_REST_API_KEY"))


def _or(filters: list[dict]) -> list[dict]:
    out: list[dict] = []
    for f in filters:
        if out:
            out.append({"operator": "OR"})
        out.append(f)
    return out


def place_filters(ugc: list[str]) -> list[dict]:
    """Phones whose chosen place (tags ac = county code, az = forecast zone code, set by the app for any US place)
    is in one of these NWS areas, leaving out phones that follow the Brazoria towns (they get the local alerts)."""
    out: list[dict] = []
    for code in sorted(set(ugc))[:60]:
        key = "ac" if code[2:3] == "C" else "az"
        if out:
            out.append({"operator": "OR"})
        out += [{"field": "tag", "key": key, "relation": "=", "value": code}, {"field": "tag", "key": "tw", "relation": "not_exists"}]
    return out


def send(cfg: dict, title: str, body: str, *, towns: list[str] | None = None, daily: bool = False,
         tag: str | None = None, url: str | None = None, ttl_minutes: int = 180, ugc: list[str] | None = None) -> dict:
    """Send one notification to phones that follow any of `towns`, want the daily forecast, or opted in to `tag`
    (evening, marine, tropical)."""
    from . import control
    if control.paused(cfg):
        print("Paused: not sending a phone notification.")
        return {"paused": True}
    key = os.environ["ONESIGNAL_REST_API_KEY"]
    if ugc:
        filters = place_filters(ugc)
    elif daily or tag:
        filters = _or(topic_filters("daily" if daily else tag))
    else:
        filters = _or(town_filters(towns or []))
    if not filters:
        return {"skipped": "no towns"}
    payload = {
        "app_id": cfg["push"]["onesignal_app_id"],
        "target_channel": "push",
        "filters": filters,
        "headings": {"en": title[:60]},
        "contents": {"en": body[:220]},
        "url": url or cfg.get("push", {}).get("open_url") or "https://updraft-weather.github.io/app/",
        "ttl": ttl_minutes * 60,
    }
    auth = key if key.lower().startswith(("key ", "basic ")) else f"Key {key}"
    r = requests.post(API, json=payload, headers={"Authorization": auth, "Content-Type": "application/json"}, timeout=30)
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"text": r.text}
    if r.status_code >= 400:
        raise RuntimeError(f"OneSignal {r.status_code}: {data}")
    return data


def send_test(cfg: dict, message: str) -> dict:
    """Send a test to every phone that turned notifications on (any town or the daily forecast)."""
    key = os.environ["ONESIGNAL_REST_API_KEY"]
    # anyone with any town picked (new format: tw exists; old format: a town_ tag)
    filters = _or([{"field": "tag", "key": "tw", "relation": "exists"}, {"field": "tag", "key": "tp", "relation": "exists"},
                   {"field": "tag", "key": "daily", "relation": "=", "value": "1"}] +
                  [{"field": "tag", "key": town_tag(t["name"]), "relation": "=", "value": "1"} for t in cfg["towns"]])
    payload = {"app_id": cfg["push"]["onesignal_app_id"], "target_channel": "push", "filters": filters,
               "headings": {"en": "⬆️ Updraft test"}, "contents": {"en": message[:220]},
               "url": cfg["push"].get("open_url") or "https://updraft-weather.github.io/app/"}
    auth = key if key.lower().startswith(("key ", "basic ")) else f"Key {key}"
    r = requests.post(API, json=payload, headers={"Authorization": auth, "Content-Type": "application/json"}, timeout=30)
    print(r.status_code, r.text)
    r.raise_for_status()
    return r.json()


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path
    cfg = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())
    msg = " ".join(sys.argv[1:]) or "Notifications are working. You'll get storm alerts for the towns you picked."
    res = send_test(cfg, msg)
    if not res.get("id"):
        sys.exit("OneSignal did not send it (often this means no phone has turned notifications on yet).")
