# Data schema (version 1)

One round is three files plus a server manifest:

```
<round id>/
  audio.wav        the recording
  events.json      key events, timeline, flagged intervals
  metadata.json    ids, passage, hardware, audio, clock mapping, quality, stats
  COMPLETE.json    written by the server: checksums, receipt time, invite label
```

The exact definition is `backend/typeracer_backend/models.py`. JSON Schema files generated
from it are in `docs/schema/`. `docs/example_export/` contains one example round.

All `*_ms` times are on the page's `performance.now()` clock, which is monotonic and is also
the clock of `KeyboardEvent.timeStamp`. All `*_sample` values are 0-based sample indexes
into `audio.wav`.

## audio.wav

32-bit IEEE float, mono, little-endian, at the sample rate the browser's audio engine ran at
(48,000 Hz on most machines). Samples are exactly what the browser delivered: no resampling,
gain, dither or filtering by the app. Standard libraries read it (`scipy.io.wavfile`,
`soundfile`); Python's built-in `wave` module does not read float WAVs.

The file is **frame-linear**: sample `i` is audio-engine frame `recording_start_frame + i`.
Frames the browser never delivered are zeros at their true position (see `gaps`).

The recording starts about 1.5 s before typing is enabled and ends about 1 s after the last
key is released.

## events.json

```
schema_version, round_id
key_events[]         every keydown and keyup during the recording
timeline[]           everything else that happened, with a time
flagged_intervals[]  stretches where a typing rule was broken
```

### key_events[]

| Field | Meaning |
|---|---|
| `seq` | Sequence number, shared with `timeline`, so the two lists can be merged in order. |
| `type` | `keydown` or `keyup`. |
| `event_time_ms` | Raw `KeyboardEvent.timeStamp`. |
| `handler_time_ms` | Raw `performance.now()` when the handler ran. |
| `handler_context_time_s` | Raw `AudioContext.currentTime` read in the handler. |
| `est_sample_offset` | **Estimated** position in `audio.wav`. See "Timing" below. |
| `code` | Physical key, for example `Slash`, `KeyA`, `ShiftLeft`. |
| `key` | What it produced, for example `?`, `a`, `Shift`, `Backspace`. |
| `location` | 0 standard, 1 left, 2 right, 3 numpad. |
| `repeat` | True for auto-repeat events from a held key. |
| `modifiers` | `shift`, `ctrl`, `alt`, `meta`, `caps_lock`, `num_lock`, `alt_graph`. |
| `is_composing` | Input-method composition in progress. |
| `phase` | `lead_in`, `typing` or `tail`. |
| `expected_char`, `passage_pos` | The target character and its index when the event arrived. |
| `error_buffer_len` | Uncorrected typos pending when the event arrived. |
| `classification` | See below. |
| `rejection_reason` | Set exactly when `classification` is `rejected`. |
| `effect` | `advance`, `error_added`, `error_removed` or `none`. |
| `flags` | `overlap`, `layout_mismatch`, `repeat`, `both_shifts`. |
| `paired_seq` | For a keyup, the `seq` of its keydown, and the reverse. |

`classification`:

| Value | Meaning |
|---|---|
| `match` | The expected character. The passage advances. |
| `typo` | A valid character that was not expected, or typed while a typo was pending. |
| `edit` | Backspace. `effect` says whether it removed a typo. |
| `modifier` | A Shift key going down. |
| `release` | Any keyup. |
| `rejected` | A rule violation. Never advances the passage. The key was still physically pressed, so its sound is in the recording. |

`rejection_reason`: `overlap`, `numpad`, `repeat`, `modifier_combo`, `both_shifts`, `caps_lock`,
`unsupported_key`, `unsupported_char`, `composition`, `not_active` (lead-in or tail).

Example: `?` on a US keyboard is four events: `ShiftLeft` down (`modifier`), `Slash` down
with `key: "?"` (`match`), `Slash` up, `ShiftLeft` up (both `release`).

`layout_mismatch` marks a character produced by a different physical key than the US layout
uses. It is accepted; use the flag to filter.

### flagged_intervals[]

One entry per overlap: from the first key's press to the release of the last key of the
cluster. `start_seq`, `end_seq`, `start_time_ms`, `end_time_ms`, `start_sample`, `end_sample`,
`codes`, `key_event_seqs`, `closed_by`. The first press of an overlap was accepted when it
happened; it is listed here and carries the `overlap` flag. Clean presses are those classified
`match`, `typo`, `edit` or `modifier` without that flag.

### timeline[]

