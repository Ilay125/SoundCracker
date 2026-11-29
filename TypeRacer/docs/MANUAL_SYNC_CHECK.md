# Checking that key markers line up with click sounds

Every key event in `events.json` carries `est_sample_offset`: where in `audio.wav` the app
estimates the event happened. This page explains how to check that estimate on a real
recording, what was measured so far, and what the numbers mean.

## How to run the check

You need a physical keyboard, a microphone, and a quiet room.

1. Start the server (`typeracer serve`) and open the site in Chrome or Edge.
2. Type one or more rounds normally and submit them.
3. In a Command Prompt in the `TypeRacer` folder, run the tool on the most recent round:

   ```bat
   .venv\Scripts\python tools\verify_sync.py --latest --keyup --out data\sync_reports\latest.html
   ```

   Or on a specific one, giving its folder (`typeracer list` shows the IDs):

   ```bat
   .venv\Scripts\python tools\verify_sync.py data\rounds\PARTICIPANT\SESSION\ROUND --out report.html
   ```

4. Read the printed summary, and open the HTML report to look at the first and last seconds
   of typing: each orange marker should sit just before a click, by the same amount at both ends.

The tool high-passes the recording, finds the click that follows each key-down marker, and
reports:

- **Offset**: click onset minus marker, in milliseconds (median and spread).
- **Drift**: how the offset changes from the start to the end of the round.
- **Inserted silence**: places where the microphone pipeline ran dry (see below), and the
  offset on each side.
- The same numbers under other mappings recomputed from the stored raw data, for comparison.

It changes nothing in the stored round. If it says it cannot find clicks, the recording is
silent, too noisy, or not of a physical keyboard.

## What was measured (29 November 2026)

One laptop: ASUS Zenbook, built-in keyboard and built-in microphone, Chrome 157 on Windows 11,
48 kHz. The browser confirmed echo cancellation, noise suppression and automatic gain control
as off. Six rounds of about one minute, 160 to 200 key presses each. No latency correction
was applied in any of them.

| Round | App build | Offset (median) | Spread (IQR) | Drift over the round |
|---|---|---|---|---|
| 1 | first | +44.3 ms (+33.5 before a dropout at 5.5 s, +44.4 after) | 6.6 ms | +2.7 ms in 65 s |
| 2 | first | +76.8 ms | 5.0 ms | +3.0 ms in 55 s |
| 3 | first | +76.7 ms | 4.0 ms | +0.8 ms in 78 s |
| 4 | current | +36.6 ms | 3.6 ms | +1.5 ms in 51 s |
| 5 | current | +36.9 ms | 3.8 ms | +0.6 ms in 51 s |
| 6 | current | +27.1 ms | 3.2 ms | -1.0 ms in 56 s |

Rounds 4 to 6 were recorded with the per-round capture reset described below. All six rows
use the current clock fit, recomputed from the anchors stored in each round. That fit was
changed after round 4 exposed a problem (point 3 below), and no new recording has been made
with it since.

What this shows:

- **Within a round the alignment is steady.** Drift stayed under 3 ms per minute, and under
  1.5 ms per minute in the current build.
- **The offset is not zero and not the same every round.** The click arrives 27 to 37 ms
  after its marker on this laptop, and the value moves by about 10 ms between rounds. Other
  devices will have other values.
- **The spread of 3 to 7 ms is partly physical.** A key's switch closes at a different moment
  than its loudest sound, and that differs from key to key.

So: treat `est_sample_offset` as "the click is a few tens of milliseconds after this point".
For sample-accurate labels, estimate the offset per round from the audio (this tool does it)
and add it.

## Three things that move the offset, and what the app does about each

These were found in the recordings above.

1. **The browser's audio engine can stall between rounds.** The audio clock fell behind the
   page clock by 2.4 s between rounds 1 and 2 and by 0.9 s between rounds 2 and 3. When the
   browser window was deliberately left for a minute (between rounds 4 and 5) it fell behind
   by 12.4 s; when the window stayed in front (rounds 5 to 6) it did not move. After the
   first stall the browser's input buffer held more audio, and every later click was about
   32 ms later (rounds 2 and 3).
   *Now:* the app reconnects the microphone to the audio graph through a new node at the
   start of every round, which empties that buffer. Round 5 was recorded right after a
   12-second stall and kept the normal offset.

2. **The microphone pipeline runs dry for a moment and inserts silence.** Round 1 has 10 ms
   of exact digital silence at 5.45 s. The frame counter does not jump, the audio simply
   resumes, so everything after it is 10 ms later in the file.
   *Now:* runs of exact zeros are detected and stored in `metadata.audio.silent_runs`. If one
   falls inside the typing, the participant sees a warning and can redo. To stay aligned across
   one, add the lengths of the silent runs that precede an event to its `est_sample_offset`
   (on round 1 that reduced the measured drift from +2.5 ms to +0.4 ms).

3. **The audio clock itself jumps against the page clock.** In round 4 it moved ahead by
   10 ms about 22 s in, while the recorded sound did not move relative to page time. A plain
   line fit through the clock anchors bent, and reported a false drift of -7 ms.
   *Now:* the clock fit finds such steps, lists them in `metadata.clock.fit.steps`, and uses
   one line for the whole round. On round 4 the drift became +1.5 ms.

A separate case is handled as planned from the start: when the audio thread skips a block
(128 samples, seen in three rounds), the gap is zero-filled at its true position and listed
in `metadata.audio.gaps`, and the offset on either side of it did not change.

## Why no latency correction is applied

- The offset differs between rounds on the same machine (27 to 37 ms here), so no single
  constant fits even one device.
- The latency values the browser reports did not match: it reported 10 ms for the microphone
  track, against a measured 27 to 77 ms.
- `getOutputTimestamp()` describes playback. Used as a mapping it put the markers a further
  57 ms early on this laptop.

Everything needed to apply a correction later is stored: raw event timestamps, the clock
anchors, the worklet frame positions, gaps, silent runs, and clock steps.

## Not yet checked

- Any other computer, browser, keyboard or microphone. External USB or Bluetooth microphones
  are likely to behave differently.
- Firefox and Safari. The capture code uses standard APIs, but none of the measurements above
  come from them.
