/* Dataset Explorer: profile summary, sortable column table, column detail panel. */
const Explorer = {
  session: null,
  profile: null,
  sortKey: "name",
  sortDir: 1,
  selected: null,

  init() {
    this.el = document.getElementById("explorer");
    if (!this.el) return;
    this.el.innerHTML = `
      <div class="explorer-summary" id="explorer-summary"></div>
      <div class="explorer-body">
        <div class="explorer-columns">
          <div class="explorer-columns-head">
            <h4>Columns</h4>
            <span class="muted">click a column to sort · click a row for details</span>
          </div>
          <div class="table-scroll" id="explorer-table"></div>
        </div>
        <div class="explorer-detail hidden" id="explorer-detail"></div>
      </div>
    `;
    this.summaryEl = this.el.querySelector("#explorer-summary");
    this.detailEl = this.el.querySelector("#explorer-detail");
    this.tableEl = this.el.querySelector("#explorer-table");
  },

  async load(session) {
    this.session = session;
    this.profile = null;
    this.selected = null;
    this.sortKey = "name";
    this.sortDir = 1;
    if (!this.el) return;
    if (!session?.dataset_id) {
      this.el.classList.add("hidden");
      return;
    }
    this.el.classList.remove("hidden");
    if (session.profile) {
      this.profile = session.profile;
      this.render();
      return;
    }
    this.fetchProfile();
  },

  async fetchProfile() {
    if (!this.session?.dataset_id) return;
    try {
      this.profile = await API.getProfile(this.session.dataset_id);
      this.render();
    } catch (e) {
      this.el.classList.add("hidden");
    }
  },

  render() {
    if (!this.profile) return;
    const p = this.profile;
    const summary = [
      `${p.row_count} rows`,
      `${p.column_count} columns`,
      `${p.duplicate_row_count} duplicate rows`,
    ];
    if (p.profiled_row_count && p.profiled_row_count < p.row_count) {
      summary.push(`profiled on ${p.profiled_row_count} sampled rows`);
    }
    this.summaryEl.textContent = summary.join(" · ");

    const cols = (p.columns || []).filter((c) => c.name !== "_rid");
    this.tableEl.replaceChildren();
    if (!cols.length) {
      this.tableEl.innerHTML = '<p class="empty">No columns.</p>';
      return;
    }

    const table = document.createElement("table");
    table.className = "data-table";
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    const headers = [
      ["name", "Column"],
      ["inferred_kind", "Kind"],
      ["null_ratio", "Null %"],
      ["distinct_count", "Distinct"],
      ["top_value", "Top value"],
    ];
    for (const [key, label] of headers) {
      const th = document.createElement("th");
      th.textContent = label;
      th.dataset.key = key;
      if (key === this.sortKey) {
        th.classList.add("sorted");
        th.textContent = `${label} ${this.sortDir === 1 ? "\u25B2" : "\u25BC"}`;
      }
      th.addEventListener("click", () => {
        if (this.sortKey === key) {
          this.sortDir = -this.sortDir;
        } else {
          this.sortKey = key;
          this.sortDir = 1;
        }
        this.render();
      });
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    const sorted = [...cols].sort((a, b) => {
      const va = this._sortValue(a, this.sortKey);
      const vb = this._sortValue(b, this.sortKey);
      if (va < vb) return -1 * this.sortDir;
      if (va > vb) return 1 * this.sortDir;
      return 0;
    });
    for (const col of sorted) {
      const tr = document.createElement("tr");
      tr.className = "explorer-row" + (this.selected === col.name ? " selected" : "");
      tr.dataset.column = col.name;
      const top = (col.top_value_frequencies || [])[0];
      const cells = [
        col.name,
        col.inferred_kind || "-",
        `${Math.round((col.null_ratio || 0) * 100)}%`,
        String(col.distinct_count ?? "-"),
        top ? `${truncate(top.value, 18)} (${top.count})` : "-",
      ];
      for (const text of cells) {
        const td = document.createElement("td");
        td.textContent = text;
        tr.appendChild(td);
      }
      tr.addEventListener("click", () => this.select(col.name));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    this.tableEl.replaceChildren(table);
  },

  _sortValue(col, key) {
    if (key === "top_value") {
      const top = (col.top_value_frequencies || [])[0];
      return top ? String(top.value).toLowerCase() : "";
    }
    const v = col[key];
    if (v === null || v === undefined) return key === "name" ? "" : -Infinity;
    return v;
  },

  select(name) {
    this.selected = name;
    this.el.querySelectorAll(".explorer-row").forEach((row) => {
      row.classList.toggle("selected", row.dataset.column === name);
    });
    const col = (this.profile?.columns || []).find((c) => c.name === name);
    if (!col) return;
    this.renderDetail(col);
  },

  renderDetail(col) {
    const d = this.detailEl;
    d.replaceChildren();

    const head = document.createElement("div");
    head.className = "explorer-detail-head";
    const title = document.createElement("h4");
    title.textContent = col.name;
    const kind = document.createElement("span");
    kind.className = "chip";
    kind.textContent = col.inferred_kind || "unknown";
    head.append(title, kind);

    const close = document.createElement("button");
    close.className = "icon-btn";
    close.title = "Close details";
    close.innerHTML = '<svg><use href="#i-x"/></svg>';
    close.addEventListener("click", () => {
      this.selected = null;
      this.el.querySelectorAll(".explorer-row").forEach((row) => row.classList.remove("selected"));
      d.classList.add("hidden");
    });
    head.appendChild(close);
    d.appendChild(head);

    const grid = document.createElement("dl");
    grid.className = "explorer-grid";
    const add = (label, value) => {
      if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return;
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = Array.isArray(value) ? value.join(", ") : String(value);
      grid.append(dt, dd);
    };
    add("Nulls", col.null_count);
    add("Distinct", col.distinct_count);
    if (col.min_length !== null && col.min_length !== undefined) {
      add("Length range", `${col.min_length}-${col.max_length}`);
    }
    add("Sample values", col.sample_values);
    add("Date formats", col.detected_date_formats);
    add("Outlier hints", col.detected_outliers_hint);
    d.appendChild(grid);

    const freqs = col.top_value_frequencies || [];
    if (freqs.length) {
      const h = document.createElement("h5");
      h.textContent = "Top values";
      d.appendChild(h);
      const wrap = document.createElement("div");
      wrap.className = "table-scroll";
      const table = document.createElement("table");
      table.className = "data-table";
      const thead = document.createElement("thead");
      const hr = document.createElement("tr");
      for (const label of ["Value", "Count"]) {
        const th = document.createElement("th");
        th.textContent = label;
        hr.appendChild(th);
      }
      thead.appendChild(hr);
      table.appendChild(thead);
      const tbody = document.createElement("tbody");
      for (const f of freqs) {
        const tr = document.createElement("tr");
        const tdV = document.createElement("td");
        tdV.textContent = String(f.value);
        const tdC = document.createElement("td");
        tdC.textContent = String(f.count);
        tr.append(tdV, tdC);
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
      d.appendChild(wrap);
    }

    const rels = (this.profile?.relationships || []).filter((r) => (r.columns || []).includes(col.name));
    if (rels.length) {
      const h = document.createElement("h5");
      h.textContent = "Relationships";
      d.appendChild(h);
      const ul = document.createElement("ul");
      ul.className = "explorer-rels";
      for (const r of rels) {
        const li = document.createElement("li");
        li.textContent = `${r.columns.join(" <-> ")} · r = ${typeof r.correlation === "number" ? r.correlation.toFixed(2) : r.correlation}`;
        li.addEventListener("click", () => {
          const other = r.columns.find((c) => c !== col.name);
          if (other) this.select(other);
        });
        ul.appendChild(li);
      }
      d.appendChild(ul);
    }

    d.classList.remove("hidden");
  },
};
