// Renders the passage and the immediate feedback for a round.

export class TypingView {
  /** @param {HTMLElement} root element containing the data-role parts used below */
  constructor(root) {
    this.root = root;
    this.passageEl = root.querySelector('[data-role="passage"]');
    this.feedbackEl = root.querySelector('[data-role="feedback"]');
    this.progressEl = root.querySelector('[data-role="progress"]');
    this.progressTextEl = root.querySelector('[data-role="progress-text"]');
    this.spans = [];
    this.errorEl = null;
    this.feedbackTimer = null;
  }

  setPassage(text) {
    this.text = text;
    this.passageEl.textContent = '';
    this.spans = [];
    for (const ch of text) {
      const span = document.createElement('span');
      span.className = 'ch';
      span.textContent = ch;
      this.passageEl.appendChild(span);
      this.spans.push(span);
    }
    this.errorEl = document.createElement('span');
    this.errorEl.className = 'err-buf';
    this.errorEl.hidden = true;
    this.update({ pos: 0, errors: [] });
    this.setFeedback('');
  }

  /** @param {{pos:number, errors:string[]}} state */
  update({ pos, errors }) {
    for (let i = 0; i < this.spans.length; i += 1) {
      const span = this.spans[i];
      span.classList.toggle('done', i < pos);
      span.classList.toggle('current', i === pos);
      span.classList.toggle('blocked', i === pos && errors.length > 0);
    }
    // Mistyped characters are shown in red just before the expected one.
    if (errors.length > 0 && pos < this.spans.length) {
      this.errorEl.textContent = errors.map((c) => (c === ' ' ? '␣' : c)).join('');
      this.errorEl.hidden = false;
      this.passageEl.insertBefore(this.errorEl, this.spans[pos]);
    } else {
      this.errorEl.hidden = true;
      if (this.errorEl.parentNode) this.errorEl.parentNode.removeChild(this.errorEl);
    }
    const fraction = this.spans.length ? pos / this.spans.length : 0;
    this.progressEl.style.width = `${(fraction * 100).toFixed(1)}%`;
    this.progressTextEl.textContent = `${pos} / ${this.spans.length}`;
    this.root.dataset.pos = String(pos);
    this.root.dataset.errors = String(errors.length);
  }

  setDimmed(dimmed) {
    this.passageEl.classList.toggle('dimmed', dimmed);
  }

  /** Shows a rule or typo message; it clears itself after a moment. */
  setFeedback(message, kind = 'rule') {
    clearTimeout(this.feedbackTimer);
    this.feedbackEl.textContent = message || '';
    this.feedbackEl.dataset.kind = message ? kind : '';
    this.feedbackEl.classList.remove('flash');
    if (message) {
      void this.feedbackEl.offsetWidth;   // restart the CSS animation
      this.feedbackEl.classList.add('flash');
      this.feedbackTimer = setTimeout(() => {
        this.feedbackEl.textContent = '';
        this.feedbackEl.dataset.kind = '';
      }, 3500);
    }
  }
}
