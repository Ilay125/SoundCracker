// Pseudonymous identifiers. No names or email addresses are ever collected.

const ALPHABET = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'; // 32 symbols, no 0/1/I/O
const PARTICIPANT_RE = /^P-[2-9A-HJ-NP-Z]{10}$/;
const PARTICIPANT_KEY = 'typeracer.participant_id';

export function isParticipantId(value) {
  return typeof value === 'string' && PARTICIPANT_RE.test(value);
}

export function newParticipantId() {
  const bytes = new Uint8Array(10);
  crypto.getRandomValues(bytes);
  let out = 'P-';
  for (const b of bytes) out += ALPHABET[b & 31];
  return out;
}

// One ID per browser, kept in localStorage so later sessions group together.
export function getParticipantId() {
  let id = null;
  try { id = window.localStorage.getItem(PARTICIPANT_KEY); } catch { /* storage blocked */ }
  if (!isParticipantId(id)) {
    id = newParticipantId();
    try { window.localStorage.setItem(PARTICIPANT_KEY, id); } catch { /* storage blocked */ }
  }
  return id;
}

// Lets someone continue under an ID they already have (another browser or device).
export function setParticipantId(value) {
  const id = String(value || '').trim().toUpperCase();
  if (!isParticipantId(id)) return null;
  try { window.localStorage.setItem(PARTICIPANT_KEY, id); } catch { /* storage blocked */ }
  return id;
}

export function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, '0'));
  return `${h.slice(0, 4).join('')}-${h.slice(4, 6).join('')}-${h.slice(6, 8).join('')}-` +
         `${h.slice(8, 10).join('')}-${h.slice(10, 16).join('')}`;
}
