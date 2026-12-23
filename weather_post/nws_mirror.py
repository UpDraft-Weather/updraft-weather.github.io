"""Backup copy of the National Weather Service data the website and app read for the six home towns.

The Weather Service's firewall sometimes blocks a visitor's internet address for a while ("Access Denied"), most
often after many requests from one household or office. The website then reads this copy, which GitHub refreshes
every 30 minutes from its own servers. Each entry is stored under the exact address the browser asks for, so the
site can swap it in without knowing what it is.

Alerts have their own, more frequent copy (status/live_alerts.json, written by the storm tracker).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "status" / "nws_mirror.json"
EVERY_MIN = 30
API = "https://api.weather.gov"
MARINE = ("GMZ335", "GMZ330", "GMZ355", "GMZ350", "GMZ375")


def _strip(j: dict) -> dict:
    """Drop the parts the site never reads (shapes, JSON-LD context) to keep the file small."""
    j = dict(j)
    for k in ("@context", "geometry"):
        j.pop(k, None)
    return j


def _get(s: requests.Session, url: str) -> dict | None:
    try:
        r = s.get(url, timeout=25)
        if r.ok:
            return r.json()
        print(f"  NWS mirror: {r.status_code} {url}")
    except Exception as e:
        print(f"  NWS mirror: {e} {url}")
    return None


def due(now: datetime | None = None) -> bool:
    try:
        old = json.loads(FILE.read_text())
        t = datetime.fromisoformat(old["updated"])
    except (FileNotFoundError, ValueError, KeyError):
        return True
    return ((now or datetime.now(timezone.utc)) - t).total_seconds() >= EVERY_MIN * 60 - 30


def build(cfg: dict, ua: str) -> dict:
    s = requests.Session()
    s.headers.update({"User-Agent": ua, "Accept": "application/geo+json"})
    data: dict[str, dict] = {}
    offices = set()
    for t in cfg["towns"]:
        purl = f"{API}/points/{t['lat']:.4f},{t['lon']:.4f}"
        pt = _get(s, purl)
        if not pt:
            continue
        data[purl] = _strip(pt)
        P = pt.get("properties") or {}
        offices.add(P.get("gridId"))
        for key in ("forecast", "forecastHourly"):
            if P.get(key) and P[key] not in data:
                j = _get(s, P[key])
                if j:
                    j = _strip(j)
                    if key == "forecastHourly":  # two days, and only the fields the site reads
                        keep = ("number", "startTime", "endTime", "isDaytime", "temperature", "temperatureUnit",
                                "probabilityOfPrecipitation", "dewpoint", "relativeHumidity", "windSpeed", "windDirection", "shortForecast")
                        j["properties"] = {"updated": j["properties"].get("updated"), "periods": [
                            {k: p.get(k) for k in keep if k in p} for p in j["properties"].get("periods", [])[:48]]}
                    data[P[key]] = j
        g = P.get("forecastGridData")
        if g and g not in data:
            j = _get(s, g)
            if j:  # only the rain amounts are read from the grid
                jp = j.get("properties") or {}
                data[g] = {"properties": {"updateTime": jp.get("updateTime"),
                                          "quantitativePrecipitation": jp.get("quantitativePrecipitation")}}
        st = P.get("observationStations")
        if st and st + "?limit=3" not in data:
            j = _get(s, st + "?limit=3")
            if j:
                data[st + "?limit=3"] = {"features": [{"id": f.get("id"), "properties": {
                    "name": f["properties"].get("name"), "stationIdentifier": f["properties"].get("stationIdentifier")}}
                    for f in j.get("features", [])[:3]]}
                for f in j.get("features", [])[:2]:
                    ou = f.get("id", "") + "/observations/latest"
                    if ou not in data:
                        o = _get(s, ou)
                        if o:
                            data[ou] = _strip(o)
        c = P.get("county")
        if c and c not in data:
            j = _get(s, c)
            if j:
                data[c] = {"properties": {"name": (j.get("properties") or {}).get("name")}}
    # marine forecasts the fishing page shows (Galveston & Matagorda bays, nearshore, offshore)
    for z in MARINE:
        mu = f"{API}/zones/coastal/{z}/forecast"
        j = _get(s, mu)
        if j:
            j = _strip(j)
            j["properties"] = {"updated": j["properties"].get("updated"), "periods": [
                {k: p.get(k) for k in ("number", "name", "detailedForecast")} for p in j["properties"].get("periods", [])[:8]]}
            data[mu] = j
    # forecast discussion and hazardous weather outlook: the list and the latest issue
    for off in sorted(o for o in offices if o):
        for kind in ("AFD", "HWO"):
            lu = f"{API}/products/types/{kind}/locations/{off}"
            j = _get(s, lu)
            if not j:
                continue
            g = j.get("@graph", [])[:3]
            data[lu] = {"@graph": g}
            if g and g[0].get("@id"):
                p = _get(s, g[0]["@id"])
                if p:
                    data[g[0]["@id"]] = _strip(p)
    return data


def update(cfg: dict, ua: str, now: datetime | None = None) -> bool:
    """Refresh the copy when it is 30 minutes old. Returns True when the file was rewritten."""
    now = now or datetime.now(timezone.utc)
    if not due(now):
        return False
    data = build(cfg, ua)
    if len(data) < 5:  # the Weather Service is having trouble from here too: keep the last good copy
        print(f"NWS mirror: only {len(data)} answers, keeping the old copy")
        return False
    FILE.parent.mkdir(exist_ok=True)
    FILE.write_text(json.dumps({"updated": now.isoformat(timespec="seconds"), "data": data}, separators=(",", ":")) + "\n")
    print(f"NWS mirror updated: {len(data)} entries ({FILE.stat().st_size // 1024} KB)")
    return True
