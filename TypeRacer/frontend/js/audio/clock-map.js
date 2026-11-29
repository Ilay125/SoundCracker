// Mapping from the page's monotonic clock (performance.now, which is also the
// clock of KeyboardEvent.timeStamp) to AudioContext frames.
//
// What is measured: while recording, the page repeatedly reads the pair
//   (performance.now(), audioContext.currentTime)            "context clock"
// and, stored next to it for audit only,
//   audioContext.getOutputTimestamp()                         "playback side"
//
// Method "context_clock_envelope_v2":
//   * audioContext.currentTime, as seen from the page, only moves when the
//     audio thread finishes a block, so each reading is the true position or
//     slightly behind it, never ahead. The *upper edge* of the readings is the
//     best estimate of "which frame the audio engine had reached at time t".
//   * The upper edge is taken per one-second bin. A jump between neighbouring
//     bins is a step of the audio clock against the page clock (seen on real
//     hardware: about 10 ms, when the browser switches its output path). Steps
//     split the round into segments.
//   * The rate (frames per ms) is fitted across the segments with the steps
//     removed, when there is enough clean data; otherwise the nominal sample
//     rate is used.
//   * ONE line is used for the whole round, anchored on the longest segment.
//     Measured on real recordings, a small step of the audio clock does not
//     move the recorded sound relative to page time (the browser's input
//     buffer absorbs it), so following the step would put a false jump into
//     the key markers. The steps are stored so this choice can be revisited.
//
// What this is NOT: it is not the time the sound hit the microphone. Capture
// latency (hardware, driver, browser buffering) sits between the two and the
// browser cannot report it exactly, so no latency correction is applied here.
// Sample positions derived from this mapping are estimates with an offset
// that is roughly constant within a round and differs between rounds and
// devices. tools/verify_sync.py measures that offset and any drift.

export const CLOCK_METHOD = 'context_clock_envelope_v2';
export const CLOCK_DESCRIPTION =
  'One line per round through the upper envelope of (performance.now, AudioContext.currentTime) ' +
  'anchors, robust to steps of the audio clock (listed in fit.steps): ' +
  'frame = frames_at_t_ref + frames_per_ms * (t_ms - t_ref_ms); ' +
  'est_sample_offset = round(frame - recording_start_frame). No latency correction applied.';
export const ANCHOR_COLUMNS = [
  'perf_now_ms', 'context_time_s', 'output_context_time_s', 'output_performance_time_ms',
];

const BIN_MS = 1000;
const MIN_BIN_ANCHORS = 5;
const STEP_MS = 2;                  // a jump of the envelope larger than this is a step
const MIN_FIT_SPAN_MS = 10000;
const MIN_FIT_BINS = 8;
const MAX_RATE_DEVIATION = 0.002;   // 2000 ppm; beyond this the fit is not believable
const ENVELOPE_QUANTILE = 0.95;

function quantile(sortedValues, q) {
  if (sortedValues.length === 0) return NaN;
  const idx = (sortedValues.length - 1) * q;
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  return sortedValues[lo] + (sortedValues[hi] - sortedValues[lo]) * (idx - lo);
}

function median(values) {
  return quantile(values.slice().sort((a, b) => a - b), 0.5);
}

/**
 * @param {Array<Array<number|null>>} anchors rows in ANCHOR_COLUMNS order
 * @param {number} sampleRate
 * @returns {object|null} the fit, or null when there is no usable anchor
 */
