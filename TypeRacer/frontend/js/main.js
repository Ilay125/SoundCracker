// App controller: screens and the session flow.
//   invite -> consent -> microphone -> hardware form (optional) -> rounds -> finish

import { Api } from './api.js';
import { APP_VERSION, TYPING, apiBase } from './config.js';
import { getParticipantId, uuid } from './ids.js';
import { HardwareForm, probeBrowserLayout, skippedHardware } from './hardware-form.js';
import { PassageBank } from './passages.js';
import { RoundController } from './round.js';
import { TypingView } from './typing-view.js';
import { UploadQueue } from './upload-queue.js';
import { Recorder } from './audio/recorder.js';

const $ = (id) => document.getElementById(id);

const api = new Api(apiBase());
const bank = new PassageBank('data/');
const view = new TypingView($('typing'));

const state = {
  appVersion: APP_VERSION,
  participantId: getParticipantId(),
  sessionId: uuid(),
  serverConfig: null,
  productBank: null,
  layoutProbe: null,
  nickname: '',         // optional; a lookup aid for deletion requests only
  hardware: null,
  consented: false,
  roundsStarted: 0,
  controller: null,     // the round in progress
  lastResult: null,     // the round awaiting a decision (review or interrupted screen)
  micLost: false,
  screen: 'loading',
};

const recorder = new Recorder({
  onTrackEvent: (type, detail) => {
    if (state.controller) state.controller.onTrackEvent(type, detail);
    if (type === 'ended') {
      state.micLost = true;
      renderReady();
    }
  },
  onLevel: ({ peak }) => {
    // 0 at -60 dBFS, full at 0 dBFS
    const dbfs = peak > 0 ? 20 * Math.log10(peak) : -100;
    const fraction = Math.min(1, Math.max(0, (dbfs + 60) / 60));
    $('meter-bar').style.width = `${(fraction * 100).toFixed(0)}%`;
    $('meter-bar').classList.toggle('hot', peak >= 0.98);
  },
});

const queue = new UploadQueue(api, () => renderRounds());
let hardwareForm = null;

// For manual debugging in the browser console and for the automated tests.
window.__typeracer = { state, recorder, queue, bank, api, results: [] };

// ------------------------------------------------------------------ screens --

function show(name) {
  state.screen = name;
  for (const section of document.querySelectorAll('main [data-screen]')) {
    section.hidden = section.dataset.screen !== name;
  }
  document.body.dataset.screen = name;
  window.scrollTo(0, 0);
}

function fatal(message) {
  $('fatal-message').textContent = message;
  show('fatal');
}

let recTimer = null;
function setRecording(on) {
  $('rec-indicator').hidden = !on;
  clearInterval(recTimer);
  if (!on) return;
  const started = performance.now();
  const tick = () => {
    const s = Math.floor((performance.now() - started) / 1000);
    $('rec-timer').textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  };
  tick();
  recTimer = setInterval(tick, 250);
}

// ---------------------------------------------------------------- API status --

async function checkApi() {
  const el = $('api-status');
  try {
    const health = await api.health();
    el.dataset.state = health.storage_writable ? 'ok' : 'warn';
    el.textContent = health.storage_writable ? 'Server: connected' : 'Server: connected, storage not writable';
    return true;
  } catch {
    el.dataset.state = 'down';
    el.textContent = 'Server: not reachable';
    return false;
  }
}

// -------------------------------------------------------------------- invite --

async function tryInvite(code) {
  await api.verifyInvite(code);
  try { window.sessionStorage.setItem('typeracer.invite', code); } catch { /* storage blocked */ }
}

async function initInvite() {
  const url = new URL(window.location.href);
  const fromLink = url.searchParams.get('invite');
  if (fromLink) {
    // keep the code out of the address bar, history and any screenshots
    url.searchParams.delete('invite');
    window.history.replaceState(null, '', url.pathname + url.search + url.hash);
  }
  let stored = null;
  try { stored = window.sessionStorage.getItem('typeracer.invite'); } catch { stored = null; }
  for (const code of [fromLink, stored]) {
    if (!code) continue;
    try {
      await tryInvite(code);
      return true;
    } catch (err) {
      $('invite-error').textContent = err.status === 401
        ? 'That invite code is not valid. Check it and try again.' : err.message;
    }
  }
  show('invite');
  $('invite-input').focus();
  return false;
}

