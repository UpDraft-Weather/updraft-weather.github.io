"""Phone notifications through OneSignal web push (free plan).

People turn notifications on inside the Updraft app; the app tags each phone with the towns it
picked (town_angleton = 1, ...) and daily = 1 for the morning forecast. This module sends to those tags.

Needs:
  config.json  -> "push": {"onesignal_app_id": "...", "enabled": true}
  secret       -> ONESIGNAL_REST_API_KEY  (from OneSignal: Settings > Keys & IDs)
"""
from __future__ import annotations

import os
import re

import requests

API = "https://api.onesignal.com/notifications"


def town_tag(name: str) -> str:
    return "town_" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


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


def send(cfg: dict, title: str, body: str, *, towns: list[str] | None = None, daily: bool = False,
         tag: str | None = None, url: str | None = None, ttl_minutes: int = 180) -> dict:
    """Send one notification to phones that follow any of `towns`, want the daily forecast, or opted in to `tag`
    (evening, marine, tropical)."""
    from . import control
    if control.paused(cfg):
        print("Paused: not sending a phone notification.")
        return {"paused": True}
    key = os.environ["ONESIGNAL_REST_API_KEY"]
    if daily or tag:
        filters = [{"field": "tag", "key": "daily" if daily else tag, "relation": "=", "value": "1"}]
    else:
        filters = _or([{"field": "tag", "key": town_tag(t), "relation": "=", "value": "1"} for t in towns or []])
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
    filters = _or([{"field": "tag", "key": "daily", "relation": "=", "value": "1"}] +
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
