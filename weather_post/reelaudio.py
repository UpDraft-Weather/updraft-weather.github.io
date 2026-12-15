"""Sound for the daily Reel: a spoken forecast (Piper, a free neural voice that runs on the GitHub runner)
over an original music bed generated here, so there is nothing to license.

  script_lines(...)  -> what the voice says in each scene
  speak(lines)       -> one WAV per line (None if the voice is unavailable; the Reel still goes out)
  soundtrack(...)    -> the final stereo mix: music ducked under the voice
"""
from __future__ import annotations

import math
import os
import re
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
import requests

SR = 48000
VOICE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{loc}/{name}/{quality}/{loc}-{name}-{quality}.onnx"
VOICE_DIR = Path(os.environ.get("UPDRAFT_VOICE_DIR", Path.home() / ".cache" / "updraft-voices"))


# ---------------------------------------------------------------- words
def _ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _band(t: int) -> str:
    tens, ones = divmod(t, 10)
    part = "lower" if ones <= 3 else "mid" if ones <= 6 else "upper"
    return f"the {part} {tens * 10}s"


def _cond(c: str) -> str:
    c = c.strip().lower()
    return c.replace("slight chance ", "a slight chance of ").replace("chance ", "a chance of ").replace("a slight a chance of", "a slight chance of")


def outlook_line(periods: list[dict], today_high: int, now: datetime) -> str:
    """One short sentence about the days ahead, from the NWS 7-day forecast periods of the outlook town."""
    days, nights = [], []
    for p in periods:
        start = datetime.fromisoformat(p["startTime"])
        if start.date() <= now.date():
            continue
        name = start.strftime("%A")
        rain = (p.get("probabilityOfPrecipitation") or {}).get("value") or 0
        (days if p.get("isDaytime") else nights).append((name, p.get("temperature"), rain))
    parts = []
    wet = next((d for d in days[:6] if d[2] >= 40), None)
    if wet:
        parts.append(f"rain chances return {wet[0]}")
    if days:
        warm = max(days[:6], key=lambda d: d[1] or -99)
        cool = min(days[:6], key=lambda d: d[1] or 999)
        if warm[1] and warm[1] - today_high >= 6:
            parts.append(f"we warm up to {warm[1]} by {warm[0]}")
        elif cool[1] and today_high - cool[1] >= 6:
            parts.append(f"it cools to {cool[1]} by {cool[0]}")
    cold = min(nights[:6], key=lambda n: n[1] or 999) if nights else None
    if cold and cold[1] is not None and cold[1] <= 36:
        parts.append(f"watch for a cold {cold[0]} night near {cold[1]}")
    if not parts:
        return "The rest of the week looks quiet."
    s = " and ".join(parts[:2])
    return f"Looking ahead, {s}."


def script_lines(data: dict, lead: dict, others: list[dict], periods: list[dict] | None, now: datetime,
                 has_radar: bool) -> dict[str, str]:
    date = f"{now.strftime('%A, %B')} {_ordinal(now.day)}"
    intro = (f"Good morning, Brazoria County! It's {date}. "
             f"In {lead['name']} today, {_cond(lead['cond'])}, with a high of {lead['high']} and a low of {lead['low']}.")
    rain = max(int(t.get("rain") or 0) for t in data["towns"])
    if rain >= 60:
        radar = "Showers and storms are likely today, so keep an eye on the radar."
    elif rain >= 30:
        radar = f"There's a {rain} percent chance of rain today, so check the radar before you head out."
    elif rain >= 15:
        radar = "The radar is mostly quiet, with only a small chance of a shower."
    else:
        radar = "The radar is quiet, and we're staying dry today."
    highs = [int(t["high"]) for t in others]
    if highs and max(highs) - min(highs) <= 3:
        graphic = f"Across the rest of the county, highs are in {_band(round(sum(highs) / len(highs)))}."
    else:
        names = [f"{t['name']} {t['high']}" for t in others]
        graphic = "Elsewhere, " + ", ".join(names[:-1]) + f", and {names[-1]}." if len(names) > 1 else ""
    if periods:
        try:
            graphic += " " + outlook_line(periods, int(lead["high"]), now)
        except Exception as e:
            print(f"Outlook line skipped ({e})")
    outro = "For live radar and storm alerts for your town, get the free Updraft app. Link in bio!"
    out = {"intro": intro, "graphic": graphic.strip(), "outro": outro}
    if has_radar:
        out["radar"] = radar
    else:
        out["intro"] += " " + radar
    return out


