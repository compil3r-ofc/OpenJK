"""Synthesised sound effects for the wasm test pack (all original).

22.05 kHz, 16-bit mono WAV, which is what the engine's mixer prefers.
"""
import io
import math
import random
import struct
import wave

RATE = 22050


def _wav(samples):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(
            struct.pack("<h", max(-32767, min(32767, int(s * 32767)))) for s in samples))
    return buf.getvalue()


def _env(i, n, attack=0.01, release=0.2):
    t = i / n
    a = min(1.0, t / attack) if attack else 1.0
    r = min(1.0, (1.0 - t) / release) if release else 1.0
    return a * r


def silence(seconds=0.05):
    return _wav([0.0] * int(RATE * seconds))


def blip(freq=660.0, seconds=0.08, volume=0.5):
    n = int(RATE * seconds)
    return _wav([volume * _env(i, n) * math.sin(2 * math.pi * freq * i / RATE) for i in range(n)])


def sweep(f0, f1, seconds, volume=0.5):
    n = int(RATE * seconds)
    out = []
    phase = 0.0
    for i in range(n):
        f = f0 + (f1 - f0) * i / n
        phase += 2 * math.pi * f / RATE
        out.append(volume * _env(i, n, 0.02, 0.3) * math.sin(phase))
    return _wav(out)


def whoosh(seconds=0.3, seed=1, volume=0.6):
    """Filtered noise sweep: a sword swing."""
    r = random.Random(seed)
    n = int(RATE * seconds)
    out = []
    lp = 0.0
    for i in range(n):
        t = i / n
        cutoff = 0.05 + 0.5 * math.sin(math.pi * t)
        lp += cutoff * (r.uniform(-1, 1) - lp)
        out.append(volume * math.sin(math.pi * t) * lp)
    return _wav(out)


def clash(seconds=0.35, seed=2, volume=0.7):
    """Metallic ring: inharmonic partials plus a noise transient."""
    r = random.Random(seed)
    n = int(RATE * seconds)
    partials = [(1340, 1.0), (2110, 0.7), (3170, 0.5), (4530, 0.35), (5890, 0.2)]
    out = []
    for i in range(n):
        t = i / RATE
        s = sum(a * math.exp(-t * (6 + k * 3)) * math.sin(2 * math.pi * f * t)
                for k, (f, a) in enumerate(partials))
        s += r.uniform(-1, 1) * math.exp(-t * 60)
        out.append(volume * 0.4 * s)
    return _wav(out)


def flame_loop(seconds=1.0, seed=3, volume=0.35):
    """Loopable crackle/roar for the flame sword hum."""
    r = random.Random(seed)
    n = int(RATE * seconds)
    raw = []
    lp = 0.0
    for i in range(n):
        lp += 0.08 * (r.uniform(-1, 1) - lp)
        crackle = r.uniform(-1, 1) if r.random() < 0.004 else 0.0
        raw.append(lp * 2.5 + crackle * 0.6)
    # crossfade the ends so it loops
    fade = n // 10
    for i in range(fade):
        t = i / fade
        raw[i] = raw[i] * t + raw[n - fade + i] * (1 - t)
    return _wav([volume * s for s in raw[: n - fade]])


def thud(seconds=0.18, freq=70.0, volume=0.8):
    n = int(RATE * seconds)
    return _wav([volume * math.exp(-8 * i / n) * math.sin(2 * math.pi * freq * (1 - 0.5 * i / n) * i / RATE)
                 for i in range(n)])


def rattle(seconds=0.4, seed=4, volume=0.5):
    """Dry bone clatter for the skeleton."""
    r = random.Random(seed)
    n = int(RATE * seconds)
    out = [0.0] * n
    for _ in range(9):
        start = r.randrange(0, n - 800)
        f = r.uniform(900, 2400)
        for i in range(700):
            out[start + i] += math.exp(-i / 90.0) * math.sin(2 * math.pi * f * i / RATE)
    return _wav([volume * 0.6 * s for s in out])


def tone_music(seconds=8.0, volume=0.25):
    """A slow, original modal arpeggio for the level's ambient track."""
    notes = [146.83, 174.61, 220.0, 261.63, 220.0, 174.61, 196.0, 233.08]
    n = int(RATE * seconds)
    per = n // len(notes)
    out = []
    for k, f in enumerate(notes):
        for i in range(per):
            e = _env(i, per, 0.08, 0.5)
            t = i / RATE
            out.append(volume * e * (math.sin(2 * math.pi * f * t)
                                     + 0.4 * math.sin(2 * math.pi * f * 2 * t)
                                     + 0.25 * math.sin(2 * math.pi * f * 0.5 * t)))
    return _wav(out)
