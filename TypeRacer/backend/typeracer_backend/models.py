"""Data schema for one uploaded round (schema version 1).

These pydantic models are the single source of truth for the upload format:
the API validates against them and `python -m typeracer_backend schema`
exports them as JSON Schema into docs/schema/.

A round is three files:
    audio.wav       32-bit float mono WAV
    events.json     -> Events
    metadata.json   -> Metadata
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import SCHEMA_VERSION

PARTICIPANT_ID_PATTERN = r"^P-[2-9A-HJ-NP-Z]{10}$"
UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
TOKEN_PATTERN = r"^[A-Za-z0-9_.-]{1,120}$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"

REJECTION_REASONS = (
    "overlap", "numpad", "repeat", "modifier_combo", "both_shifts", "caps_lock",
    "unsupported_key", "unsupported_char", "composition", "not_active",
)

ParticipantId = Field(pattern=PARTICIPANT_ID_PATTERN)
Uuid = Field(pattern=UUID_PATTERN)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- metadata --

class Choice(Strict):
    """A selected option: the stable id from the product bank plus the label shown."""
    id: str = Field(pattern=TOKEN_PATTERN)
    label: str = Field(max_length=200)


class Hardware(Strict):
    """Optional, self-reported. All fields may be null when the form is skipped."""
    form_skipped: bool
    keyboard_type: Optional[Literal["external", "builtin", "unknown"]] = None
    brand: Optional[Choice] = Field(default=None, description="External brand or laptop manufacturer")
    line: Optional[Choice] = Field(default=None, description="Product line/model or laptop family")
    variant: Optional[Choice] = Field(default=None, description="Exact variant or laptop model")
    product_free_text: Optional[str] = Field(default=None, max_length=200)
    layout: Optional[Choice] = None
    microphone_type: Optional[Literal["builtin", "external", "unknown"]] = None
    product_bank_version: Optional[str] = Field(default=None, max_length=80)
    browser_layout_probe: Optional[Dict[str, str]] = Field(
        default=None,
        description="navigator.keyboard.getLayoutMap() for a few codes, when the browser offers it")


class Passage(Strict):
    id: str = Field(pattern=TOKEN_PATTERN)
    kind: Optional[str] = Field(default=None, max_length=40)
    text: str = Field(min_length=1, max_length=2000, description="Exact text shown to the participant")
    bank_version: Optional[str] = Field(default=None, max_length=80)
    charset_id: Optional[str] = Field(default=None, max_length=80)


class Client(Strict):
    user_agent: str = Field(max_length=600)
    platform: Optional[str] = Field(default=None, max_length=120)
    language: Optional[str] = Field(default=None, max_length=40)


class Timing(Strict):
    """All *_ms values are on the performance.now() timeline of the page."""
    clock: Literal["performance.now"]
    performance_time_origin_ms: float = Field(description="performance.timeOrigin (Unix ms)")
    wall_clock_start_iso: str = Field(max_length=40, description="Client wall clock at round start; informational")
    event_time_source: Literal["event.timeStamp", "handler"] = Field(
        description="Which raw timestamp est_sample_offset was computed from")
    round_start_ms: float
    recording_start_ms: Optional[float] = Field(description="Estimated from the clock mapping")
    typing_enabled_ms: Optional[float]
    passage_completed_ms: Optional[float]
    recording_end_ms: Optional[float] = Field(description="Estimated from the clock mapping")
    round_end_ms: float


class Segment(Strict):
    """A run of real captured samples. file_start is the 0-based sample index in audio.wav."""
    file_start: int = Field(ge=0)
    context_frame_start: int = Field(ge=0)
    length: int = Field(gt=0)


class Gap(Segment):
    """A run of frames the browser did not deliver; zero-filled in audio.wav at its true position."""
    reason: Literal["missing_frames", "no_input"]


class SilentRun(Strict):
    """A run of exactly-zero samples outside the known gaps: filler inserted by the capture
    pipeline when it ran dry. The frame counter does not jump, so audio after the run is
    later in the file, by the run's length, than it would otherwise have been."""
    file_start: int = Field(ge=0)
    length: int = Field(gt=0)


