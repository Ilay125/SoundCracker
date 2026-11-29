// A small searchable dropdown (ARIA combobox with a listbox popup).
//
// Options are {id, label}. "Pinned" options (Other, I don't know) stay
// visible whatever is typed in the search box.

let counter = 0;

export class Combobox {
  /**
   * @param {HTMLElement} container empty element to build into
   * @param {object} opts {label, placeholder}
   */
  constructor(container, { label, placeholder = 'Type to search' }) {
    counter += 1;
    this.id = `combo-${counter}`;
    this.options = [];
    this.pinned = [];
    this.selected = null;
    this.active = -1;
    this.visible = [];
    this.onChange = () => {};

    container.classList.add('combo');
    this.container = container;
    this.labelEl = document.createElement('label');
    this.labelEl.htmlFor = `${this.id}-input`;
    this.labelEl.textContent = label;
    this.input = document.createElement('input');
    this.input.type = 'text';
    this.input.id = `${this.id}-input`;
    this.input.placeholder = placeholder;
    this.input.autocomplete = 'off';
    this.input.spellcheck = false;
    this.input.setAttribute('role', 'combobox');
    this.input.setAttribute('aria-autocomplete', 'list');
    this.input.setAttribute('aria-expanded', 'false');
    this.input.setAttribute('aria-controls', `${this.id}-list`);
    this.list = document.createElement('ul');
    this.list.id = `${this.id}-list`;
    this.list.setAttribute('role', 'listbox');
    this.list.hidden = true;
    container.append(this.labelEl, this.input, this.list);

    this.input.addEventListener('focus', () => this.open());
    this.input.addEventListener('input', () => { this.open(); });
    this.input.addEventListener('keydown', (e) => this.onKeyDown(e));
    this.input.addEventListener('blur', () => this.onBlur());
    // mousedown, not click: it runs before the input's blur closes the list
    this.list.addEventListener('mousedown', (e) => {
      const item = e.target.closest('li[data-index]');
      if (!item) return;
      e.preventDefault();
      this.choose(this.visible[Number(item.dataset.index)]);
    });
  }

  setLabel(text) { this.labelEl.textContent = text; }

  setOptions(options, pinned = []) {
    this.options = options.slice();
    this.pinned = pinned.slice();
    this.setValue(null, { silent: true });
  }

  setDisabled(disabled) {
    this.input.disabled = disabled;
    this.container.classList.toggle('disabled', disabled);
    if (disabled) this.close();
  }

  setHidden(hidden) { this.container.hidden = hidden; }

  get value() { return this.selected ? { id: this.selected.id, label: this.selected.label } : null; }

  setValue(option, { silent = false } = {}) {
    this.selected = option || null;
    this.input.value = option ? option.label : '';
    if (!silent) this.onChange(this.value);
  }

  /** Select by id if that option exists (used to restore a saved form). */
  setValueById(id, { silent = true } = {}) {
    const found = [...this.options, ...this.pinned].find((o) => o.id === id);
    if (found) this.setValue(found, { silent });
    return !!found;
  }

  filtered() {
    const typed = this.input.value.trim().toLowerCase();
    const showAll = !typed || (this.selected && this.selected.label.toLowerCase() === typed);
    const matches = showAll ? this.options
      : this.options.filter((o) => o.label.toLowerCase().includes(typed));
    return [...matches, ...this.pinned];
  }

  open() {
    if (this.input.disabled) return;
    this.visible = this.filtered();
    this.list.textContent = '';
    this.visible.forEach((option, index) => {
      const li = document.createElement('li');
      li.setAttribute('role', 'option');
      li.id = `${this.id}-opt-${index}`;
      li.dataset.index = String(index);
      li.dataset.optionId = option.id;
      li.textContent = option.label;
      if (this.pinned.includes(option)) li.classList.add('pinned');
      if (this.selected && option.id === this.selected.id) li.setAttribute('aria-selected', 'true');
      this.list.appendChild(li);
    });
    this.active = -1;
    this.list.hidden = this.visible.length === 0;
    this.input.setAttribute('aria-expanded', String(!this.list.hidden));
  }

  close() {
    this.list.hidden = true;
    this.active = -1;
    this.input.setAttribute('aria-expanded', 'false');
    this.input.removeAttribute('aria-activedescendant');
  }

  highlight(index) {
    const items = this.list.children;
    if (!items.length) return;
    this.active = (index + items.length) % items.length;
    for (let i = 0; i < items.length; i += 1) items[i].classList.toggle('active', i === this.active);
    items[this.active].scrollIntoView({ block: 'nearest' });
    this.input.setAttribute('aria-activedescendant', items[this.active].id);
  }

  onKeyDown(e) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (this.list.hidden) this.open();
      this.highlight(this.active + 1);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (this.list.hidden) this.open();
      this.highlight(this.active - 1);
    } else if (e.key === 'Enter') {
      if (!this.list.hidden) {
        e.preventDefault();
        const pick = this.active >= 0 ? this.visible[this.active]
          : (this.visible.length === 1 ? this.visible[0] : null);
        if (pick) this.choose(pick);
      }
    } else if (e.key === 'Escape') {
      this.close();
      this.input.value = this.selected ? this.selected.label : '';
    }
  }

  onBlur() {
    const typed = this.input.value.trim().toLowerCase();
    if (!typed) {
      if (this.selected) this.setValue(null);
    } else if (!this.selected || this.selected.label.toLowerCase() !== typed) {
      // accept an exact label typed by hand, otherwise fall back to the selection
      const exact = [...this.options, ...this.pinned].find((o) => o.label.toLowerCase() === typed);
      if (exact) this.setValue(exact);
      else this.input.value = this.selected ? this.selected.label : '';
    }
    this.close();
  }

  choose(option) {
    this.setValue(option);
    this.close();
  }
}
