// Optional hardware form: dependent, searchable dropdowns driven by
// data/product_bank.json. Every answer is optional and the whole form can be
// skipped. The result stores both the stable ids and the labels shown.

import { Combobox } from './combobox.js';

const SAVE_KEY = 'typeracer.hardware_form';
const PROBE_CODES = [
  'KeyQ', 'KeyW', 'KeyY', 'KeyZ', 'KeyA', 'KeyM', 'Semicolon', 'Quote', 'Minus', 'Slash',
  'Digit2', 'Backquote', 'BracketLeft', 'IntlBackslash',
];

/** What the browser itself says the layout produces for a few keys (Chromium only). */
export async function probeBrowserLayout() {
  try {
    if (!(navigator.keyboard && navigator.keyboard.getLayoutMap)) return null;
    const map = await navigator.keyboard.getLayoutMap();
    const out = {};
    for (const code of PROBE_CODES) {
      const value = map.get(code);
      if (typeof value === 'string') out[code] = value.slice(0, 8);
    }
    return Object.keys(out).length ? out : null;
  } catch {
    return null;
  }
}

export function skippedHardware(bank, layoutProbe) {
  return {
    form_skipped: true,
    keyboard_type: null,
    brand: null,
    line: null,
    variant: null,
    product_free_text: null,
    layout: null,
    microphone_type: null,
    product_bank_version: (bank && bank.bank_version) || null,
    browser_layout_probe: layoutProbe || null,
  };
}

export class HardwareForm {
  /**
   * @param {HTMLFormElement} form the #hw-form element
   * @param {object} bank product_bank.json
   */
  constructor(form, bank) {
    this.form = form;
    this.bank = bank;
    this.levelsEl = form.querySelector('#hw-levels');
    this.freeText = form.querySelector('#hw-freetext');
    this.layoutSelect = form.querySelector('#hw-layout');
    this.pinned = [
      { id: 'other', label: bank.special_options.other },
      { id: 'unknown', label: bank.special_options.unknown },
    ];
    this.combos = [1, 2, 3].map((n) => new Combobox(form.querySelector(`#hw-level-${n}`), { label: '' }));
    this.combos[0].onChange = () => this.onLevelChange(0);
    this.combos[1].onChange = () => this.onLevelChange(1);

    for (const layout of bank.layouts) {
      const opt = document.createElement('option');
      opt.value = layout.id;
      opt.textContent = layout.label;
      this.layoutSelect.appendChild(opt);
    }
    const micBox = form.querySelector('#hw-mic-options');
    for (const mic of bank.microphone_types) {
      const label = document.createElement('label');
      label.className = 'radio';
      const input = document.createElement('input');
      input.type = 'radio';
      input.name = 'mictype';
      input.value = mic.id;
      label.append(input, ` ${mic.label}`);
      micBox.appendChild(label);
    }
    for (const radio of form.querySelectorAll('input[name="kbtype"]')) {
      radio.addEventListener('change', () => this.onTypeChange());
    }
    this.onTypeChange();
    this.restore();
  }

  get keyboardType() {
    const checked = this.form.querySelector('input[name="kbtype"]:checked');
    return checked ? checked.value : null;
  }

  section() {
    const type = this.keyboardType;
    return type === 'external' || type === 'builtin' ? this.bank[type] : null;
  }

  onTypeChange() {
    const section = this.section();
    this.levelsEl.hidden = !section;
    if (!section) return;
    section.level_labels.forEach((label, i) => this.combos[i].setLabel(label));
    this.combos[0].setOptions(section.items, this.pinned);
    this.combos[0].setHidden(false);
    this.onLevelChange(0);
  }

  /** A parent changed: refill the next level from its children and clear the rest. */
  onLevelChange(level) {
    const section = this.section();
    if (!section) return;
    for (let i = level + 1; i < 3; i += 1) {
      const parent = this.findItem(i - 1);
      const children = parent && Array.isArray(parent.children) ? parent.children : null;
      this.combos[i].setOptions(children || [], children ? this.pinned : []);
      this.combos[i].setHidden(!children);
    }
  }

  /** The bank entry currently selected at a level (null for Other / I don't know / nothing). */
  findItem(level) {
    const section = this.section();
    if (!section) return null;
    let items = section.items;
    let found = null;
    for (let i = 0; i <= level; i += 1) {
      const value = this.combos[i].value;
      found = value ? (items || []).find((it) => it.id === value.id) : null;
      if (!found) return null;
      items = found.children;
    }
    return found;
  }

  getValue(layoutProbe) {
    const type = this.keyboardType;
    const withLevels = type === 'external' || type === 'builtin';
    const pick = (i) => (withLevels && !this.combos[i].container.hidden ? this.combos[i].value : null);
    const layoutId = this.layoutSelect.value;
    const layout = this.bank.layouts.find((l) => l.id === layoutId);
    const mic = this.form.querySelector('input[name="mictype"]:checked');
    const free = withLevels ? this.freeText.value.trim().slice(0, 200) : '';
    return {
      form_skipped: false,
      keyboard_type: type,
      brand: pick(0),
      line: pick(1),
      variant: pick(2),
      product_free_text: free || null,
      layout: layout ? { id: layout.id, label: layout.label } : null,
      microphone_type: mic ? mic.value : null,
      product_bank_version: this.bank.bank_version || null,
      browser_layout_probe: layoutProbe || null,
    };
  }

  /** Remember the answers in this browser so the next session is prefilled. */
  save() {
    const v = this.getValue(null);
    const saved = {
      keyboard_type: v.keyboard_type,
      ids: [v.brand, v.line, v.variant].map((c) => (c ? c.id : null)),
      free: v.product_free_text,
      layout: v.layout ? v.layout.id : '',
      mic: v.microphone_type,
    };
    try { window.localStorage.setItem(SAVE_KEY, JSON.stringify(saved)); } catch { /* storage blocked */ }
  }

  restore() {
    let saved = null;
    try { saved = JSON.parse(window.localStorage.getItem(SAVE_KEY) || 'null'); } catch { saved = null; }
    if (!saved || typeof saved !== 'object') return;
    const type = this.form.querySelector(`input[name="kbtype"][value="${saved.keyboard_type}"]`);
    if (type) {
      type.checked = true;
      this.onTypeChange();
      (saved.ids || []).forEach((id, i) => {
        if (id && i < 3 && !this.combos[i].container.hidden && this.combos[i].setValueById(id)) {
          this.onLevelChange(i);
        }
      });
      if (typeof saved.free === 'string') this.freeText.value = saved.free;
    }
    if (saved.layout && this.bank.layouts.some((l) => l.id === saved.layout)) {
      this.layoutSelect.value = saved.layout;
    }
    const mic = this.form.querySelector(`input[name="mictype"][value="${saved.mic}"]`);
    if (mic) mic.checked = true;
  }
}
