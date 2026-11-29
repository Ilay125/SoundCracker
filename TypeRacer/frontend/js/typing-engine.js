// Typing rules as a pure state machine: no DOM, no clocks, no audio.
//
// Feed it keydown/keyup descriptions; it answers how each event is classified
// and whether the passage advances. The round controller does the logging.
//
// Classifications
//   match     the expected character, passage advances
//   typo      a valid character that is not the expected one (enters the error buffer)
//   edit      Backspace
//   modifier  a Shift key going down
//   release   any keyup
//   rejected  a rule violation; never advances; see rejection_reason
//
// Rule violations (rejection_reason)
//   not_active      key pressed during the lead-in or the tail
//   composition     IME / dead-key composition
//   repeat          auto-repeat from a held key
//   modifier_combo  Ctrl, Alt or Meta involved
//   overlap         another non-Shift key was still held
//   numpad          key on the numeric keypad
//   both_shifts     both Shift keys held
//   unsupported_key a key that produces no character (Enter, Tab, arrows, ...)
//   caps_lock       a letter typed with Caps Lock on
//   unsupported_char a character outside the configured set

export const SHIFT_CODES = new Set(['ShiftLeft', 'ShiftRight']);
const MODIFIER_CODES = new Set([
  'ControlLeft', 'ControlRight', 'AltLeft', 'AltRight', 'MetaLeft', 'MetaRight', 'OSLeft', 'OSRight',
]);
const MODIFIER_KEYS = new Set(['Control', 'Alt', 'Meta', 'OS', 'AltGraph', 'Fn', 'Hyper', 'Super']);
const COMPOSITION_KEYS = new Set(['Process', 'Dead', 'Unidentified']);

export const FEEDBACK = {
  overlap: 'Release each key before pressing the next one.',
  numpad: 'Use the number keys in the top row, not the numpad.',
  repeat: 'Press each key once; do not hold it down.',
  modifier_combo: 'Avoid Ctrl, Alt and other shortcut keys during a round.',
  both_shifts: 'Use one Shift key at a time.',
  caps_lock: 'Caps Lock is on. Turn it off and use Shift for capitals.',
  unsupported_key: 'That key is not used in this exercise.',
  unsupported_char: 'That character is not part of this exercise. Is your keyboard set to English (US)?',
  composition: 'Turn off the input method or dead keys for this exercise.',
  buffer_full: 'Use Backspace to remove the mistakes before going on.',
};

/**
 * @param {object} opts
 * @param {string} opts.text        the passage
 * @param {string} opts.characters  supported characters (charset.json "characters")
 * @param {object} [opts.usKeyMap]  charset.json "us_key_map", used to flag layout mismatches
 * @param {number} [opts.maxErrors] size of the typo buffer
 */
