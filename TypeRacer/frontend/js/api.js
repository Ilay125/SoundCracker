// Thin client for the backend API.

import { TIMING } from './config.js';

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'network', problems = [], retryable = true } = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.problems = problems;
    this.retryable = retryable;
  }
}

async function readError(response) {
  let body = null;
  try { body = await response.json(); } catch { /* not JSON */ }
  const code = (body && body.error) || `http_${response.status}`;
  const message = (body && body.message) || `The server answered ${response.status}.`;
  // 4xx answers will not change on retry, except "try again later" ones.
  const retryable = response.status >= 500 || response.status === 429 || response.status === 408;
  return new ApiError(message, {
    status: response.status, code, problems: (body && body.problems) || [], retryable,
  });
}

export class Api {
  constructor(base = '') {
    this.base = base.replace(/\/$/, '');
    this.inviteCode = null;
  }

  url(path) { return `${this.base}${path}`; }

  async getJson(path) {
    let response;
    try {
      response = await fetch(this.url(path), { cache: 'no-store' });
    } catch (err) {
      throw new ApiError('The server cannot be reached.', { code: 'network' });
    }
    if (!response.ok) throw await readError(response);
    return response.json();
  }

  health() { return this.getJson('/api/health'); }
  config() { return this.getJson('/api/config'); }

  async verifyInvite(code) {
    // A code is sent in a request header, which can only carry plain ASCII. Anything else
    // can never be a valid code, so say so instead of failing with a network-style error.
    if (!/^[\x21-\x7e]+$/.test(code)) {
      throw new ApiError('That invite code is not valid.', { status: 401, code: 'invalid_invite', retryable: false });
    }
    let response;
    try {
      response = await fetch(this.url('/api/invite/verify'), {
        method: 'POST', headers: { 'X-Invite-Code': code }, cache: 'no-store',
      });
    } catch (err) {
      throw new ApiError('The server cannot be reached.', { code: 'network' });
    }
    if (!response.ok) throw await readError(response);
    this.inviteCode = code;
    return true;
  }

  // Uploads one round. The same roundId and bytes can be sent again safely:
  // the server answers "already_stored" instead of creating a duplicate.
  // `nickname` is optional and travels beside the round, not inside it: the server keeps
  // it in a separate lookup file for deletion requests.
  async uploadRound(roundId, { audio, events, metadata }, nickname = null) {
    const form = new FormData();
    form.append('metadata', metadata, 'metadata.json');
    form.append('events', events, 'events.json');
    form.append('audio', audio, 'audio.wav');
    if (nickname) form.append('nickname', nickname);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMING.uploadTimeoutMs);
    let response;
    try {
      response = await fetch(this.url(`/api/rounds/${encodeURIComponent(roundId)}`), {
        method: 'PUT', body: form, signal: controller.signal, cache: 'no-store',
        headers: { 'X-Invite-Code': this.inviteCode || '' },
      });
    } catch (err) {
      const timedOut = err && err.name === 'AbortError';
      throw new ApiError(timedOut ? 'The upload timed out.' : 'The upload could not reach the server.',
        { code: timedOut ? 'timeout' : 'network' });
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) throw await readError(response);
    return response.json();
  }
}
