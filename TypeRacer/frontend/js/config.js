// Tunable constants for the browser app. Edit here; no build step is needed.

export const APP_VERSION = '0.1.0';
export const SCHEMA_VERSION = 1;

export const TIMING = {
  leadInMs: 1500,          // recording runs this long before typing is enabled
  tailMs: 1000,            // recording continues this long after the last key is released
  maxReleaseWaitMs: 3000,  // stop waiting for key releases after this long
  anchorIntervalMs: 50,    // how often a clock anchor is taken while recording
  startTimeoutMs: 4000,    // give up if the audio engine does not start
  sourceSettleMs: 300,     // wait after reconnecting the microphone node, before recording
  uploadTimeoutMs: 180000,
};

export const TYPING = {
  maxErrorBuffer: 8,          // uncorrected typos allowed before input is ignored
  minCharsForPartialSubmit: 10,
};

export const QUALITY = {
  silencePeak: 1e-4,            // below this peak the recording counts as silent (-80 dBFS)
  silenceRmsDbfs: -80,
  clipLevel: 0.999,
  clipSamplesWarn: 5,
  keySnrWarnDb: 6,
  keySnrMinKeys: 5,
  voicedSecondsWarn: 0.6,
  clockRangeWarnMs: 25,
  dropoutWarnMs: 20,            // lost audio during typing, in total, before a dropout warning
};

// The API lives on the same origin in production. When the frontend is served
// separately during development (for example `python -m http.server` in
// frontend/), open the page as  http://localhost:5500/?api=http://localhost:8000
// The override is honoured on localhost only, so a crafted link cannot point a
// participant's browser at another server.
export function apiBase() {
  const host = window.location.hostname;
  const local = host === 'localhost' || host === '127.0.0.1' || host === '[::1]';
  if (!local) return '';
  const params = new URLSearchParams(window.location.search);
  const fromQuery = params.get('api');
  if (fromQuery) {
    try {
      const url = new URL(fromQuery);
      const base = url.origin;
      window.sessionStorage.setItem('typeracer.api_base', base);
      return base;
    } catch { /* ignore a malformed value */ }
  }
  return window.sessionStorage.getItem('typeracer.api_base') || '';
}