class AudioContextInfo(Strict):
    sample_rate: float
    base_latency_s: Optional[float] = None
    output_latency_s: Optional[float] = None
    state: Optional[str] = Field(default=None, max_length=20)


class Audio(Strict):
    container: Literal["wav"]
    encoding: Literal["pcm_f32le"]
    sample_rate: int = Field(ge=8000, le=192000)
    channels: Literal[1]
    num_samples: int = Field(gt=0)
    duration_s: float = Field(gt=0)
    sha256: Optional[str] = Field(default=None, pattern=SHA256_PATTERN)
    mono_method: str = Field(max_length=40)
    source_channels_observed: Optional[int] = None
    lead_in_ms: float
    tail_ms: float
    requested_constraints: Dict[str, Any]
    track_settings: Dict[str, Any] = Field(description="MediaStreamTrack.getSettings() without device identifiers")
    context: AudioContextInfo
    recording_start_frame: int = Field(ge=0, description="AudioContext frame of sample 0 of audio.wav")
    recording_end_frame: int = Field(ge=0, description="AudioContext frame just past the last sample")
    segments: List[Segment] = Field(max_length=10000)
    gaps: List[Gap] = Field(max_length=10000)
    silent_runs: List[SilentRun] = Field(max_length=10000)


class ClockStep(Strict):
    """A jump of the audio clock against the page clock during the round."""
    time_ms: float
    frames: float = Field(description="Size of the jump in frames; positive = audio clock moved ahead")


class ClockFit(Strict):
    """context_frame(t) = frames_at_t_ref + frames_per_ms * (t - t_ref_ms)."""
    t_ref_ms: float
    frames_at_t_ref: float
    frames_per_ms: float
    nominal_frames_per_ms: float
    fitted_frames_per_ms: Optional[float]
    slope_source: Literal["fit", "nominal"]
    n_anchors: int = Field(ge=1)
    envelope_quantile: float
    residual_rms_ms: float
    residual_min_ms: float
    residual_max_ms: float
    steps: List[ClockStep] = Field(max_length=1000, description="Audio-clock steps found; the line ignores them")
    reference_start_ms: float = Field(description="Start of the segment the line is anchored on")
    reference_end_ms: float


class Clock(Strict):
    """Everything needed to audit or recompute the event-time to sample mapping."""
    method: str = Field(max_length=60)
    description: str = Field(max_length=600)
    latency_correction_s: float = Field(description="Correction included in est_sample_offset; 0 = none")
    fit: ClockFit
    anchor_columns: List[str] = Field(max_length=8)
    anchors: List[List[Optional[float]]] = Field(max_length=60000)
    reported_latency: Dict[str, Optional[float]] = Field(
        description="Values the browser reported; stored for reference, not applied")


class QualityWarning(Strict):
    code: str = Field(max_length=40)
    message: str = Field(max_length=400)
    detail: Optional[Dict[str, Any]] = None


class Quality(Strict):
    warnings: List[QualityWarning] = Field(max_length=50)
    metrics: Dict[str, Any]
    detector_versions: Dict[str, str]


class Stats(Strict):
    passage_length: int = Field(ge=0)
    chars_completed: int = Field(ge=0)
    typing_duration_ms: Optional[float]
    n_keydown: int = Field(ge=0)
    n_keyup: int = Field(ge=0)
    n_match: int = Field(ge=0)
    n_typo: int = Field(ge=0)
    n_edit: int = Field(ge=0)
    n_rejected: int = Field(ge=0)
    n_flagged_intervals: int = Field(ge=0)
    wpm: Optional[float]
    accuracy: Optional[float]


