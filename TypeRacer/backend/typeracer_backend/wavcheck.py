"""Inspect 32-bit IEEE-float WAV files without the stdlib `wave` module.

The stdlib `wave` module only reads integer PCM (it raises on format tag 3),
so this is a small RIFF parser built on `struct`. It accepts:

  * WAVE_FORMAT_IEEE_FLOAT (tag 3), 32 bits per sample
  * WAVE_FORMAT_EXTENSIBLE (tag 0xFFFE) whose sub-format is IEEE float, 32 bits

Stdlib only.
"""

from __future__ import annotations

import math
import os
import struct
import sys
from array import array
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, BinaryIO, Dict, Optional, Union

WAVE_FORMAT_PCM = 0x0001
WAVE_FORMAT_IEEE_FLOAT = 0x0003
WAVE_FORMAT_EXTENSIBLE = 0xFFFE
# KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = {00000003-0000-0010-8000-00AA00389B71}
_SUBFORMAT_IEEE_FLOAT = bytes.fromhex("0300000000001000800000aa00389b71")

MIN_SAMPLE_RATE = 8000
MAX_SAMPLE_RATE = 192000
# Microphone samples are nominally within [-1, 1]. Anything far beyond that
# means the file is not what it claims to be.
MAX_ABS_SAMPLE = 64.0
_SCAN_CHUNK_BYTES = 1 << 20


class WavError(ValueError):
    """The file is not an acceptable float WAV."""


@dataclass
class WavInfo:
    container_format_tag: int   # tag in the fmt chunk (3 or 0xFFFE)
    format_tag: int             # effective sample format (always 3 here)
    channels: int
    sample_rate: int
    bits_per_sample: int
    block_align: int
    num_frames: int
    data_offset: int
    data_bytes: int
    fact_frames: Optional[int]
    file_bytes: int
    peak: Optional[float] = None        # max |sample|, set when scanned
    zero_samples: Optional[int] = None  # exact zeros, set when scanned

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _read_exact(fh: BinaryIO, n: int, what: str) -> bytes:
    data = fh.read(n)
    if len(data) != n:
        raise WavError(f"truncated file while reading {what}")
    return data


def _parse_fmt(body: bytes) -> Dict[str, int]:
    if len(body) < 16:
        raise WavError("fmt chunk shorter than 16 bytes")
    tag, channels, rate, byte_rate, block_align, bits = struct.unpack("<HHIIHH", body[:16])
    effective = tag
    if tag == WAVE_FORMAT_EXTENSIBLE:
        if len(body) < 40:
            raise WavError("extensible fmt chunk shorter than 40 bytes")
        cb_size, _valid_bits, _mask = struct.unpack("<HHI", body[16:24])
        if cb_size < 22:
            raise WavError("extensible fmt chunk has cbSize < 22")
        if body[24:40] != _SUBFORMAT_IEEE_FLOAT:
            raise WavError("extensible WAV sub-format is not IEEE float")
        effective = WAVE_FORMAT_IEEE_FLOAT
    if effective != WAVE_FORMAT_IEEE_FLOAT:
        name = "integer PCM" if effective == WAVE_FORMAT_PCM else f"format tag {tag:#06x}"
        raise WavError(f"unsupported encoding ({name}); expected 32-bit IEEE float")
    if bits != 32:
        raise WavError(f"unsupported float width ({bits} bits); expected 32")
    if channels < 1:
        raise WavError("channel count is zero")
    if not (MIN_SAMPLE_RATE <= rate <= MAX_SAMPLE_RATE):
        raise WavError(f"sample rate {rate} outside {MIN_SAMPLE_RATE}-{MAX_SAMPLE_RATE}")
    if block_align != channels * 4:
        raise WavError(f"block align {block_align} does not match {channels} channel(s) of float32")
    if byte_rate != rate * block_align:
        raise WavError("byte rate does not match sample rate and block align")
    return {"container_tag": tag, "tag": effective, "channels": channels, "rate": rate,
            "block_align": block_align, "bits": bits}


