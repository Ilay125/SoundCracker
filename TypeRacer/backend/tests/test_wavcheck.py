"""The float-WAV validator (stdlib only; the project targets Python 3.14)."""

from __future__ import annotations

import struct
import sys

import pytest

from helpers import chunk, click_samples, make_wav
from typeracer_backend.wavcheck import WavError, inspect_wav, read_float_samples


def write(tmp_path, data, name="a.wav"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_plain_ieee_float_wav(tmp_path):
    samples = click_samples(4800)
    info = inspect_wav(write(tmp_path, make_wav(samples, 44100)))
    assert (info.format_tag, info.container_format_tag) == (3, 3)
    assert (info.channels, info.sample_rate, info.bits_per_sample) == (1, 44100, 32)
    assert info.num_frames == 4800 and info.fact_frames == 4800
    assert info.peak == pytest.approx(max(abs(s) for s in samples), rel=1e-6)


def test_extensible_float_wav(tmp_path):
    info = inspect_wav(write(tmp_path, make_wav([0.0, 0.5, -0.5], extensible=True)))
    assert info.container_format_tag == 0xFFFE and info.format_tag == 3 and info.num_frames == 3


def test_fact_chunk_is_optional_and_odd_chunks_are_padded(tmp_path):
    odd_list = chunk(b"LIST", b"INFOx")     # 5 bytes, needs a pad byte
    info = inspect_wav(write(tmp_path, make_wav([0.1] * 10, fact=False, extra_before_data=odd_list)))
    assert info.num_frames == 10 and info.fact_frames is None


def test_stdlib_wave_module_is_not_relied_on(tmp_path):
    """Documents why wavcheck exists: the stdlib reader refuses float WAVs."""
    import wave
    path = write(tmp_path, make_wav([0.0] * 10))
    with pytest.raises(wave.Error):
        wave.open(str(path), "rb")
    assert inspect_wav(path).num_frames == 10


@pytest.mark.parametrize("label,data,fragment", [
    ("not riff", b"hello world, definitely not audio", "RIFF"),
    ("truncated", make_wav([0.1] * 1000)[:-400], "RIFF size"),
    ("padded", make_wav([0.1] * 1000) + b"\x00" * 16, "RIFF size"),
    ("nan", make_wav([0.0, float("nan"), 0.0]), "NaN"),
    ("inf", make_wav([0.0, float("inf"), float("-inf")]), "NaN or infinite"),
    ("huge", make_wav([0.0, 1.0e6]), "outside"),
    ("stereo", make_wav([0.1] * 8, channels=2), "mono"),
    ("empty file", b"", "truncated"),
    ("empty data", make_wav([]), "empty"),
])
def test_bad_files_are_rejected(tmp_path, label, data, fragment):
    with pytest.raises(WavError) as exc:
        inspect_wav(write(tmp_path, data))
    assert fragment.lower() in str(exc.value).lower(), label


def test_integer_pcm_is_rejected(tmp_path):
    body = (b"WAVE" + chunk(b"fmt ", struct.pack("<HHIIHH", 1, 1, 48000, 96000, 2, 16))
            + chunk(b"data", b"\x00\x00" * 100))
    with pytest.raises(WavError, match="integer PCM"):
        inspect_wav(write(tmp_path, b"RIFF" + struct.pack("<I", len(body)) + body))


def test_64_bit_float_is_rejected(tmp_path):
    body = (b"WAVE" + chunk(b"fmt ", struct.pack("<HHIIHHH", 3, 1, 48000, 48000 * 8, 8, 64, 0))
            + chunk(b"data", struct.pack("<4d", 0.0, 0.1, 0.2, 0.3)))
    with pytest.raises(WavError, match="float width"):
        inspect_wav(write(tmp_path, b"RIFF" + struct.pack("<I", len(body)) + body))


def test_wrong_fact_count_and_wrong_block_align_are_rejected(tmp_path):
    good = bytearray(make_wav([0.1] * 100))
    fact_at = bytes(good).index(b"fact") + 8
    good[fact_at:fact_at + 4] = struct.pack("<I", 99)
    with pytest.raises(WavError, match="fact"):
        inspect_wav(write(tmp_path, bytes(good)))

    body = (b"WAVE" + chunk(b"fmt ", struct.pack("<HHIIHHH", 3, 1, 48000, 48000 * 4, 2, 32, 0))
            + chunk(b"data", b"\x00" * 400))
    with pytest.raises(WavError, match="block align"):
        inspect_wav(write(tmp_path, b"RIFF" + struct.pack("<I", len(body)) + body, "b.wav"))


def test_samples_survive_bit_exactly_and_scipy_agrees(tmp_path):
    samples = click_samples(2000) + [1.0, -1.0, 1e-7, 0.0]
    path = write(tmp_path, make_wav(samples, 48000))
    info, read = read_float_samples(path)
    packed = struct.unpack(f"<{len(samples)}f", struct.pack(f"<{len(samples)}f", *samples))
    assert list(read) == list(packed)

    wavfile = pytest.importorskip("scipy.io.wavfile")
    rate, data = wavfile.read(str(path))
    assert rate == 48000 and str(data.dtype) == "float32" and data.shape == (len(samples),)
    assert data.tolist() == list(packed)


def test_runs_on_supported_python():
    assert sys.version_info >= (3, 14)