$('invite-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const code = $('invite-input').value.trim();
  if (!code) return;
  $('invite-error').textContent = '';
  try {
    await tryInvite(code);
    afterInvite();
  } catch (err) {
    $('invite-error').textContent = err.status === 401
      ? 'That invite code is not valid. Check it and try again.' : err.message;
  }
});

function afterInvite() {
  show('intro');
  openConsent();
}

// ------------------------------------------------------------------- consent --

function fillConsent() {
  const c = (state.serverConfig && state.serverConfig.consent) || {};
  $('consent-operator').textContent = c.operator || '';
  $('consent-access').textContent = c.access_statement || '';
  $('consent-use').textContent = c.use_statement || '';
  $('consent-deletion').textContent = c.deletion_statement || '';
  $('consent-contact').textContent = c.contact || '';
  $('consent-pid').textContent = state.participantId;
  $('placeholder-banner').hidden = !(state.serverConfig && state.serverConfig.consent_has_placeholders);
}

function openConsent() {
  $('consent-check').checked = false;
  $('consent-agree').disabled = true;
  const dialog = $('consent-dialog');
  if (!dialog.open) dialog.showModal();
  dialog.querySelector('.consent-body').scrollTop = 0;
}

$('consent-check').addEventListener('change', () => {
  $('consent-agree').disabled = !$('consent-check').checked;
});
$('consent-agree').addEventListener('click', () => {
  if (!$('consent-check').checked) return;
  state.consented = true;
  $('consent-dialog').close();
  show('mic');
});
$('consent-decline').addEventListener('click', () => {
  state.consented = false;
  $('consent-dialog').close();
  show('declined');
});
// Escape must not count as agreeing or silently dismiss the dialog.
$('consent-dialog').addEventListener('cancel', (e) => e.preventDefault());
$('consent-copy-pid').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(state.participantId);
    $('consent-copy-pid').textContent = 'Copied';
  } catch { /* clipboard unavailable; the ID is visible to copy by hand */ }
});
$('intro-open-consent').addEventListener('click', openConsent);
$('declined-review').addEventListener('click', () => { show('intro'); openConsent(); });

// ---------------------------------------------------------------- microphone --

const MIC_HELP = {
  denied: 'Click the lock or microphone icon next to the address bar, set Microphone to "Allow", then press the button again. If no prompt appears, the browser or the operating system may be blocking microphone access in its privacy settings.',
  no_device: 'Plug in a microphone or enable the built-in one in your sound settings, then press the button again.',
  in_use: 'Close other apps that are using the microphone (calls, recorders), then press the button again.',
  insecure: 'Open this site through its https:// address.',
  unsupported: 'Please use a current version of Chrome, Edge or Firefox on a computer.',
  engine: 'Reload the page and try again. If it keeps happening, try another browser.',
};

async function connectMicrophone() {
  if (!state.consented) { openConsent(); return false; }
  $('mic-error').hidden = true;
  $('mic-allow').disabled = true;
  try {
    await recorder.open();
    state.micLost = false;
    return true;
  } catch (err) {
    $('mic-error-text').textContent = err.message || 'The microphone could not be opened.';
    $('mic-error-help').textContent = MIC_HELP[err.kind] || MIC_HELP.engine;
    $('mic-error').hidden = false;
    return false;
  } finally {
    $('mic-allow').disabled = false;
  }
}

$('mic-allow').addEventListener('click', async () => {
  if (await connectMicrophone()) show('hardware');
});

$('mic-reconnect').addEventListener('click', async () => {
  $('mic-reconnect-error').textContent = '';
  try {
    await recorder.open();
    state.micLost = false;
    renderReady();
  } catch (err) {
    $('mic-reconnect-error').textContent = `${err.message} ${MIC_HELP[err.kind] || ''}`;
  }
});

// ------------------------------------------------------------------ hardware --

const NICKNAME_KEY = 'typeracer.nickname';

