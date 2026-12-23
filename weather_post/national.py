"""Storm alerts for Updraft users anywhere in the US.

Phones that turned on alerts for a place outside the Brazoria County towns carry two tags (set by the app):
  ac = the NWS county code of that place (e.g. COC031), az = its forecast-zone code (e.g. COZ039).
Every pass of the storm watch reads the nation's active alerts, and each new major warning or watch is sent once
to the phones whose place it covers (by those codes). The Brazoria towns keep their own, more detailed alerts
(alerts.py and stormtrack.py), and phones that follow them are left out here so nobody gets the same alert twice.

State: status/national_push.json  ({event key: when sent}), pruned after two days.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from . import notify

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "status" / "national_push.json"
API = "https://api.weather.gov/alerts/active"

# the alerts worth waking someone's phone for, most urgent first
EVENTS = ["Tornado Warning", "Extreme Wind Warning", "Flash Flood Warning", "Severe Thunderstorm Warning", "Storm Surge Warning",
          "Hurricane Warning", "Tsunami Warning", "Tornado Watch", "Blizzard Warning", "Ice Storm Warning"]
ICON = {"Tornado Warning": "🌪️", "Extreme Wind Warning": "💨", "Flash Flood Warning": "🌊", "Severe Thunderstorm Warning": "⛈️",
        "Storm Surge Warning": "🌊", "Hurricane Warning": "🌀", "Tsunami Warning": "🌊", "Tornado Watch": "⚠️",
        "Blizzard Warning": "❄️", "Ice Storm Warning": "🧊"}
STALE_MIN = 30      # don't send alerts issued longer ago than this (catching up after a gap)


def _key(p: dict) -> str:
    """One key per storm/event (VTEC office.phenomenon.significance.number), so updates aren't sent again."""
    from .stormtrack import storm_key
    return storm_key(p)


def _upgraded(p: dict) -> bool:
    """A tornado or flash flood emergency, or a 'considerable'/'destructive' tag: worth a second alert."""
    pr = p.get("parameters") or {}
    tags = " ".join((pr.get("tornadoDamageThreat") or []) + (pr.get("thunderstormDamageThreat") or []) + (pr.get("flashFloodDamageThreat") or []))
    return "CATASTROPHIC" in tags or "DESTRUCTIVE" in tags or "EMERGENCY" in (p.get("headline") or "").upper()


def run(cfg: dict, ua: str, now: datetime, live: bool) -> bool:
    """Send any new major alert to the phones it covers. Returns True when the state file changed."""
    if not cfg.get("push", {}).get("national", True):
        return False
    r = requests.get(API, params={"status": "actual", "message_type": "alert,update", "event": ",".join(EVENTS)},
                     headers={"User-Agent": ua, "Accept": "application/geo+json"}, timeout=30)
    r.raise_for_status()
    feats = r.json().get("features", [])
    try:
        st = json.loads(STATE.read_text())
    except (FileNotFoundError, ValueError):
        st = None
    first = st is None
    st = st or {"sent": {}}
    sent = st["sent"]
    changed = first
    # urgent first, so a busy pass reaches tornado warnings before watches
    feats.sort(key=lambda f: EVENTS.index(f["properties"]["event"]) if f["properties"].get("event") in EVENTS else 99)
    n = 0
    for f in feats:
        p = f["properties"]
        ugc = (p.get("geocode") or {}).get("UGC") or []
        if not ugc or p.get("event") not in EVENTS:
            continue
        k = _key(p)
        up = _upgraded(p)
        sk = k + ("|up" if up else "")
        if sk in sent:
            continue
        issued = datetime.fromisoformat(p.get("sent") or p.get("effective") or now.isoformat())
        ends = p.get("ends") or p.get("expires")
        too_old = now - issued > timedelta(minutes=STALE_MIN)
        ending = ends and datetime.fromisoformat(ends) - now < timedelta(minutes=5)
        if first or too_old or ending or (p.get("messageType") == "Update" and not up):
            sent[sk] = now.isoformat()      # remember it without sending (first run, late, or a routine update)
            changed = True
            continue
        area = (p.get("areaDesc") or "").split(";")
        where = area[0].strip() + (f" + {len(area) - 1} more" if len(area) > 1 else "")
        until = ""
        if ends:
            try:
                until = " until " + datetime.fromisoformat(ends).strftime("%-I:%M %p").lstrip("0")
            except ValueError:
                pass
        title = f"{ICON.get(p['event'], '⚠️')} {'EMERGENCY: ' if up else ''}{p['event']}{until}"
        body = f"{where}. {(p.get('headline') or '').split(' by NWS')[0]}"[:200]
        print(f"  national push → {p['event']} [{k}] {where} ({len(ugc)} areas)")
        if live and notify.ready(cfg):
            try:
                res = notify.send(cfg, title, body + " Tap for details.", ugc=ugc, ttl_minutes=60,
                                  url="https://updraft-weather.github.io/app/severe.html")
                print(f"    sent: {res.get('id') or res}")
            except Exception as e:
                print(f"    push failed: {e}")
                continue
        sent[sk] = now.isoformat()
        changed = True
        n += 1
        if n >= 25:      # spread a very busy afternoon over several passes
            break
    # forget events older than two days
    cut = now - timedelta(days=2)
    for kk in [kk for kk, t in sent.items() if datetime.fromisoformat(t) < cut]:
        del sent[kk]
        changed = True
    if changed:
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(st, separators=(",", ":"), sort_keys=True) + "\n")
    if first:
        print(f"National alerts: first run, {len(sent)} active alerts remembered (none sent)")
    return changed
