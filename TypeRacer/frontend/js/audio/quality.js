// On-device, advisory quality checks for one recorded round.
//
// Nothing here leaves the browser and nothing here discards a round: the
// result is a list of warnings shown to the participant, who decides whether
// to redo, and the same list is stored with the round.

import { QUALITY } from '../config.js';

export const DETECTOR_VERSIONS = {
  level: 'level_v1',
  keystroke_snr: 'keystroke_snr_v1',
  speech: 'voiced_autocorr_v2',
  clock: 'clock_step_v1',
  silent_runs: 'exact_zero_runs_v1',
};

const MESSAGES = {
  silence: 'The recording is silent. Check that the right microphone is selected and not muted.',
  clipping: 'The microphone signal is distorting (clipping). Lower the input level or move the microphone away from the keyboard.',
  dropout: 'Some audio went missing during the round (a dropout). The gap is marked, but a redo is better.',
  capture_underrun: 'The microphone signal cut out for a moment during the round. The spot is marked, but a redo is better.',
  clock_discontinuity: 'The audio clock jumped during the round, so some key timings may be off. A redo is better.',
  low_keystroke_snr: 'The key presses are hard to hear above the background noise. Is the microphone near the keyboard?',
  speech_suspected: 'Voices, music or another tonal sound may be in this recording. If someone was talking, please redo the round.',
};

function db(x) {
  return x > 0 ? 20 * Math.log10(x) : -Infinity;
}

function finiteOrNull(x) {
  return Number.isFinite(x) ? x : null;
}

function percentile(values, q) {
  if (values.length === 0) return NaN;
  const sorted = Float64Array.from(values).sort();
  const idx = (sorted.length - 1) * q;
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
}

function frameRms(samples, frameLen) {
  const n = Math.floor(samples.length / frameLen);
  const out = new Float64Array(n);
  for (let f = 0; f < n; f += 1) {
    let sum = 0;
    const start = f * frameLen;
    for (let i = start; i < start + frameLen; i += 1) sum += samples[i] * samples[i];
    out[f] = Math.sqrt(sum / frameLen);
  }
  return out;
}

export function levelMetrics(samples) {
  let peak = 0;
  let sumSq = 0;
  let clipped = 0;
  for (let i = 0; i < samples.length; i += 1) {
    const a = Math.abs(samples[i]);
    if (a > peak) peak = a;
    if (a >= QUALITY.clipLevel) clipped += 1;
    sumSq += a * a;
  }
  const rms = samples.length ? Math.sqrt(sumSq / samples.length) : 0;
  return { peak, rms, clipped };
}

// Median level around key presses compared with the background level.
export function keystrokeSnr(samples, sampleRate, keydownSamples) {
  const frameLen = Math.max(1, Math.round(sampleRate * 0.02));
  const rms = frameRms(samples, frameLen);
  if (rms.length < 5) return { noise_floor: NaN, snr_db: NaN, keys: 0 };
  const noise = percentile(rms, 0.1);
  const before = Math.round(sampleRate * 0.01);
  const after = Math.round(sampleRate * 0.15);   // generous: the capture delay is unknown
  const peaks = [];
  for (const s of keydownSamples) {
    if (!Number.isFinite(s)) continue;
    const f0 = Math.max(0, Math.floor((s - before) / frameLen));
    const f1 = Math.min(rms.length - 1, Math.floor((s + after) / frameLen));
    if (f1 < f0) continue;
    let m = 0;
    for (let f = f0; f <= f1; f += 1) if (rms[f] > m) m = rms[f];
    peaks.push(m);
  }
  const typical = peaks.length ? percentile(peaks, 0.5) : NaN;
  return { noise_floor: noise, snr_db: db(typical) - db(noise), keys: peaks.length };
}

