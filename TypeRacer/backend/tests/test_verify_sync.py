"""tools/verify_sync.py must recover an offset and a drift that were planted on purpose."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import verify_sync  # noqa: E402
from helpers import key_event, make_round, make_wav  # noqa: E402

RATE = 48000


def planted_round(tmp_path: Path, *, offset_ms: float, drift_ppm: float, seconds: float = 30.0,
                  noise: float = 0.002) -> Path:
    """A round whose clicks trail their markers by offset_ms, growing by drift_ppm."""
    rng = np.random.default_rng(7)
    n = int(RATE * seconds)
    audio = rng.normal(0.0, noise, n)
    click_len = int(RATE * 0.010)
    envelope = np.exp(-np.arange(click_len) / (RATE * 0.0015))

    metadata, events, _ = make_round(n_samples=n, rate=RATE, text="x" * 150)
    key_events = []
    seq = 2
    t = 1.6
    for i in range(150):
        if t > seconds - 0.6:
            break
        marker = int(t * RATE)
        true_delay = offset_ms / 1000.0 + drift_ppm * 1e-6 * t + rng.normal(0, 0.0003)
        onset = marker + int(round(true_delay * RATE))
        audio[onset:onset + click_len] += rng.uniform(-1, 1, click_len) * envelope * 0.3
        # a quieter release click 70 ms later, which must not confuse the detector
        rel = onset + int(0.07 * RATE)
        audio[rel:rel + click_len] += rng.uniform(-1, 1, click_len) * envelope * 0.08
        key_events.append(key_event(seq, "keydown", "KeyX", "x", t * 1000.0, marker,
                                    classification="match", expected="x", pos=i, effect="advance",
                                    paired=seq + 1))
        key_events.append(key_event(seq + 1, "keyup", "KeyX", "x", t * 1000.0 + 70, marker + int(0.07 * RATE),
                                    classification="release", expected="x", pos=i + 1, paired=seq))
        seq += 2
        t += float(rng.uniform(0.12, 0.24))
    events["key_events"] = key_events
    events["timeline"] = events["timeline"][:2]
    start = metadata["audio"]["recording_start_frame"]
    # anchors consistent with the markers: context frame = start + 48 * t_ms, read up to 8 ms late
    anchors = []
    for t_ms in np.arange(0.0, seconds * 1000.0, 50.0):
        stale = float(rng.uniform(0, 8.0))
        anchors.append([float(t_ms), (start + 48.0 * (t_ms - stale)) / RATE, None, None])
    metadata["clock"]["anchors"] = anchors
    metadata["clock"]["fit"]["envelope_quantile"] = 0.95

    round_dir = tmp_path / "round"
    round_dir.mkdir()
    (round_dir / "audio.wav").write_bytes(make_wav(audio.astype("float32").tolist(), RATE))
    (round_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (round_dir / "events.json").write_text(json.dumps(events), encoding="utf-8")
    return round_dir


@pytest.mark.parametrize("offset_ms,drift_ppm", [(23.0, 0.0), (41.0, 150.0), (8.0, -200.0)])
def test_planted_offset_and_drift_are_recovered(tmp_path, offset_ms, drift_ppm):
    result = verify_sync.analyse(planted_round(tmp_path, offset_ms=offset_ms, drift_ppm=drift_ppm))
    assert "error" not in result
    s = result["stored_estimate"]
    assert s["n"] >= 140
    mid_time = 15.0
    assert s["median_ms"] == pytest.approx(offset_ms + drift_ppm * 1e-3 * mid_time, abs=1.0)
    # the spread of raw offsets includes the planted drift itself
    assert s["iqr_ms"] < 2.0 + abs(drift_ppm) * 1e-3 * s["span_s"] / 2
    assert s["drift_ppm"] == pytest.approx(drift_ppm, abs=40.0)
    assert s["drift_over_round_ms"] == pytest.approx(drift_ppm * 1e-3 * s["span_s"], abs=1.0)
    # the anchors reproduce the stored markers to within the envelope tolerance
    assert result["variants"]["recomputed"]["median_ms"] == pytest.approx(s["median_ms"], abs=1.5)


def test_report_is_written_and_silent_audio_is_refused(tmp_path):
    round_dir = planted_round(tmp_path, offset_ms=20.0, drift_ppm=0.0, seconds=12.0)
    result = verify_sync.analyse(round_dir, include_keyup=True)
    page = verify_sync.build_report(result)
    assert "Marker-to-click alignment" in page and "<svg" in page and "Table of every key press" in page
    assert "key_releases" in result
    text = verify_sync.format_text({k: v for k, v in result.items() if k != "_plot"})
    assert ("offset: median +19." in text or "offset: median +20." in text) and "drift:" in text

    silent = tmp_path / "silent"
    silent.mkdir()
    meta = json.loads((round_dir / "metadata.json").read_text())
    (silent / "metadata.json").write_text(json.dumps(meta))
    (silent / "events.json").write_text((round_dir / "events.json").read_text())
    (silent / "audio.wav").write_bytes(make_wav([0.0] * meta["audio"]["num_samples"], RATE))
    assert "error" in verify_sync.analyse(silent)