# ---------------------------------------------------------------- voice
# Spellings the voice reads instead of the real word, so local names sound right (captions are not affected).
PRONOUNCE = {"Brazoria": "Brozoria", "Pearland": "Pairland", "Updraft": "Uppdraft"}  # bruh-ZOR-ee-uh, PAIR-lund, UP-draft


def say(text: str, extra: dict | None = None) -> str:
    for word, spoken in {**PRONOUNCE, **(extra or {})}.items():
        text = re.sub(rf"\b{re.escape(word)}\b", spoken, text)
    return text


def _voice_model(name: str) -> Path:
    loc, who, quality = name.split("-")
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    onnx = VOICE_DIR / f"{name}.onnx"
    for path, url in ((onnx, VOICE_URL.format(lang=loc.split("_")[0], loc=loc, name=who, quality=quality)),
                      (onnx.with_suffix(".onnx.json"), VOICE_URL.format(lang=loc.split("_")[0], loc=loc, name=who,
                                                                         quality=quality) + ".json")):
        if not path.exists() or path.stat().st_size < 100:
            r = requests.get(url, timeout=180)
            r.raise_for_status()
            path.write_bytes(r.content)
    return onnx


def _read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        sr, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        x = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != SR:  # linear resample to 48 kHz (the voice is 22.05 kHz)
        t_new = np.arange(int(len(x) * SR / sr)) / SR
        x = np.interp(t_new, np.arange(len(x)) / sr, x).astype(np.float32)
    return x


def speak(lines: dict[str, str], voice: str, out_dir: Path, speed: float = 1.0, pronounce: dict | None = None) -> dict[str, np.ndarray] | None:
    """Mono 48 kHz audio for each line, or None if the voice can't be loaded."""
    try:
        try:
            from piper_tts import PiperVoice, SynthesisConfig
        except ImportError:
            from piper import PiperVoice, SynthesisConfig
        pv = PiperVoice.load(_voice_model(voice))
        cfg = SynthesisConfig(length_scale=1.0 / speed, sentence_silence=0.18)
        out = {}
        for key, text in lines.items():
            path = out_dir / f"voice_{key}.wav"
            with wave.open(str(path), "wb") as w:
                pv.synthesize_wav(say(text, pronounce), w, syn_config=cfg)
            out[key] = _trim(_read_wav(path))
        return out
    except Exception as e:
        print(f"Voice-over unavailable ({e}); the Reel will have music only")
        return None


def _trim(x: np.ndarray, thresh: float = 0.01) -> np.ndarray:
    idx = np.flatnonzero(np.abs(x) > thresh)
    return x[max(0, idx[0] - 480): idx[-1] + 2400] if len(idx) else x


# ---------------------------------------------------------------- music (original, generated)
_NOTE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _hz(n: str) -> float:
    pitch, octave = n[:-1], int(n[-1])
    semis = _NOTE[pitch[0]] + (1 if "#" in pitch else -1 if "b" in pitch[1:] else 0)
    return 440.0 * 2 ** ((semis + 12 * (octave + 1) - 69) / 12)


# a warm, hopeful loop: Fmaj7 - Am7 - Cmaj7/E - G6sus  (two bars each at 92 BPM)
CHORDS = [("F2", ["F3", "A3", "C4", "E4"]), ("A2", ["E3", "G3", "C4", "A3"]),
          ("C3", ["E3", "G3", "B3", "D4"]), ("G2", ["D3", "G3", "C4", "E4"])]
BPM = 92