// The nickname is saved whether the hardware questions are answered or skipped.
function readNickname() {
  const value = $('nickname-input').value.replace(/\s+/g, ' ').trim().slice(0, 40);
  try {
    if (value) window.localStorage.setItem(NICKNAME_KEY, value);
    else window.localStorage.removeItem(NICKNAME_KEY);
  } catch { /* storage blocked */ }
  return value;
}

$('hw-form').addEventListener('submit', (e) => {
  e.preventDefault();
  state.nickname = readNickname();
  state.hardware = hardwareForm.getValue(state.layoutProbe);
  hardwareForm.save();
  showReady();
});
$('hw-skip').addEventListener('click', () => {
  state.nickname = readNickname();
  state.hardware = skippedHardware(state.productBank, state.layoutProbe);
  showReady();
});

// --------------------------------------------------------------------- ready --

function renderRounds() {
  for (const list of [$('rounds-list'), $('finished-rounds')]) {
    list.textContent = '';
    for (const item of queue.items) {
      const li = document.createElement('li');
      li.dataset.roundId = item.roundId;
      li.dataset.status = item.status;
      const text = document.createElement('span');
      const what = `${item.label}${item.roundStatus === 'interrupted' ? ' (partial)' : ''}`;
      const status = {
        uploading: 'uploading…',
        uploaded: 'uploaded ✓',
        failed: `upload failed: ${item.message}`,
        rejected: `not accepted by the server: ${item.message}`,
      }[item.status];
      text.textContent = `${what}: ${status}`;
      li.appendChild(text);
      if (item.status === 'failed') {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = 'Retry upload';
        button.className = 'retry-upload';
        button.addEventListener('click', () => queue.retry(item.roundId));
        li.appendChild(button);
      }
      list.appendChild(li);
    }
  }
  $('rounds-heading').hidden = queue.items.length === 0;
  renderFinishedSummary();
}

function renderReady(note = null) {
  $('ready-title').textContent = `Round ${queue.items.length + 1}`;
  $('mic-lost').hidden = !state.micLost;
  $('start-round').disabled = state.micLost;
  if (note !== null) {
    $('ready-note').textContent = note;
    $('ready-note').hidden = !note;
  }
}

function showReady(note = '') {
  state.lastResult = null;
  renderReady(note);
  renderRounds();
  show('ready');
}

$('start-round').addEventListener('click', () => startRound());
$('end-session').addEventListener('click', () => endSession());

// --------------------------------------------------------------------- round --

const PHASE_TEXT = {
  starting: 'Starting the recording…',
  lead_in: 'Recording has started. Get ready: typing begins in a moment.',
  typing: 'Type the text below.',
  tail: 'Done! Hold on a second while the recording finishes.',
  finalizing: 'Checking the recording…',
};

async function startRound({ passage = null, retryOf = null } = {}) {
  if (state.controller) return;
  if (!recorder.isOpen) {
    state.micLost = true;
    showReady();
    return;
  }
  let chosen = passage;
  try {
    chosen = chosen || await bank.pick();
  } catch (err) {
    showReady(`The passage could not be loaded (${err.message}). Check your connection and try again.`);
    return;
  }

  view.setPassage(chosen.text);
  view.setDimmed(true);
  $('phase-banner').textContent = PHASE_TEXT.starting;
  $('phase-banner').dataset.phase = 'starting';
  $('meter-bar').style.width = '0%';
  show('round');
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();

  const controller = new RoundController({
    recorder,
    passage: chosen,
    charset: bank.charset,
    session: {
      participantId: state.participantId,
      sessionId: state.sessionId,
      roundIndex: state.roundsStarted,
      hardware: state.hardware || skippedHardware(state.productBank, state.layoutProbe),
      retryOf,
    },
    hooks: {
      onPhase: (phase) => {
        $('phase-banner').textContent = PHASE_TEXT[phase] || '';
        $('phase-banner').dataset.phase = phase;
        view.setDimmed(phase !== 'typing');
        if (phase === 'lead_in') setRecording(true);
        if (phase === 'finalizing') setRecording(false);
      },
      onKey: (record, res, engine) => {
        view.update({ pos: engine.pos, errors: engine.errors });
        if (res.feedback) view.setFeedback(res.feedback, 'rule');
        else if (res.classification === 'typo') view.setFeedback('Wrong key. Remove it with Backspace.', 'typo');
        else if (res.classification === 'match' || res.effect === 'error_removed') view.setFeedback('');
      },
    },
  });
  state.roundsStarted += 1;
  state.controller = controller;
  controller.start();
  const result = await controller.done;
  state.controller = null;
  setRecording(false);

  if (result.status === 'completed' || result.status === 'interrupted') {
    window.__typeracer.results.push({ roundId: result.roundId, status: result.status,
      metadata: result.metadata, events: result.events });
    window.__typeracer.lastResult = result;
  }
  if (result.status === 'completed') {
    bank.markUsed(result.passage.id);
    showReview(result);
  } else if (result.status === 'interrupted') {
    showInterrupted(result);
  } else if (result.status === 'discarded') {
    showReady('That round was discarded. Nothing was uploaded.');
  } else {
    const message = (result.error && result.error.message) || 'unknown error';
    if (!recorder.isOpen) state.micLost = true;
    showReady(`The round could not be recorded (${message}). Nothing was uploaded.`);
  }
}

