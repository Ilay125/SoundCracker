// AudioWorklet processor: hands raw microphone blocks to the page, each tagged
// with the AudioContext frame index of its first sample.
//
// Outside a recording it drops every block: nothing is buffered or posted.
// It never modifies samples and never skips a block silently: a block that
// arrives without an input channel is reported as "no_input" so the page can
// zero-fill it at the right position.

const CHUNK_FRAMES = 2048;

class RecorderProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.recording = false;
    this.startPending = false;
    this.stopPending = false;
    this.id = null;
    this.buf = new Float32Array(CHUNK_FRAMES);
    this.bufLen = 0;
    this.bufStartFrame = 0;
    this.maxChannels = 0;
    this.port.onmessage = (event) => {
      const msg = event.data || {};
      if (msg.cmd === 'start') {
        this.id = msg.id;
        this.startPending = true;
        this.stopPending = false;
      } else if (msg.cmd === 'stop') {
        if (this.recording) {
          this.stopPending = true;
        } else {
          // start never took effect; answer so the page does not wait forever
          this.startPending = false;
          this.port.postMessage({ type: 'stopped', id: msg.id, endFrame: null, maxChannels: 0 });
        }
      }
    };
  }

  flush() {
    if (this.bufLen === 0) return;
    const out = this.buf.slice(0, this.bufLen);
    this.port.postMessage(
      { type: 'audio', id: this.id, frame: this.bufStartFrame, samples: out }, [out.buffer]);
    this.bufLen = 0;
  }

  process(inputs) {
    // currentFrame, currentTime and sampleRate are AudioWorkletGlobalScope globals.
    if (this.startPending) {
      this.startPending = false;
      this.recording = true;
      this.bufLen = 0;
      this.maxChannels = 0;
      this.port.postMessage({
        type: 'started', id: this.id, frame: currentFrame, contextTime: currentTime, sampleRate,
      });
    }
    if (!this.recording) return true;

    const input = inputs[0];
    const channel = input && input.length > 0 ? input[0] : null;
    let blockLength = 128;
    if (channel) {
      blockLength = channel.length;
      if (input.length > this.maxChannels) this.maxChannels = input.length;
      const contiguous = this.bufStartFrame + this.bufLen === currentFrame;
      if (this.bufLen > 0 && (!contiguous || this.bufLen + blockLength > this.buf.length)) {
        this.flush();
      }
      if (this.bufLen === 0) this.bufStartFrame = currentFrame;
      this.buf.set(channel, this.bufLen);   // channel 0 only; no mixing
      this.bufLen += blockLength;
    } else {
      this.flush();
      this.port.postMessage({ type: 'no_input', id: this.id, frame: currentFrame, length: blockLength });
    }

    if (this.stopPending) {
      this.stopPending = false;
      this.recording = false;
      this.flush();
      this.port.postMessage({
        type: 'stopped', id: this.id, endFrame: currentFrame + blockLength, maxChannels: this.maxChannels,
      });
    }
    return true;
  }
}

registerProcessor('typeracer-recorder', RecorderProcessor);
