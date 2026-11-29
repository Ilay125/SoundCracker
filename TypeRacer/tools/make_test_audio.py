#!/usr/bin/env python3
"""Generate synthetic microphone input for the automated browser tests.

Chrome can replace the microphone with a WAV file:
    --use-fake-device-for-media-stream --use-file-for-fake-audio-capture=<file>
That option needs 16-bit PCM, so these fixtures are PCM (the app itself still
records and uploads 32-bit float).

    python tools/make_test_audio.py [output_dir]

Files: clicks.wav (key-like clicks over a quiet noise floor), silence.wav,
clipped.wav (clicks driven into clipping), voiced.wav (a voice-like tone).
None of this is real keyboard audio.
"""

from __future__ import annotations

import sys
import wave
from pathlib import Path

import numpy as np

RATE = 48000
SECONDS = 20


def _write(path: Path, x: np.ndarray) -> None:
    pcm = np.clip(np.round(x * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def _clicks(rng: np.random.Generator, amplitude: float, every_s: float = 0.15) -> np.ndarray:
    n = RATE * SECONDS
    x = rng.normal(0.0, 0.001, n)
    length = int(RATE * 0.012)
    envelope = np.exp(-np.arange(length) / (RATE * 0.002))
    for start in range(int(RATE * 0.05), n - length, int(RATE * every_s)):
        x[start:start + length] += rng.uniform(-1, 1, length) * envelope * amplitude
    return x


def generate(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(20261129)
    t = np.arange(RATE * SECONDS) / RATE

    files = {}
    files["clicks"] = out_dir / "clicks.wav"
    _write(files["clicks"], _clicks(rng, 0.3))

    files["silence"] = out_dir / "silence.wav"
    _write(files["silence"], np.zeros(RATE * SECONDS))

    files["clipped"] = out_dir / "clipped.wav"
    _write(files["clipped"], _clicks(rng, 4.0))      # far beyond full scale -> hard clipping

    voiced = rng.normal(0.0, 0.001, RATE * SECONDS)
    syllable = ((t * 3.0) % 1.0) < 0.65               # on/off like speech
    tone = sum(np.sin(2 * np.pi * 140.0 * h * t) / h for h in range(1, 7))
    voiced += 0.06 * syllable * tone
    files["voiced"] = out_dir / "voiced.wav"
    _write(files["voiced"], voiced)
    return files


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "tests" / "e2e" / "_artifacts"
    for name, path in generate(target).items():
        print(f"{name}: {path}")