$('discard-round').addEventListener('click', () => {
  if (state.controller) state.controller.discard();
});

// -------------------------------------------------------------------- review --

function setStats(dl, rows) {
  dl.textContent = '';
  for (const [label, value] of rows) {
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value;
    dl.append(dt, dd);
  }
}

let audioUrl = null;
function releaseAudio() {
  const audio = $('review-audio');
  audio.pause();
  audio.removeAttribute('src');
  audio.load();
  if (audioUrl) URL.revokeObjectURL(audioUrl);
  audioUrl = null;
}

function showReview(result) {
  state.lastResult = result;
  const { stats, audio, quality } = result.metadata;
  setStats($('review-stats'), [
    ['Recording length', `${audio.duration_s.toFixed(1)} s`],
    ['Speed', stats.wpm ? `${Math.round(stats.wpm)} words per minute` : 'n/a'],
    ['Accuracy', stats.accuracy !== null ? `${Math.round(stats.accuracy * 100)}%` : 'n/a'],
    ['Typos corrected', String(stats.n_typo)],
  ]);
  const list = $('review-warnings');
  list.textContent = '';
  for (const w of quality.warnings) {
    const li = document.createElement('li');
    li.dataset.code = w.code;
    li.textContent = w.message;
    list.appendChild(li);
  }
  const flags = $('review-flags');
  flags.hidden = stats.n_rejected === 0;
  flags.textContent = stats.n_rejected === 0 ? '' :
    `${stats.n_rejected} key press${stats.n_rejected === 1 ? '' : 'es'} broke a typing rule ` +
    '(for example two keys held at once). They are marked in the log; the round is still useful.';
  releaseAudio();
  audioUrl = URL.createObjectURL(result.blobs.audio);
  $('review-audio').src = audioUrl;
  show('review');
}

function submitResult(result) {
  releaseAudio();
  queue.submit(result, `Round ${queue.items.length + 1}`, state.nickname || null);
  showReady('');
}

$('review-submit').addEventListener('click', () => {
  if (state.lastResult) submitResult(state.lastResult);
});
$('review-redo').addEventListener('click', () => {
  const previous = state.lastResult;
  if (!previous) return;
  releaseAudio();
  state.lastResult = null;   // dropped: never uploaded
  startRound({ passage: previous.passage, retryOf: previous.roundId });
});
$('review-discard').addEventListener('click', () => {
  releaseAudio();
  showReady('That round was discarded. Nothing was uploaded.');
});

// --------------------------------------------------------------- interrupted --

const INTERRUPT_TEXT = {
  focus_lost: ['The typing tab lost focus, so the recording was stopped.',
    'Keep this tab in front and avoid clicking outside the page during a round.'],
  tab_hidden: ['The tab was hidden, so the recording was stopped.',
    'Keep this tab open and in front during a round.'],
  microphone_ended: ['The microphone stopped: it was unplugged, or the permission was taken away.',
    'Plug it back in if needed, click the lock or microphone icon next to the address bar, set Microphone to "Allow", then press Retry.'],
  microphone_muted: ['The microphone was muted by the computer, so the recording was stopped.',
    'Unmute the microphone (hardware switch or sound settings), then press Retry.'],
  audio_engine_stopped: ['The audio engine stopped, so the recording was stopped.',
    'Press Retry. If it keeps happening, reload the page.'],
};

