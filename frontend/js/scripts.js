/* Scripts tab — compact list of executed scripts; click a row to open the
   full script (description, stats, error, code) in a large modal overlay. */

const Scripts = {
  runId: null,
  entries: [],
  open: false,

  init() {
    this.list = document.getElementById('scripts-list');
  },

  async load(runId) {
    this.runId = runId;
    if (!runId) { this.render(); return; }
    try {
      const data = await API.scripts(runId);
      this.entries = Array.isArray(data) ? data : (data.scripts || []);
    } catch (e) {
      this.entries = [];
    }
    this.render();
  },

  render() {
    const list = this.list;
    if (!list) return;
    list.innerHTML = '';

    if (!this.entries.length) {
      const p = document.createElement('p');
      p.className = 'empty';
      p.textContent = 'No scripts executed yet.';
      list.appendChild(p);
      return;
    }

    for (const entry of this.entries) {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'script-row';
      row.title = 'Click to view script';

      const order = document.createElement('span');
      order.className = 'script-order';
      order.textContent = entry.order ?? '•';

      const main = document.createElement('span');
      main.className = 'script-main';

      const name = document.createElement('span');
      name.className = 'script-name';
      name.textContent = entry.name || entry.script_name || 'script';
      main.appendChild(name);

      const stats = document.createElement('span');
      stats.className = 'script-stats';
      stats.textContent = this.formatStats(entry);
      main.appendChild(stats);

      const status = document.createElement('span');
      status.className = 'script-status';
      status.dataset.ok = entry.ok ? 'true' : 'false';
      status.textContent = entry.ok ? 'ok' : 'failed';

      row.append(order, main, status);
      row.addEventListener('click', () => this.openModal(entry));
      list.appendChild(row);
    }
  },

  formatStats(entry) {
    const parts = [];
    for (const [k, v] of Object.entries(entry.stats || {})) {
      if (k === 'ok' || k === 'columns_dropped') continue;
      parts.push(`${k}: ${v}`);
    }
    return parts.join(' · ') || 'no stats';
  },

  /* ── modal viewer ─────────────────────────────────────────── */

  openModal(entry) {
    let overlay = document.getElementById('script-modal');
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.id = 'script-modal';
      overlay.className = 'modal-overlay hidden';
      overlay.innerHTML = `
        <div class="modal" role="dialog" aria-modal="true" aria-label="Script details">
          <div class="modal-head">
            <div class="modal-title-wrap">
              <span class="modal-order"></span>
              <h3 class="modal-title"></h3>
              <span class="script-status modal-status"></span>
            </div>
            <button class="icon-btn modal-close" title="Close (Esc)" aria-label="Close">
              <svg><use href="#i-x"/></svg>
            </button>
          </div>
          <div class="modal-body">
            <p class="modal-desc muted"></p>
            <div class="modal-stats"></div>
            <pre class="modal-error hidden"></pre>
            <pre class="script-code-view"><code></code></pre>
          </div>
        </div>`;
      document.body.appendChild(overlay);

      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) this.closeModal();
      });
      overlay.querySelector('.modal-close').addEventListener('click', () => this.closeModal());
      document.addEventListener('keydown', this._escHandler = (e) => {
        if (e.key === 'Escape' && !overlay.classList.contains('hidden')) this.closeModal();
      });
    }

    overlay.querySelector('.modal-order').textContent = entry.order ?? '•';
    overlay.querySelector('.modal-title').textContent = entry.name || entry.script_name || 'script';
    const status = overlay.querySelector('.modal-status');
    status.dataset.ok = entry.ok ? 'true' : 'false';
    status.textContent = entry.ok ? 'ok' : 'failed';

    overlay.querySelector('.modal-desc').textContent =
      entry.description || 'No description provided.';

    const statsWrap = overlay.querySelector('.modal-stats');
    statsWrap.innerHTML = '';
    const stats = entry.stats || {};
    const keys = Object.keys(stats).filter((k) => k !== 'ok' && k !== 'columns_dropped');
    if (keys.length) {
      for (const k of keys) {
        const chip = document.createElement('span');
        chip.className = 'stat-chip';
        chip.textContent = `${k}: ${stats[k]}`;
        statsWrap.appendChild(chip);
        if (k === 'rows_before' && stats.columns_dropped !== undefined) {
          const chip2 = document.createElement('span');
          chip2.className = 'stat-chip';
          chip2.textContent = `columns_dropped: ${stats.columns_dropped}`;
          statsWrap.appendChild(chip2);
        }
      }
    } else {
      const chip = document.createElement('span');
      chip.className = 'stat-chip';
      chip.textContent = 'no stats';
      statsWrap.appendChild(chip);
    }

    const err = overlay.querySelector('.modal-error');
    if (entry.error) {
      err.textContent = entry.error;
      err.classList.remove('hidden');
    } else {
      err.classList.add('hidden');
    }

    overlay.querySelector('.script-code-view code').textContent = entry.code || '// no code available';

    overlay.classList.remove('hidden');
    this.open = true;
  },

  closeModal() {
    const overlay = document.getElementById('script-modal');
    if (overlay) overlay.classList.add('hidden');
    this.open = false;
  },
};