export function fitClock(anchors, sampleRate) {
  const pts = [];
  for (const row of anchors) {
    const t = row[0];
    const c = row[1];
    if (Number.isFinite(t) && Number.isFinite(c)) pts.push([t, c * sampleRate]);
  }
  if (pts.length === 0 || !(sampleRate > 0)) return null;
  pts.sort((a, b) => a[0] - b[0]);

  const nominal = sampleRate / 1000;
  const t0 = pts[0][0];
  const resid = (p) => p[1] - nominal * (p[0] - t0);   // frames ahead of a nominal-rate clock

  // 1. upper envelope per bin
  const bins = [];
  for (const p of pts) {
    const index = Math.floor((p[0] - t0) / BIN_MS);
    let bin = bins[bins.length - 1];
    if (!bin || bin.index !== index) {
      bin = { index, n: 0, r: -Infinity, t: p[0] };
      bins.push(bin);
    }
    bin.n += 1;
    const r = resid(p);
    if (r > bin.r) { bin.r = r; bin.t = p[0]; }
  }
  const full = bins.filter((b) => b.n >= MIN_BIN_ANCHORS);

  // 2. steps: the envelope jumps and stays there
  const stepFrames = STEP_MS * nominal;
  const segments = [];
  const steps = [];
  let current = [];
  for (let k = 0; k < full.length; k += 1) {
    if (k > 0) {
      const before = median(full.slice(Math.max(0, k - 3), k).map((b) => b.r));
      const after = median(full.slice(k, k + 3).map((b) => b.r));
      if (Math.abs(full[k].r - full[k - 1].r) > stepFrames && Math.abs(after - before) > stepFrames) {
        steps.push({ time_ms: t0 + full[k].index * BIN_MS, frames: after - before });
        segments.push(current);
        current = [];
      }
    }
    current.push(full[k]);
  }
  if (current.length) segments.push(current);

  // 3. rate: one slope shared by all segments, each with its own level
  let fitted = null;
  let sxx = 0;
  let sxy = 0;
  let usedBins = 0;
  let usedSpan = 0;
  for (const seg of segments) {
    if (seg.length < 3) continue;
    const tMean = seg.reduce((s, b) => s + b.t, 0) / seg.length;
    const rMean = seg.reduce((s, b) => s + b.r, 0) / seg.length;
    for (const b of seg) {
      sxx += (b.t - tMean) * (b.t - tMean);
      sxy += (b.t - tMean) * (b.r - rMean);
    }
    usedBins += seg.length;
    usedSpan += seg[seg.length - 1].t - seg[0].t;
  }
  if (sxx > 0 && usedBins >= MIN_FIT_BINS && usedSpan >= MIN_FIT_SPAN_MS) fitted = nominal + sxy / sxx;
  const usable = fitted !== null && Math.abs(fitted / nominal - 1) <= MAX_RATE_DEVIATION;
  const slope = usable ? fitted : nominal;

  // 4. one line for the round, anchored on the longest segment
  let refStart = pts[0][0];
  let refEnd = pts[pts.length - 1][0];
  if (segments.length > 1) {
    let best = -1;
    segments.forEach((seg, i) => {
      const start = i === 0 ? pts[0][0] : t0 + seg[0].index * BIN_MS;
      const end = i === segments.length - 1 ? pts[pts.length - 1][0] : t0 + (seg[seg.length - 1].index + 1) * BIN_MS;
      if (end - start > best) { best = end - start; refStart = start; refEnd = end; }
    });
  }
  const ref = pts.filter((p) => p[0] >= refStart && p[0] <= refEnd);
  const used = ref.length ? ref : pts;
  let tRef = 0;
  for (const p of used) tRef += p[0];
  tRef /= used.length;
  const residuals = used.map(([t, f]) => f - slope * (t - tRef)).sort((a, b) => a - b);
  const intercept = quantile(residuals, ENVELOPE_QUANTILE);

  let sumSq = 0;
  for (const r of residuals) sumSq += (r - intercept) * (r - intercept);
  return {
    t_ref_ms: tRef,
    frames_at_t_ref: intercept,
    frames_per_ms: slope,
    nominal_frames_per_ms: nominal,
    fitted_frames_per_ms: fitted,
    slope_source: usable ? 'fit' : 'nominal',
    n_anchors: pts.length,
    envelope_quantile: ENVELOPE_QUANTILE,
    residual_rms_ms: Math.sqrt(sumSq / residuals.length) / nominal,
    residual_min_ms: (residuals[0] - intercept) / nominal,
    residual_max_ms: (residuals[residuals.length - 1] - intercept) / nominal,
    steps,
    reference_start_ms: refStart,
    reference_end_ms: refEnd,
  };
}

export function timeToFrame(fit, tMs) {
  return fit.frames_at_t_ref + fit.frames_per_ms * (tMs - fit.t_ref_ms);
}

export function frameToTime(fit, frame) {
  return fit.t_ref_ms + (frame - fit.frames_at_t_ref) / fit.frames_per_ms;
}

export function timeToSample(fit, tMs, recordingStartFrame) {
  if (!fit || !Number.isFinite(tMs)) return null;
  const value = Math.round(timeToFrame(fit, tMs) - recordingStartFrame);
  return Number.isFinite(value) ? value : null;
}

/**
 * How far the two clocks moved against each other during the round, using the
 * nominal rate so that a jump cannot hide inside a fitted slope. A large
 * range means the audio engine stalled (and audio was probably lost).
 */
export function clockDiscontinuity(anchors) {
  const d = [];
  for (const row of anchors) {
    if (Number.isFinite(row[0]) && Number.isFinite(row[1])) d.push(row[1] * 1000 - row[0]);
  }
  if (d.length < 5) return { range_ms: 0, max_step_ms: 0, n: d.length };
  const smooth = [];
  for (let i = 2; i < d.length - 2; i += 1) {
    const w = d.slice(i - 2, i + 3).sort((a, b) => a - b);
    smooth.push(w[2]);
  }
  let lo = Infinity;
  let hi = -Infinity;
  let maxStep = 0;
  for (let i = 0; i < smooth.length; i += 1) {
    if (smooth[i] < lo) lo = smooth[i];
    if (smooth[i] > hi) hi = smooth[i];
    if (i > 0) maxStep = Math.max(maxStep, Math.abs(smooth[i] - smooth[i - 1]));
  }
  return { range_ms: hi - lo, max_step_ms: maxStep, n: d.length };
}
