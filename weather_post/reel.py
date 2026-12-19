"""Daily forecast Reel: a ~25 second vertical video with a spoken forecast and music, posted to Facebook Reels and Instagram Reels.

Scenes: today's forecast card -> live radar loop -> the morning graphic -> "get the app" card.
Built from the morning graphic the website already published (today.png / today.json) plus the
NWS radar loop, so it runs separately from the 6 AM job (from extras.py, kind "reel").

  python -m weather_post.reel --sample        # build a sample video from local files (no network, no posting)
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from jinja2 import Environment, FileSystemLoader
from PIL import Image, ImageSequence

from . import icons, nws, reelaudio
from .main import FONT_CDN, PKG, ROOT, display_url, render_html, site_url

W, H, FPS = 1080, 1920, 30
OUT = ROOT / "build"
RADAR = "https://radar.weather.gov/ridge/standard/{station}_loop.gif"
UA = {"User-Agent": "Updraft weather (github.io)"}

# scene boxes (x, y, w, h) where the moving pictures go
RADAR_BOX = (60, 560, 960, 880)
GRAPHIC_BOX = (110, 520, 860, 1075)


# ---------------------------------------------------------------- data
def load_today(cfg: dict, now: datetime, sample: bool = False) -> tuple[dict, Image.Image]:
    if sample:
        data = json.loads((ROOT / "site" / "today.json").read_text())
        img = Image.open(ROOT / "site" / "today.png")
    else:
        base = site_url(cfg).rstrip("/")
        data = requests.get(f"{base}/today.json", params={"t": int(time.time())}, timeout=30, headers=UA).json()
        if data.get("date") != now.date().isoformat():
            raise RuntimeError(f"The website still has {data.get('date')}'s forecast; waiting for today's")
        r = requests.get(f"{base}/today.png", params={"t": int(time.time())}, timeout=60, headers=UA)
        r.raise_for_status()
        img = Image.open(io.BytesIO(r.content))
    return data, img.convert("RGB")


def radar_frames(cfg: dict, sample: bool = False) -> list[Image.Image]:
    try:
        if sample:  # stand-in radar: a moving blob on a dark map
            from PIL import ImageDraw
            out = []
            for i in range(10):
                im = Image.new("RGB", (600, 550), (24, 34, 48))
                d = ImageDraw.Draw(im)
                d.line((0, 360, 600, 330), fill=(90, 100, 110), width=3)
                d.ellipse((80 + i * 30, 160, 260 + i * 30, 300), fill=(40, 200, 70))
                d.ellipse((130 + i * 30, 200, 210 + i * 30, 260), fill=(240, 220, 40))
                out.append(im)
            return out
        station = cfg.get("alerts", {}).get("radar_station", "KHGX")
        r = requests.get(RADAR.format(station=station), params={"t": int(time.time())}, timeout=60, headers=UA)
        r.raise_for_status()
        gif = Image.open(io.BytesIO(r.content))
        frames = [f.convert("RGB") for f in ImageSequence.Iterator(gif)]
        return frames or []
    except Exception as e:
        print(f"Radar loop unavailable ({e}); the radar scene will be skipped")
        return []


# ---------------------------------------------------------------- pictures
def _env() -> Environment:
    return Environment(loader=FileSystemLoader(PKG), autoescape=True)


def scene_png(name: str, ctx: dict) -> Image.Image:
    html = _env().get_template("reel.html").render(**{"font_dir": FONT_CDN, "scene": name, "box_x": 0, "box_w": 0, "box_top": 0, "box_h": 0, **ctx})
    path = render_html(html, OUT / f"reel_{name}.png", f"reel_{name}.html", size=(W, H))
    return Image.open(path).convert("RGB")


def fit(img: Image.Image, w: int, h: int) -> Image.Image:
    """Scale to cover w x h and center-crop."""
    s = max(w / img.width, h / img.height)
    im = img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


def rounded(img: Image.Image, radius: int = 34) -> tuple[Image.Image, Image.Image]:
    from PIL import ImageDraw
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius, fill=255)
    return img, mask


def zoomed(img: Image.Image, scale: float) -> Image.Image:
    """Center zoom by `scale` (>= 1) keeping the same size."""
    if scale <= 1.0001:
        return img
    w, h = img.size
    cw, ch = w / scale, h / scale
    x, y = (w - cw) / 2, (h - ch) / 2
    return img.resize((w, h), Image.BICUBIC, box=(x, y, x + cw, y + ch))


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------- video
def build_video(cfg: dict, now: datetime, sample: bool = False) -> tuple[Path, str]:
    data, graphic = load_today(cfg, now, sample)
    towns = data["towns"]
    lead = next((t for t in towns if t["name"] == cfg.get("outlook_town")), towns[0])
    lead = {**lead, "icon_svg": icons.svg(icons.classify(lead["cond"], True))}
    others = [t for t in towns if t["name"] != lead["name"]]
    url = display_url(site_url(cfg)) + "/app"
    date_label = now.strftime("%A, %B %-d")
    stamp = now.strftime("%-I:%M %p")

    intro = scene_png("intro", {"date_label": date_label, "lead": lead, "others": others})
    radar = radar_frames(cfg, sample)
    bx, by, bw, bh = RADAR_BOX
    radar_bg = scene_png("radar", {"kicker": "Houston / Galveston", "title": "Live radar",
                                   "sub": "Last hour, ending " + stamp, "foot_left": "Data: National Weather Service",
                                   "foot_right": url, "box_x": bx, "box_w": bw, "box_top": by, "box_h": bh}) if radar else None
    gx, gy, gw, gh = GRAPHIC_BOX
    graphic_bg = scene_png("graphic", {"kicker": "Today + 7-day outlook", "title": "All six towns",
                                       "sub": "Rain totals, gusts, sunrise and the week ahead",
                                       "foot_left": "Full forecast", "foot_right": url,
                                       "box_x": gx, "box_w": gw, "box_top": gy, "box_h": gh})
    outro = scene_png("outro", {"url": url})

    radar_tiles = [fit(f, bw, bh) for f in radar]
    _, rmask = rounded(Image.new("RGB", (bw, bh)))
    gtile = fit(graphic, gw, gh)
    _, gmask = rounded(Image.new("RGB", (gw, gh)))

    # (render function, seconds)
    def intro_f(t: float, dur: float) -> Image.Image:
        return zoomed(intro, 1.06 - 0.06 * ease(t / dur))

    def radar_f(t: float, dur: float) -> Image.Image:
        frame = radar_bg.copy()
        n = len(radar_tiles)
        # play the loop about twice, holding the latest frame at the end
        i = min(n - 1, int((t / max(dur - 0.6, 0.1)) * n * 2) % n if t < dur - 0.6 else n - 1)
        frame.paste(radar_tiles[i], (bx, by), rmask)
        return frame

    def graphic_f(t: float, dur: float) -> Image.Image:
        frame = graphic_bg.copy()
        frame.paste(zoomed(gtile, 1.0 + 0.12 * ease(t / dur)), (gx, gy), gmask)
        return frame

    def outro_f(t: float, dur: float) -> Image.Image:
        return zoomed(outro, 1.0 + 0.03 * ease(t / dur))

    rconf = cfg.get("extras", {}).get("reel", {})
    keys = ["intro"] + (["radar"] if radar_tiles else []) + ["graphic", "outro"]
    fns = {"intro": intro_f, "radar": radar_f, "graphic": graphic_f, "outro": outro_f}
    base = {"intro": 3.2, "radar": 5.0, "graphic": 4.6, "outro": 3.0}
    lead_town = next((t for t in cfg["towns"] if t["name"] == lead["name"]), cfg["towns"][0])

    # voice-over: one line per scene; each scene lasts as long as its line needs
    voices = None
    if rconf.get("voice", True):
        periods = None
        if not sample:
            try:
                periods = nws.forecast_periods(lead_town, UA["User-Agent"])
            except Exception as e:
                print(f"Outlook unavailable ({e})")
        lines = reelaudio.script_lines(data, lead, others, periods, now, bool(radar_tiles))
        for k in keys:
            print(f"Voice [{k}]: {lines.get(k, '')}")
        voices = reelaudio.speak(lines, rconf.get("voice_model", "en_US-ryan-high"), OUT, float(rconf.get("voice_speed", 1.05)), rconf.get("pronounce"))
    lead_in = {"intro": 0.45}
    durs = {}
    for k in keys:
        need = (len(voices[k]) / reelaudio.SR + lead_in.get(k, 0.25) + 0.55) if voices and k in voices else 0
        durs[k] = round(max(base[k], need), 2)
    scenes = [(fns[k], durs[k]) for k in keys]
    fade = 0.4
    total = sum(durs.values())
    if total > 88:
        raise RuntimeError(f"Reel would be {total:.0f}s; Reels must be under 90s")

    audio = None
    if rconf.get("music", True) or voices:
        try:
            clips, t0 = [], 0.0
            for k in keys:
                if voices and k in voices:
                    clips.append((t0 + lead_in.get(k, 0.25), voices[k]))
                t0 += durs[k]
            audio = reelaudio.soundtrack(total + 0.2, clips, OUT / "reel_audio.wav",
                                         music_level=float(rconf.get("music_level", 0.5)) if rconf.get("music", True) else 0.0)
        except Exception as e:
            print(f"Soundtrack failed ({e}); the Reel will be silent")

    ffmpeg = _ffmpeg()
    out = OUT / "reel.mp4"
    OUT.mkdir(exist_ok=True)
    cmd = [ffmpeg, "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           *(["-i", str(audio)] if audio else ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]),
           "-shortest", "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-g", str(FPS * 2), "-keyint_min", str(FPS * 2), "-sc_threshold", "0", "-flags", "+cgop",
           *(["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"] if audio else []),
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for si, (fn, dur) in enumerate(scenes):
            frames = int(round(dur * FPS))
            for k in range(frames):
                t = k / FPS
                img = fn(t, dur)
                # cross-fade into the next scene during the last `fade` seconds
                if si + 1 < len(scenes) and t > dur - fade:
                    nxt_fn, nxt_dur = scenes[si + 1]
                    a = ease((t - (dur - fade)) / fade)
                    img = Image.blend(img, nxt_fn(0.0, nxt_dur), a)
                elif si == 0 and t < 0.35:  # fade in from black
                    img = Image.blend(Image.new("RGB", (W, H), (4, 8, 20)), img, ease(t / 0.35))
                proc.stdin.write(img.tobytes())
    finally:
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg failed to build the video")

    lines = [f"⬆️ Your morning forecast | {date_label} 🔊", ""]
    for t in towns:
        lines.append(f"{t['name']}: {t['high']}°/{t['low']}° {t['cond']}, rain {t['rain']}%")
    lines += ["", "📲 Free app, live radar + storm alerts for your town: link in bio",
              f"{cfg.get('hashtags', '#Updraft #txwx #BrazoriaCounty')} #weather #TexasWeather"]
    return out, "\n".join(lines)


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


# ---------------------------------------------------------------- posting
def _api(cfg: dict) -> str:
    return f"https://graph.facebook.com/{cfg.get('graph_api_version', 'v25.0')}"


def _check(r: requests.Response, what: str) -> dict:
    try:
        data = r.json()
    except ValueError:
        data = {"text": r.text[:300]}
    if r.status_code != 200 or (isinstance(data, dict) and "error" in data):
        raise RuntimeError(f"{what}: HTTP {r.status_code}: {str(data)[:400]}")
    return data


def post_facebook_reel(cfg: dict, mp4: Path, description: str) -> dict:
    page, token = os.environ["FB_PAGE_ID"], os.environ["FB_PAGE_TOKEN"]
    api, ver = _api(cfg), cfg.get("graph_api_version", "v25.0")
    start = _check(requests.post(f"{api}/{page}/video_reels", data={"upload_phase": "start", "access_token": token}, timeout=60),
                   "Facebook reel start")
    vid = start["video_id"]
    body = mp4.read_bytes()
    _check(requests.post(f"https://rupload.facebook.com/video-upload/{ver}/{vid}", data=body, timeout=300,
                         headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(body)),
                                  "Content-Type": "application/octet-stream"}), "Facebook reel upload")
    done = _check(requests.post(f"{api}/{page}/video_reels", timeout=60, data={
        "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED", "description": description[:2000],
        "access_token": token}), "Facebook reel publish")
    return {"video_id": vid, **done}


def post_instagram_reel(cfg: dict, mp4: Path, caption: str) -> dict:
    token = os.environ["FB_PAGE_TOKEN"]
    api, ver = _api(cfg), cfg.get("graph_api_version", "v25.0")
    acct = _check(requests.get(f"{api}/{os.environ['FB_PAGE_ID']}", timeout=30,
                               params={"fields": "instagram_business_account", "access_token": token}),
                  "Instagram account lookup").get("instagram_business_account")
    if not acct:
        raise RuntimeError("No Instagram professional account is linked to the Facebook page")
    ig = acct["id"]
    c = _check(requests.post(f"{api}/{ig}/media", timeout=60, data={
        "media_type": "REELS", "upload_type": "resumable", "share_to_feed": "true",
        "caption": caption[:2150], "access_token": token}), "Instagram reel container")
    cid = c["id"]
    body = mp4.read_bytes()
    _check(requests.post(c.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{ver}/{cid}", data=body, timeout=300,
                         headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(body))}),
           "Instagram reel upload")
    for _ in range(60):  # Instagram processes the video before it can be published (usually under a minute)
        st = _check(requests.get(f"{api}/{cid}", timeout=30, params={"fields": "status_code,status", "access_token": token}),
                    "Instagram reel status")
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram could not process the reel: {st}")
        time.sleep(5)
    else:
        raise RuntimeError("Instagram took too long to process the reel")
    return _check(requests.post(f"{api}/{ig}/media_publish", timeout=60,
                                data={"creation_id": cid, "access_token": token}), "Instagram reel publish")


def publish(cfg: dict, mp4: Path, caption: str) -> dict:
    """Post to Facebook Reels and (if turned on) Instagram Reels. Each side fails on its own."""
    from . import control
    if control.paused(cfg):
        print("Paused: not posting the Reel.")
        return {"paused": True}
    out, errors = {}, []
    try:
        out["facebook"] = post_facebook_reel(cfg, mp4, caption)
        print(f"Facebook reel: {out['facebook']}")
    except Exception as e:
        errors.append(f"Facebook: {e}")
    if cfg.get("instagram", {}).get("enabled"):
        try:
            out["instagram"] = post_instagram_reel(cfg, mp4, caption)
            print(f"Instagram reel: {out['instagram']}")
        except Exception as e:
            errors.append(f"Instagram: {e}")
    for e in errors:
        print(f"Reel post failed: {e}")
    if errors and not out:
        raise RuntimeError("; ".join(errors))
    return out


if __name__ == "__main__":
    cfg = json.loads((ROOT / "config.json").read_text())
    now = datetime.now(ZoneInfo(cfg["timezone"]))
    path, text = build_video(cfg, now, sample="--sample" in sys.argv)
    print(path, path.stat().st_size, "bytes")
    print(text)