export function createEngine({ text, characters, usKeyMap = {}, maxErrors = 8 }) {
  const allowed = new Set(characters);
  const heldKeys = new Map();   // code -> seq of its keydown (non-Shift keys)
  const heldShift = new Map();  // code -> seq of its keydown
  const intervals = [];         // closed overlap intervals
  let cluster = null;           // the open overlap interval, if any
  let pos = 0;
  let errors = [];
  let phase = 'lead_in';
  let completed = false;

  function base() {
    return {
      expected_char: pos < text.length ? text[pos] : null,
      passage_pos: pos,
      error_buffer_len: errors.length,
      classification: null,
      rejection_reason: null,
      effect: 'none',
      flags: [],
      paired_seq: null,
      retro_flag_seqs: [],   // earlier keydowns that must now be flagged 'overlap'
      feedback: null,
      completed_now: false,
    };
  }

  function reject(res, reason, { silent = false } = {}) {
    res.classification = 'rejected';
    res.rejection_reason = reason;
    if (!silent) res.feedback = FEEDBACK[reason] || null;
    return res;
  }

  function noteInCluster(ev, res) {
    if (!cluster) return;
    if (!res.flags.includes('overlap')) res.flags.push('overlap');
    cluster.key_event_seqs.push(ev.seq);
  }

  function closeCluster(endSeq, closedBy) {
    intervals.push({
      type: 'overlap',
      start_seq: cluster.start_seq,
      end_seq: Math.max(endSeq, cluster.start_seq),
      codes: [...cluster.codes],
      key_event_seqs: cluster.key_event_seqs.slice(),
      closed_by: closedBy,
    });
    cluster = null;
  }

  function keyDown(ev) {
    const res = base();
    const isShift = SHIFT_CODES.has(ev.code) || ev.key === 'Shift';
    const isModifier = MODIFIER_CODES.has(ev.code) || MODIFIER_KEYS.has(ev.key);

    if (isShift) {
      res.classification = 'modifier';
      if (ev.repeat) {
        res.flags.push('repeat');   // a held Shift auto-repeats; harmless
      } else {
        heldShift.set(ev.code, ev.seq);
        if (heldShift.size > 1) res.flags.push('both_shifts');
      }
      noteInCluster(ev, res);
      return res;
    }

    if (isModifier) {
      reject(res, 'modifier_combo', { silent: phase !== 'typing' || ev.repeat });
      noteInCluster(ev, res);
      return res;
    }

    // The event's own modifier state is authoritative: if it says Shift is
    // up, forget any Shift whose keyup we never saw.
    if (!ev.shift) heldShift.clear();

    if (ev.repeat) {
      reject(res, phase === 'typing' ? 'repeat' : 'not_active', { silent: phase !== 'typing' });
      noteInCluster(ev, res);
      return res;
    }

    // Track the physical press whatever happens to it below.
    heldKeys.delete(ev.code);   // a second keydown without a keyup: the old one is stale
    const overlapping = heldKeys.size > 0;
    if (overlapping && !cluster) {
      const heldSeqs = [...heldKeys.values()].sort((a, b) => a - b);
      cluster = {
        start_seq: heldSeqs[0],
        codes: new Set(heldKeys.keys()),
        key_event_seqs: heldSeqs.slice(),
      };
      res.retro_flag_seqs = heldSeqs.slice();
    }
    heldKeys.set(ev.code, ev.seq);
    if (cluster) {
      cluster.codes.add(ev.code);
      noteInCluster(ev, res);
    }

    if (phase !== 'typing') return reject(res, 'not_active', { silent: true });
    if (ev.isComposing || COMPOSITION_KEYS.has(ev.key)) return reject(res, 'composition');
    if (ev.ctrl || ev.alt || ev.meta) return reject(res, 'modifier_combo');
    if (overlapping) return reject(res, 'overlap');
    if (ev.location === 3 || (ev.code || '').startsWith('Numpad')) return reject(res, 'numpad');
    if (heldShift.size > 1) return reject(res, 'both_shifts');

    if (ev.code === 'Backspace' || ev.key === 'Backspace') {
      res.classification = 'edit';
      if (errors.length > 0) {
        errors.pop();
        res.effect = 'error_removed';
      }
      return res;
    }

    if (typeof ev.key !== 'string' || ev.key.length !== 1) return reject(res, 'unsupported_key');
    if (ev.capsLock && /[A-Za-z]/.test(ev.key)) return reject(res, 'caps_lock');
    if (!allowed.has(ev.key)) return reject(res, 'unsupported_char');

    const us = usKeyMap[ev.key];
    if (us && (us.code !== ev.code || us.shift !== !!ev.shift)) res.flags.push('layout_mismatch');

    if (errors.length === 0 && ev.key === text[pos]) {
      res.classification = 'match';
      res.effect = 'advance';
      pos += 1;
      if (pos >= text.length) {
        completed = true;
        res.completed_now = true;
      }
      return res;
    }

    res.classification = 'typo';
    if (errors.length < maxErrors) {
      errors.push(ev.key);
      res.effect = 'error_added';
    } else {
      res.feedback = FEEDBACK.buffer_full;
    }
    return res;
  }

  function keyUp(ev) {
    const res = base();
    res.classification = 'release';
    const isShift = SHIFT_CODES.has(ev.code) || ev.key === 'Shift';
    const map = isShift ? heldShift : heldKeys;
    if (map.has(ev.code)) {
      res.paired_seq = map.get(ev.code);
      map.delete(ev.code);
    }
    if (cluster) {
      noteInCluster(ev, res);
      if (heldKeys.size === 0) closeCluster(ev.seq, 'release');
    }
    return res;
  }

  return {
    keyDown,
    keyUp,
    get pos() { return pos; },
    get errors() { return errors.slice(); },
    get phase() { return phase; },
    set phase(value) { phase = value; },
    get completed() { return completed; },
    get length() { return text.length; },
    get intervals() { return intervals.slice(); },
    allReleased() { return heldKeys.size === 0 && heldShift.size === 0; },
    // Forget held keys (after focus loss their keyups never arrive).
    resetHeld() { heldKeys.clear(); heldShift.clear(); },
    // Call once when the round ends: closes an overlap that is still open.
    finish(lastSeq) {
      if (cluster) closeCluster(lastSeq, 'round_end');
      return intervals.slice();
    },
  };
}
