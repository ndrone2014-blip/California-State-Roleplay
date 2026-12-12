"""Radio sounds for the voice dispatcher: assets/sounds/radio_in.wav (key-up chirp) and radio_out.wav (end tone).

Run: python tools/make_sounds.py
"""
from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "assets" / "sounds"
RATE = 48000


def tone(parts: list[tuple[float, float]], noise: float = 0.0, vol: float = 0.45) -> list[float]:
    samples: list[float] = []
    for freq, dur in parts:
        n = int(RATE * dur)
        for i in range(n):
            env = min(1.0, i / 240, (n - i) / 240)            # tiny fade in/out: no clicks
            s = math.sin(2 * math.pi * freq * i / RATE) if freq else 0.0
            samples.append(vol * env * s + noise * (random.random() * 2 - 1))
    return samples


def save(name: str, samples: list[float]) -> None:
    with wave.open(str(OUT / name), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, s)) * 32000)) for s in samples))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    random.seed(7)
    save("radio_in.wav", tone([(1400, 0.07), (0, 0.02), (1850, 0.09)]) + tone([(0, 0.12)], noise=0.05))
    save("radio_out.wav", tone([(0, 0.08)], noise=0.06) + tone([(1850, 0.06), (1400, 0.08)]))
    save("priority.wav", tone([(960, 0.18), (760, 0.18)] * 3, vol=0.5))
    print("Wrote radio sounds to", OUT)


if __name__ == "__main__":
    main()
