"""Hail & rotation tracks for the website's radar: the last 24 hours, whole country.

Each NWS radar flags the storm cells it sees for hail (estimated size) and rotation (mesocyclone strength, tornado
vortex signatures). Iowa State's mesonet publishes the current cells for every radar (nexrad_attr.geojson). The storm
watch (alerts.yml) runs about every 3.5 minutes, and each run adds the flagged cells to status/storm_history.json, so
the radar page can draw where hail fell and where storms rotated.

Kept small on purpose: only cells with hail of half an inch or more, rotation or a tornado signature; one row per
cell per scan; the same storm seen by two radars kept once; rows older than 24 hours dropped; at most 12,000 rows.
The file is committed at most every 20 minutes (the watch's own commit carries it).

Row: [cell id, minute (unix minutes), lat, lon, hail inches, rotation strength (0 = none), tornado signature 0/1]

  python -m weather_post.storm_history --sample    # run on made-up cells (no network, nothing saved)
"""
from __future__ import annotations

import json
import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "status" / "storm_history.json"
MARK = Path("/tmp/updraft_storm_history_commit")   # when the file was last handed to a commit (this watch run)
ATTR = "https://mesonet.agron.iastate.edu/geojson/nexrad_attr.geojson"
KEEP_H, MAX_ROWS, COMMIT_MIN = 24, 12000, 20
# airport (TDWR) radars: only used for storms no main NWS radar is tracking
TDWR = set("ADW ATL BNA BOS BWI CLE CLT CMH CVG DAL DCA DEN DFW DTW EWR FLL HOU IAD IAH ICT IDS JFK LAS LGA LVE MCI MCO MDW MEM "
           "MIA MKE MSP MSY OKC ORD PBI PHL PHX PIT RDU SDF SJU SLC STL TPA TUL".split())


def _km(a: float, b: float, c: float, d: float) -> float:
    r = math.pi / 180
    x = (d - b) * r * math.cos((a + c) / 2 * r)
    return math.hypot(x, (c - a) * r) * 6371


def _rot(v) -> int:
    s = str(v or "").strip().upper()
    if not s or s == "NONE":
        return 0
    return int(s) if s.isdigit() else 1


def rows_from(feats: list[dict], now: datetime) -> list[list]:
    """Flagged cells from one snapshot, newest scans only, each storm once."""
    cand = []
    for f in feats:
        p, g = f.get("properties") or {}, f.get("geometry") or {}
        try:
            valid = datetime.fromisoformat(str(p["valid"]).replace("Z", "+00:00"))
            lon, lat = g["coordinates"][:2]
        except (KeyError, ValueError, TypeError):
            continue
        if now - valid > timedelta(minutes=20):
            continue
        hail = float(p.get("max_size") or 0)
        rot, tvs = _rot(p.get("meso")), 1 if str(p.get("tvs") or "NONE").upper() != "NONE" else 0
        if hail < 0.5 and not rot and not tvs:
            continue
        cand.append((p.get("nexrad", "") in TDWR, float(p.get("range") or 999),
                     [f"{p.get('nexrad', '')}{p.get('storm_id', '')}", int(valid.timestamp() // 60), round(lat, 3), round(lon, 3),
                      round(hail * 4) / 4, rot, tvs]))
    cand.sort(key=lambda c: (c[0], c[1]))   # main radars first, then the closest radar's view
    kept: list[list] = []
    for _, _, r in cand:
        if any(abs(k[1] - r[1]) <= 5 and _km(k[2], k[3], r[2], r[3]) < 8 for k in kept):
            continue
        kept.append(r)
    return kept


def merge(old: list[list], new: list[list], now: datetime) -> list[list]:
    cutoff = int((now - timedelta(hours=KEEP_H)).timestamp() // 60)
    seen = {(r[0], r[1]) for r in old}
    out = [r for r in old if r[1] >= cutoff] + [r for r in new if (r[0], r[1]) not in seen]
    out.sort(key=lambda r: r[1])
    return out[-MAX_ROWS:]


def update(ua: str, now: datetime, feats: list[dict] | None = None, save: bool = True) -> bool:
    """Add this snapshot. Returns True when the file should go into the watch's commit."""
    if feats is None:
        r = requests.get(ATTR, headers={"User-Agent": ua}, timeout=30)
        r.raise_for_status()
        feats = r.json().get("features", [])
    try:
        old = json.loads(FILE.read_text()).get("rows", [])
    except (FileNotFoundError, ValueError):
        old = []
    rows = merge(old, rows_from(feats, now), now)
    changed = rows != old
    print(f"Storm history: {len(rows)} rows ({len(rows) - len([r for r in old if r in rows])} new)")
    if not save or not changed:
        return False
    FILE.parent.mkdir(exist_ok=True)
    FILE.write_text(json.dumps({"updated": now.isoformat(timespec="seconds"), "rows": rows}, separators=(",", ":")))
    due = not MARK.exists() or time.time() - MARK.stat().st_mtime > COMMIT_MIN * 60
    if due:
        MARK.touch()
    return due


def _sample() -> None:
    now = datetime.now(timezone.utc)
    t = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    feats = [
        {"geometry": {"coordinates": [-95.40, 29.20]}, "properties": {"nexrad": "HGX", "storm_id": "A1", "valid": t, "max_size": 1.25, "meso": "NONE", "tvs": "NONE", "range": 20}},
        {"geometry": {"coordinates": [-95.41, 29.21]}, "properties": {"nexrad": "HOU", "storm_id": "B7", "valid": t, "max_size": 1.0, "meso": "NONE", "tvs": "NONE", "range": 15}},
        {"geometry": {"coordinates": [-96.00, 30.00]}, "properties": {"nexrad": "HGX", "storm_id": "C2", "valid": t, "max_size": 0, "meso": "3", "tvs": "TVS", "range": 90}},
        {"geometry": {"coordinates": [-97.00, 31.00]}, "properties": {"nexrad": "GRK", "storm_id": "D4", "valid": t, "max_size": 0.25, "meso": "NONE", "tvs": "NONE", "range": 40}},
    ]
    rows = rows_from(feats, now)
    print(json.dumps(rows))
    assert len(rows) == 2, "airport radar duplicate and pea-size hail must be dropped"
    assert rows[0][0] == "HGXA1" and rows[1][5] == 3 and rows[1][6] == 1
    old = [["OLD", int((now - timedelta(hours=30)).timestamp() // 60), 0, 0, 1, 0, 0]]
    m = merge(old, rows, now)
    assert len(m) == 2 and merge(m, rows, now) == m, "old rows pruned, repeats not added twice"
    print("sample ok")


if __name__ == "__main__":
    if "--sample" in sys.argv:
        _sample()
    else:
        print(update("(Updraft storm history test)", datetime.now(timezone.utc), save=False))