// Seconds of sustained, pitched sound standing out from the background.
// Key clicks are short and noise-like; speech and music hold a pitch for
// a tenth of a second or more. Steady hum does not count because it *is*
// the background level.
//
// "Pitched" means the autocorrelation has a real peak at some lag between
// 75 and 500 Hz. A value that is merely highest at the shortest lag is not a
// pitch: that is what a low thud does (a key bottoming out on a laptop case),
// and on real recordings it was the main source of false alarms.
export function voicedSeconds(samples, sampleRate) {
  const factor = Math.max(1, Math.round(sampleRate / 8000));
  const fs = sampleRate / factor;
  const n = Math.floor(samples.length / factor);
  const x = new Float32Array(n);
  for (let i = 0; i < n; i += 1) {
    let sum = 0;
    const start = i * factor;
    for (let k = 0; k < factor; k += 1) sum += samples[start + k];
    x[i] = sum / factor;
  }
  const frameLen = Math.round(fs * 0.03);
  const hop = Math.round(fs * 0.015);
  const minLag = Math.max(2, Math.floor(fs / 500));
  const maxLag = Math.min(frameLen - 20, Math.ceil(fs / 75));
  const frames = Math.floor((n - frameLen) / hop) + 1;
  if (frames < 8 || maxLag <= minLag) return { seconds: 0, longest_run_s: 0 };

  const rms = new Float64Array(frames);
  const buf = new Float32Array(frameLen);
  for (let f = 0; f < frames; f += 1) {
    const start = f * hop;
    let mean = 0;
    for (let i = 0; i < frameLen; i += 1) mean += x[start + i];
    mean /= frameLen;
    let e = 0;
    for (let i = 0; i < frameLen; i += 1) { const v = x[start + i] - mean; e += v * v; }
    rms[f] = Math.sqrt(e / frameLen);
  }
  const noise = percentile(rms, 0.1);
  const threshold = Math.max(noise * 3, 3e-4);

  const voiced = new Uint8Array(frames);
  const corr = new Float32Array(maxLag - minLag + 1);
  for (let f = 0; f < frames; f += 1) {
    if (rms[f] < threshold) continue;
    const start = f * hop;
    let mean = 0;
    for (let i = 0; i < frameLen; i += 1) mean += x[start + i];
    mean /= frameLen;
    for (let i = 0; i < frameLen; i += 1) buf[i] = x[start + i] - mean;
    for (let lag = minLag; lag <= maxLag; lag += 1) {
      let xy = 0;
      let xx = 0;
      let yy = 0;
      const m = frameLen - lag;
      for (let i = 0; i < m; i += 1) {
        const a = buf[i];
        const b = buf[i + lag];
        xy += a * b;
        xx += a * a;
        yy += b * b;
      }
      corr[lag - minLag] = xx > 0 && yy > 0 ? xy / Math.sqrt(xx * yy) : 0;
    }
    // the strongest interior peak (not the ends of the lag range)
    let best = 0;
    for (let k = 1; k < corr.length - 1; k += 1) {
      if (corr[k] > best && corr[k] >= corr[k - 1] && corr[k] >= corr[k + 1]) best = corr[k];
    }
    if (best >= 0.6) voiced[f] = 1;
  }

  const minRun = 6;   // about 100 ms of continuous pitch
  let total = 0;
  let longest = 0;
  let run = 0;
  for (let f = 0; f <= frames; f += 1) {
    if (f < frames && voiced[f]) {
      run += 1;
    } else {
      if (run >= minRun) total += run;
      if (run > longest) longest = run;
      run = 0;
    }
  }
  return { seconds: total * hop / fs, longest_run_s: longest * hop / fs };
}

/**
 * @param {Float32Array} samples
 * @param {number} sampleRate
 * @param {object} ctx
 * @param {number[]} ctx.keydownSamples estimated sample positions of clean key presses
 * @param {object[]} ctx.gaps          gaps from assembleRecording
 * @param {object[]} ctx.silentRuns    inserted-silence runs from findSilentRuns
 * @param {number[]} [ctx.typingSpan]  [firstSample, lastSample] of the key events; problems
 *                                     outside it are stored but do not raise a warning
 * @param {object} ctx.clock           result of clockDiscontinuity
 */
