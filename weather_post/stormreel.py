"""Storm radar Reel: when a Tornado, Severe Thunderstorm or Flash Flood Warning is issued for our towns, a short
vertical video (about 12 seconds) of the latest radar loop from the local NWS radar, which shows the warning boxes,
titled with the warning and when it ends, posted to Facebook Reels (and Instagram Reels when that is turned on).

Off until config.json alerts.storm_reel.enabled is true. The alert watch (alerts.py) calls it right after the
warning's regular post, at most one Reel per warning.

  python -m weather_post.stormreel --sample    # build a sample video from made-up radar (no network, no posting)
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

from . import reel
from .main import ROOT, display_url, site_url

REEL_EVENTS = ("Tornado Warning", "Severe Thunderstorm Warning", "Flash Flood Warning", "Extreme Wind Warning")


def wanted(event: str, cfg: dict) -> bool:
    conf = cfg.get("alerts", {}).get("storm_reel", {})
    return bool(conf.get("enabled", False)) and event in conf.get("events", REEL_EVENTS)


def build(cfg: dict, v: dict, now: datetime, sample: bool = False) -> tuple[Path, str]:
    """v is the alert's view (alerts.view): event, until, towns, area, headline."""
    frames = reel.radar_frames(cfg, sample)
    if len(frames) < 2:
        raise RuntimeError("the radar loop is unavailable")
    W, H, FPS = reel.W, reel.H, reel.FPS
    site = display_url(site_url(cfg))
    towns = ", ".join(v.get("towns") or []) or v.get("area", "")
    bx, by, bw, bh = 60, 760, 960, 880   # lower than the daily Reel's box: warning names run to three lines
    bg = reel.scene_png("radar", {"kicker": "Live radar · " + now.strftime("%-I:%M %p"), "title": v["event"],
                                  "sub": f"Until {v['until']} · {towns}"[:90], "foot_left": "Radar: National Weather Service",
                                  "foot_right": site, "box_x": bx, "box_w": bw, "box_top": by, "box_h": bh})
    outro = reel.scene_png("outro", {"url": site + "/app"})
    tiles = [reel.fit(f, bw, bh) for f in frames]
    _, mask = reel.rounded(Image.new("RGB", (bw, bh)))

    radar_s, outro_s, fade = 9.0, 2.6, 0.4

    def radar_f(t: float) -> Image.Image:
        img = bg.copy()
        n = len(tiles)
        # the loop three times, holding on the latest scan for the last 0.8 s
        i = n - 1 if t > radar_s - 0.8 else int(t / ((radar_s - 0.8) / (3 * n))) % n
        img.paste(tiles[i], (bx, by), mask)
        return img

    out = reel.OUT / "storm_reel.mp4"
    reel.OUT.mkdir(exist_ok=True)
    cmd = [reel._ffmpeg(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000", "-shortest", "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-g", str(FPS * 2), "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for k in range(int(radar_s * FPS)):
            t = k / FPS
            img = radar_f(t)
            if t < 0.3:
                img = Image.blend(Image.new("RGB", (W, H), (4, 8, 20)), img, reel.ease(t / 0.3))
            elif t > radar_s - fade:
                img = Image.blend(img, outro, reel.ease((t - (radar_s - fade)) / fade))
            proc.stdin.write(img.tobytes())
        for k in range(int(outro_s * FPS)):
            proc.stdin.write(reel.zoomed(outro, 1.0 + 0.03 * reel.ease(k / FPS / outro_s)).tobytes())
    finally:
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg failed to build the storm reel")

    text = (f"⚠️ {v['event']} until {v['until']}: {towns}\n"
            + (f"{v['headline']}\n" if v.get("headline") else "")
            + f"\n📡 Live radar and storm tracker: {site}/radar\n📲 Storm alerts on your phone: {site}/app\n"
            + f"{cfg.get('hashtags', '#Updraft #txwx #BrazoriaCounty')} #weather")
    return out, text


def _sample() -> None:
    cfg = json.loads((ROOT / "config.json").read_text())
    now = datetime.now(ZoneInfo(cfg["timezone"]))
    v = {"event": "Severe Thunderstorm Warning", "until": "4:45 PM", "towns": ["Angleton", "Lake Jackson"],
         "area": "Brazoria County", "headline": "Sample only: 60 mph wind gusts and quarter size hail."}
    path, text = build(cfg, v, now, sample=True)
    print(path, path.stat().st_size, "bytes")
    print(text)


if __name__ == "__main__":
    if "--sample" in sys.argv:
        _sample()
