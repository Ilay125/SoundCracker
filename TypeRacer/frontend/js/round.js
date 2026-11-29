// One typing round from "Start" to a finished result:
//   recording starts -> lead-in -> typing -> all keys released -> tail -> stop
// or an interruption (focus lost, microphone lost) or a discard.
//
// Keyboard and focus listeners are attached only while the recording runs.
// The result holds the three files to upload: audio.wav, events.json and
// metadata.json. Nothing is uploaded from here.

import { APP_VERSION, SCHEMA_VERSION, TIMING, TYPING } from './config.js';
import { uuid } from './ids.js';
import { createEngine } from './typing-engine.js';
import { assembleRecording, findSilentRuns } from './audio/assemble.js';
import {
  ANCHOR_COLUMNS, CLOCK_DESCRIPTION, CLOCK_METHOD, clockDiscontinuity, fitClock, frameToTime,
  timeToSample,
} from './audio/clock-map.js';
import { analyzeQuality } from './audio/quality.js';
import { encodeWavFloat32, sha256Hex } from './audio/wav.js';

const CLEAN_PRESS = new Set(['match', 'typo', 'edit']);
const NEVER_PREVENT = /^(F\d{1,2}|Escape)$/;

function clip(text, max) {
  return String(text ?? '').slice(0, max);
}

function jsonBlob(value) {
  return new Blob([JSON.stringify(value)], { type: 'application/json' });
}

export class RoundController {
  /**
   * @param {object} opts
   * @param {import('./audio/recorder.js').Recorder} opts.recorder
   * @param {{id:string, kind:string, text:string, bank_version:string, charset_id:string}} opts.passage
   * @param {{characters:string, us_key_map:object}} opts.charset
   * @param {object} opts.session {participantId, sessionId, roundIndex, hardware, retryOf}
   * @param {object} [opts.hooks] {onPhase, onKey, onProgress}
   */
  constructor({ recorder, passage, charset, session, hooks = {} }) {
    this.recorder = recorder;
    this.passage = passage;
    this.charset = charset;
    this.session = session;
    this.hooks = hooks;
    this.roundId = uuid();
    this.state = 'idle';   // idle | starting | lead_in | typing | tail | finalizing | done
    this.seq = 0;
    this.keyEvents = [];
    this.timeline = [];
    this.bySeq = new Map();
    this.times = {
      round_start_ms: null, typing_enabled_ms: null, passage_completed_ms: null, round_end_ms: null,
    };
    this.firstTypingKeyMs = null;
    this.eventTimeUnreliable = false;
    this.timers = new Set();
    this.engine = createEngine({
      text: passage.text,
      characters: charset.characters,
      usKeyMap: charset.us_key_map,
      maxErrors: TYPING.maxErrorBuffer,
    });
    this.done = new Promise((resolve) => { this.resolveDone = resolve; });

    this.onKey = this.onKey.bind(this);
    this.onBlur = this.onBlur.bind(this);
    this.onFocus = this.onFocus.bind(this);
    this.onVisibility = this.onVisibility.bind(this);
  }

  // ------------------------------------------------------------ lifecycle --

  async start() {
    if (this.state !== 'idle') return;
    this.state = 'starting';
    this.wallClockStart = new Date().toISOString();
    this.times.round_start_ms = performance.now();
    this.pushTimeline('round_start', this.times.round_start_ms, 'performance.now', {
      round_index: this.session.roundIndex, passage_id: this.passage.id,
    });
    try {
      await this.recorder.start(this.roundId);
    } catch (err) {
      this.state = 'done';
      this.resolveDone({ status: 'error', roundId: this.roundId, error: err });
      return;
    }
    if (this.state !== 'starting') {
      // discarded while the engine was starting: stop what just began, keep nothing
      try { await this.recorder.stop(); } catch { /* nothing to keep */ }
      return;
    }
    // Reserve the sequence number now; the time is filled in from the clock
    // mapping once the recording is complete.
    this.recordingStartEntry = this.pushTimeline('recording_start', null, 'clock_mapping', null);
    this.attach();
    this.setPhase('lead_in');
    this.after(TIMING.leadInMs, () => this.enableTyping());
    if (!document.hasFocus() || document.visibilityState === 'hidden') {
      this.interrupt('focus_lost', { at: 'start' });
    }
  }