export function analyzeQuality(samples, sampleRate, {
  keydownSamples = [], gaps = [], silentRuns = [], clock = null, typingSpan = null,
} = {}) {
  const warnings = [];
  const warn = (code, detail) => warnings.push({ code, message: MESSAGES[code], detail: detail || null });

  const level = levelMetrics(samples);
  const rmsDb = db(level.rms);
  const silent = level.peak < QUALITY.silencePeak || rmsDb < QUALITY.silenceRmsDbfs;
  if (silent) warn('silence', { peak: level.peak, rms_dbfs: finiteOrNull(rmsDb) });
  if (level.clipped >= QUALITY.clipSamplesWarn) warn('clipping', { clipped_samples: level.clipped });

  // A dropout before the first key or after the last one cannot disturb the
  // alignment between key markers and clicks, so it is recorded (metrics and
  // audio.gaps / audio.silent_runs) without asking the participant to redo.
  const [spanStart, spanEnd] = typingSpan || [0, samples.length];
  const duringTyping = (piece) => piece.file_start + piece.length > spanStart && piece.file_start < spanEnd;
  const typingGaps = gaps.filter(duringTyping);
  const typingGapSamples = typingGaps.reduce((s, g) => s + g.length, 0);
  if (typingGapSamples >= (QUALITY.dropoutWarnMs / 1000) * sampleRate) {
    warn('dropout', { gaps: typingGaps.length, samples: typingGapSamples });
  }
  const silentRunSamples = silentRuns.reduce((s, r) => s + r.length, 0);
  const typingRuns = silentRuns.filter(duringTyping);
  if (!silent && typingRuns.length > 0) {
    warn('capture_underrun', {
      runs: typingRuns.length, samples: typingRuns.reduce((s, r) => s + r.length, 0),
    });
  }
  if (clock && clock.range_ms > QUALITY.clockRangeWarnMs) {
    warn('clock_discontinuity', { range_ms: clock.range_ms, max_step_ms: clock.max_step_ms });
  }

  let snr = { noise_floor: NaN, snr_db: NaN, keys: 0 };
  let voiced = { seconds: 0, longest_run_s: 0 };
  if (!silent) {
    snr = keystrokeSnr(samples, sampleRate, keydownSamples);
    if (snr.keys >= QUALITY.keySnrMinKeys && Number.isFinite(snr.snr_db) && snr.snr_db < QUALITY.keySnrWarnDb) {
      warn('low_keystroke_snr', { snr_db: snr.snr_db, keys: snr.keys });
    }
    voiced = voicedSeconds(samples, sampleRate);
    if (voiced.seconds >= QUALITY.voicedSecondsWarn) {
      warn('speech_suspected', { voiced_seconds: voiced.seconds, longest_run_s: voiced.longest_run_s });
    }
  }

  return {
    warnings,
    metrics: {
      peak: level.peak,
      rms_dbfs: finiteOrNull(rmsDb),
      clipped_samples: level.clipped,
      noise_floor_dbfs: finiteOrNull(db(snr.noise_floor)),
      keystroke_snr_db: finiteOrNull(snr.snr_db),
      keystrokes_measured: snr.keys,
      voiced_seconds: voiced.seconds,
      voiced_longest_run_s: voiced.longest_run_s,
      gap_count: gaps.length,
      gap_samples: gaps.reduce((s, g) => s + g.length, 0),
      silent_run_count: silentRuns.length,
      silent_run_samples: silentRunSamples,
      clock_range_ms: clock ? clock.range_ms : null,
      clock_max_step_ms: clock ? clock.max_step_ms : null,
    },
    detector_versions: DETECTOR_VERSIONS,
  };
}
