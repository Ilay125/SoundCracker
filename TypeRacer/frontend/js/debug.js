// Diagnostics page: API reachability, data files, microphone report, key events.
// Nothing on this page is uploaded.

import { Api } from './api.js';
import { apiBase } from './config.js';
import { Recorder } from './audio/recorder.js';
import { assembleRecording } from './audio/assemble.js';
import { clockDiscontinuity, fitClock } from './audio/clock-map.js';
import { levelMetrics } from './audio/quality.js';

const $ = (id) => document.getElementById(id);
const api = new Api(apiBase());

function row(table, name, ok, detail) {
  const tr = document.createElement('tr');
  const th = document.createElement('th');
  th.textContent = name;
  const state = document.createElement('td');
  state.textContent = ok === null ? '' : (ok ? 'OK' : 'FAILED');
  state.className = ok === null ? '' : (ok ? 'ok' : 'bad');
  const td = document.createElement('td');
  td.textContent = detail;
  tr.append(th, state, td);
  table.appendChild(tr);
}

async function checkApi() {
  const table = $('api-table');
  table.textContent = '';
  row(table, 'Page origin', null, window.location.origin);
  row(table, 'API base', null, api.base || '(same origin)');
  try {
    const health = await api.health();
    row(table, 'GET /api/health', true, JSON.stringify(health));
    row(table, 'Storage writable', !!health.storage_writable, String(health.storage_writable));
  } catch (err) {
    row(table, 'GET /api/health', false, `${err.message} (status ${err.status || 'none'})`);
  }
  try {
    const cfg = await api.config();
    row(table, 'GET /api/config', true,
      `app ${cfg.app_version}, schema ${cfg.schema_version}, max upload ${cfg.limits.max_upload_bytes} bytes`);
    row(table, 'Consent text filled in', !cfg.consent_has_placeholders,
      cfg.consent_has_placeholders ? 'still contains REPLACE placeholders' : 'yes');
  } catch (err) {
    row(table, 'GET /api/config', false, err.message);
  }
}

async function checkEnvironment() {
  const table = $('env-table');
  table.textContent = '';
  const fetchJson = async (path) => {
    const r = await fetch(path, { cache: 'no-cache' });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  };
  for (const [name, path, describe] of [
    ['Passage index', 'data/passages/index.json', (d) => `${d.total} passages in ${d.files.length} files, version ${d.bank_version}`],
    ['Character set', 'data/charset.json', (d) => `${d.id}: ${d.characters.length} characters`],
    ['Product bank', 'data/product_bank.json', (d) => `version ${d.bank_version}: ${d.external.items.length} keyboard brands, ${d.builtin.items.length} laptop makers`],
  ]) {
    try {
      row(table, name, true, describe(await fetchJson(path)));
    } catch (err) {
      row(table, name, false, `${path}: ${err.message}`);
    }
  }
  row(table, 'Secure context (needed for the microphone)', window.isSecureContext, window.location.protocol);
  row(table, 'getUserMedia', !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia), '');
  row(table, 'AudioWorklet', !!(window.AudioContext && window.AudioWorkletNode), '');
  row(table, 'AudioContext.getOutputTimestamp (stored for audit only)',
    !!(window.AudioContext && AudioContext.prototype.getOutputTimestamp), '');
  row(table, 'Keyboard layout map (optional)', null,
    navigator.keyboard && navigator.keyboard.getLayoutMap ? 'available' : 'not available in this browser');
  row(table, 'User agent', null, navigator.userAgent);
}

async function micTest() {
  const out = $('mic-output');
  const recorder = new Recorder();
  out.textContent = 'Asking for the microphone...';
  try {
    await recorder.open();
    out.textContent = 'Recording two seconds...';
    await recorder.start('diagnostic');
    await new Promise((resolve) => setTimeout(resolve, 2000));
    const rec = await recorder.stop();
    const assembled = assembleRecording(rec);
    const level = levelMetrics(assembled.samples);
    const fit = fitClock(rec.anchors, rec.sampleRate);
    const report = {
      ...recorder.describe(),
      recording: {
        sample_rate: rec.sampleRate,
        samples: assembled.samples.length,
        seconds: assembled.samples.length / rec.sampleRate,
        source_channels_observed: rec.maxChannels,
        segments: assembled.segments.length,
        gaps: assembled.gaps,
        peak: level.peak,
        peak_dbfs: level.peak > 0 ? 20 * Math.log10(level.peak) : null,
        rms_dbfs: level.rms > 0 ? 20 * Math.log10(level.rms) : null,
        clipped_samples: level.clipped,
      },
      clock: { anchors: rec.anchors.length, fit, discontinuity: clockDiscontinuity(rec.anchors) },
    };
    out.textContent = JSON.stringify(report, null, 2);
  } catch (err) {
    out.textContent = `Failed: ${err.message} (${err.kind || err.name || 'error'})`;
  } finally {
    recorder.close();
  }
}

let viewing = false;
const lines = [];
function onKey(e) {
  const delta = (performance.now() - e.timeStamp).toFixed(2);
  lines.push(`${e.type.padEnd(7)} code=${e.code.padEnd(12)} key=${JSON.stringify(e.key).padEnd(12)} ` +
    `loc=${e.location} repeat=${e.repeat} shift=${e.shiftKey} ctrl=${e.ctrlKey} alt=${e.altKey} ` +
    `caps=${e.getModifierState('CapsLock')} timeStamp=${e.timeStamp.toFixed(2)} handler_delay_ms=${delta}`);
  while (lines.length > 30) lines.shift();
  $('keys-output').textContent = lines.join('\n');
  if (!e.ctrlKey && !e.altKey && !e.metaKey) e.preventDefault();
}

$('keys-toggle').addEventListener('click', () => {
  viewing = !viewing;
  $('keys-toggle').textContent = viewing ? 'Stop viewer' : 'Start viewer';
  $('keys-toggle').blur();
  if (viewing) {
    lines.length = 0;
    $('keys-output').textContent = 'Press some keys...';
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('keyup', onKey, true);
  } else {
    window.removeEventListener('keydown', onKey, true);
    window.removeEventListener('keyup', onKey, true);
    $('keys-output').textContent = 'Viewer is off.';
  }
});
$('api-recheck').addEventListener('click', checkApi);
$('mic-test').addEventListener('click', micTest);

checkApi();
checkEnvironment();