def inspect_wav_file(fh: BinaryIO, file_bytes: int, *, require_mono: bool = True,
                     scan: bool = True) -> WavInfo:
    """Parse and validate a float WAV from an open binary file positioned at 0."""
    head = _read_exact(fh, 12, "RIFF header")
    if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        raise WavError("not a RIFF/WAVE file")
    riff_size = struct.unpack("<I", head[4:8])[0]
    if riff_size + 8 != file_bytes:
        raise WavError(f"RIFF size field ({riff_size}) does not match file size ({file_bytes}); "
                       "the upload is truncated or padded")

    fmt: Optional[Dict[str, int]] = None
    fact_frames: Optional[int] = None
    data_offset: Optional[int] = None
    data_bytes = 0
    pos = 12
    while pos < file_bytes:
        if file_bytes - pos < 8:
            raise WavError("trailing bytes after the last chunk")
        fh.seek(pos)
        cid, size = struct.unpack("<4sI", _read_exact(fh, 8, "chunk header"))
        body_start = pos + 8
        if body_start + size > file_bytes:
            raise WavError(f"chunk {cid!r} extends past the end of the file")
        if cid == b"fmt ":
            if fmt is not None:
                raise WavError("more than one fmt chunk")
            fmt = _parse_fmt(_read_exact(fh, size, "fmt chunk"))
        elif cid == b"fact":
            if size >= 4:
                fact_frames = struct.unpack("<I", _read_exact(fh, 4, "fact chunk"))[0]
        elif cid == b"data":
            if data_offset is not None:
                raise WavError("more than one data chunk")
            if fmt is None:
                raise WavError("data chunk appears before the fmt chunk")
            data_offset, data_bytes = body_start, size
        pos = body_start + size + (size & 1)   # chunks are word-aligned

    if fmt is None:
        raise WavError("missing fmt chunk")
    if data_offset is None:
        raise WavError("missing data chunk")
    if data_bytes == 0:
        raise WavError("data chunk is empty")
    if data_bytes % fmt["block_align"]:
        raise WavError("data chunk size is not a whole number of frames")
    num_frames = data_bytes // fmt["block_align"]
    if fact_frames is not None and fact_frames != num_frames:
        raise WavError(f"fact chunk says {fact_frames} frames but the data chunk holds {num_frames}")
    if require_mono and fmt["channels"] != 1:
        raise WavError(f"expected mono audio, found {fmt['channels']} channels")

    info = WavInfo(
        container_format_tag=fmt["container_tag"], format_tag=fmt["tag"],
        channels=fmt["channels"], sample_rate=fmt["rate"], bits_per_sample=fmt["bits"],
        block_align=fmt["block_align"], num_frames=num_frames, data_offset=data_offset,
        data_bytes=data_bytes, fact_frames=fact_frames, file_bytes=file_bytes,
    )
    if scan:
        _scan_samples(fh, info)
    return info


def _scan_samples(fh: BinaryIO, info: WavInfo) -> None:
    """Check every sample is finite and sane; record peak and zero count."""
    fh.seek(info.data_offset)
    remaining = info.data_bytes
    peak = 0.0
    zeros = 0
    while remaining > 0:
        n = min(remaining, _SCAN_CHUNK_BYTES)
        n -= n % 4
        chunk = _read_exact(fh, n, "sample data")
        remaining -= n
        samples = array("f")
        samples.frombytes(chunk)
        if sys.byteorder == "big":
            samples.byteswap()
        # sum() is non-finite if and only if some sample is NaN or +-Inf
        # (float32 values summed as doubles cannot overflow).
        if not math.isfinite(sum(samples)):
            raise WavError("audio contains NaN or infinite samples")
        hi, lo = max(samples), min(samples)
        peak = max(peak, hi, -lo)
        zeros += samples.count(0.0)
    if peak > MAX_ABS_SAMPLE:
        raise WavError(f"sample magnitude {peak:.3g} is far outside the [-1, 1] range")
    info.peak = peak
    info.zero_samples = zeros


def inspect_wav(path: Union[str, Path], *, require_mono: bool = True, scan: bool = True) -> WavInfo:
    path = Path(path)
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        return inspect_wav_file(fh, size, require_mono=require_mono, scan=scan)


def read_float_samples(path: Union[str, Path]) -> "tuple[WavInfo, array]":
    """Return (info, samples) with samples as array('f'); for tools and tests."""
    info = inspect_wav(path, require_mono=False, scan=False)
    with open(path, "rb") as fh:
        fh.seek(info.data_offset)
        samples = array("f")
        samples.frombytes(fh.read(info.data_bytes))
    if sys.byteorder == "big":
        samples.byteswap()
    return info, samples