`seq`, `type`, `time_ms`, `time_source`, `est_sample_offset`, `detail`. Types: `round_start`,
`recording_start`, `typing_enabled`, `passage_completed`, `round_end`, `recording_end`,
`window_blur`, `window_focus`, `visibility_hidden`, `visibility_visible`, `interruption`,
`track_mute`, `track_unmute`, `track_ended`, `audio_context_state`, `quality_warning`.

`recording_start` and `recording_end` have `time_source: "clock_mapping"`: their sample
positions are exact (0 and the file length) and their times are derived from the mapping.

## metadata.json

| Block | Content |
|---|---|
| ids | `participant_id` (random, per browser), `session_id`, `round_id`, `round_index`, `schema_version`, `app_version`. The optional nickname a participant may give is **not** here or anywhere else in a round: it is kept in the operator-only file `nicknames.json` and is not exported. |
| `status` | `completed`, or `interrupted` with `interruption_reason` (a partial round the participant chose to submit). |
| `retry_of` | Round ID of the previous attempt at the same passage in this session. That attempt was not necessarily uploaded. |
| `passage` | `id`, `kind`, the exact `text` shown, `bank_version`, `charset_id`. |
| `hardware` | Optional self-report. `form_skipped`; `keyboard_type`; `brand`, `line`, `variant`, each `{id, label}` from the product bank (`other` and `unknown` are possible ids); `product_free_text`; `layout`; `microphone_type`; `browser_layout_probe`. |
| `client` | `user_agent`, `platform`, `language`. |
| `timing` | Round and recording times, `performance_time_origin_ms`, and `event_time_source` (which raw timestamp the estimates use). |
| `audio` | Format, `sample_rate`, `num_samples`, `sha256`, what was requested from the browser (`requested_constraints`) and what it reported (`track_settings`, without device identifiers), `recording_start_frame`, `segments`, `gaps`, `silent_runs`. |
| `clock` | The mapping: `method`, `fit`, every raw anchor, the latencies the browser reported. |
| `quality` | `warnings` shown to the participant, `metrics`, detector versions. |
| `stats` | Counts, speed, accuracy. |

### audio.segments, audio.gaps, audio.silent_runs

- `segments`: runs of real audio, `{file_start, context_frame_start, length}`.
- `gaps`: frames the browser never delivered, same fields plus `reason`. They are zeros in the
  file, at their true position. Segments and gaps together cover the file exactly, so key
  markers after a gap are still in the right place.
- `silent_runs`: runs of exact zeros that are **not** gaps, `{file_start, length}`. The
  microphone pipeline ran dry and inserted filler. The frame counter did not jump, so the audio
  after such a run is later in the file by the run's length. To keep a marker aligned across
  one, add the total length of the silent runs before it.

### clock

```
frame(t_ms)        = fit.frames_at_t_ref + fit.frames_per_ms * (t_ms - fit.t_ref_ms)
est_sample_offset  = round(frame(event time) - audio.recording_start_frame)
```

- `anchors`: rows of `[perf_now_ms, context_time_s, output_context_time_s, output_performance_time_ms]`,
  taken about 20 times a second during the recording. The first two columns are the context
  clock the mapping uses. The last two are `getOutputTimestamp()`, which describes playback
  and is stored for audit only.
- `fit`: the line, whether its rate was fitted or nominal (`slope_source`), residuals, and
  `steps`: jumps of the audio clock against the page clock that the line deliberately ignores.
- `latency_correction_s`: correction included in the estimates. It is 0.
- `reported_latency`: what the browser said. Stored, not used.

## Timing: how far to trust est_sample_offset

It is an estimate of which audio frame the browser's audio engine had reached at the key
event's time. It is **not** corrected for capture latency, because the browser cannot report
that reliably. Measured on one laptop, the click sound starts 27 to 37 ms after the marker,
steady within a round and different between rounds. `docs/MANUAL_SYNC_CHECK.md` has the
measurements and `tools/verify_sync.py` measures any stored round.

For sample-accurate labels, estimate the offset per round from the audio and add it. The raw
timestamps and anchors are kept so that any other mapping can be computed later.

## COMPLETE.json

Written by the server after all three files were stored and validated: `round_id`,
`participant_id`, `session_id`, `status`, `passage_id`, `received_at_utc`, `invite_label`,
and the size and SHA-256 of each file. `received_at_utc` is a server time for bookkeeping; it
plays no part in synchronisation.

## Export

`python -m typeracer_backend export` writes `rounds/<round id>/` with the four files above,
plus `index.csv` (one row per round, with the hardware answers and a hardware group id),
`coverage.json` and `coverage.txt`, `banks/`, `schema/` and `EXPORT_INFO.json`.
