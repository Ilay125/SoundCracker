// Microphone session: one getUserMedia stream and one AudioContext, reused for
// every round. Audio is captured only between start() and stop(); outside
// that window the worklet drops every block.

import { TIMING } from '../config.js';

// Processing that would alter key-click sounds is requested off. The browser
// may ignore a request; what it actually applied is read back from
// track.getSettings() and stored with every round.
export const REQUESTED_CONSTRAINTS = {
  channelCount: 1,
  echoCancellation: false,
  noiseSuppression: false,
  autoGainControl: false,
  voiceIsolation: false,
};

const STRIP_SETTINGS = new Set(['deviceId', 'groupId']);   // device identifiers are not collected

export class MicrophoneError extends Error {
  constructor(message, kind) {
    super(message);
    this.kind = kind;   // 'denied' | 'no_device' | 'in_use' | 'unsupported' | 'insecure' | 'engine'
  }
}

function describeGetUserMediaError(err) {
  const name = err && err.name;
  if (name === 'NotAllowedError' || name === 'SecurityError') {
    return new MicrophoneError('Microphone access was blocked.', 'denied');
  }
  if (name === 'NotFoundError' || name === 'OverconstrainedError') {
    return new MicrophoneError('No microphone was found on this computer.', 'no_device');
  }
  if (name === 'NotReadableError' || name === 'AbortError') {
    return new MicrophoneError('The microphone is busy or could not be started.', 'in_use');
  }
  return new MicrophoneError(`The microphone could not be opened (${name || 'unknown error'}).`, 'engine');
}

export class Recorder {
  /**
   * @param {object} [handlers]
   * @param {(type:string, detail?:object)=>void} [handlers.onTrackEvent] 'ended' | 'mute' | 'unmute' | 'context_state'
   * @param {(level:{rms:number, peak:number})=>void} [handlers.onLevel] called while recording
   */
  constructor({ onTrackEvent = () => {}, onLevel = () => {} } = {}) {
    this.onTrackEvent = onTrackEvent;
    this.onLevel = onLevel;
    this.stream = null;
    this.track = null;
    this.context = null;
    this.node = null;
    this.source = null;
    this.sink = null;
    this.current = null;     // the recording in progress
    this.anchorTimer = null;
    this.openCount = 0;      // how many times getUserMedia succeeded this page load
  }

  get isOpen() {
    return !!(this.track && this.track.readyState === 'live' && this.context
              && this.context.state !== 'closed');
  }

  get isRecording() { return !!this.current; }