function showInterrupted(result) {
  state.lastResult = result;
  const [reason, help] = INTERRUPT_TEXT[result.reason] || ['The round was interrupted.', 'Press Retry to start it again.'];
  $('interrupted-reason').textContent = reason;
  $('interrupted-help').textContent = help;
  $('interrupted-error').textContent = '';
  const typed = result.metadata.stats.chars_completed;
  $('interrupted-submit').hidden = typed < TYPING.minCharsForPartialSubmit;
  show('interrupted');
}

$('interrupted-retry').addEventListener('click', async () => {
  const previous = state.lastResult;
  if (!previous) return;
  $('interrupted-error').textContent = '';
  if (!recorder.isOpen) {
    try {
      await recorder.open();
      state.micLost = false;
    } catch (err) {
      $('interrupted-error').textContent = `${err.message} ${MIC_HELP[err.kind] || ''}`;
      return;
    }
  }
  state.lastResult = null;   // the partial recording is dropped: never uploaded
  startRound({ passage: previous.passage, retryOf: previous.roundId });
});
$('interrupted-submit').addEventListener('click', () => {
  if (!state.lastResult) return;
  bank.markUsed(state.lastResult.passage.id);
  if (!recorder.isOpen) state.micLost = true;
  submitResult(state.lastResult);
});
$('interrupted-end').addEventListener('click', () => endSession());

// -------------------------------------------------------------------- finish --

function renderFinishedSummary() {
  const done = queue.uploadedCount;
  const open = queue.unfinished.length;
  let text = `${done} round${done === 1 ? ' was' : 's were'} uploaded in this session.`;
  if (open) {
    text += ` ${open} round${open === 1 ? ' is' : 's are'} not uploaded yet: use Retry below, ` +
      'or they will be lost when you close this page.';
  }
  $('finished-summary').textContent = text;
}

async function endSession() {
  if (state.controller) await state.controller.discard();
  state.lastResult = null;
  releaseAudio();
  recorder.close();   // releases the microphone
  setRecording(false);
  $('finished-pid').textContent = state.participantId;
  $('finished-sid').textContent = state.sessionId;
  $('finished-nick').textContent = state.nickname;
  $('finished-nick').hidden = !state.nickname;
  $('finished-nick-label').hidden = !state.nickname;
  $('finished-keep').textContent = state.nickname
    ? 'To have your data deleted later, send us your nickname or your participant ID.'
    : 'Keep your participant ID if you may want your data deleted later.';
  const c = (state.serverConfig && state.serverConfig.consent) || {};
  $('finished-deletion').textContent = `${c.deletion_statement || ''} Contact: ${c.contact || ''}`;
  renderRounds();
  show('finished');
}

$('finished-new').addEventListener('click', () => window.location.reload());
$('fatal-reload').addEventListener('click', () => window.location.reload());

// Leaving the page releases the microphone. Warn first if that would lose work.
window.addEventListener('beforeunload', (e) => {
  if (state.controller || state.lastResult || queue.unfinished.length) {
    e.preventDefault();
    e.returnValue = '';
  }
});
window.addEventListener('pagehide', () => recorder.close());

// ---------------------------------------------------------------------- boot --

async function boot() {
  $('footer-pid').textContent = state.participantId;
  const reachable = await checkApi();
  setInterval(checkApi, 30000);
  if (!reachable) {
    fatal('The study server cannot be reached. Check your internet connection and reload. ' +
      'If the problem continues, tell the person who invited you.');
    return;
  }
  try {
    [state.serverConfig, state.productBank] = await Promise.all([
      api.config(), bank.fetchJson('product_bank.json'), bank.load(),
    ]);
  } catch (err) {
    fatal(`The study could not be loaded (${err.message}). Reload the page to try again.`);
    return;
  }
  state.layoutProbe = await probeBrowserLayout();
  hardwareForm = new HardwareForm($('hw-form'), state.productBank);
  try { $('nickname-input').value = window.localStorage.getItem(NICKNAME_KEY) || ''; } catch { /* storage blocked */ }
  fillConsent();
  if (await initInvite()) afterInvite();
}

boot();
