"""
Voice lines and sound effects for The Geneva Suggestion.

    uv run make_sounds.py            # everything
    uv run make_sounds.py sfx        # only the synthesized sound effects
    uv run make_sounds.py voice      # only the voice lines

Voice: Microsoft neural TTS through edge-tts (needs internet), then a light "defence system"
treatment: band-limited, a short helmet-like resonance, a faint ring-mod shimmer and soft
clipping. Raw TTS is cached in cache/, so tweaking the effect never re-downloads.
Lines, cooldowns and which sound effect goes with what live in voice_lines.json.

Sound effects are synthesized from scratch with numpy (no samples), so they're original.

Writes ../person_tracker/static/sounds/{sfx,voice}/*.wav plus manifest.json, which the
tracker reads to know what to play for each event.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, lfilter, sosfilt

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
OUT = HERE.parent / "person_tracker" / "static" / "sounds"
SR = 44100
rng = np.random.default_rng(1949)  # the year of the actual Geneva Conventions


# ---------------------------------------------------------------- DSP helpers

def n_(d: float) -> int:
    return int(round(d * SR))


def tt(d: float) -> np.ndarray:
    return np.arange(n_(d)) / SR


def noise(d: float) -> np.ndarray:
    return rng.standard_normal(n_(d))


def _sos(kind: str, f, order: int = 2):
    return butter(order, f, btype=kind, fs=SR, output="sos")


def lp(x, f, o=2):
    return sosfilt(_sos("lowpass", f, o), x)


def hp(x, f, o=2):
    return sosfilt(_sos("highpass", f, o), x)


def bp(x, lo, hi, o=2):
    return sosfilt(_sos("bandpass", [lo, hi], o), x)


def env(d: float, tau: float, attack: float = 0.0) -> np.ndarray:
    t = tt(d)
    e = np.exp(-t / tau)
    if attack:
        e *= np.clip(t / attack, 0, 1)
    return e


def bell(d: float, center: float, width: float) -> np.ndarray:
    return np.exp(-(((tt(d) - center) / width) ** 2))


def fades(x: np.ndarray, a: float = 0.003, r: float = 0.008) -> np.ndarray:
    x = x.copy()
    na, nr = min(n_(a), len(x)), min(n_(r), len(x))
    if na:
        x[:na] *= np.linspace(0, 1, na)
    if nr:
        x[-nr:] *= np.linspace(1, 0, nr)
    return x


def phase(freq) -> np.ndarray:
    return 2 * np.pi * np.cumsum(freq) / SR


def tone(f: float, d: float, harm=(1, 0, 0.22, 0, 0.08), a=0.004, r=0.012) -> np.ndarray:
    """Slightly square-ish beep (additive odd harmonics)."""
    t = tt(d)
    y = sum(h * np.sin(2 * np.pi * f * (k + 1) * t) for k, h in enumerate(harm) if h)
    return fades(y, a, r)


def glide(f0: float, f1: float, d: float, harm=(1, 0, 0.2), expo: bool = True) -> np.ndarray:
    t = tt(d)
    f = f0 * (f1 / f0) ** (t / d) if expo else f0 + (f1 - f0) * t / d
    ph = phase(f)
    return sum(h * np.sin(ph * (k + 1)) for k, h in enumerate(harm) if h)


def fm_bell(f: float, d: float, tau: float, index: float = 2.2, ratio: float = 2.0) -> np.ndarray:
    t = tt(d)
    i_t = index * np.exp(-t / (tau * 0.6))
    y = np.sin(2 * np.pi * f * t + i_t * np.sin(2 * np.pi * f * ratio * t))
    return y * env(d, tau, 0.003)


def saw_harm(freq: np.ndarray, n: int = 10) -> np.ndarray:
    ph = phase(freq)
    return sum(np.sin(ph * k) / k for k in range(1, n + 1))


class Buf:
    def __init__(self, d: float) -> None:
        self.x = np.zeros(n_(d))

    def add(self, sig: np.ndarray, at: float, gain: float = 1.0) -> None:
        i = n_(at)
        n = min(len(sig), len(self.x) - i)
        if n > 0:
            self.x[i:i + n] += sig[:n] * gain


def soft_clip(x: np.ndarray, drive: float) -> np.ndarray:
    pk = np.max(np.abs(x)) or 1.0
    return np.tanh(drive * x / pk) / np.tanh(drive)


def finish(x: np.ndarray, target_rms_db: float = -19.0, peak_db: float = -1.0) -> np.ndarray:
    """Loudness-match: RMS over the active part to a target, never exceeding the peak ceiling."""
    x = x - np.mean(x)
    pk = np.max(np.abs(x))
    if pk == 0:
        return x
    frame = n_(0.02)
    frames = x[: len(x) // frame * frame].reshape(-1, frame) if len(x) >= frame else x[None, :]
    fr = np.sqrt(np.mean(frames ** 2, axis=1))
    active = fr[fr > fr.max() * 0.1]
    rms = np.sqrt(np.mean(active ** 2)) if len(active) else pk
    g = min(10 ** (target_rms_db / 20) / rms, 10 ** (peak_db / 20) / pk)
    y = x * g
    # trim trailing near-silence, keep a short tail
    thr = 10 ** (-60 / 20)
    nz = np.nonzero(np.abs(y) > thr)[0]
    if len(nz):
        y = y[: min(len(y), nz[-1] + n_(0.03))]
    return fades(y, 0.0005, 0.01)


def write_wav(path: Path, x: np.ndarray) -> float:
    path.parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(path, SR, (np.clip(x, -1, 1) * 32767).astype(np.int16))
    return round(len(x) / SR, 3)


# ---------------------------------------------------------------- sound effects

def click(d: float = 0.006, f: float = 2500, tau: float = 0.0012) -> np.ndarray:
    return hp(noise(d), f) * env(d, tau)


def sfx_shot() -> np.ndarray:
    """Spring blaster: sear click, piston thump, air burst, dart pop, spring ring, whoosh."""
    d = 0.8
    b = Buf(d)
    b.add(click(0.006, 2500, 0.0012), 0.0, 0.6)
    t = tt(0.3)
    b.add(np.sin(phase(52 + 110 * np.exp(-t / 0.028))) * env(0.3, 0.05, 0.0015), 0.006, 1.0)
    b.add(np.sin(2 * np.pi * 96 * tt(0.3)) * env(0.3, 0.07, 0.002), 0.008, 0.35)
    b.add(bp(noise(0.25), 500, 3500) * env(0.25, 0.045, 0.003), 0.008, 0.9)
    b.add(bp(noise(0.05), 1500, 7000) * env(0.05, 0.007, 0.0008), 0.038, 0.55)
    b.add(np.sin(2 * np.pi * 820 * tt(0.06)) * env(0.06, 0.012, 0.0008), 0.038, 0.25)
    for f, a, tau in ((1180, 0.07, 0.09), (2360, 0.05, 0.07), (3730, 0.035, 0.05), (5150, 0.02, 0.04)):
        t = tt(0.4)
        b.add(np.sin(2 * np.pi * f * t * (1 + 0.002 * np.sin(2 * np.pi * 7 * t))) * env(0.4, tau, 0.001), 0.007, a)
    for k, (lo, hi) in enumerate(((2600, 5200), (1800, 3800), (1200, 2600), (800, 1800), (500, 1200))):
        b.add(bp(noise(0.4), lo, hi) * bell(0.4, 0.05 + 0.05 * k, 0.06), 0.03, 0.16 * (1 - 0.12 * k))
    for _ in range(5):
        b.add(bp(noise(0.012), 1500, 5000) * env(0.012, 0.002), 0.06 + rng.uniform(0, 0.12), rng.uniform(0.05, 0.15))
    return soft_clip(b.x, 1.6)


def chk(gain: float, low_f: float) -> np.ndarray:
    d = 0.12
    b = Buf(d)
    b.add(click(0.004, 3000, 0.0012), 0, 0.7)
    b.add(bp(noise(0.06), 1200, 4500) * env(0.06, 0.012, 0.0005), 0.001, 0.6)
    b.add(np.sin(2 * np.pi * low_f * tt(0.1)) * env(0.1, 0.025, 0.001), 0.001, 0.8)
    return b.x * gain


def slide(d: float, up: bool) -> np.ndarray:
    bands = ((600, 1500), (1000, 2500), (1600, 4000))
    b = Buf(d)
    for k, (lo, hi) in enumerate(bands if up else bands[::-1]):
        b.add(bp(noise(d), lo, hi) * bell(d, d * (0.25 + 0.25 * k), d * 0.22), 0, 0.35)
    return b.x


def sfx_prime() -> np.ndarray:
    """Slide pulled back (spring compresses, catch clicks), then slammed forward."""
    b = Buf(0.62)
    b.add(chk(0.5, 220), 0.0)
    b.add(slide(0.13, True), 0.01, 0.8)
    b.add(chk(0.9, 180), 0.14)
    b.add(click(0.004, 3500, 0.001), 0.156, 0.5)
    b.add(click(0.004, 3500, 0.001), 0.168, 0.4)
    b.add(slide(0.09, False), 0.30, 0.7)
    b.add(chk(1.0, 140), 0.39)
    return soft_clip(b.x, 1.3)


def sfx_dry() -> np.ndarray:
    b = Buf(0.22)
    b.add(click(0.005, 2800, 0.001), 0, 0.8)
    b.add(np.sin(2 * np.pi * 300 * tt(0.05)) * env(0.05, 0.012, 0.0008), 0.002, 0.4)
    b.add(click(0.004, 3200, 0.0008), 0.1, 0.5)
    b.add(bp(noise(0.03), 1500, 4000) * env(0.03, 0.006), 0.102, 0.25)
    return b.x


def sfx_lock() -> np.ndarray:
    b = Buf(0.42)
    b.add(click(0.004, 4000, 0.0008), 0, 0.3)
    b.add(tone(1400, 0.055), 0.0, 0.8)
    b.add(tone(1400, 0.055), 0.09, 0.8)
    b.add(tone(2100, 0.17) * env(0.17, 0.25), 0.18, 0.9)
    return b.x


def sfx_lost() -> np.ndarray:
    d = 0.45
    t = tt(d)
    y = glide(1100, 500, d) * (1 - 0.35 * (0.5 + 0.5 * np.sin(2 * np.pi * 16 * t))) * env(d, 0.3, 0.005)
    return fades(y, 0.004, 0.05)


def sfx_boot() -> np.ndarray:
    d = 2.4
    b = Buf(d)
    b.add(np.sin(2 * np.pi * 70 * tt(0.2)) * env(0.2, 0.04, 0.001), 0, 0.8)
    b.add(click(0.006, 2000, 0.0015), 0, 0.6)
    up = 1.25
    t = tt(up)
    f = 45 * (210 / 45) ** (t / up)
    hum = lp(saw_harm(f, 10), 1600) * (t / up) ** 1.5
    hum = fades(hum, 0.01, 0.06)
    b.add(hum, 0.05, 0.55)
    b.add(np.sin(phase(1500 * (6500 / 1500) ** (t / up))) * (t / up) ** 2, 0.05, 0.05)
    b.add(hp(noise(0.3), 2000) * env(0.3, 0.09, 0.005), 1.24, 0.22)
    for at, f0, tau, g in ((1.34, 784, 0.18, 0.5), (1.48, 1047, 0.2, 0.5), (1.62, 1568, 0.55, 0.6)):
        b.add(fm_bell(f0, 0.8, tau), at, g)
    return soft_clip(b.x, 1.2)


def sfx_shutdown() -> np.ndarray:
    d = 1.5
    b = Buf(d)
    for at, f0, g in ((0.0, 1568, 0.5), (0.14, 1047, 0.5), (0.28, 784, 0.5)):
        b.add(fm_bell(f0, 0.6, 0.2), at, g)
    dn = 1.1
    t = tt(dn)
    f = 210 * (35 / 210) ** (t / dn)
    b.add(fades(lp(saw_harm(f, 10), 1400) * (1 - t / dn) ** 1.2, 0.02, 0.05), 0.3, 0.5)
    b.add(np.sin(2 * np.pi * 70 * tt(0.15)) * env(0.15, 0.03, 0.001), 1.38, 0.7)
    b.add(click(0.005, 2000, 0.0012), 1.38, 0.5)
    return soft_clip(b.x, 1.2)


def sfx_alarm() -> np.ndarray:
    seg = 0.16
    b = Buf(seg * 6 + 0.05)
    for i in range(6):
        b.add(tone(880 if i % 2 == 0 else 660, seg, harm=(1, 0, 0.33, 0, 0.2, 0, 0.14, 0, 0.11), a=0.005, r=0.01), i * seg)
    return soft_clip(lp(b.x, 5000), 1.8)


def sfx_scan() -> np.ndarray:
    b = Buf(1.4)
    ping = np.sin(2 * np.pi * 1250 * tt(0.9)) * env(0.9, 0.22, 0.003)
    b.add(glide(950, 1250, 0.03, harm=(1,)) * 0.3, 0)
    b.add(ping, 0.0, 1.0)
    b.add(lp(ping, 3000), 0.33, 0.35)
    b.add(lp(ping, 2000), 0.66, 0.15)
    return b.x


def sfx_confirm() -> np.ndarray:
    b = Buf(0.16)
    b.add(tone(880, 0.05), 0)
    b.add(tone(1320, 0.07), 0.065)
    return b.x


def sfx_deny() -> np.ndarray:
    b = Buf(0.2)
    b.add(tone(520, 0.07, harm=(1, 0, 0.35, 0, 0.18)), 0)
    b.add(tone(390, 0.09, harm=(1, 0, 0.35, 0, 0.18)), 0.09)
    return b.x


def sfx_error() -> np.ndarray:
    b = Buf(0.36)
    sq = (1, 0, 1 / 3, 0, 1 / 5, 0, 1 / 7, 0, 1 / 9, 0, 1 / 11, 0, 1 / 13)
    b.add(tone(165, 0.13, harm=sq, a=0.004, r=0.02), 0)
    b.add(tone(165, 0.13, harm=sq, a=0.004, r=0.02), 0.18)
    return lp(b.x, 3500)


def sfx_warn() -> np.ndarray:
    b = Buf(0.24)
    for i in range(3):
        b.add(tone(2400, 0.045), i * 0.08)
    return b.x


def sfx_calibrate() -> np.ndarray:
    b = Buf(0.55)
    for i in range(5):
        k = 1.1 ** i
        b.add(fades(glide(700 * k, 1600 * k, 0.06, harm=(1, 0, 0.15)), 0.003, 0.01), i * 0.09, 0.8)
    return b.x


def sfx_ui() -> np.ndarray:
    return np.sin(2 * np.pi * 3000 * tt(0.012)) * env(0.012, 0.002, 0.0003)


def sfx_sting() -> np.ndarray:
    """Logo sting: rack, shot, then a bright chord."""
    b = Buf(2.4)
    b.add(finish(sfx_prime()), 0, 0.7)
    b.add(finish(sfx_shot()), 0.6, 1.0)
    for f0 in (1047, 1319, 1568):  # C6 E6 G6
        b.add(fm_bell(f0, 1.6, 0.6, index=1.6), 0.7, 0.28)
    return soft_clip(b.x, 1.2)


SFX = {
    "shot": sfx_shot, "prime": sfx_prime, "dry": sfx_dry, "lock": sfx_lock, "lost": sfx_lost,
    "boot": sfx_boot, "shutdown": sfx_shutdown, "alarm": sfx_alarm, "scan": sfx_scan,
    "confirm": sfx_confirm, "deny": sfx_deny, "error": sfx_error, "warn": sfx_warn,
    "calibrate": sfx_calibrate, "ui": sfx_ui, "sting": sfx_sting,
}
SFX_LEVEL = {  # RMS targets (dBFS) so short beeps and the shot sit level with the voice (-17)
    "shot": -13.0, "prime": -15.5, "sting": -14.5, "boot": -16.5, "shutdown": -16.5, "alarm": -15.0,
    "lock": -15.0, "lost": -16.0, "warn": -17.0, "scan": -17.0, "calibrate": -17.0, "confirm": -17.5,
    "deny": -17.5, "error": -16.5, "dry": -16.0, "ui": -22.0}


def build_sfx() -> dict:
    out = {}
    for name, fn in SFX.items():
        x = finish(fn(), SFX_LEVEL.get(name, -19.0))
        dur = write_wav(OUT / "sfx" / f"{name}.wav", x)
        out[name] = {"file": f"sfx/{name}.wav", "dur": dur}
        print(f"  sfx/{name}.wav  {dur:.2f}s")
    return out


# ---------------------------------------------------------------- voice

def cache_path(text: str, voice: str, rate: str, pitch: str) -> Path:
    h = hashlib.sha1(f"{voice}|{rate}|{pitch}|{text}".encode()).hexdigest()[:16]
    return CACHE / f"{h}.mp3"


async def fetch_all(jobs: list[tuple[str, Path]], voice: str, rate: str, pitch: str) -> None:
    import edge_tts
    sem = asyncio.Semaphore(4)

    async def one(text: str, path: Path) -> None:
        async with sem:
            for attempt in range(3):
                try:
                    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(path))
                    return
                except Exception as e:  # noqa: BLE001
                    if attempt == 2:
                        raise RuntimeError(f"TTS failed for {text!r}: {e}") from e
                    await asyncio.sleep(1.5)

    await asyncio.gather(*(one(t, p) for t, p in jobs))


def decode(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.float32).astype(np.float64)


def robotize(x: np.ndarray) -> np.ndarray:
    pk = np.max(np.abs(x)) or 1.0
    idx = np.nonzero(np.abs(x) > pk * 0.02)[0]  # trim TTS leading/trailing silence
    if len(idx):
        x = x[max(0, idx[0] - n_(0.02)): idx[-1] + n_(0.06)]
    x = x / pk
    x = lp(hp(x, 140, 2), 7800, 4)
    D, g = n_(0.0031), 0.32  # helmet resonance (feedback comb, ~320 Hz)
    a = np.zeros(D + 1)
    a[0], a[D] = 1.0, -g
    comb = lfilter([1 - g], a, x)
    y = 0.62 * x + 0.55 * comb
    t = np.arange(len(y)) / SR
    y = y + 0.2 * y * np.sin(2 * np.pi * 92 * t)  # faint ring-mod shimmer
    y = soft_clip(y, 1.8)
    # radio key clicks before and after
    pre, post = np.zeros(n_(0.05)), np.zeros(n_(0.05))
    pre[:n_(0.004)] += click(0.004, 3000, 0.0009) * 0.06
    post[-n_(0.004):] += click(0.004, 3000, 0.0009) * 0.05
    return np.concatenate([pre, y, post])


def build_voice(cfg: dict) -> dict:
    voice, rate, pitch = cfg["voice"], cfg.get("rate", "+0%"), cfg.get("pitch", "+0Hz")
    CACHE.mkdir(exist_ok=True)
    jobs = []
    for ev in cfg["events"].values():
        for text in ev["lines"]:
            p = cache_path(text, voice, rate, pitch)
            if not p.exists() or p.stat().st_size == 0:
                jobs.append((text, p))
    if jobs:
        print(f"  fetching {len(jobs)} lines from TTS ({voice})...")
        asyncio.run(fetch_all(jobs, voice, rate, pitch))

    events = {}
    vdir = OUT / "voice"
    vdir.mkdir(parents=True, exist_ok=True)
    keep = set()
    for name, ev in cfg["events"].items():
        lines = []
        for i, text in enumerate(ev["lines"], 1):
            fname = f"{name}_{i:02d}.wav"
            keep.add(fname)
            x = finish(robotize(decode(cache_path(text, voice, rate, pitch))), -17.0)
            lines.append({"text": text, "file": f"voice/{fname}", "dur": write_wav(vdir / fname, x)})
        events[name] = {k: ev[k] for k in ("label", "sfx", "cooldown", "priority") if k in ev} | {"lines": lines}
        print(f"  {name}: {len(lines)} line(s)")
    for f in vdir.glob("*.wav"):  # drop lines that were removed from the script
        if f.name not in keep:
            f.unlink()
    return events


def main() -> None:
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    cfg = json.loads((HERE / "voice_lines.json").read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    man_path = OUT / "manifest.json"
    manifest = json.loads(man_path.read_text()) if man_path.exists() else {}

    if what in ("all", "sfx"):
        print("sound effects:")
        manifest["sfx"] = build_sfx()
    if what in ("all", "voice"):
        print("voice lines:")
        manifest["events"] = build_voice(cfg)
        manifest["voice"] = cfg["voice"]
    manifest["generated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    man_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    # same data as a script, so the brand guide can read it even when opened straight from disk
    (OUT / "manifest.js").write_text("window.GS_MANIFEST = " + json.dumps(manifest) + ";\n", encoding="utf-8")
    print(f"wrote {man_path}")


if __name__ == "__main__":
    main()