  enableTyping() {
    if (this.state !== 'lead_in') return;
    this.times.typing_enabled_ms = performance.now();
    this.pushTimeline('typing_enabled', this.times.typing_enabled_ms, 'performance.now', null);
    this.setPhase('typing');
  }

  setPhase(phase) {
    this.state = phase;
    this.engine.phase = phase;
    if (this.hooks.onPhase) this.hooks.onPhase(phase);
  }

  after(ms, fn) {
    const id = setTimeout(() => { this.timers.delete(id); fn(); }, ms);
    this.timers.add(id);
    return id;
  }

  clearTimers() {
    for (const id of this.timers) clearTimeout(id);
    this.timers.clear();
  }

  attach() {
    window.addEventListener('keydown', this.onKey, true);
    window.addEventListener('keyup', this.onKey, true);
    window.addEventListener('blur', this.onBlur);
    window.addEventListener('focus', this.onFocus);
    document.addEventListener('visibilitychange', this.onVisibility);
    this.attached = true;
  }

  detach() {
    if (!this.attached) return;
    window.removeEventListener('keydown', this.onKey, true);
    window.removeEventListener('keyup', this.onKey, true);
    window.removeEventListener('blur', this.onBlur);
    window.removeEventListener('focus', this.onFocus);
    document.removeEventListener('visibilitychange', this.onVisibility);
    this.attached = false;
  }

  get active() {
    return this.state === 'lead_in' || this.state === 'typing' || this.state === 'tail';
  }

  // --------------------------------------------------------------- events --

  pushTimeline(type, timeMs, timeSource, detail) {
    const entry = {
      seq: this.seq, type, time_ms: timeMs, time_source: timeSource,
      est_sample_offset: null, detail: detail || null,
    };
    this.seq += 1;
    this.timeline.push(entry);
    return entry;
  }

  onKey(e) {
    if (!this.active || !e.isTrusted) return;
    const handlerTime = performance.now();
    const contextTime = this.recorder.contextTime();
    const mod = (name) => (e.getModifierState ? e.getModifierState(name) : false);
    if (!Number.isFinite(e.timeStamp) || Math.abs(e.timeStamp - handlerTime) > 2000) {
      this.eventTimeUnreliable = true;   // this browser's event clock is not performance.now()
    }

    const record = {
      seq: this.seq,
      type: e.type,
      event_time_ms: Number.isFinite(e.timeStamp) ? e.timeStamp : handlerTime,
      handler_time_ms: handlerTime,
      handler_context_time_s: Number.isFinite(contextTime) ? contextTime : null,
      est_sample_offset: null,
      code: clip(e.code, 40),
      key: clip(e.key, 40),
      location: Math.min(3, Math.max(0, e.location | 0)),
      repeat: !!e.repeat,
      modifiers: {
        shift: !!e.shiftKey, ctrl: !!e.ctrlKey, alt: !!e.altKey, meta: !!e.metaKey,
        caps_lock: mod('CapsLock'), num_lock: mod('NumLock'), alt_graph: mod('AltGraph'),
      },
      is_composing: !!e.isComposing,
      phase: this.engine.phase,
    };
    this.seq += 1;

    const input = {
      seq: record.seq, code: record.code, key: record.key, location: record.location,
      repeat: record.repeat, shift: record.modifiers.shift, ctrl: record.modifiers.ctrl,
      alt: record.modifiers.alt, meta: record.modifiers.meta,
      capsLock: record.modifiers.caps_lock, isComposing: record.is_composing,
    };
    const res = e.type === 'keydown' ? this.engine.keyDown(input) : this.engine.keyUp(input);

    record.expected_char = res.expected_char;
    record.passage_pos = res.passage_pos;
    record.error_buffer_len = res.error_buffer_len;
    record.classification = res.classification;
    record.rejection_reason = res.rejection_reason;
    record.effect = res.effect;
    record.flags = res.flags;
    record.paired_seq = res.paired_seq;
    this.keyEvents.push(record);
    this.bySeq.set(record.seq, record);

    for (const seq of res.retro_flag_seqs) {
      const earlier = this.bySeq.get(seq);
      if (earlier && !earlier.flags.includes('overlap')) earlier.flags.push('overlap');
    }
    if (e.type === 'keyup' && res.paired_seq !== null) {
      const down = this.bySeq.get(res.paired_seq);
      if (down) down.paired_seq = record.seq;
    }
    if (e.type === 'keydown' && record.phase === 'typing' && this.firstTypingKeyMs === null
        && CLEAN_PRESS.has(record.classification)) {
      this.firstTypingKeyMs = record.event_time_ms;
    }

    // Keep the browser from acting on the key (scrolling on Space, activating
    // a focused button, quick-find) but leave real shortcuts alone.
    if (!e.ctrlKey && !e.altKey && !e.metaKey && !NEVER_PREVENT.test(e.key)) e.preventDefault();

    if (this.hooks.onKey) this.hooks.onKey(record, res, this.engine);

    if (res.completed_now) this.onPassageCompleted(handlerTime);
    else if (this.state === 'tail' && this.waitingForRelease && this.engine.allReleased()) {
      this.beginTail();
    }
  }

