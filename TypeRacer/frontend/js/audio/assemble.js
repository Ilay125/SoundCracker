// Builds the frame-linear recording: sample i of the file is AudioContext
// frame (startFrame + i). Frames that never arrived are left as zeros at
// their true position and listed in `gaps`, so every later sample (and every
// key marker) keeps its place.

/**
 * @param {object} rec
 * @param {number} rec.startFrame  context frame of file sample 0
 * @param {number} rec.endFrame    context frame just past the last sample
 * @param {{frame:number, samples:Float32Array}[]} rec.chunks
 * @param {{frame:number, length:number}[]} [rec.noInput] blocks that had no input channel
 */
export function assembleRecording({ startFrame, endFrame, chunks, noInput = [] }) {
  const total = Math.max(0, endFrame - startFrame);
  const samples = new Float32Array(total);
  const covered = [];

  const ordered = chunks.slice().sort((a, b) => a.frame - b.frame);
  for (const chunk of ordered) {
    let fileStart = chunk.frame - startFrame;
    let src = chunk.samples;
    if (fileStart < 0) {            // chunk begins before the recording window
      src = src.subarray(Math.min(src.length, -fileStart));
      fileStart = 0;
    }
    if (fileStart >= total || src.length === 0) continue;
    if (fileStart + src.length > total) src = src.subarray(0, total - fileStart);
    samples.set(src, fileStart);
    covered.push([fileStart, fileStart + src.length]);
  }

  // merge touching or overlapping ranges into segments
  covered.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const range of covered) {
    const last = merged[merged.length - 1];
    if (last && range[0] <= last[1]) last[1] = Math.max(last[1], range[1]);
    else merged.push(range.slice());
  }

  const segments = merged.map(([a, b]) => ({
    file_start: a, context_frame_start: startFrame + a, length: b - a,
  }));

  const noInputRanges = noInput.map((b) => [b.frame - startFrame, b.frame - startFrame + b.length]);
  const gaps = [];
  let cursor = 0;
  const addGap = (a, b) => {
    if (b <= a) return;
    const reason = noInputRanges.some(([x, y]) => x < b && y > a) ? 'no_input' : 'missing_frames';
    gaps.push({ file_start: a, context_frame_start: startFrame + a, length: b - a, reason });
  };
  for (const [a, b] of merged) {
    addGap(cursor, a);
    cursor = b;
  }
  addGap(cursor, total);

  return { samples, segments, gaps };
}

/**
 * Runs of exactly-zero samples that are NOT one of the known gaps.
 *
 * A live microphone never delivers dozens of exact zeros in a row, so such a
 * run is filler the capture pipeline inserted when it briefly ran dry (an
 * underrun). Unlike a gap, the frame counter does not jump: the audio simply
 * resumes afterwards, so everything after the run is later in the file than
 * it would have been, by the length of the run.
 *
 * @returns {{file_start:number, length:number}[]}
 */
export function findSilentRuns(samples, gaps = [], minLength = 32, maxRuns = 2000) {
  const runs = [];
  const sorted = gaps.slice().sort((a, b) => a.file_start - b.file_start);
  let gapIndex = 0;
  let runStart = -1;
  const close = (end) => {
    if (runStart >= 0 && end - runStart >= minLength && runs.length < maxRuns) {
      runs.push({ file_start: runStart, length: end - runStart });
    }
    runStart = -1;
  };
  for (let i = 0; i < samples.length; i += 1) {
    while (gapIndex < sorted.length
           && i >= sorted[gapIndex].file_start + sorted[gapIndex].length) gapIndex += 1;
    const inGap = gapIndex < sorted.length && i >= sorted[gapIndex].file_start;
    if (samples[i] === 0 && !inGap) {
      if (runStart < 0) runStart = i;
    } else {
      close(i);
    }
  }
  close(samples.length);
  return runs;
}
