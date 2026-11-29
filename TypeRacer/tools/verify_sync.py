#!/usr/bin/env python3
"""Check how well key-event markers line up with click sounds in a stored round.

    python tools/verify_sync.py <round_dir>              # folder with audio.wav, events.json, metadata.json
    python tools/verify_sync.py --data-dir data --latest
    python tools/verify_sync.py <round_dir> --out report.html --json

What it does
  1. High-passes the recording and builds a short-time level envelope.
  2. Finds one overall lag between the key-down markers and the click sounds.
  3. Around each marker (shifted by that lag) finds the click onset.
  4. Reports, for the stored estimate (est_sample_offset):
       offset = click onset minus marker, in ms (median and spread), and
       drift  = how that offset changes from the start to the end of the round.
  5. Recomputes the markers from the raw clock anchors under other candidate
     mappings, for comparison only.

A positive offset means the click is later in the file than its marker, which
is what capture latency produces. Nothing here changes any data.

Needs numpy and scipy (requirements-dev.txt).
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from typeracer_backend.wavcheck import read_float_samples  # noqa: E402

PRESS_CLASSES = ("match", "typo", "edit")
LAG_SEARCH_MS = (-150.0, 400.0)
ONSET_WINDOW_MS = 30.0


# ------------------------------------------------------------------ loading --

def load_round(round_dir: Path) -> Tuple[np.ndarray, int, Dict[str, Any], Dict[str, Any]]:
    info, samples = read_float_samples(round_dir / "audio.wav")
    audio = np.frombuffer(samples, dtype=np.float32).astype(np.float64)
    metadata = json.loads((round_dir / "metadata.json").read_text(encoding="utf-8"))
    events = json.loads((round_dir / "events.json").read_text(encoding="utf-8"))
    return audio, info.sample_rate, metadata, events


def latest_round(data_dir: Path) -> Path:
    manifests = sorted((data_dir / "rounds").glob("*/*/*/COMPLETE.json"),
                       key=lambda p: p.stat().st_mtime)
    if not manifests:
        raise SystemExit(f"no stored rounds under {data_dir / 'rounds'}")
    return manifests[-1].parent


# ----------------------------------------------------------------- envelope --

def click_envelope(audio: np.ndarray, rate: int) -> np.ndarray:
    """Level of the recording above 1 kHz, smoothed over 0.5 ms."""
    cutoff = min(1000.0, rate * 0.2)
    sos = signal.butter(2, cutoff, btype="highpass", fs=rate, output="sos")
    high = signal.sosfiltfilt(sos, audio)
    win = max(1, int(round(rate * 0.0005)))
    power = np.convolve(high * high, np.ones(win) / win, mode="same")
    return np.sqrt(power)


def noise_threshold(env: np.ndarray) -> float:
    med = float(np.median(env))
    mad = float(np.median(np.abs(env - med)))
    return med + 8.0 * 1.4826 * mad + 1e-9


def coarse_lag(env: np.ndarray, rate: int, markers: np.ndarray) -> Tuple[int, float]:
    """Lag (samples) that best lines the markers up with clicks, and how clear the peak is."""
    step = max(1, int(round(rate * 0.001)))
    n_bins = len(env) // step
    binned = env[: n_bins * step].reshape(n_bins, step).max(axis=1)
    lags = np.arange(int(LAG_SEARCH_MS[0]), int(LAG_SEARCH_MS[1]) + 1)       # in 1 ms bins
    marker_bins = np.round(markers / step).astype(int)
    scores = np.zeros(len(lags))
    for i, lag in enumerate(lags):
        idx = marker_bins + lag
        idx = idx[(idx >= 0) & (idx < n_bins - 2)]
        if len(idx):
            # a click may straddle two bins
            scores[i] = float(np.sum(np.maximum(binned[idx], binned[idx + 1])))
    best = int(np.argmax(scores))
    clarity = float(scores[best] / (np.median(scores) + 1e-12))
    return int(lags[best] * step), clarity


def find_onsets(env: np.ndarray, rate: int, markers: np.ndarray, lag: int,
                threshold: float) -> List[Optional[int]]:
    """For each marker, the sample where the nearby click starts (None if no click)."""
    half = int(round(rate * ONSET_WINDOW_MS / 1000.0))
    onsets: List[Optional[int]] = []
    for m in markers:
        centre = int(m) + lag
        lo, hi = max(0, centre - half), min(len(env), centre + half)
        if hi - lo < 4:
            onsets.append(None)
            continue
        window = env[lo:hi]
        peak = float(window.max())
        if peak < threshold * 1.5:
            onsets.append(None)
            continue
        level = max(threshold, 0.2 * peak)
        above = np.nonzero(window >= level)[0]
        onsets.append(lo + int(above[0]))
    return onsets


def silent_runs(audio: np.ndarray, gaps: List[Dict[str, Any]], min_length: int = 32) -> List[Tuple[int, int]]:
    """(start, length) of exact-zero runs outside the known gaps: filler inserted by the
    capture pipeline. Audio after such a run is later in the file by the run's length."""
    zero = audio == 0.0
    for g in gaps:
        zero[g["file_start"]: g["file_start"] + g["length"]] = False
    edges = np.diff(np.concatenate([[0], zero.astype(np.int8), [0]]))
    starts, ends = np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]
    return [(int(s), int(e - s)) for s, e in zip(starts, ends) if e - s >= min_length]