class Metadata(Strict):
    schema_version: Literal[1]
    app_version: str = Field(max_length=40)
    participant_id: str = ParticipantId
    session_id: str = Uuid
    round_id: str = Uuid
    round_index: int = Field(ge=0, description="0-based count of rounds started in this session")
    status: Literal["completed", "interrupted"]
    interruption_reason: Optional[str] = Field(default=None, max_length=60)
    retry_of: Optional[str] = Field(default=None, pattern=UUID_PATTERN)
    passage: Passage
    hardware: Hardware
    client: Client
    timing: Timing
    audio: Audio
    clock: Clock
    quality: Quality
    stats: Stats


# ------------------------------------------------------------------ events --

class Modifiers(Strict):
    shift: bool
    ctrl: bool
    alt: bool
    meta: bool
    caps_lock: bool
    num_lock: bool
    alt_graph: bool


class KeyEvent(Strict):
    seq: int = Field(ge=0, description="Round-wide sequence number shared with the timeline")
    type: Literal["keydown", "keyup"]
    event_time_ms: float = Field(description="KeyboardEvent.timeStamp (raw)")
    handler_time_ms: float = Field(description="performance.now() inside the handler (raw)")
    handler_context_time_s: Optional[float] = Field(description="AudioContext.currentTime inside the handler (raw)")
    est_sample_offset: Optional[int] = Field(description="Estimated 0-based sample index in audio.wav")
    code: str = Field(max_length=40, description="Physical key, KeyboardEvent.code")
    key: str = Field(max_length=40, description="Produced character or key name, KeyboardEvent.key")
    location: int = Field(ge=0, le=3)
    repeat: bool
    modifiers: Modifiers
    is_composing: bool
    phase: Literal["lead_in", "typing", "tail"]
    expected_char: Optional[str] = Field(max_length=4, description="Target character when the event arrived")
    passage_pos: int = Field(ge=0, description="Index of expected_char in the passage when the event arrived")
    error_buffer_len: int = Field(ge=0, description="Uncorrected typos pending when the event arrived")
    classification: Literal["match", "typo", "edit", "modifier", "release", "rejected"]
    rejection_reason: Optional[Literal[REJECTION_REASONS]] = None  # type: ignore[valid-type]
    effect: Literal["advance", "error_added", "error_removed", "none"]
    flags: List[str] = Field(max_length=8)
    paired_seq: Optional[int] = Field(default=None, description="keyup: seq of its keydown; keydown: seq of its keyup")

    @model_validator(mode="after")
    def _reason_matches_classification(self) -> "KeyEvent":
        if (self.classification == "rejected") != (self.rejection_reason is not None):
            raise ValueError("rejection_reason must be set exactly when classification is 'rejected'")
        return self


class TimelineEvent(Strict):
    seq: int = Field(ge=0)
    type: str = Field(max_length=40)
    time_ms: float
    time_source: Literal["performance.now", "event.timeStamp", "clock_mapping"]
    est_sample_offset: Optional[int]
    detail: Optional[Dict[str, Any]] = None


class FlaggedInterval(Strict):
    """A stretch of the recording where a typing rule was broken (audio is kept)."""
    type: Literal["overlap"]
    start_seq: int = Field(ge=0)
    end_seq: int = Field(ge=0)
    start_time_ms: float
    end_time_ms: float
    start_sample: Optional[int]
    end_sample: Optional[int]
    codes: List[str] = Field(max_length=32)
    key_event_seqs: List[int] = Field(max_length=2000)
    closed_by: Literal["release", "round_end"]


class Events(Strict):
    schema_version: Literal[1]
    round_id: str = Uuid
    key_events: List[KeyEvent] = Field(max_length=50000)
    timeline: List[TimelineEvent] = Field(max_length=5000)
    flagged_intervals: List[FlaggedInterval] = Field(max_length=5000)

    @model_validator(mode="after")
    def _sequences_increase(self) -> "Events":
        for name in ("key_events", "timeline"):
            last = -1
            for ev in getattr(self, name):
                if ev.seq <= last:
                    raise ValueError(f"{name}: seq must be strictly increasing (saw {ev.seq} after {last})")
                last = ev.seq
        return self