  async open() {
    if (this.isOpen) return;
    this.close();
    if (!window.isSecureContext) {
      throw new MicrophoneError('Microphone access needs a secure (https) page.', 'insecure');
    }
    if (!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)
        || !(window.AudioContext && window.AudioWorkletNode)) {
      throw new MicrophoneError('This browser cannot record audio the way this study needs.', 'unsupported');
    }

    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { ...REQUESTED_CONSTRAINTS }, video: false });
    } catch (err) {
      throw describeGetUserMediaError(err);
    }
    this.openCount += 1;
    this.stream = stream;
    this.track = stream.getAudioTracks()[0];

    try {
      const settings = this.track.getSettings ? this.track.getSettings() : {};
      // Run the audio graph at the microphone's own rate when the browser
      // tells us what it is, so the capture path is not resampled.
      const rate = settings.sampleRate;
      let context = null;
      if (Number.isFinite(rate) && rate >= 8000 && rate <= 96000) {
        try { context = new AudioContext({ sampleRate: rate, latencyHint: 'interactive' }); } catch { context = null; }
      }
      if (!context) context = new AudioContext({ latencyHint: 'interactive' });
      this.context = context;
      await context.audioWorklet.addModule(new URL('./recorder-worklet.js', import.meta.url));

      this.source = context.createMediaStreamSource(stream);
      this.node = new AudioWorkletNode(context, 'typeracer-recorder', {
        numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1],
      });
      // The node writes silence to its output; routing it through a muted
      // gain to the destination keeps the graph pulled in every browser
      // without ever playing the microphone back.
      this.sink = context.createGain();
      this.sink.gain.value = 0;
      this.source.connect(this.node);
      this.node.connect(this.sink);
      this.sink.connect(context.destination);
      this.node.port.onmessage = (event) => this.onWorkletMessage(event.data);

      if (context.state !== 'running') await context.resume();
    } catch (err) {
      this.close();
      if (err instanceof MicrophoneError) throw err;
      throw new MicrophoneError(`The audio engine could not start (${err && err.message}).`, 'engine');
    }

    this.track.addEventListener('ended', () => this.onTrackEvent('ended'));
    this.track.addEventListener('mute', () => this.onTrackEvent('mute'));
    this.track.addEventListener('unmute', () => this.onTrackEvent('unmute'));
    this.context.addEventListener('statechange', () => {
      if (this.context) this.onTrackEvent('context_state', { state: this.context.state });
    });
  }

  // What the browser reports about the capture path. Stored, not acted on.
  describe() {
    const settings = {};
    const raw = this.track && this.track.getSettings ? this.track.getSettings() : {};
    for (const [key, value] of Object.entries(raw)) {
      if (!STRIP_SETTINGS.has(key) && (typeof value !== 'object' || value === null)) settings[key] = value;
    }
    const ctx = this.context;
    const num = (v) => (Number.isFinite(v) ? v : null);
    return {
      requested_constraints: { ...REQUESTED_CONSTRAINTS },
      track_settings: settings,
      context: {
        sample_rate: ctx ? ctx.sampleRate : 0,
        base_latency_s: ctx ? num(ctx.baseLatency) : null,
        output_latency_s: ctx ? num(ctx.outputLatency) : null,
        state: ctx ? ctx.state : null,
      },
      reported_latency: {
        base_latency_s: ctx ? num(ctx.baseLatency) : null,
        output_latency_s: ctx ? num(ctx.outputLatency) : null,
        track_latency_s: num(raw.latency),
      },
    };
  }

  contextTime() {
    return this.context ? this.context.currentTime : null;
  }

  // One clock anchor, in ANCHOR_COLUMNS order (see clock-map.js).
  takeAnchor() {
    const ctx = this.context;
    if (!ctx) return null;
    const now = performance.now();
    const contextTime = ctx.currentTime;
    let outContext = null;
    let outPerf = null;
    if (ctx.getOutputTimestamp) {
      try {
        const ts = ctx.getOutputTimestamp();
        if (ts && Number.isFinite(ts.contextTime) && Number.isFinite(ts.performanceTime)
            && ts.performanceTime > 0) {
          outContext = ts.contextTime;
          outPerf = ts.performanceTime;
        }
      } catch { /* not available */ }
    }
    return [now, contextTime, outContext, outPerf];
  }

  pushAnchor() {
    if (!this.current) return;
    const anchor = this.takeAnchor();
    if (anchor) this.current.anchors.push(anchor);
  }

  onWorkletMessage(msg) {
    const cur = this.current;
    if (!cur || !msg || msg.id !== cur.id) return;
    if (msg.type === 'started') {
      cur.startFrame = msg.frame;
      cur.resolveStarted();
    } else if (msg.type === 'audio') {
      cur.chunks.push({ frame: msg.frame, samples: msg.samples });
      let sum = 0;
      let peak = 0;
      const s = msg.samples;
      for (let i = 0; i < s.length; i += 1) {
        const a = Math.abs(s[i]);
        if (a > peak) peak = a;
        sum += a * a;
      }
      this.onLevel({ rms: Math.sqrt(sum / Math.max(1, s.length)), peak });
    } else if (msg.type === 'no_input') {
      cur.noInput.push({ frame: msg.frame, length: msg.length });
    } else if (msg.type === 'stopped') {
      cur.endFrame = msg.endFrame;
      cur.maxChannels = msg.maxChannels;
      cur.resolveStopped();
    }
  }

  // Reconnects the microphone to the graph through a brand-new source node.
  // The same stream is reused, so no new permission prompt. Why: the browser
  // keeps a small buffer between the microphone and the audio graph, and its
  // fill level (which is extra delay) can change while the page sits idle,
  // for example when the audio engine stalls between rounds. A new node
  // starts with an empty buffer, so every round begins from the same state.
  resetSource() {
    try { this.source.disconnect(); } catch { /* not connected */ }
    this.source = this.context.createMediaStreamSource(this.stream);
    this.source.connect(this.node);
  }

  /** Starts capturing. Resolves once the first block of this recording exists. */
  async start(id) {
    if (!this.isOpen) throw new MicrophoneError('The microphone is not connected.', 'engine');
    if (this.current) throw new Error('a recording is already in progress');
    if (this.context.state !== 'running') {
      try { await this.context.resume(); } catch { /* handled by the timeout below */ }
    }
    this.resetSource();
    // let the new node's buffer fill before the first recorded block
    await new Promise((resolve) => setTimeout(resolve, TIMING.sourceSettleMs));
    if (!this.isOpen) throw new MicrophoneError('The microphone is not connected.', 'engine');
    if (this.current) throw new Error('a recording is already in progress');
    const cur = {
      id, chunks: [], noInput: [], anchors: [], startFrame: null, endFrame: null, maxChannels: 0,
    };
    const started = new Promise((resolve) => { cur.resolveStarted = resolve; });
    cur.stopped = new Promise((resolve) => { cur.resolveStopped = resolve; });
    this.current = cur;
    this.pushAnchor();
    this.node.port.postMessage({ cmd: 'start', id });

    let timer;
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new MicrophoneError('The audio engine did not start.', 'engine')),
        TIMING.startTimeoutMs);
    });
    try {
      await Promise.race([started, timeout]);
    } catch (err) {
      this.node.port.postMessage({ cmd: 'stop', id });
      this.current = null;
      throw err;
    } finally {
      clearTimeout(timer);
    }
    this.pushAnchor();
    this.anchorTimer = setInterval(() => this.pushAnchor(), TIMING.anchorIntervalMs);
  }

  /** Stops capturing and returns everything recorded since start(). */
  async stop() {
    const cur = this.current;
    if (!cur) return null;
    this.pushAnchor();
    clearInterval(this.anchorTimer);
    this.anchorTimer = null;
    this.node.port.postMessage({ cmd: 'stop', id: cur.id });
    // If the audio thread has died the answer never comes; do not hang.
    await Promise.race([cur.stopped, new Promise((resolve) => setTimeout(resolve, 1500))]);
    this.pushAnchor();
    this.current = null;

    let endFrame = cur.endFrame;
    if (endFrame === null || endFrame === undefined) {
      endFrame = cur.startFrame;
      for (const c of cur.chunks) endFrame = Math.max(endFrame, c.frame + c.samples.length);
      for (const b of cur.noInput) endFrame = Math.max(endFrame, b.frame + b.length);
    }
    return {
      id: cur.id,
      sampleRate: this.context ? this.context.sampleRate : 0,
      startFrame: cur.startFrame,
      endFrame,
      chunks: cur.chunks,
      noInput: cur.noInput,
      anchors: cur.anchors,
      maxChannels: cur.maxChannels,
    };
  }

  /** Releases the microphone and the audio engine. */
  close() {
    clearInterval(this.anchorTimer);
    this.anchorTimer = null;
    this.current = null;
    if (this.stream) {
      for (const t of this.stream.getTracks()) {
        try { t.stop(); } catch { /* already stopped */ }
      }
    }
    if (this.context && this.context.state !== 'closed') {
      this.context.close().catch(() => {});
    }
    this.stream = null;
    this.track = null;
    this.context = null;
    this.node = null;
    this.source = null;
    this.sink = null;
  }
}