  onPassageCompleted(now) {
    this.times.passage_completed_ms = now;
    this.pushTimeline('passage_completed', now, 'performance.now', null);
    this.setPhase('tail');
    this.waitingForRelease = true;
    // The final key is still down here; wait for its release, then the tail.
    this.releaseTimer = this.after(TIMING.maxReleaseWaitMs, () => this.beginTail());
  }

  beginTail() {
    if (!this.waitingForRelease || this.state !== 'tail') return;
    this.waitingForRelease = false;
    clearTimeout(this.releaseTimer);
    this.timers.delete(this.releaseTimer);
    this.after(TIMING.tailMs, () => this.finish('completed', null));
  }

  onBlur(e) {
    if (!this.active) return;
    this.pushTimeline('window_blur', performance.now(), 'performance.now', null);
    this.interrupt('focus_lost', null);
  }

  onFocus() {
    if (!this.active) return;
    this.pushTimeline('window_focus', performance.now(), 'performance.now', null);
  }

  onVisibility() {
    if (!this.active) return;
    const hidden = document.visibilityState === 'hidden';
    this.pushTimeline(hidden ? 'visibility_hidden' : 'visibility_visible', performance.now(),
      'performance.now', null);
    if (hidden) this.interrupt('tab_hidden', null);
  }

  /** Microphone events forwarded by the app while this round is active. */
  onTrackEvent(type, detail) {
    if (!this.active) return;
    const name = { ended: 'track_ended', mute: 'track_mute', unmute: 'track_unmute',
      context_state: 'audio_context_state' }[type] || `track_${type}`;
    this.pushTimeline(name, performance.now(), 'performance.now', detail || null);
    if (type === 'ended') this.interrupt('microphone_ended', null);
    else if (type === 'mute') this.interrupt('microphone_muted', null);
    else if (type === 'context_state' && detail && detail.state !== 'running') {
      this.interrupt('audio_engine_stopped', detail);
    }
  }

  interrupt(reason, detail) {
    if (!this.active) return;
    this.pushTimeline('interruption', performance.now(), 'performance.now',
      { reason, ...(detail || {}) });
    this.finish('interrupted', reason);
  }

  /** Stops the recording and throws everything away. Nothing can be uploaded afterwards. */
  async discard() {
    if (this.state === 'done' || this.state === 'finalizing') return;
    const wasRecording = this.active;
    this.state = 'done';
    this.clearTimers();
    this.detach();
    if (wasRecording || this.recorder.isRecording) {
      try { await this.recorder.stop(); } catch { /* nothing to keep anyway */ }
    }
    this.keyEvents = [];
    this.timeline = [];
    this.resolveDone({ status: 'discarded', roundId: this.roundId });
  }

