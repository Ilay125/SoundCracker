// Browser-run unit tests for the pure modules (no build step, no Node).
// Open /tests/unit.html; results are also exposed as window.__unit for the
// automated end-to-end suite.

import { createEngine } from '../js/typing-engine.js';
import { assembleRecording, findSilentRuns } from '../js/audio/assemble.js';
import {
  clockDiscontinuity, fitClock, frameToTime, timeToFrame, timeToSample,
} from '../js/audio/clock-map.js';
import { WAV_HEADER_BYTES, encodeWavFloat32 } from '../js/audio/wav.js';
import { analyzeQuality, voicedSeconds } from '../js/audio/quality.js';

const results = [];
function test(name, fn) {
  try {
    fn();
    results.push({ name, ok: true, error: null });
  } catch (err) {
    results.push({ name, ok: false, error: String(err && err.message ? err.message : err) });
  }
}
function assert(cond, message) {
  if (!cond) throw new Error(message || 'assertion failed');
}
function eq(actual, expected, message) {
  const a = JSON.stringify(actual);
  const b = JSON.stringify(expected);
  if (a !== b) throw new Error(`${message || 'not equal'}: got ${a}, expected ${b}`);
}
function near(actual, expected, tol, message) {
  if (!(Math.abs(actual - expected) <= tol)) {
    throw new Error(`${message || 'not close'}: got ${actual}, expected ${expected} +- ${tol}`);
  }
}
function rng(seed) {   // mulberry32, deterministic
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const charset = await (await fetch('../data/charset.json')).json();

// ------------------------------------------------------------------ engine --

function harness(text) {
  const engine = createEngine({ text, characters: charset.characters, usKeyMap: charset.us_key_map, maxErrors: 3 });
  engine.phase = 'typing';
  let seq = 0;
  const ev = (over) => ({
    seq: seq++, code: '', key: '', location: 0, repeat: false, shift: false, ctrl: false,
    alt: false, meta: false, capsLock: false, isComposing: false, ...over,
  });
  const codeFor = (ch) => charset.us_key_map[ch];
  return {
    engine,
    down: (over) => { const e = ev(over); return { e, r: engine.keyDown(e) }; },
    up: (over) => { const e = ev(over); return { e, r: engine.keyUp(e) }; },
    // press and release one character the way a US keyboard produces it
    tap(ch) {
      const k = codeFor(ch);
      if (k.shift) engine.keyDown(ev({ code: 'ShiftLeft', key: 'Shift', location: 1, shift: true }));
      const r = engine.keyDown(ev({ code: k.code, key: ch, shift: k.shift }));
      engine.keyUp(ev({ code: k.code, key: ch, shift: k.shift }));
      if (k.shift) engine.keyUp(ev({ code: 'ShiftLeft', key: 'Shift', location: 1 }));
      return r;
    },
  };
}

test('engine: matching characters advance and complete the passage', () => {
  const h = harness('Hi!');
  eq(h.tap('H').classification, 'match');
  eq(h.tap('i').effect, 'advance');
  const last = h.tap('!');
  assert(last.completed_now && h.engine.completed, 'passage should be complete');
  eq(h.engine.pos, 3);
  assert(h.engine.allReleased(), 'all keys released');
});

test('engine: a typo enters the error buffer and Backspace is a distinct edit', () => {
  const h = harness('cat');
  const typo = h.tap('x');
  eq([typo.classification, typo.effect, typo.expected_char, typo.passage_pos], ['typo', 'error_added', 'c', 0]);
  const stillTypo = h.tap('c');   // correct key, but the mistake is still there
  eq([stillTypo.classification, h.engine.pos, h.engine.errors.length], ['typo', 0, 2]);
  const bs1 = h.down({ code: 'Backspace', key: 'Backspace' });
  h.up({ code: 'Backspace', key: 'Backspace' });
  eq([bs1.r.classification, bs1.r.effect, bs1.r.error_buffer_len], ['edit', 'error_removed', 2]);
  h.down({ code: 'Backspace', key: 'Backspace' });
  h.up({ code: 'Backspace', key: 'Backspace' });
  eq(h.engine.errors.length, 0);
  const idle = h.down({ code: 'Backspace', key: 'Backspace' });
  h.up({ code: 'Backspace', key: 'Backspace' });
  eq([idle.r.classification, idle.r.effect], ['edit', 'none']);
  eq(h.tap('c').classification, 'match');
});

test('engine: a full error buffer ignores further typos and says so', () => {
  const h = harness('a');
  h.tap('x'); h.tap('y'); h.tap('z');
  const extra = h.tap('q');
  eq([extra.classification, extra.effect, h.engine.errors.length], ['typo', 'none', 3]);
  assert(extra.feedback, 'feedback expected');
});

test('engine: ? is Shift + Slash with separate Shift down and up', () => {
  const h = harness('?');
  const shiftDown = h.down({ code: 'ShiftRight', key: 'Shift', location: 2, shift: true });
  eq(shiftDown.r.classification, 'modifier');
  const q = h.down({ code: 'Slash', key: '?', shift: true });
  eq([q.r.classification, q.r.expected_char, q.r.flags], ['match', '?', []]);
  const slashUp = h.up({ code: 'Slash', key: '?', shift: true });
  eq([slashUp.r.classification, slashUp.r.paired_seq], ['release', q.e.seq]);
  const shiftUp = h.up({ code: 'ShiftRight', key: 'Shift', location: 2 });
  eq([shiftUp.r.classification, shiftUp.r.paired_seq], ['release', shiftDown.e.seq]);
});

test('engine: numpad input is rejected and does not advance', () => {
  const h = harness('1');
  const r = h.down({ code: 'Numpad1', key: '1', location: 3 }).r;
  eq([r.classification, r.rejection_reason, h.engine.pos], ['rejected', 'numpad', 0]);
});

test('engine: auto-repeat is rejected and does not advance', () => {
  const h = harness('aa');
  eq(h.down({ code: 'KeyA', key: 'a' }).r.classification, 'match');
  const rep = h.down({ code: 'KeyA', key: 'a', repeat: true }).r;
  eq([rep.classification, rep.rejection_reason, h.engine.pos], ['rejected', 'repeat', 1]);
});

test('engine: overlap flags the whole interval including the first press', () => {
  const h = harness('ab');
  const a = h.down({ code: 'KeyA', key: 'a' });
  eq(a.r.classification, 'match');
  const b = h.down({ code: 'KeyB', key: 'b' });   // a is still held
  eq([b.r.classification, b.r.rejection_reason], ['rejected', 'overlap']);
  eq(b.r.retro_flag_seqs, [a.e.seq], 'first press must be flagged retroactively');
  eq(h.engine.pos, 1, 'rejected key must not advance');
  const aUp = h.up({ code: 'KeyA', key: 'a' });
  assert(aUp.r.flags.includes('overlap'), 'release inside the interval is flagged');
  eq(h.engine.intervals.length, 0, 'interval stays open while b is held');
  const bUp = h.up({ code: 'KeyB', key: 'b' });
  const [iv] = h.engine.intervals;
  eq([iv.type, iv.start_seq, iv.end_seq, iv.closed_by], ['overlap', a.e.seq, bUp.e.seq, 'release']);
  eq(iv.key_event_seqs, [a.e.seq, b.e.seq, aUp.e.seq, bUp.e.seq]);
  eq(iv.codes.slice().sort(), ['KeyA', 'KeyB']);
  eq(h.tap('b').classification, 'match', 'after releasing, the key can be typed again');
});

test('engine: an overlap still open at the end is closed by round_end', () => {
  const h = harness('ab');
  h.down({ code: 'KeyA', key: 'a' });
  h.down({ code: 'KeyB', key: 'b' });
  const [iv] = h.engine.finish(1);
  eq([iv.closed_by, iv.start_seq], ['round_end', 0]);
});

test('engine: Ctrl combinations and modifier keys are rejected', () => {
  const h = harness('c');
  eq(h.down({ code: 'ControlLeft', key: 'Control', ctrl: true }).r.rejection_reason, 'modifier_combo');
  const c = h.down({ code: 'KeyC', key: 'c', ctrl: true }).r;
  eq([c.rejection_reason, h.engine.pos], ['modifier_combo', 0]);
});

test('engine: Caps Lock letters are rejected, digits are not', () => {
  const h = harness('A1');
  eq(h.down({ code: 'KeyA', key: 'A', capsLock: true }).r.rejection_reason, 'caps_lock');
  h.up({ code: 'KeyA', key: 'A' });
  h.tap('A');
  const one = h.down({ code: 'Digit1', key: '1', capsLock: true }).r;
  eq(one.classification, 'match');
});

test('engine: unsupported characters and keys are rejected', () => {
  const h = harness('e');
  eq(h.down({ code: 'KeyE', key: 'é' }).r.rejection_reason, 'unsupported_char');
  h.up({ code: 'KeyE', key: 'é' });
  eq(h.down({ code: 'Enter', key: 'Enter' }).r.rejection_reason, 'unsupported_key');
  h.up({ code: 'Enter', key: 'Enter' });
  eq(h.down({ code: 'KeyE', key: 'Dead' }).r.rejection_reason, 'composition');
  eq(h.engine.pos, 0);
});

test('engine: keys during the lead-in are logged as not_active', () => {
  const h = harness('a');
  h.engine.phase = 'lead_in';
  const r = h.down({ code: 'KeyA', key: 'a' }).r;
  eq([r.classification, r.rejection_reason, h.engine.pos], ['rejected', 'not_active', 0]);
});

test('engine: both Shift keys together are rejected', () => {
  const h = harness('A');
  h.down({ code: 'ShiftLeft', key: 'Shift', shift: true });
  const second = h.down({ code: 'ShiftRight', key: 'Shift', shift: true }).r;
  assert(second.flags.includes('both_shifts'));
  eq(h.down({ code: 'KeyA', key: 'A', shift: true }).r.rejection_reason, 'both_shifts');
});

test('engine: a non-US key for a character is accepted but flagged layout_mismatch', () => {
  const h = harness('"');
  h.down({ code: 'ShiftLeft', key: 'Shift', shift: true });
  const r = h.down({ code: 'Digit2', key: '"', shift: true }).r;   // UK layout
  eq(r.classification, 'match');
  assert(r.flags.includes('layout_mismatch'));
});

// ---------------------------------------------------------------- assemble --

function ramp(startValue, n) {
  const a = new Float32Array(n);
  for (let i = 0; i < n; i += 1) a[i] = startValue + i;
  return a;
}

test('assemble: contiguous chunks give one segment and no gaps', () => {
  const out = assembleRecording({
    startFrame: 1000, endFrame: 1300,
    chunks: [{ frame: 1000, samples: ramp(0, 128) }, { frame: 1128, samples: ramp(128, 172) }],
  });
  eq(out.segments, [{ file_start: 0, context_frame_start: 1000, length: 300 }]);
  eq(out.gaps, []);
  eq([out.samples[0], out.samples[127], out.samples[128], out.samples[299]], [0, 127, 128, 299]);
});

test('assemble: dropped frames are zero-filled in place and later samples do not move', () => {
  // frames 1128..1255 never arrive
  const out = assembleRecording({
    startFrame: 1000, endFrame: 1384,
    chunks: [{ frame: 1000, samples: ramp(1, 128) }, { frame: 1256, samples: ramp(257, 128) }],
  });
  eq(out.samples.length, 384);
  eq(out.gaps, [{ file_start: 128, context_frame_start: 1128, length: 128, reason: 'missing_frames' }]);
  eq(out.segments.length, 2);
  eq(out.segments[1], { file_start: 256, context_frame_start: 1256, length: 128 });
  eq([out.samples[127], out.samples[128], out.samples[255], out.samples[256]], [128, 0, 0, 257]);
  // a marker at context frame 1300 lands on the same file sample with or without the gap
  eq(out.samples[1300 - 1000], 257 + (1300 - 1256));
});

test('assemble: blocks without an input channel become no_input gaps', () => {
  const out = assembleRecording({
    startFrame: 0, endFrame: 384,
    chunks: [{ frame: 0, samples: ramp(1, 128) }, { frame: 256, samples: ramp(1, 128) }],
    noInput: [{ frame: 128, length: 128 }],
  });
  eq(out.gaps, [{ file_start: 128, context_frame_start: 128, length: 128, reason: 'no_input' }]);
});

test('assemble: leading and trailing holes are reported, stray audio is clipped', () => {
  const out = assembleRecording({
    startFrame: 100, endFrame: 400,
    chunks: [{ frame: 72, samples: ramp(1, 128) }, { frame: 200, samples: ramp(1, 100) }],
  });
  eq(out.samples.length, 300);
  eq(out.segments.map((s) => [s.file_start, s.length]), [[0, 200]]);
  eq(out.gaps.map((g) => [g.file_start, g.length]), [[200, 100]]);
  eq(out.samples[0], 29, 'first kept sample is frame 100 of the chunk starting at 72');
});

test('assemble: inserted silence is found, known gaps and ordinary samples are not', () => {
  const a = new Float32Array(4000).fill(0.01);
  a.fill(0, 500, 980);          // 480 zeros: a capture buffer that never arrived
  a.fill(0, 2000, 2128);        // a known gap (zero-filled by assembleRecording)
  a.fill(0, 2128, 2140);        // 12 zeros right after it: too short to count
  a.fill(0, 3000, 3020);        // 20 zeros: too short
  a.fill(0, 3900, 4000);        // run that reaches the end of the file
  const gaps = [{ file_start: 2000, context_frame_start: 2000, length: 128, reason: 'missing_frames' }];
  eq(findSilentRuns(a, gaps), [{ file_start: 500, length: 480 }, { file_start: 3900, length: 100 }]);
  eq(findSilentRuns(new Float32Array(100).fill(0.5)), []);
  eq(findSilentRuns(new Float32Array(1000)), [{ file_start: 0, length: 1000 }]);
});

// ------------------------------------------------------------------- clock --

function syntheticAnchors({ seconds, rate, offsetFrames, staleMs, seed, stepAtMs = null, stepMs = 0 }) {
  const rand = rng(seed);
  const anchors = [];
  for (let t = 5000; t <= 5000 + seconds * 1000; t += 50) {
    let frame = offsetFrames + rate * t;
    if (stepAtMs !== null && t >= stepAtMs) frame -= stepMs * rate;
    const stale = rand() * staleMs * rate;   // currentTime is never ahead, only behind
    anchors.push([t, (frame - stale) / 48000, null, null]);
  }
  return anchors;
}

test('clock: recovers the mapping from stale-only readings', () => {
  const trueRate = 48.0024;   // 50 ppm fast
  const anchors = syntheticAnchors({ seconds: 30, rate: trueRate, offsetFrames: 12345, staleMs: 10, seed: 3 });
  const fit = fitClock(anchors, 48000);
  eq(fit.slope_source, 'fit');
  near(fit.frames_per_ms / trueRate, 1, 30e-6, 'rate within 30 ppm');
  for (const t of [5000, 20000, 35000]) {
    near(timeToFrame(fit, t), 12345 + trueRate * t, 48 * 1.5, `frame at ${t} ms within 1.5 ms`);
  }
  assert(fit.residual_max_ms >= 0 && fit.residual_min_ms < 0, 'residuals straddle the envelope');
});

test('clock: a 10 ms step of the audio clock does not bend the line', () => {
  // real hardware: the audio clock jumped ahead by 480 frames 20 s into a 54 s round
  const anchors = syntheticAnchors({ seconds: 54, rate: 48, offsetFrames: 9000, staleMs: 10, seed: 13, stepAtMs: 25000, stepMs: -10 });
  const fit = fitClock(anchors, 48000);
  near(fit.frames_per_ms / 48, 1, 20e-6, 'rate stays at the true rate (a plain line fit would be ~170 ppm off)');
  eq(fit.steps.length, 1);
  near(fit.steps[0].frames, 480, 60, 'step size');
  near(fit.steps[0].time_ms, 25000, 1500, 'step time');
  // one line for the whole round, anchored on the longer segment (after the step)
  assert(fit.reference_start_ms > 24000, 'anchored on the segment after the step');
  for (const t of [6000, 30000, 58000]) {
    near(timeToFrame(fit, t), 9000 + 480 + 48 * t, 48 * 1.5, `frame at ${t} ms`);
  }
});

test('clock: a clean round reports no steps', () => {
  const fit = fitClock(syntheticAnchors({ seconds: 40, rate: 48.001, offsetFrames: 0, staleMs: 12, seed: 17 }), 48000);
  eq(fit.steps, []);
  near(fit.frames_per_ms, 48.001, 48 * 20e-6);
});

test('clock: a short round falls back to the nominal rate', () => {
  const anchors = syntheticAnchors({ seconds: 4, rate: 48, offsetFrames: 777, staleMs: 10, seed: 5 });
  const fit = fitClock(anchors, 48000);
  eq([fit.slope_source, fit.frames_per_ms], ['nominal', 48]);
  near(timeToFrame(fit, 7000), 777 + 48 * 7000, 48 * 1.5);
});

test('clock: time and frame conversions are inverse; sample offsets are integers', () => {
  const fit = fitClock(syntheticAnchors({ seconds: 20, rate: 48, offsetFrames: 100, staleMs: 5, seed: 9 }), 48000);
  near(frameToTime(fit, timeToFrame(fit, 12345.678)), 12345.678, 1e-6);
  const s = timeToSample(fit, 9000, 250000);
  assert(Number.isInteger(s), 'integer sample offset');
  eq(timeToSample(null, 9000, 0), null);
  eq(fitClock([], 48000), null);
});

test('clock: a 40 ms step between the clocks is detected, a clean run is not', () => {
  const clean = syntheticAnchors({ seconds: 20, rate: 48, offsetFrames: 0, staleMs: 10, seed: 11 });
  assert(clockDiscontinuity(clean).range_ms < 25, 'clean run stays under the warning level');
  const stepped = syntheticAnchors({ seconds: 20, rate: 48, offsetFrames: 0, staleMs: 10, seed: 11, stepAtMs: 15000, stepMs: 40 });
  assert(clockDiscontinuity(stepped).range_ms > 25, 'step is visible');
});

// --------------------------------------------------------------------- wav --

test('wav: header is a valid float WAV with a fact chunk and bit-exact samples', () => {
  const samples = new Float32Array([0, 1, -1, 0.5, 1e-7, 1.25, -3.4028234663852886e38]);
  const buffer = encodeWavFloat32(samples, 44100);
  const v = new DataView(buffer);
  const ascii = (o) => String.fromCharCode(v.getUint8(o), v.getUint8(o + 1), v.getUint8(o + 2), v.getUint8(o + 3));
  eq([ascii(0), ascii(8), ascii(12), ascii(38), ascii(50)], ['RIFF', 'WAVE', 'fmt ', 'fact', 'data']);
  eq(v.getUint32(4, true), buffer.byteLength - 8, 'RIFF size');
  eq([v.getUint32(16, true), v.getUint16(20, true), v.getUint16(22, true), v.getUint32(24, true)], [18, 3, 1, 44100]);
  eq([v.getUint32(28, true), v.getUint16(32, true), v.getUint16(34, true), v.getUint16(36, true)], [176400, 4, 32, 0]);
  eq([v.getUint32(46, true), v.getUint32(54, true)], [samples.length, samples.length * 4]);
  eq(buffer.byteLength, WAV_HEADER_BYTES + samples.length * 4);
  for (let i = 0; i < samples.length; i += 1) {
    assert(Object.is(v.getFloat32(WAV_HEADER_BYTES + i * 4, true), samples[i]), `sample ${i} is bit-exact`);
  }
});

// ----------------------------------------------------------------- quality --

const SR = 48000;
function noise(n, level, seed) {
  const rand = rng(seed);
  const a = new Float32Array(n);
  for (let i = 0; i < n; i += 1) a[i] = (rand() * 2 - 1) * level;
  return a;
}
function addClick(a, at, amp, seed) {
  const rand = rng(seed);
  const len = Math.round(SR * 0.012);
  for (let i = 0; i < len && at + i < a.length; i += 1) {
    a[at + i] += (rand() * 2 - 1) * amp * Math.exp(-i / (SR * 0.002));
  }
}
function codes(q) { return q.warnings.map((w) => w.code); }

test('quality: digital silence is reported', () => {
  const q = analyzeQuality(new Float32Array(SR * 2), SR, { keydownSamples: [1000, 20000] });
  assert(codes(q).includes('silence'));
  eq(q.metrics.peak, 0);
});

test('quality: clean key clicks raise no warning', () => {
  const a = noise(SR * 6, 0.001, 21);
  const keys = [];
  for (let k = 0; k < 30; k += 1) {
    const at = Math.round(SR * (0.5 + k * 0.17));
    keys.push(at - Math.round(SR * 0.02));   // marker 20 ms before the click, like a real capture delay
    addClick(a, at, 0.3, 100 + k);
  }
  const q = analyzeQuality(a, SR, { keydownSamples: keys });
  eq(codes(q), [], `unexpected warnings ${JSON.stringify(q.warnings)}`);
  assert(q.metrics.keystroke_snr_db > 20, 'clicks stand well above the noise');
});

test('quality: clipping is reported', () => {
  const a = noise(SR * 2, 0.001, 22);
  for (let i = 5000; i < 5040; i += 1) a[i] = i % 2 ? 1 : -1;
  assert(codes(analyzeQuality(a, SR, {})).includes('clipping'));
});

test('quality: a sustained voice-like sound is flagged, advisory only', () => {
  const a = noise(SR * 6, 0.001, 23);
  for (let i = SR; i < SR * 4; i += 1) {
    const t = i / SR;
    const syllable = (t * 3) % 1 < 0.65 ? 1 : 0;   // on-off like speech
    let v = 0;
    for (let h = 1; h <= 6; h += 1) v += Math.sin(2 * Math.PI * 140 * h * t) / h;
    a[i] += 0.05 * syllable * v;
  }
  const q = analyzeQuality(a, SR, {});
  assert(codes(q).includes('speech_suspected'), `voiced ${q.metrics.voiced_seconds}`);
  assert(voicedSeconds(noise(SR * 3, 0.01, 24), SR).seconds === 0, 'plain noise is not voiced');
});

test('quality: low thuds (keys bottoming out) are not mistaken for a voice', () => {
  const a = noise(SR * 6, 0.001, 29);
  for (let k = 0; k < 25; k += 1) {
    const at = Math.round(SR * (0.4 + k * 0.2));
    for (let i = 0; i < SR * 0.12; i += 1) {         // 120 ms decaying 45 Hz thump
      a[at + i] += 0.05 * Math.exp(-i / (SR * 0.04)) * Math.sin(2 * Math.PI * 45 * i / SR);
    }
    addClick(a, at, 0.2, 300 + k);
  }
  const v = voicedSeconds(a, SR);
  assert(v.seconds < 0.3, `thuds counted as voiced: ${v.seconds}`);
});

test('quality: quiet keys against loud noise are flagged', () => {
  const a = noise(SR * 4, 0.05, 25);
  const keys = [];
  for (let k = 0; k < 10; k += 1) {
    const at = SR * (0.5 + k * 0.3);
    keys.push(at);
    addClick(a, at, 0.02, 200 + k);
  }
  assert(codes(analyzeQuality(a, SR, { keydownSamples: keys })).includes('low_keystroke_snr'));
});

test('quality: inserted silence is flagged, but not on top of a silent recording', () => {
  const a = noise(SR * 2, 0.01, 27);
  const q = analyzeQuality(a, SR, { silentRuns: [{ file_start: 4800, length: 480 }] });
  assert(codes(q).includes('capture_underrun'));
  eq([q.metrics.silent_run_count, q.metrics.silent_run_samples], [1, 480]);
  const silent = analyzeQuality(new Float32Array(SR), SR, { silentRuns: [{ file_start: 0, length: SR }] });
  eq(codes(silent), ['silence']);
});

test('quality: lost audio during typing and clock jumps become warnings', () => {
  const a = noise(SR * 2, 0.01, 26);
  const q = analyzeQuality(a, SR, {
    gaps: [{ file_start: 30000, context_frame_start: 30000, length: 1280, reason: 'missing_frames' }],
    clock: { range_ms: 41, max_step_ms: 39 },
    typingSpan: [20000, 80000],
  });
  assert(codes(q).includes('dropout') && codes(q).includes('clock_discontinuity'));
  eq([q.metrics.gap_count, q.metrics.gap_samples], [1, 1280]);
});

test('quality: a tiny gap, or a dropout outside the typing, is recorded without a warning', () => {
  const a = noise(SR * 2, 0.01, 28);
  const q = analyzeQuality(a, SR, {
    gaps: [{ file_start: 30000, context_frame_start: 30000, length: 128, reason: 'missing_frames' }],
    silentRuns: [{ file_start: 4000, length: 480 }],      // during the lead-in
    typingSpan: [20000, 80000],
  });
  eq(codes(q), []);
  eq([q.metrics.gap_count, q.metrics.silent_run_count, q.metrics.silent_run_samples], [1, 1, 480]);
  const during = analyzeQuality(a, SR, { silentRuns: [{ file_start: 40000, length: 480 }], typingSpan: [20000, 80000] });
  eq(codes(during), ['capture_underrun']);
});

// ------------------------------------------------------------------ report --

const failed = results.filter((r) => !r.ok);
const table = document.getElementById('results');
for (const r of results) {
  const tr = document.createElement('tr');
  const state = document.createElement('td');
  state.textContent = r.ok ? 'PASS' : 'FAIL';
  state.className = r.ok ? 'ok' : 'bad';
  const name = document.createElement('td');
  name.textContent = r.error ? `${r.name}: ${r.error}` : r.name;
  tr.append(state, name);
  table.appendChild(tr);
}
document.getElementById('summary').textContent =
  `${results.length - failed.length} passed, ${failed.length} failed`;
window.__unit = { total: results.length, failed: failed.length, results };
