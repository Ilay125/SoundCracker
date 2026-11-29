"""Builders for synthetic rounds used by the backend tests."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import struct
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

INVITE = "test-invite-code"
PARTICIPANT = "P-ABCDEFGH23"
FLOAT_GUID = bytes.fromhex("0300000000001000800000aa00389b71")


def chunk(cid: bytes, body: bytes) -> bytes:
    return cid + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) % 2 else b"")


def make_wav(samples: Sequence[float], rate: int = 48000, *, channels: int = 1,
             extensible: bool = False, fact: bool = True, extra_before_data: bytes = b"",
             format_tag: int = 3, bits: int = 32) -> bytes:
    """A float WAV like the browser produces, with knobs to build broken ones."""
    data = struct.pack(f"<{len(samples)}f", *samples)
    block = channels * bits // 8
    if extensible:
        fmt = struct.pack("<HHIIHH", 0xFFFE, channels, rate, rate * block, block, bits)
        fmt += struct.pack("<HHI", 22, bits, 0x4 if channels == 1 else 0x3) + FLOAT_GUID
    else:
        fmt = struct.pack("<HHIIHHH", format_tag, channels, rate, rate * block, block, bits, 0)
    body = b"WAVE" + chunk(b"fmt ", fmt)
    if fact:
        body += chunk(b"fact", struct.pack("<I", len(samples) // channels))
    body += extra_before_data + chunk(b"data", data)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def click_samples(n: int = 4800, rate: int = 48000) -> List[float]:
    out = [0.001 * math.sin(i * 0.37) for i in range(n)]
    for start in (n // 4, n // 2):
        for i in range(60):
            if start + i < n:
                out[start + i] += 0.4 * math.exp(-i / 12.0) * (1 if i % 2 else -1)
    return out


def key_event(seq: int, type_: str, code: str, key: str, t_ms: float, sample: int, *,
              classification: str, expected: Optional[str], pos: int, effect: str = "none",
              shift: bool = False, reason: Optional[str] = None, flags: Optional[List[str]] = None,
              paired: Optional[int] = None, location: int = 0) -> Dict[str, Any]:
    return {
        "seq": seq, "type": type_, "event_time_ms": t_ms, "handler_time_ms": t_ms + 0.4,
        "handler_context_time_s": 1.0 + t_ms / 1000.0, "est_sample_offset": sample,
        "code": code, "key": key, "location": location, "repeat": False,
        "modifiers": {"shift": shift, "ctrl": False, "alt": False, "meta": False,
                      "caps_lock": False, "num_lock": False, "alt_graph": False},
        "is_composing": False, "phase": "typing", "expected_char": expected, "passage_pos": pos,
        "error_buffer_len": 0, "classification": classification, "rejection_reason": reason,
        "effect": effect, "flags": flags or [], "paired_seq": paired,
    }


def make_round(*, round_id: Optional[str] = None, participant_id: str = PARTICIPANT,
               session_id: Optional[str] = None, text: str = "Hi", n_samples: int = 4800,
               rate: int = 48000, hardware: Optional[Dict[str, Any]] = None,
               status: str = "completed") -> Tuple[Dict[str, Any], Dict[str, Any], bytes]:
    """Return (metadata, events, wav_bytes) for a small valid round typing `text` = 'Hi'."""
    round_id = round_id or str(uuid.uuid4())
    session_id = session_id or str(uuid.uuid4())
    wav = make_wav(click_samples(n_samples, rate), rate)
    start_frame = 96000

    events = {
        "schema_version": 1,
        "round_id": round_id,
        "key_events": [
            key_event(2, "keydown", "ShiftLeft", "Shift", 1000.0, 1000, classification="modifier",
                      expected="H", pos=0, shift=True, paired=5, location=1),
            key_event(3, "keydown", "KeyH", "H", 1020.0, 1200, classification="match",
                      expected="H", pos=0, effect="advance", shift=True, paired=4),
            key_event(4, "keyup", "KeyH", "H", 1040.0, 1700, classification="release",
                      expected="i", pos=1, shift=True, paired=3),
            key_event(5, "keyup", "ShiftLeft", "Shift", 1045.0, 1900, classification="release",
                      expected="i", pos=1, paired=2, location=1),
            key_event(6, "keydown", "KeyI", "i", 1060.0, 2400, classification="match",
                      expected="i", pos=1, effect="advance", paired=7),
            key_event(7, "keyup", "KeyI", "i", 1075.0, 3000, classification="release",
                      expected=None, pos=2, paired=6),
        ],
        "timeline": [
            {"seq": 0, "type": "round_start", "time_ms": 990.0, "time_source": "performance.now",
             "est_sample_offset": -10, "detail": {"round_index": 0}},
            {"seq": 1, "type": "recording_start", "time_ms": 991.0, "time_source": "clock_mapping",
             "est_sample_offset": 0, "detail": {"context_frame": start_frame}},
            {"seq": 8, "type": "round_end", "time_ms": 1090.0, "time_source": "performance.now",
             "est_sample_offset": 4700, "detail": {"status": status}},
            {"seq": 9, "type": "recording_end", "time_ms": 1091.0, "time_source": "clock_mapping",
             "est_sample_offset": n_samples, "detail": None},
        ],
        "flagged_intervals": [],
    }
    metadata = {
        "schema_version": 1,
        "app_version": "0.1.0",
        "participant_id": participant_id,
        "session_id": session_id,
        "round_id": round_id,
        "round_index": 0,
        "status": status,
        "interruption_reason": "focus_lost" if status == "interrupted" else None,
        "retry_of": None,
        "passage": {"id": "p0001", "kind": "story", "text": text, "bank_version": "test",
                    "charset_id": "us-en-v1"},
        "hardware": hardware or {
            "form_skipped": True, "keyboard_type": None, "brand": None, "line": None,
            "variant": None, "product_free_text": None, "layout": None,
            "microphone_type": None, "product_bank_version": "test", "browser_layout_probe": None,
        },
        "client": {"user_agent": "pytest", "platform": "test", "language": "en"},
        "timing": {
            "clock": "performance.now", "performance_time_origin_ms": 1.7e12,
            "wall_clock_start_iso": "2026-11-29T10:00:00.000Z",
            "event_time_source": "event.timeStamp", "round_start_ms": 990.0,
            "recording_start_ms": 991.0, "typing_enabled_ms": 995.0,
            "passage_completed_ms": 1060.0, "recording_end_ms": 1091.0, "round_end_ms": 1090.0,
        },
        "audio": {
            "container": "wav", "encoding": "pcm_f32le", "sample_rate": rate, "channels": 1,
            "num_samples": n_samples, "duration_s": n_samples / rate,
            "sha256": hashlib.sha256(wav).hexdigest(), "mono_method": "channel_0",
            "source_channels_observed": 1, "lead_in_ms": 1500, "tail_ms": 1000,
            "requested_constraints": {"echoCancellation": False, "noiseSuppression": False,
                                      "autoGainControl": False, "channelCount": 1},
            "track_settings": {"echoCancellation": False, "sampleRate": rate},
            "context": {"sample_rate": rate, "base_latency_s": 0.01, "output_latency_s": 0.02,
                        "state": "running"},
            "recording_start_frame": start_frame,
            "recording_end_frame": start_frame + n_samples,
            "segments": [{"file_start": 0, "context_frame_start": start_frame, "length": n_samples}],
            "gaps": [],
            "silent_runs": [],
        },
        "clock": {
            "method": "context_clock_envelope_v2", "description": "test", "latency_correction_s": 0,
            "fit": {"t_ref_ms": 1040.0, "frames_at_t_ref": 98000.0, "frames_per_ms": 48.0,
                    "nominal_frames_per_ms": 48.0, "fitted_frames_per_ms": None,
                    "slope_source": "nominal", "n_anchors": 3, "envelope_quantile": 0.95,
                    "residual_rms_ms": 1.0, "residual_min_ms": -3.0, "residual_max_ms": 0.2,
                    "steps": [], "reference_start_ms": 991.0, "reference_end_ms": 1091.0},
            "anchor_columns": ["perf_now_ms", "context_time_s", "output_context_time_s",
                               "output_performance_time_ms"],
            "anchors": [[991.0, 2.0, 1.98, 990.0], [1040.0, 2.049, None, None],
                        [1091.0, 2.1, 2.08, 1090.0]],
            "reported_latency": {"base_latency_s": 0.01, "output_latency_s": 0.02,
                                 "track_latency_s": None},
        },
        "quality": {"warnings": [], "metrics": {"peak": 0.4}, "detector_versions": {"level": "level_v1"}},
        "stats": {
            "passage_length": len(text), "chars_completed": len(text) if status == "completed" else 1,
            "typing_duration_ms": 40.0, "n_keydown": 3, "n_keyup": 3, "n_match": 2, "n_typo": 0,
            "n_edit": 0, "n_rejected": 0, "n_flagged_intervals": 0, "wpm": 60.0, "accuracy": 1.0,
        },
    }
    return metadata, events, wav


def as_files(metadata: Dict[str, Any], events: Dict[str, Any], wav: bytes) -> Dict[str, Any]:
    return {
        "metadata": ("metadata.json", json.dumps(metadata).encode(), "application/json"),
        "events": ("events.json", json.dumps(events).encode(), "application/json"),
        "audio": ("audio.wav", wav, "audio/wav"),
    }


def with_audio(metadata: Dict[str, Any], wav: bytes, *, n_samples: Optional[int] = None) -> Dict[str, Any]:
    """Copy of metadata whose checksum (and optionally length) matches another wav."""
    m = copy.deepcopy(metadata)
    m["audio"]["sha256"] = hashlib.sha256(wav).hexdigest()
    if n_samples is not None:
        a = m["audio"]
        a["num_samples"] = n_samples
        a["duration_s"] = n_samples / a["sample_rate"]
        a["recording_end_frame"] = a["recording_start_frame"] + n_samples
        a["segments"] = [{"file_start": 0, "context_frame_start": a["recording_start_frame"],
                          "length": n_samples}]
    return m
