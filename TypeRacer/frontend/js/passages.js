// Passage bank access. The bank lives in data/passages/: index.json lists the
// files and how many passages each holds; a file is fetched only when one of
// its passages is picked.
//
// Selection is uniform over the whole bank and never depends on the hardware
// the participant reported.

const SEEN_KEY = 'typeracer.seen_passages';

export class PassageBank {
  constructor(baseUrl = 'data/') {
    this.baseUrl = baseUrl;
    this.index = null;
    this.charset = null;
    this.files = new Map();
    this.sessionSeen = new Set();
    this.browserSeen = new Set();
    try {
      const stored = JSON.parse(window.localStorage.getItem(SEEN_KEY) || '[]');
      if (Array.isArray(stored)) this.browserSeen = new Set(stored);
    } catch { /* storage blocked or corrupt */ }
  }

  async fetchJson(path) {
    const response = await fetch(`${this.baseUrl}${path}`, { cache: 'no-cache' });
    if (!response.ok) throw new Error(`Could not load ${path} (${response.status})`);
    return response.json();
  }

  async load() {
    [this.index, this.charset] = await Promise.all([
      this.fetchJson('passages/index.json'), this.fetchJson('charset.json'),
    ]);
    this.allowed = new Set(this.charset.characters);
    this.total = this.index.files.reduce((n, f) => n + f.count, 0);
    if (!this.total) throw new Error('The passage bank is empty.');
    return this;
  }

  async file(name) {
    if (!this.files.has(name)) {
      const doc = await this.fetchJson(`passages/${name}`);
      this.files.set(name, doc.passages || []);
    }
    return this.files.get(name);
  }

  async at(globalIndex) {
    let offset = globalIndex;
    for (const f of this.index.files) {
      if (offset < f.count) return (await this.file(f.file))[offset];
      offset -= f.count;
    }
    return null;
  }

  usable(p) {
    return p && typeof p.text === 'string' && p.text.length > 0
      && [...p.text].every((c) => this.allowed.has(c));
  }

  /**
   * A random passage not yet used in this session and, while possible, not
   * yet seen in this browser.
   */
  async pick() {
    if (this.browserSeen.size >= this.total) this.browserSeen.clear();
    let fallback = null;
    for (let attempt = 0; attempt < 400; attempt += 1) {
      const p = await this.at(Math.floor(Math.random() * this.total));
      if (!this.usable(p) || this.sessionSeen.has(p.id)) continue;
      if (!this.browserSeen.has(p.id) || attempt >= 60) return this.decorate(p);
      fallback = fallback || p;
    }
    if (fallback) return this.decorate(fallback);
    // Every passage was used in this session: start over.
    this.sessionSeen.clear();
    return this.decorate(await this.at(Math.floor(Math.random() * this.total)));
  }

  decorate(p) {
    return {
      id: p.id, kind: p.kind || null, text: p.text,
      bank_version: this.index.bank_version || null,
      charset_id: this.charset.id || null,
    };
  }

  /** Call when a passage has been typed, so it is not offered again. */
  markUsed(id) {
    this.sessionSeen.add(id);
    this.browserSeen.add(id);
    try {
      window.localStorage.setItem(SEEN_KEY, JSON.stringify([...this.browserSeen]));
    } catch { /* storage blocked */ }
  }
}