# -------------------------------------------------------- cross validation --

def cross_validate(meta: Metadata, events: Events, *, wav_sample_rate: Optional[int] = None,
                   wav_num_frames: Optional[int] = None, wav_channels: Optional[int] = None,
                   max_round_seconds: float = 600.0) -> List[str]:
    """Checks that span the three files. Returns a list of problems."""
    problems: List[str] = []
    a = meta.audio

    if events.round_id != meta.round_id:
        problems.append("events.round_id differs from metadata.round_id")
    if meta.schema_version != SCHEMA_VERSION or events.schema_version != SCHEMA_VERSION:
        problems.append("unsupported schema_version")

    if wav_sample_rate is not None and wav_sample_rate != a.sample_rate:
        problems.append(f"audio sample rate {wav_sample_rate} differs from metadata ({a.sample_rate})")
    if wav_num_frames is not None and wav_num_frames != a.num_samples:
        problems.append(f"audio has {wav_num_frames} samples but metadata says {a.num_samples}")
    if wav_channels is not None and wav_channels != 1:
        problems.append("audio is not mono")
    if a.num_samples / a.sample_rate > max_round_seconds:
        problems.append(f"round longer than {max_round_seconds:.0f} s")
    if a.recording_end_frame - a.recording_start_frame != a.num_samples:
        problems.append("recording_end_frame - recording_start_frame differs from num_samples")

    # segments + gaps must tile [0, num_samples) exactly and stay frame-linear
    pieces = sorted([("segment", s) for s in a.segments] + [("gap", g) for g in a.gaps],
                    key=lambda kv: kv[1].file_start)
    cursor = 0
    for kind, piece in pieces:
        if piece.file_start != cursor:
            problems.append(f"audio {kind} at file sample {piece.file_start} leaves a hole or overlaps "
                            f"(expected {cursor})")
            break
        if piece.context_frame_start - piece.file_start != a.recording_start_frame:
            problems.append(f"audio {kind} at file sample {piece.file_start} is not frame-linear")
            break
        cursor += piece.length
    else:
        if cursor != a.num_samples:
            problems.append(f"segments and gaps cover {cursor} samples, expected {a.num_samples}")

    for run in a.silent_runs:
        if run.file_start + run.length > a.num_samples:
            problems.append(f"silent run at file sample {run.file_start} extends past the recording")
            break

    slack = a.sample_rate  # estimates may fall up to 1 s outside the file
    lo, hi = -slack, a.num_samples + slack
    for ev in events.key_events:
        if ev.est_sample_offset is not None and not (lo <= ev.est_sample_offset <= hi):
            problems.append(f"key event seq {ev.seq}: est_sample_offset {ev.est_sample_offset} "
                            "is far outside the recording")
            break
    for iv in events.flagged_intervals:
        if iv.end_seq < iv.start_seq:
            problems.append(f"flagged interval starting at seq {iv.start_seq} ends before it starts")
            break

    text_len = len(meta.passage.text)
    if meta.stats.passage_length != text_len:
        problems.append("stats.passage_length differs from the passage text length")
    if meta.stats.chars_completed > text_len:
        problems.append("stats.chars_completed exceeds the passage length")
    if meta.status == "completed" and meta.stats.chars_completed != text_len:
        problems.append("status is 'completed' but the passage was not fully typed")
    if meta.status == "interrupted" and not meta.interruption_reason:
        problems.append("status is 'interrupted' but interruption_reason is missing")

    ncols = len(meta.clock.anchor_columns)
    if any(len(row) != ncols for row in meta.clock.anchors):
        problems.append("clock.anchors rows do not match clock.anchor_columns")
    return problems


def json_schemas() -> Dict[str, Dict[str, Any]]:
    return {
        "metadata.schema.json": Metadata.model_json_schema(),
        "events.schema.json": Events.model_json_schema(),
    }