# -------------------------------------------------------------------- stats --

def theil_sen(x: np.ndarray, y: np.ndarray) -> Tuple[float, float]:
    """Robust line fit: (slope, intercept)."""
    if len(x) < 2:
        return 0.0, float(y[0]) if len(y) else 0.0
    i, j = np.triu_indices(len(x), k=1)
    dx = x[j] - x[i]
    keep = np.abs(dx) > 1e-9
    slope = float(np.median((y[j] - y[i])[keep] / dx[keep])) if keep.any() else 0.0
    return slope, float(np.median(y - slope * x))


def summarise(times_s: np.ndarray, offsets_ms: np.ndarray) -> Dict[str, Any]:
    if len(offsets_ms) == 0:
        return {"n": 0}
    slope, intercept = theil_sen(times_s, offsets_ms)      # ms per second
    span = float(times_s.max() - times_s.min())
    q25, q50, q75 = (float(v) for v in np.percentile(offsets_ms, [25, 50, 75]))
    order = np.argsort(times_s)
    quarter = max(1, len(order) // 4)
    return {
        "n": int(len(offsets_ms)),
        "median_ms": q50,
        "iqr_ms": q75 - q25,
        "p05_ms": float(np.percentile(offsets_ms, 5)),
        "p95_ms": float(np.percentile(offsets_ms, 95)),
        "first_quarter_median_ms": float(np.median(offsets_ms[order[:quarter]])),
        "last_quarter_median_ms": float(np.median(offsets_ms[order[-quarter:]])),
        "drift_ms_per_s": slope,
        "drift_ppm": slope * 1000.0,
        "drift_over_round_ms": slope * span,
        "span_s": span,
        "fit_intercept_ms": intercept,
    }


# ----------------------------------------------------- alternative mappings --

def _envelope_fit_v2(t_ms: np.ndarray, frames: np.ndarray, nominal: float, quantile: float):
    """Python twin of fitClock() in frontend/js/audio/clock-map.js (context_clock_envelope_v2).

    Returns (t_ref, intercept, slope, steps). Keep the two implementations in step.
    """
    order = np.argsort(t_ms)
    t, f = t_ms[order], frames[order]
    t0 = float(t[0])
    resid = f - nominal * (t - t0)
    index = np.floor((t - t0) / 1000.0).astype(int)
    bins = []                                   # (index, time of max, max residual)
    for i in np.unique(index):
        m = index == i
        if m.sum() >= 5:
            k = int(np.argmax(resid[m]))
            bins.append((int(i), float(t[m][k]), float(resid[m][k])))
    step_frames = 2.0 * nominal
    segments, steps, current = [], [], []
    for k, b in enumerate(bins):
        if k > 0:
            before = float(np.median([x[2] for x in bins[max(0, k - 3):k]]))
            after = float(np.median([x[2] for x in bins[k:k + 3]]))
            if abs(b[2] - bins[k - 1][2]) > step_frames and abs(after - before) > step_frames:
                steps.append({"time_ms": t0 + b[0] * 1000.0, "frames": after - before})
                segments.append(current)
                current = []
        current.append(b)
    if current:
        segments.append(current)

    sxx = sxy = 0.0
    used_bins, used_span = 0, 0.0
    for seg in segments:
        if len(seg) < 3:
            continue
        ts = np.array([x[1] for x in seg])
        rs = np.array([x[2] for x in seg])
        sxx += float(np.sum((ts - ts.mean()) ** 2))
        sxy += float(np.sum((ts - ts.mean()) * (rs - rs.mean())))
        used_bins += len(seg)
        used_span += float(ts[-1] - ts[0])
    slope = nominal
    if sxx > 0 and used_bins >= 8 and used_span >= 10000:
        fitted = nominal + sxy / sxx
        if abs(fitted / nominal - 1) <= 0.002:
            slope = fitted

    ref_start, ref_end = float(t[0]), float(t[-1])
    if len(segments) > 1:
        best = -1.0
        for i, seg in enumerate(segments):
            start = float(t[0]) if i == 0 else t0 + seg[0][0] * 1000.0
            end = float(t[-1]) if i == len(segments) - 1 else t0 + (seg[-1][0] + 1) * 1000.0
            if end - start > best:
                best, ref_start, ref_end = end - start, start, end
    m = (t >= ref_start) & (t <= ref_end)
    if not m.any():
        m = np.ones(len(t), dtype=bool)
    t_ref = float(t[m].mean())
    r = np.sort(f[m] - slope * (t[m] - t_ref))
    idx = (len(r) - 1) * quantile
    lo, hi = int(np.floor(idx)), int(np.ceil(idx))
    intercept = float(r[lo] + (r[hi] - r[lo]) * (idx - lo))
    return t_ref, intercept, slope, steps


def _envelope_fit(t_ms: np.ndarray, frames: np.ndarray, nominal: float, quantile: float):
    """The earlier rule (context_clock_envelope_v1): one plain line fit, not robust to steps."""
    t_ref = float(t_ms.mean())
    slope = nominal
    if len(t_ms) >= 20 and (t_ms[-1] - t_ms[0]) >= 10000:
        dt = t_ms - t_ref
        sxx = float(np.sum(dt * dt))
        if sxx > 0:
            fitted = float(np.sum(dt * (frames - frames.mean())) / sxx)
            if abs(fitted / nominal - 1) <= 0.002:
                slope = fitted
    resid = np.sort(frames - slope * (t_ms - t_ref))
    idx = (len(resid) - 1) * quantile
    lo, hi = int(np.floor(idx)), int(np.ceil(idx))
    intercept = float(resid[lo] + (resid[hi] - resid[lo]) * (idx - lo))
    return t_ref, intercept, slope


def alternative_markers(metadata: Dict[str, Any], key_events: List[Dict[str, Any]],
                        rate: int) -> Dict[str, Dict[str, Any]]:
    """Marker positions recomputed from the raw data under other mappings."""
    clock, audio = metadata["clock"], metadata["audio"]
    start = audio["recording_start_frame"]
    cols = clock["anchor_columns"]
    rows = clock["anchors"]
    source = metadata["timing"]["event_time_source"]
    t_event = np.array([e["handler_time_ms"] if source == "handler" else e["event_time_ms"]
                        for e in key_events], dtype=float)
    out: Dict[str, Dict[str, Any]] = {}
    nominal = rate / 1000.0

    def column(name: str) -> np.ndarray:
        i = cols.index(name)
        return np.array([np.nan if r[i] is None else r[i] for r in rows], dtype=float)

    # A. recompute the stored method from the anchors (audits the stored numbers)
    t, c = column("perf_now_ms"), column("context_time_s")
    ok = np.isfinite(t) & np.isfinite(c)
    if ok.any():
        q = clock["fit"].get("envelope_quantile", 0.95)
        t_ref2, intercept2, slope2, steps2 = _envelope_fit_v2(t[ok], c[ok] * rate, nominal, q)
        v2 = np.round(intercept2 + slope2 * (t_event - t_ref2) - start)
        if clock["method"].endswith("_v1"):
            t_ref, intercept, slope = _envelope_fit(t[ok], c[ok] * rate, nominal, q)
            out["recomputed"] = {
                "label": "Stored method (v1), recomputed from the stored anchors",
                "samples": np.round(intercept + slope * (t_event - t_ref) - start),
            }
            out["step_robust_v2"] = {
                "label": f"Step-robust method (v2) recomputed from the stored anchors "
                         f"[{len(steps2)} clock step(s), rate {slope2 / nominal - 1:+.1e}]",
                "samples": v2,
            }
        else:
            out["recomputed"] = {
                "label": f"Stored method, recomputed from the stored anchors [{len(steps2)} clock step(s)]",
                "samples": v2,
            }

    # B. playback-side clock (getOutputTimestamp): describes output, shown for comparison
    tp, cp = column("output_performance_time_ms"), column("output_context_time_s")
    ok = np.isfinite(tp) & np.isfinite(cp)
    if ok.sum() >= 2:
        slope_b = nominal
        t_ref_b = float(tp[ok].mean())
        intercept_b = float(np.median(cp[ok] * rate - nominal * (tp[ok] - t_ref_b)))
        out["playback"] = {
            "label": "Playback-side clock (getOutputTimestamp), no correction",
            "samples": np.round(intercept_b + slope_b * (t_event - t_ref_b) - start),
        }

    # C. the raw per-event reading of AudioContext.currentTime in the key handler
    h = np.array([np.nan if e.get("handler_context_time_s") is None else e["handler_context_time_s"]
                  for e in key_events], dtype=float)
    if np.isfinite(h).all() and len(h):
        out["handler_reading"] = {
            "label": "currentTime read inside each key handler (raw, no fit)",
            "samples": np.round(h * rate - start),
        }

    # D. stored estimate plus the latency the browser reports for the microphone track
    reported = clock.get("reported_latency") or {}
    track = reported.get("track_latency_s")
    if isinstance(track, (int, float)) and track > 0:
        stored = np.array([np.nan if e["est_sample_offset"] is None else e["est_sample_offset"]
                           for e in key_events], dtype=float)
        out["plus_track_latency"] = {
            "label": f"Stored estimate + browser-reported track latency ({track * 1000:.1f} ms)",
            "samples": stored + round(track * rate),
        }
    return out


# ----------------------------------------------------------------- analysis --

def analyse(round_dir: Path, include_keyup: bool = False) -> Dict[str, Any]:
    audio, rate, metadata, events = load_round(round_dir)
    presses = [e for e in events["key_events"]
               if e["type"] == "keydown" and not e["repeat"] and e["classification"] in PRESS_CLASSES
               and "overlap" not in e["flags"] and e["est_sample_offset"] is not None]
    result: Dict[str, Any] = {
        "round_dir": str(round_dir),
        "round_id": metadata["round_id"],
        "sample_rate": rate,
        "duration_s": len(audio) / rate,
        "clock_method": metadata["clock"]["method"],
        "latency_correction_s": metadata["clock"]["latency_correction_s"],
        "slope_source": metadata["clock"]["fit"]["slope_source"],
        "reported_latency": metadata["clock"].get("reported_latency"),
        "gaps": metadata["audio"]["gaps"],
        "track_settings": metadata["audio"]["track_settings"],
        "key_presses_considered": len(presses),
    }
    if len(presses) < 5:
        result["error"] = "fewer than 5 clean key presses; cannot measure alignment"
        return result

    env = click_envelope(audio, rate)
    threshold = noise_threshold(env)
    markers = np.array([e["est_sample_offset"] for e in presses], dtype=float)
    lag, clarity = coarse_lag(env, rate, markers)
    onsets = find_onsets(env, rate, markers, lag, threshold)
    found = np.array([o is not None for o in onsets])
    result["coarse_lag_ms"] = lag / rate * 1000.0
    result["lag_peak_clarity"] = clarity
    result["clicks_found"] = int(found.sum())
    if found.sum() < 5:
        result["error"] = ("clicks could not be found near the markers; the recording may be "
                           "silent, very noisy, or not of a physical keyboard")
        return result
    if clarity < 1.5:
        result["warning"] = ("the marker-to-click lag is not clearly defined (weak peak); "
                             "treat the numbers below with caution")

    onset_arr = np.array([o if o is not None else np.nan for o in onsets], dtype=float)
    times = onset_arr[found] / rate
    offsets = (onset_arr[found] - markers[found]) / rate * 1000.0
    result["stored_estimate"] = summarise(times, offsets)

    # Inserted silence shifts everything after it; show the offset stretch by stretch.
    runs = silent_runs(audio, metadata["audio"]["gaps"])
    result["inserted_silence"] = [{"time_s": s / rate, "samples": n, "ms": n / rate * 1000.0}
                                  for s, n in runs]
    bounds = [0] + [s + n for s, n in runs] + [len(audio)]
    stretches = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        inside = found & (onset_arr >= a) & (onset_arr < b)
        if inside.any():
            stretches.append({"from_s": a / rate, "to_s": b / rate, "n": int(inside.sum()),
                              "median_ms": float(np.median((onset_arr[inside] - markers[inside]) / rate * 1000.0))})
    result["stretches"] = stretches

    alternatives = alternative_markers(metadata, presses, rate)
    if runs:
        run_starts = np.array([s for s, _ in runs])
        run_lengths = np.array([n for _, n in runs])
        shift = np.array([run_lengths[run_starts < o].sum() if np.isfinite(o) else 0 for o in onset_arr])
        alternatives["plus_inserted_silence"] = {
            "label": "Stored estimate + inserted silence so far in the round",
            "samples": markers + shift,
        }

    variants: Dict[str, Any] = {}
    for name, alt in alternatives.items():
        alt_samples = np.asarray(alt["samples"], dtype=float)
        ok = found & np.isfinite(alt_samples)
        entry = summarise(onset_arr[ok] / rate, (onset_arr[ok] - alt_samples[ok]) / rate * 1000.0)
        entry["label"] = alt["label"]
        if name == "recomputed":
            both = np.isfinite(alt_samples)
            entry["max_difference_from_stored_samples"] = float(
                np.max(np.abs(alt_samples[both] - markers[both]))) if both.any() else None
        variants[name] = entry
    result["variants"] = variants

    result["per_key"] = [
        {"seq": e["seq"], "key": e["key"], "code": e["code"], "classification": e["classification"],
         "marker_sample": int(m), "onset_sample": (None if o is None else int(o)),
         "offset_ms": (None if o is None else (o - m) / rate * 1000.0)}
        for e, m, o in zip(presses, markers, onsets)
    ]
    if include_keyup:
        ups = [e for e in events["key_events"] if e["type"] == "keyup"
               and e["est_sample_offset"] is not None and "overlap" not in e["flags"]
               and e["code"] not in ("ShiftLeft", "ShiftRight")]
        up_markers = np.array([e["est_sample_offset"] for e in ups], dtype=float)
        up_onsets = find_onsets(env, rate, up_markers, lag, threshold)
        ok = np.array([o is not None for o in up_onsets])
        if ok.sum() >= 5:
            arr = np.array([o if o is not None else np.nan for o in up_onsets], dtype=float)
            result["key_releases"] = summarise(arr[ok] / rate, (arr[ok] - up_markers[ok]) / rate * 1000.0)
    result["_plot"] = {"env": env, "threshold": threshold}
    return result


def format_text(r: Dict[str, Any]) -> str:
    lines = [f"Round {r['round_id']}", f"  folder: {r['round_dir']}",
             f"  audio: {r['duration_s']:.1f} s at {r['sample_rate']} Hz, {len(r['gaps'])} gap(s)",
             f"  mapping: {r['clock_method']} (slope: {r['slope_source']}), "
             f"latency correction applied: {r['latency_correction_s']} s",
             f"  browser-reported latency: {json.dumps(r['reported_latency'])}"]
    if "error" in r:
        lines.append(f"  CANNOT MEASURE: {r['error']}")
        return "\n".join(lines)
    if "warning" in r:
        lines.append(f"  WARNING: {r['warning']}")
    s = r["stored_estimate"]
    lines += [
        f"  clean key presses: {r['key_presses_considered']}, clicks found: {r['clicks_found']}",
        "",
        "  STORED ESTIMATE (est_sample_offset): click onset minus marker",
        f"    offset: median {s['median_ms']:+.2f} ms, IQR {s['iqr_ms']:.2f} ms, "
        f"5th-95th percentile {s['p05_ms']:+.2f} to {s['p95_ms']:+.2f} ms",
        f"    first quarter of the round: {s['first_quarter_median_ms']:+.2f} ms   "
        f"last quarter: {s['last_quarter_median_ms']:+.2f} ms",
        f"    drift:  {s['drift_over_round_ms']:+.2f} ms over {s['span_s']:.1f} s "
        f"({s['drift_ppm']:+.0f} ppm)",
    ]
    if r.get("inserted_silence"):
        lines.append("    inserted silence (capture underrun): " + ", ".join(
            f"{x['ms']:.1f} ms at {x['time_s']:.2f} s" for x in r["inserted_silence"]))
        lines.append("    offset stretch by stretch: " + "; ".join(
            f"{x['from_s']:.1f}-{x['to_s']:.1f} s: {x['median_ms']:+.1f} ms (n={x['n']})" for x in r["stretches"]))
    else:
        lines.append("    inserted silence (capture underrun): none")
    lines += [
        "",
        "  OTHER MAPPINGS, recomputed from the stored raw data (comparison only)",
    ]
    for name, v in r["variants"].items():
        if not v.get("n"):
            continue
        extra = ""
        if v.get("max_difference_from_stored_samples") is not None:
            extra = f"   [max difference from stored: {v['max_difference_from_stored_samples']:.0f} samples]"
        lines.append(f"    {v['label']}:")
        lines.append(f"      offset median {v['median_ms']:+.2f} ms, IQR {v['iqr_ms']:.2f} ms, "
                     f"drift {v['drift_over_round_ms']:+.2f} ms ({v['drift_ppm']:+.0f} ppm){extra}")
    if "key_releases" in r:
        k = r["key_releases"]
        lines.append(f"  KEY RELEASES: offset median {k['median_ms']:+.2f} ms, IQR {k['iqr_ms']:.2f} ms (n={k['n']})")
    return "\n".join(lines)


# ------------------------------------------------------------------- report --

CSS = """
.viz-root { color-scheme: light; --surface-1:#ffffff; --page:#f9f9f9; --text-primary:#191919;
  --text-secondary:#666666; --grid:#e7e7e7; --axis:#c2c2c2; --border:rgba(11,11,11,0.10);
  --series-1:#257de0; --series-2:#f47230; --series-3:#00b894; }
@media (prefers-color-scheme: dark) { :root:where(:not([data-theme="light"])) .viz-root {
  color-scheme: dark; --surface-1:#191919; --page:#0b0b0b; --text-primary:#efefef;
  --text-secondary:#9c9c9c; --grid:#303030; --axis:#474747; --border:rgba(255,255,255,0.10);
  --series-1:#338ced; --series-2:#e76624; --series-3:#00a888; } }
:root[data-theme="dark"] .viz-root { color-scheme: dark; --surface-1:#191919; --page:#0b0b0b;
  --text-primary:#efefef; --text-secondary:#9c9c9c; --grid:#303030; --axis:#474747;
  --border:rgba(255,255,255,0.10); --series-1:#338ced; --series-2:#e76624; --series-3:#00a888; }
html, body { margin:0; }
.viz-root { background:var(--page); color:var(--text-primary); min-height:100vh; padding:24px;
  font-family:system-ui,-apple-system,"Segoe UI",sans-serif; line-height:1.45; box-sizing:border-box; }
.wrap { max-width:960px; margin:0 auto; }
h1 { font-size:22px; margin:0 0 4px; } h2 { font-size:16px; margin:0 0 2px; }
.sub { color:var(--text-secondary); font-size:13px; margin:0 0 12px; }
.card { background:var(--surface-1); border:1px solid var(--border); border-radius:10px;
  padding:16px 18px; margin:0 0 16px; }
.tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin:0 0 16px; }
.tile { background:var(--surface-1); border:1px solid var(--border); border-radius:10px; padding:12px 14px; }
.tile .label { color:var(--text-secondary); font-size:13px; }
.tile .value { font-size:26px; font-weight:600; }
.tile .note { color:var(--text-secondary); font-size:12px; }
.legend { display:flex; flex-wrap:wrap; gap:6px 18px; font-size:13px; color:var(--text-secondary); margin:6px 0 4px; }
.legend span { display:inline-flex; align-items:center; gap:6px; }
svg { display:block; width:100%; height:auto; }
svg text { fill:var(--text-secondary); font-size:12px; font-variant-numeric:tabular-nums; }
.grid { stroke:var(--grid); stroke-width:1; } .axis { stroke:var(--axis); stroke-width:1; }
.s1-line { stroke:var(--series-1); stroke-width:2; fill:none; stroke-linejoin:round; stroke-linecap:round; }
.s1-area { fill:var(--series-1); fill-opacity:0.10; stroke:none; }
.s1-dot { fill:var(--series-1); stroke:var(--surface-1); stroke-width:2; }
.s2-tick { stroke:var(--series-2); stroke-width:2; stroke-linecap:round; }
.s3-dot { fill:var(--series-3); stroke:var(--surface-1); stroke-width:2; }
.hit { fill:transparent; stroke:none; cursor:default; }
table { border-collapse:collapse; width:100%; font-size:13px; font-variant-numeric:tabular-nums; }
th, td { text-align:left; padding:4px 10px; border-bottom:1px solid var(--grid); }
th { color:var(--text-secondary); font-weight:500; }
details summary { cursor:pointer; color:var(--text-secondary); font-size:13px; }
#tip { position:fixed; pointer-events:none; background:var(--text-primary); color:var(--surface-1);
  padding:6px 9px; border-radius:6px; font-size:12px; white-space:pre; display:none; z-index:10; }
"""

TOOLTIP_JS = """
const tip = document.getElementById('tip');
document.addEventListener('mousemove', (e) => {
  const el = e.target.closest('[data-tip]');
  if (!el) { tip.style.display = 'none'; return; }
  tip.textContent = el.dataset.tip;
  tip.style.display = 'block';
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = Math.min(window.innerWidth - w - 8, e.clientX + 14) + 'px';
  tip.style.top = Math.max(8, e.clientY - h - 12) + 'px';
});
"""


def _nice_ticks(lo: float, hi: float, target: int = 5) -> List[float]:
    if hi <= lo:
        hi = lo + 1.0
    raw = (hi - lo) / target
    mag = 10 ** np.floor(np.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    first = np.ceil(lo / step) * step
    return [float(v) for v in np.arange(first, hi + step * 1e-6, step)]


def _fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".") if abs(v) < 100 else f"{v:.0f}"


class Plot:
    W, H, L, R, T, B = 920, 280, 56, 16, 12, 38

    def __init__(self, x0: float, x1: float, y0: float, y1: float):
        self.x0, self.x1, self.y0, self.y1 = x0, x1, y0, y1
        self.parts: List[str] = []

    def x(self, v: float) -> float:
        return self.L + (v - self.x0) / (self.x1 - self.x0) * (self.W - self.L - self.R)

    def y(self, v: float) -> float:
        return self.H - self.B - (v - self.y0) / (self.y1 - self.y0) * (self.H - self.T - self.B)

    def axes(self, x_title: str, y_title: str) -> None:
        for v in _nice_ticks(self.y0, self.y1):
            y = self.y(v)
            self.parts.append(f'<line class="grid" x1="{self.L}" x2="{self.W - self.R}" y1="{y:.1f}" y2="{y:.1f}"/>')
            self.parts.append(f'<text x="{self.L - 8}" y="{y + 4:.1f}" text-anchor="end">{_fmt(v)}</text>')
        base = self.H - self.B
        self.parts.append(f'<line class="axis" x1="{self.L}" x2="{self.W - self.R}" y1="{base}" y2="{base}"/>')
        for v in _nice_ticks(self.x0, self.x1, 8):
            x = self.x(v)
            self.parts.append(f'<text x="{x:.1f}" y="{base + 16}" text-anchor="middle">{_fmt(v)}</text>')
        self.parts.append(f'<text x="{(self.L + self.W - self.R) / 2:.0f}" y="{self.H - 4}" text-anchor="middle">{html.escape(x_title)}</text>')
        self.parts.append(f'<text transform="translate(13 {(self.T + base) / 2:.0f}) rotate(-90)" text-anchor="middle">{html.escape(y_title)}</text>')

    def svg(self, label: str) -> str:
        return (f'<svg viewBox="0 0 {self.W} {self.H}" role="img" aria-label="{html.escape(label)}">'
                + "".join(self.parts) + "</svg>")


def _offset_chart(r: Dict[str, Any]) -> str:
    rate = r["sample_rate"]
    pts = [(k["onset_sample"] / rate, k["offset_ms"], k) for k in r["per_key"] if k["offset_ms"] is not None]
    xs = np.array([p[0] for p in pts])
    ys = np.array([p[1] for p in pts])
    pad = max(1.0, (ys.max() - ys.min()) * 0.15)
    p = Plot(0.0, r["duration_s"], float(ys.min() - pad), float(ys.max() + pad))
    p.axes("Time in the recording (s)", "Offset (ms)")
    s = r["stored_estimate"]
    fx0, fx1 = float(xs.min()), float(xs.max())
    fy = lambda t: s["fit_intercept_ms"] + s["drift_ms_per_s"] * t   # noqa: E731
    p.parts.append(f'<line class="s1-line" x1="{p.x(fx0):.1f}" y1="{p.y(fy(fx0)):.1f}" '
                   f'x2="{p.x(fx1):.1f}" y2="{p.y(fy(fx1)):.1f}"/>')
    for t, off, k in pts:
        tipt = html.escape(f"key {k['key']!r} ({k['code']}), seq {k['seq']}\n"
                           f"at {t:.3f} s\noffset {off:+.2f} ms")
        cx, cy = p.x(t), p.y(off)
        p.parts.append(f'<circle class="s1-dot" cx="{cx:.1f}" cy="{cy:.1f}" r="4"/>'
                       f'<circle class="hit" cx="{cx:.1f}" cy="{cy:.1f}" r="10" data-tip="{tipt}"/>')
    # one direct label: the fitted value at the end of the line
    p.parts.append(f'<text x="{p.W - p.R - 4}" y="{p.T + 10}" text-anchor="end">'
                   f'fit: {fy(fx0):+.1f} ms at the first key, {fy(fx1):+.1f} ms at the last</text>')
    return p.svg("Offset between click onset and key-down marker for every key press, over time")


def _zoom_chart(r: Dict[str, Any], t0: float, t1: float, label: str) -> str:
    rate = r["sample_rate"]
    env = r["_plot"]["env"]
    a, b = max(0, int(t0 * rate)), min(len(env), int(t1 * rate))
    seg = env[a:b]
    bins = 900
    step = max(1, len(seg) // bins)
    n = len(seg) // step
    reduced = seg[: n * step].reshape(n, step).max(axis=1)
    top = float(reduced.max()) * 1.12 + 1e-9
    p = Plot(t0, t1, 0.0, top)
    p.axes("Time in the recording (s)", "Level above 1 kHz")
    xs = [p.x(t0 + (i + 0.5) * step / rate) for i in range(n)]
    ys = [p.y(float(v)) for v in reduced]
    base = p.y(0.0)
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    p.parts.append(f'<polygon class="s1-area" points="{xs[0]:.1f},{base:.1f} {line} {xs[-1]:.1f},{base:.1f}"/>')
    p.parts.append(f'<polyline class="s1-line" points="{line}"/>')
    for k in r["per_key"]:
        tm = k["marker_sample"] / rate
        if not (t0 <= tm <= t1):
            continue
        x = p.x(tm)
        tipt = f"key {k['key']!r} ({k['code']}), seq {k['seq']}\nestimated key-down at {tm:.4f} s"
        if k["offset_ms"] is not None:
            tipt += f"\nclick onset {k['offset_ms']:+.2f} ms later"
        p.parts.append(f'<line class="s2-tick" x1="{x:.1f}" x2="{x:.1f}" y1="{p.T + 4}" y2="{base:.1f}"/>'
                       f'<rect class="hit" x="{x - 6:.1f}" y="{p.T}" width="12" height="{base - p.T:.1f}" '
                       f'data-tip="{html.escape(tipt)}"/>')
    for k in r["per_key"]:
        if k["onset_sample"] is None:
            continue
        to = k["onset_sample"] / rate
        if not (t0 <= to <= t1):
            continue
        lo = max(a, k["onset_sample"])
        hi = min(b, lo + int(rate * 0.01))
        peak = float(env[lo:hi].max()) if hi > lo else 0.0
        tipt = html.escape(f"key {k['key']!r}: click onset at {to:.4f} s\n{k['offset_ms']:+.2f} ms after its marker")
        cx, cy = p.x(to), p.y(peak)
        p.parts.append(f'<circle class="s3-dot" cx="{cx:.1f}" cy="{cy:.1f}" r="4"/>'
                       f'<circle class="hit" cx="{cx:.1f}" cy="{cy:.1f}" r="10" data-tip="{tipt}"/>')
    return p.svg(label)


ZOOM_LEGEND = (
    '<div class="legend">'
    '<span><svg width="22" height="10" style="width:22px"><line class="s1-line" x1="1" x2="21" y1="5" y2="5"/></svg>'
    'Recording level above 1 kHz</span>'
    '<span><svg width="10" height="14" style="width:10px"><line class="s2-tick" x1="5" x2="5" y1="1" y2="13"/></svg>'
    'Estimated key-down position (marker)</span>'
    '<span><svg width="12" height="12" style="width:12px"><circle class="s3-dot" cx="6" cy="6" r="4"/></svg>'
    'Detected click onset</span></div>')


def build_report(r: Dict[str, Any]) -> str:
    esc = html.escape
    head = (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>Sync check {esc(r["round_id"][:8])}</title><style>{CSS}</style></head>'
            f'<body><div class="viz-root"><div class="wrap">')
    body = [f'<h1>Marker-to-click alignment</h1>'
            f'<p class="sub">Round {esc(r["round_id"])} &middot; {r["duration_s"]:.1f} s at {r["sample_rate"]} Hz '
            f'&middot; mapping {esc(r["clock_method"])}, latency correction applied: {r["latency_correction_s"]} s</p>']
    if "error" in r:
        body.append(f'<div class="card"><h2>Cannot measure</h2><p>{esc(r["error"])}</p></div>')
        return head + "".join(body) + "</div></div></body></html>"
    s = r["stored_estimate"]
    tiles = [
        ("Median offset", f"{s['median_ms']:+.1f} ms", "click onset minus marker"),
        ("Spread (IQR)", f"{s['iqr_ms']:.1f} ms", f"5th to 95th: {s['p05_ms']:+.1f} to {s['p95_ms']:+.1f} ms"),
        ("Drift over the round", f"{s['drift_over_round_ms']:+.2f} ms", f"{s['drift_ppm']:+.0f} ppm over {s['span_s']:.1f} s"),
        ("Clicks measured", f"{s['n']}", f"of {r['key_presses_considered']} clean key presses"),
    ]
    body.append('<div class="tiles">' + "".join(
        f'<div class="tile"><div class="label">{esc(a)}</div><div class="value">{esc(b)}</div>'
        f'<div class="note">{esc(c)}</div></div>' for a, b, c in tiles) + "</div>")
    if "warning" in r:
        body.append(f'<div class="card"><strong>Caution:</strong> {esc(r["warning"])}</div>')

    body.append('<div class="card"><h2>Offset of every key press, with the fitted drift line</h2>'
                '<p class="sub">Each dot is one key press: how many milliseconds after its marker the click '
                'starts in the recording. A flat line means no drift.</p>'
                '<div class="legend"><span><svg width="12" height="12" style="width:12px">'
                '<circle class="s1-dot" cx="6" cy="6" r="4"/></svg>Key press</span>'
                '<span><svg width="22" height="10" style="width:22px"><line class="s1-line" x1="1" x2="21" y1="5" y2="5"/></svg>'
                'Robust linear fit</span></div>' + _offset_chart(r) + "</div>")

    found = [k for k in r["per_key"] if k["onset_sample"] is not None]
    rate = r["sample_rate"]
    first_t = found[0]["marker_sample"] / rate
    last_t = found[-1]["onset_sample"] / rate
    win = min(2.5, max(0.6, (last_t - first_t) / 2))
    start0 = max(0.0, first_t - 0.2)
    end1 = min(r["duration_s"], last_t + 0.3)
    for title, t0, t1 in (("Beginning of the typing", start0, start0 + win),
                          ("End of the typing", max(0.0, end1 - win), end1)):
        body.append(f'<div class="card"><h2>{title}</h2><p class="sub">Each marker should sit just before '
                    f'its click, by the same amount at both ends.</p>{ZOOM_LEGEND}'
                    + _zoom_chart(r, t0, t1, f"{title}: recording level with key-down markers and detected click onsets")
                    + "</div>")

    rows = []
    for name, v in [("stored", dict(r["stored_estimate"], label="Stored estimate (est_sample_offset)"))] + list(r["variants"].items()):
        if not v.get("n"):
            continue
        rows.append(f'<tr><td>{esc(v["label"])}</td><td>{v["median_ms"]:+.2f}</td><td>{v["iqr_ms"]:.2f}</td>'
                    f'<td>{v["drift_over_round_ms"]:+.2f}</td><td>{v["drift_ppm"]:+.0f}</td></tr>')
    if r.get("inserted_silence"):
        where = ", ".join(f"{x['ms']:.1f} ms at {x['time_s']:.2f} s" for x in r["inserted_silence"])
        parts = "; ".join(f"{x['from_s']:.1f} to {x['to_s']:.1f} s: {x['median_ms']:+.1f} ms ({x['n']} keys)"
                          for x in r["stretches"])
        silence_note = (f'<p class="sub" style="margin-top:10px">Inserted silence (the microphone pipeline ran dry): '
                        f'{esc(where)}. Audio after each one is later in the file by its length. '
                        f'Median offset between them: {esc(parts)}.</p>')
    else:
        silence_note = '<p class="sub" style="margin-top:10px">No inserted silence found in this recording.</p>'
    lat = r["reported_latency"] or {}
    lat_text = ", ".join(f"{k.replace('_s', '').replace('_', ' ')}: "
                         + ("not reported" if v is None else f"{v * 1000:.1f} ms") for k, v in lat.items())
    body.append('<div class="card"><h2>Other mappings, recomputed from the stored raw data</h2>'
                '<p class="sub">Comparison only. Nothing is corrected in the stored round.</p>'
                '<table><tr><th>Mapping</th><th>Median offset (ms)</th><th>IQR (ms)</th>'
                '<th>Drift over round (ms)</th><th>Drift (ppm)</th></tr>' + "".join(rows) + "</table>"
                f'<p class="sub" style="margin-top:10px">Browser-reported latencies: {esc(lat_text)}</p>'
                + silence_note + '</div>')

    key_rows = "".join(
        f'<tr><td>{k["seq"]}</td><td>{esc(repr(k["key"]))}</td><td>{esc(k["code"])}</td>'
        f'<td>{k["marker_sample"]}</td><td>{"" if k["onset_sample"] is None else k["onset_sample"]}</td>'
        f'<td>{"no click found" if k["offset_ms"] is None else format(k["offset_ms"], "+.2f")}</td></tr>'
        for k in r["per_key"])
    body.append('<div class="card"><details><summary>Table of every key press</summary>'
                '<table><tr><th>Seq</th><th>Key</th><th>Code</th><th>Marker (sample)</th>'
                '<th>Click onset (sample)</th><th>Offset (ms)</th></tr>' + key_rows + "</table></details></div>")
    return (head + "".join(body) + '</div><div id="tip"></div></div>'
            f"<script>{TOOLTIP_JS}</script></body></html>")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("round_dir", nargs="?", type=Path)
    ap.add_argument("--data-dir", type=Path, default=ROOT / "data")
    ap.add_argument("--latest", action="store_true", help="use the most recently stored round")
    ap.add_argument("--out", type=Path, help="write an HTML report here")
    ap.add_argument("--json", action="store_true", help="print the numbers as JSON")
    ap.add_argument("--keyup", action="store_true", help="also measure key releases")
    args = ap.parse_args()

    round_dir = args.round_dir or (latest_round(args.data_dir) if args.latest else None)
    if round_dir is None:
        ap.error("give a round folder, or --latest")
    result = analyse(round_dir, include_keyup=args.keyup)
    if args.out and "_plot" in result or args.out and "error" in result:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(build_report(result), encoding="utf-8")
    printable = {k: v for k, v in result.items() if k != "_plot"}
    if args.json:
        print(json.dumps(printable, indent=2))
    else:
        print(format_text(printable))
        if args.out:
            print(f"\n  report: {args.out}")
    return 1 if "error" in result else 0


if __name__ == "__main__":
    sys.exit(main())
