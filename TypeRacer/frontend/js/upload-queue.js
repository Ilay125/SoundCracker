// Uploads each submitted round on its own, as soon as it is submitted.
//
// A round keeps its id and its exact bytes until the server confirms it, so
// "Retry" re-sends the same thing and the server cannot store it twice. One
// round failing does not affect rounds already uploaded or later ones.

export class UploadQueue {
  /**
   * @param {import('./api.js').Api} api
   * @param {() => void} onChange called whenever any item's status changes
   */
  constructor(api, onChange = () => {}) {
    this.api = api;
    this.onChange = onChange;
    this.items = [];
  }

  /** Hand over a finished round result; uploading starts immediately. */
  submit(result, label, nickname = null) {
    const item = {
      roundId: result.roundId,
      label,
      nickname,
      passageId: result.passage.id,
      roundStatus: result.status,
      status: 'uploading',     // uploading | uploaded | failed | rejected
      message: '',
      attempts: 0,
      blobs: result.blobs,
      response: null,
    };
    this.items.push(item);
    this.send(item);
    return item;
  }

  retry(roundId) {
    const item = this.items.find((it) => it.roundId === roundId);
    if (item && item.status === 'failed') this.send(item);
  }

  async send(item) {
    item.status = 'uploading';
    item.message = '';
    item.attempts += 1;
    this.onChange();
    try {
      item.response = await this.api.uploadRound(item.roundId, item.blobs, item.nickname);
      item.status = 'uploaded';
      item.blobs = null;   // the server has it; free the memory
    } catch (err) {
      const problems = err.problems && err.problems.length ? ` (${err.problems.slice(0, 2).join('; ')})` : '';
      item.message = `${err.message || 'Upload failed.'}${problems}`;
      // A retry cannot fix a round the server refuses as invalid or conflicting.
      item.status = err.retryable === false && err.status !== 401 ? 'rejected' : 'failed';
      if (item.status === 'rejected') item.blobs = null;
    }
    this.onChange();
  }

  get unfinished() {
    return this.items.filter((it) => it.status === 'uploading' || it.status === 'failed');
  }

  get uploadedCount() {
    return this.items.filter((it) => it.status === 'uploaded').length;
  }
}