  async finish(status, reason) {
    if (!this.active) return;
    this.state = 'finalizing';
    this.clearTimers();
    this.detach();
    this.times.round_end_ms = performance.now();
    this.pushTimeline('round_end', this.times.round_end_ms, 'performance.now',
      { status, reason: reason || null });
    const recordingEndEntry = this.pushTimeline('recording_end', null, 'clock_mapping', null);
    if (this.hooks.onPhase) this.hooks.onPhase('finalizing');
    try {
      const recording = await this.recorder.stop();
      const result = await this.buildResult(status, reason, recording, recordingEndEntry);
      this.state = 'done';
      this.resolveDone(result);
    } catch (err) {
      this.state = 'done';
      this.resolveDone({ status: 'error', roundId: this.roundId, error: err });
    }
  }

  // --------------------------------------------------------------- result --

  async buildResult(status, reason, recording, recordingEndEntry) {
    if (!recording || recording.startFrame === null || recording.endFrame <= recording.startFrame) {
      throw new Error('No audio was captured for this round.');
    }
    const { sampleRate, startFrame, endFrame, anchors } = recording;
    const assembled = assembleRecording(recording);
    const silentRuns = findSilentRuns(assembled.samples, assembled.gaps);
    const fit = fitClock(anchors, sampleRate);
    if (!fit) throw new Error('No clock anchors were recorded; the round cannot be aligned.');

    const source = this.eventTimeUnreliable ? 'handler' : 'event.timeStamp';
    const toSample = (tMs) => timeToSample(fit, tMs, startFrame);
    for (const ev of this.keyEvents) {
      ev.est_sample_offset = toSample(source === 'handler' ? ev.handler_time_ms : ev.event_time_ms);
    }
    const recordingStartMs = frameToTime(fit, startFrame);
    const recordingEndMs = frameToTime(fit, endFrame);
    this.recordingStartEntry.time_ms = recordingStartMs;
    this.recordingStartEntry.est_sample_offset = 0;
    this.recordingStartEntry.detail = { context_frame: startFrame };
    recordingEndEntry.time_ms = recordingEndMs;
    recordingEndEntry.est_sample_offset = assembled.samples.length;
    recordingEndEntry.detail = { context_frame: endFrame };
    for (const entry of this.timeline) {
      if (entry.time_source !== 'clock_mapping') entry.est_sample_offset = toSample(entry.time_ms);
    }

    const lastSeq = this.keyEvents.length ? this.keyEvents[this.keyEvents.length - 1].seq : 0;
    const timeOf = (ev) => (source === 'handler' ? ev.handler_time_ms : ev.event_time_ms);
    const flaggedIntervals = this.engine.finish(lastSeq).map((iv) => {
      const first = this.bySeq.get(iv.start_seq);
      const last = this.bySeq.get(iv.end_seq);
      const startMs = first ? timeOf(first) : recordingStartMs;
      const endMs = iv.closed_by === 'round_end' || !last ? recordingEndMs : timeOf(last);
      return {
        type: iv.type,
        start_seq: iv.start_seq,
        end_seq: iv.end_seq,
        start_time_ms: startMs,
        end_time_ms: endMs,
        start_sample: toSample(startMs),
        end_sample: toSample(endMs),
        codes: iv.codes,
        key_event_seqs: iv.key_event_seqs,
        closed_by: iv.closed_by,
      };
    });

    // ---- quality (advisory) ----
    const cleanKeydowns = this.keyEvents
      .filter((ev) => ev.type === 'keydown' && CLEAN_PRESS.has(ev.classification)
        && !ev.flags.includes('overlap') && ev.est_sample_offset !== null)
      .map((ev) => ev.est_sample_offset);
    const typingSamples = this.keyEvents
      .filter((ev) => ev.phase === 'typing' && ev.est_sample_offset !== null)
      .map((ev) => ev.est_sample_offset);
    const typingSpan = typingSamples.length
      ? [Math.min(...typingSamples), Math.max(...typingSamples)] : null;
    const quality = analyzeQuality(assembled.samples, sampleRate, {
      typingSpan,
      keydownSamples: cleanKeydowns, gaps: assembled.gaps, silentRuns,
      clock: clockDiscontinuity(anchors),
    });
    for (const w of quality.warnings) {
      this.pushTimeline('quality_warning', performance.now(), 'performance.now', { code: w.code });
    }

    // ---- stats ----
    const count = (pred) => this.keyEvents.reduce((n, ev) => n + (pred(ev) ? 1 : 0), 0);
    const nMatch = count((ev) => ev.classification === 'match');
    const nTypo = count((ev) => ev.classification === 'typo');
    const typingEnd = this.times.passage_completed_ms ?? this.times.round_end_ms;
    const typingDuration = this.firstTypingKeyMs !== null ? Math.max(0, typingEnd - this.firstTypingKeyMs) : null;
    const stats = {
      passage_length: this.passage.text.length,
      chars_completed: this.engine.pos,
      typing_duration_ms: typingDuration,
      n_keydown: count((ev) => ev.type === 'keydown'),
      n_keyup: count((ev) => ev.type === 'keyup'),
      n_match: nMatch,
      n_typo: nTypo,
      n_edit: count((ev) => ev.classification === 'edit'),
      n_rejected: count((ev) => ev.classification === 'rejected'),
      n_flagged_intervals: flaggedIntervals.length,
      wpm: typingDuration && typingDuration > 0 ? (this.engine.pos / 5) / (typingDuration / 60000) : null,
      accuracy: nMatch + nTypo > 0 ? nMatch / (nMatch + nTypo) : null,
    };

    // ---- files ----
    const wav = encodeWavFloat32(assembled.samples, sampleRate);
    const audioSha = await sha256Hex(wav);
    const mic = this.recorder.describe();

    const metadata = {
      schema_version: SCHEMA_VERSION,
      app_version: APP_VERSION,
      participant_id: this.session.participantId,
      session_id: this.session.sessionId,
      round_id: this.roundId,
      round_index: this.session.roundIndex,
      status,
      interruption_reason: status === 'interrupted' ? (reason || 'unknown') : null,
      retry_of: this.session.retryOf || null,
      passage: {
        id: this.passage.id,
        kind: this.passage.kind || null,
        text: this.passage.text,
        bank_version: this.passage.bank_version || null,
        charset_id: this.passage.charset_id || null,
      },
      hardware: this.session.hardware,
      client: {
        user_agent: clip(navigator.userAgent, 600),
        platform: clip(navigator.platform || '', 120) || null,
        language: clip(navigator.language || '', 40) || null,
      },
      timing: {
        clock: 'performance.now',
        performance_time_origin_ms: performance.timeOrigin,
        wall_clock_start_iso: this.wallClockStart,
        event_time_source: source,
        round_start_ms: this.times.round_start_ms,
        recording_start_ms: recordingStartMs,
        typing_enabled_ms: this.times.typing_enabled_ms,
        passage_completed_ms: this.times.passage_completed_ms,
        recording_end_ms: recordingEndMs,
        round_end_ms: this.times.round_end_ms,
      },
      audio: {
        container: 'wav',
        encoding: 'pcm_f32le',
        sample_rate: sampleRate,
        channels: 1,
        num_samples: assembled.samples.length,
        duration_s: assembled.samples.length / sampleRate,
        sha256: audioSha,
        mono_method: 'channel_0',
        source_channels_observed: recording.maxChannels || null,
        lead_in_ms: TIMING.leadInMs,
        tail_ms: TIMING.tailMs,
        requested_constraints: mic.requested_constraints,
        track_settings: mic.track_settings,
        context: mic.context,
        recording_start_frame: startFrame,
        recording_end_frame: endFrame,
        segments: assembled.segments,
        gaps: assembled.gaps,
        silent_runs: silentRuns,
      },
      clock: {
        method: CLOCK_METHOD,
        description: CLOCK_DESCRIPTION,
        latency_correction_s: 0,
        fit,
        anchor_columns: ANCHOR_COLUMNS,
        anchors,
        reported_latency: mic.reported_latency,
      },
      quality,
      stats,
    };
    const events = {
      schema_version: SCHEMA_VERSION,
      round_id: this.roundId,
      key_events: this.keyEvents,
      timeline: this.timeline,
      flagged_intervals: flaggedIntervals,
    };

    return {
      status,
      reason: reason || null,
      roundId: this.roundId,
      passage: this.passage,
      metadata,
      events,
      samples: assembled.samples,
      blobs: {
        audio: new Blob([wav], { type: 'audio/wav' }),
        events: jsonBlob(events),
        metadata: jsonBlob(metadata),
      },
    };
  }
}