def music(seconds: float, seed: int = 7) -> np.ndarray:
    """Stereo (n, 2) float32 music bed: soft pad, plucked arpeggio, sub bass and a light shaker."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    out = np.zeros((n, 2), np.float32)
    beat = 60 / BPM
    bar = beat * 4
    chord_len = bar * 2
    rng = np.random.default_rng(seed)

    def add(sig: np.ndarray, start: int, pan: float = 0.0):
        end = min(n, start + len(sig))
        if end <= start:
            return
        s = sig[: end - start]
        out[start:end, 0] += s * math.cos((pan + 1) * math.pi / 4)
        out[start:end, 1] += s * math.sin((pan + 1) * math.pi / 4)

    k = 0
    pos = 0.0
    while pos < seconds:
        root, notes = CHORDS[k % len(CHORDS)]
        i0 = int(pos * SR)
        ln = int(min(chord_len + 0.6, seconds - pos + 0.6) * SR)
        tt = np.arange(ln) / SR
        env = np.minimum(1, tt / 0.9) * np.minimum(1, np.maximum(0, (ln / SR - tt) / 0.7))
        # pad: detuned sines with a couple of soft harmonics
        for j, nt in enumerate(notes):
            f = _hz(nt)
            for det, pan in ((-0.0025, -0.6), (0.0025, 0.6)):
                ph = rng.uniform(0, 6.28)
                w = 2 * np.pi * f * (1 + det) * tt + ph
                s = (np.sin(w) + 0.22 * np.sin(2 * w) + 0.08 * np.sin(3 * w)) * env * 0.032
                add(s.astype(np.float32), i0, pan)
        # sub bass, pulsing on beats 1 and 3
        fb = _hz(root)
        for b in range(0, 8, 2):
            st = pos + b * beat
            if st >= seconds:
                break
            bl = int(beat * 1.9 * SR)
            bt = np.arange(bl) / SR
            benv = np.minimum(1, bt / 0.02) * np.exp(-bt * 1.6)
            add((np.sin(2 * np.pi * fb * bt) * benv * 0.16).astype(np.float32), int(st * SR))
        # plucked arpeggio on eighth notes, ping-ponging left/right
        arp = [notes[0], notes[1], notes[2], notes[3], notes[2], notes[1]]
        for e in range(16):
            st = pos + e * beat / 2
            if st >= seconds:
                break
            nt = arp[e % len(arp)]
            f = _hz(nt) * 2
            pl = int(0.9 * SR)
            pt = np.arange(pl) / SR
            penv = np.minimum(1, pt / 0.004) * np.exp(-pt * 5.5)
            s = (np.sin(2 * np.pi * f * pt) + 0.3 * np.sin(4 * np.pi * f * pt) * np.exp(-pt * 9)) * penv * 0.05
            add(s.astype(np.float32), int(st * SR), -0.45 if e % 2 else 0.45)
        # shaker on the off-beats
        for e in range(16):
            st = pos + e * beat / 2 + beat / 4
            if st >= seconds:
                break
            sl = int(0.09 * SR)
            st_ = np.arange(sl) / SR
            nz = rng.standard_normal(sl).astype(np.float32)
            nz = np.diff(nz, prepend=0)  # crude high-pass
            add(nz * np.exp(-st_ * 45) * (0.016 if e % 2 else 0.01), int(st * SR), 0.25)
        pos += chord_len
        k += 1

    fade_in, fade_out = int(0.8 * SR), int(1.6 * SR)
    ramp = np.ones(n, np.float32)
    ramp[:fade_in] = np.linspace(0, 1, fade_in)
    ramp[-fade_out:] = np.minimum(ramp[-fade_out:], np.linspace(1, 0, fade_out))
    out *= ramp[:, None]
    return out


# ---------------------------------------------------------------- mix
def _smooth(x: np.ndarray, win: int) -> np.ndarray:
    c = np.cumsum(np.concatenate([[0], x]))
    y = (c[win:] - c[:-win]) / win
    pad = win // 2
    return np.concatenate([np.full(pad, y[0]), y, np.full(len(x) - len(y) - pad, y[-1])])


def soundtrack(seconds: float, voice: list[tuple[float, np.ndarray]], out: Path,
               music_level: float = 0.5, duck_to: float = 0.16) -> Path:
    """Mix voice clips (start second, mono audio) over the music bed and write a 48 kHz stereo WAV."""
    n = int(seconds * SR)
    bed = music(seconds)
    bed *= 0.9 / (np.max(np.abs(bed)) or 1)  # loudness of the bed is set by music_level below
    vo = np.zeros(n, np.float32)
    for start, clip in voice:
        i = int(start * SR)
        j = min(n, i + len(clip))
        if j > i:
            vo[i:j] += clip[: j - i]
    if voice:
        peak = np.max(np.abs(vo)) or 1
        vo *= 0.8 / peak
        # duck the music while someone is talking (attack/release from a 0.35 s moving window)
        active = (_smooth(np.abs(vo), int(0.05 * SR)) > 0.02).astype(np.float32)
        active = np.clip(_smooth(active, int(0.35 * SR)) * 2.5, 0, 1)
        gain = music_level - (music_level - duck_to) * active
    else:
        gain = np.full(n, music_level, np.float32)
    mix = bed * gain[:, None] + vo[:, None]
    peak = np.max(np.abs(mix)) or 1
    if peak > 0.95:
        mix *= 0.95 / peak
    pcm = (np.clip(mix, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return out
