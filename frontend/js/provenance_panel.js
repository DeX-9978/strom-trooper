/* Provenance history panel (v2 Phase 2, Task 15). */
const ProvenancePanel = {
  runId: null,
  entries: [],

  init() {
    this.el = document.getElementById("provenance-list");
    this.countEl = document.getElementById("provenance-count");
    if (!this.el) return;
  },

  async render(runId) {
    this.runId = runId;
    if (!this.el) return;
    if (!runId) {
      this.el.replaceChildren();
      if (this.countEl) this.countEl.textContent = "";
      return;
    }
    try {
      this.entries = await API.getProvenance(runId);
    } catch (e) {
      this.entries = [];
    }
    this.renderList();
  },

  renderList() {
    if (this.countEl) {
      this.countEl.textContent = this.entries.length ? `${this.entries.length} entries` : "";
    }
    this.el.replaceChildren();
    if (!this.entries.length) {
      const p = document.createElement("p");
      p.className = "empty";
      p.textContent = "No provenance entries yet.";
      this.el.appendChild(p);
      return;
    }

    const groups = new Map();
    for (const e of this.entries) {
      const key = e.finding_id || "(no finding)";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(e);
    }

    for (const [findingId, entries] of groups) {
      const group = document.createElement("div");
      group.className = "prov-group";

      const head = document.createElement("div");
      head.className = "prov-group-head";
      const title = document.createElement("h4");
      title.textContent = `Finding ${findingId}`;
      const toggle = document.createElement("button");
      toggle.className = "btn btn-ghost btn-xs";
      toggle.textContent = "Hide";
      toggle.addEventListener("click", () => {
        const hidden = body.classList.toggle("hidden");
        toggle.textContent = hidden ? "Show" : "Hide";
      });
      head.append(title, toggle);
      group.appendChild(head);

      const body = document.createElement("div");
      body.className = "prov-group-body";
      const scroll = document.createElement("div");
      scroll.className = "table-scroll";
      const table = document.createElement("table");
      table.className = "data-table";
      const thead = document.createElement("thead");
      const hr = document.createElement("tr");
      for (const label of ["Record", "Column", "Original", "Applied", "Method", "Status", ""]) {
        const th = document.createElement("th");
        th.textContent = label;
        hr.appendChild(th);
      }
      thead.appendChild(hr);
      table.appendChild(thead);
      const tbody = document.createElement("tbody");
      for (const e of entries) {
        tbody.appendChild(this._row(e));
      }
      table.appendChild(tbody);
      scroll.appendChild(table);
      body.appendChild(scroll);
      group.appendChild(body);
      this.el.appendChild(group);
    }
  },

  _row(e) {
    const tr = document.createElement("tr");
    tr.className = "prov-row" + (e.status === "reverted" ? " reverted" : "");
    tr.dataset.entryId = e.entry_id;

    const cells = [
      e.record_id,
      e.column,
      e.original_value === null || e.original_value === undefined ? "(null)" : String(e.original_value),
      e.applied_value === null || e.applied_value === undefined ? "(null)" : String(e.applied_value),
      e.method,
      e.status,
    ];
    for (const text of cells) {
      const td = document.createElement("td");
      td.textContent = text;
      tr.appendChild(td);
    }

    const tdAction = document.createElement("td");
    if (e.status === "applied" && !e.reverts_entry_id) {
      const btn = document.createElement("button");
      btn.className = "btn btn-ghost btn-xs";
      btn.textContent = "Revert";
      btn.addEventListener("click", () => this._revert(e, tr));
      tdAction.appendChild(btn);
    }
    tr.appendChild(tdAction);
    return tr;
  },

  async _revert(e, tr) {
    try {
      const inverse = await API.revertEntry(this.runId, e.entry_id);
      toast(`Reverted ${e.entry_id.slice(0, 8)}`, "ok");
      await this.render(this.runId);
    } catch (err) {
      toast(`Revert failed: ${err.message}`, "err");
    }
  },
};
