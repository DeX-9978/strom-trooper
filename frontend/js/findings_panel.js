/* Curation findings review panel (v2 Phase 2, Task 14). */
const FindingsPanel = {
  runId: null,
  findings: [],
  previews: {},

  init() {
    this.el = document.getElementById("curation-findings");
    if (!this.el) return;
  },

  async render(runId) {
    this.runId = runId;
    if (!this.el) return;
    if (!runId) {
      this.el.classList.add("hidden");
      return;
    }
    try {
      this.findings = await API.getFindings(runId);
    } catch (e) {
      this.findings = [];
    }
    if (!this.findings.length) {
      this.el.classList.add("hidden");
      return;
    }
    this.el.classList.remove("hidden");
    this.renderList();
  },

  renderList() {
    this.el.replaceChildren();
    for (const f of this.findings) {
      this.el.appendChild(this._card(f));
    }
  },

  _card(f) {
    const card = document.createElement("div");
    card.className = "finding-card";
    card.dataset.findingId = f.id;

    const head = document.createElement("div");
    head.className = "finding-card-head";
    const title = document.createElement("h4");
    title.textContent = `${f.id} · ${f.column}`;
    const type = document.createElement("span");
    type.className = "chip";
    type.textContent = f.issue_type;
    const conf = document.createElement("span");
    conf.className = "chip chip-conf";
    conf.textContent = `conf ${(f.issue_confidence ?? 0).toFixed(2)}`;
    const status = document.createElement("span");
    status.className = `chip chip-status status-${f.status}`;
    status.textContent = f.status;
    head.append(title, type, conf, status);
    card.appendChild(head);

    if (f.evidence) {
      const ev = document.createElement("p");
      ev.className = "finding-evidence muted";
      ev.textContent = f.evidence;
      card.appendChild(ev);
    }

    if (f.observations?.length) {
      const wrap = document.createElement("div");
      wrap.className = "table-scroll obs-scroll";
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
      for (const o of f.observations) {
        const tr = document.createElement("tr");
        const tdV = document.createElement("td");
        tdV.textContent = o.value === null || o.value === undefined ? "(null)" : String(o.value);
        const tdC = document.createElement("td");
        tdC.textContent = String(o.count);
        tr.append(tdV, tdC);
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
      card.appendChild(wrap);
    }

    const corrections = f.proposed_corrections || [];
    const body = document.createElement("div");
    body.className = "finding-corrections";
    if (!corrections.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No proposal yet.";
      body.appendChild(p);
      body.appendChild(this._lifecycleActions(f));
    } else if (corrections.length === 1) {
      body.appendChild(this._correctionBlock(f, corrections[0]));
    } else {
      const h = document.createElement("h5");
      h.textContent = `${corrections.length} proposed corrections`;
      body.appendChild(h);
      for (const c of corrections) {
        body.appendChild(this._correctionBlock(f, c));
      }
    }
    card.appendChild(body);
    return card;
  },

  _correctionBlock(f, c) {
    const block = document.createElement("div");
    block.className = "correction-block";
    block.dataset.correctionId = c.id;

    const head = document.createElement("div");
    head.className = "correction-head";
    const action = document.createElement("span");
    action.className = "chip";
    action.textContent = c.action;
    const cstatus = document.createElement("span");
    cstatus.className = `chip chip-status status-${c.status}`;
    cstatus.textContent = c.status;
    const conf = document.createElement("span");
    conf.className = "muted";
    conf.textContent = `conf ${(c.correction_confidence ?? 0).toFixed(2)}`;
    head.append(action, cstatus, conf);
    block.appendChild(head);

    if (c.reasoning) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = c.reasoning;
      block.appendChild(p);
    }

    if (c.mapping && Object.keys(c.mapping).length) {
      const map = document.createElement("p");
      map.className = "correction-mapping";
      for (const [orig, repl] of Object.entries(c.mapping)) {
        const span = document.createElement("span");
        span.className = "mapping-pair";
        span.textContent = `"${orig}" -> "${repl}"`;
        map.appendChild(span);
      }
      block.appendChild(map);
    }

    const previewWrap = document.createElement("div");
    previewWrap.className = "correction-preview hidden";
    block.appendChild(previewWrap);

    const actions = document.createElement("div");
    actions.className = "correction-actions";
    if (c.status === "pending_review" || c.status === "modified") {
      const previewBtn = document.createElement("button");
      previewBtn.className = "btn btn-ghost btn-xs";
      previewBtn.textContent = "Preview";
      previewBtn.addEventListener("click", () => this._loadPreview(f.id, c.id, previewWrap, previewBtn));
      const acceptBtn = document.createElement("button");
      acceptBtn.className = "btn btn-primary btn-xs";
      acceptBtn.textContent = "Accept";
      acceptBtn.addEventListener("click", () => this._accept(f, c));
      const rejectBtn = document.createElement("button");
      rejectBtn.className = "btn btn-ghost btn-xs";
      rejectBtn.textContent = "Reject";
      rejectBtn.addEventListener("click", () => this._reject(f, c));
      const modifyBtn = document.createElement("button");
      modifyBtn.className = "btn btn-ghost btn-xs";
      modifyBtn.textContent = "Modify";
      modifyBtn.addEventListener("click", () => this._modify(f, c));
      actions.append(previewBtn, acceptBtn, rejectBtn, modifyBtn);
    } else {
      const note = document.createElement("span");
      note.className = "muted";
      note.textContent = `Correction ${c.status}.`;
      actions.appendChild(note);
    }
    block.appendChild(actions);
    return block;
  },

  async _loadPreview(findingId, correctionId, wrap, btn) {
    btn.disabled = true;
    try {
      const preview = await API.getCorrectionPreview(this.runId, findingId, correctionId);
      wrap.replaceChildren();
      const meta = document.createElement("p");
      meta.className = "muted";
      meta.textContent = `Affects ${preview.affected_count} records · ${preview.changed_count} values will change · ${preview.reversible ? "Reversible" : "Not reversible"}`;
      wrap.appendChild(meta);
      if (preview.sample_rows?.length) {
        const scroll = document.createElement("div");
        scroll.className = "table-scroll";
        const table = document.createElement("table");
        table.className = "data-table";
        const thead = document.createElement("thead");
        const hr = document.createElement("tr");
        for (const label of ["_rid", "Column", "Original", "Proposed"]) {
          const th = document.createElement("th");
          th.textContent = label;
          hr.appendChild(th);
        }
        thead.appendChild(hr);
        table.appendChild(thead);
        const tbody = document.createElement("tbody");
        for (const row of preview.sample_rows) {
          const tr = document.createElement("tr");
          for (const key of ["record_id", "column", "original_value", "proposed_value"]) {
            const td = document.createElement("td");
            td.textContent = row[key] === null || row[key] === undefined ? "-" : String(row[key]);
            tr.appendChild(td);
          }
          tbody.appendChild(tr);
        }
        table.appendChild(tbody);
        scroll.appendChild(table);
        wrap.appendChild(scroll);
      }
      wrap.classList.remove("hidden");
      btn.textContent = "Hide preview";
      btn.onclick = () => {
        wrap.classList.add("hidden");
        btn.textContent = "Preview";
        btn.onclick = () => this._loadPreview(findingId, correctionId, wrap, btn);
      };
    } catch (e) {
      toast(`Preview failed: ${e.message}`, "err");
    } finally {
      btn.disabled = false;
    }
  },

  async _accept(f, c) {
    try {
      await API.acceptCorrection(this.runId, f.id, c.id);
      toast(`Accepted correction for ${f.id}`, "ok");
      await this.render(this.runId);
    } catch (e) {
      toast(`Accept failed: ${e.message}`, "err");
    }
  },

  async _reject(f, c) {
    try {
      await API.rejectCorrection(this.runId, f.id, c.id);
      toast(`Rejected correction for ${f.id}`, "ok");
      await this.render(this.runId);
    } catch (e) {
      toast(`Reject failed: ${e.message}`, "err");
    }
  },

  async _modify(f, c) {
    const raw = window.prompt(
      `Edit mapping as JSON (original -> replacement):\n${JSON.stringify(c.mapping || {}, null, 2)}`
    );
    if (raw === null) return;
    let mapping;
    try {
      mapping = JSON.parse(raw);
    } catch (e) {
      toast("Invalid JSON mapping", "err");
      return;
    }
    const updated = { ...c, mapping, status: "modified" };
    try {
      await API.modifyCorrection(this.runId, f.id, c.id, updated);
      toast(`Modified correction for ${f.id}`, "ok");
      await this.render(this.runId);
    } catch (e) {
      toast(`Modify failed: ${e.message}`, "err");
    }
  },

  _lifecycleActions(f) {
    const actions = document.createElement("div");
    actions.className = "correction-actions";
    if (f.status === "open") {
      const deferBtn = document.createElement("button");
      deferBtn.className = "btn btn-ghost btn-xs";
      deferBtn.textContent = "Defer";
      deferBtn.addEventListener("click", async () => {
        try {
          await API.deferFinding(this.runId, f.id);
          toast(`Deferred ${f.id}`, "ok");
          await this.render(this.runId);
        } catch (e) {
          toast(`Defer failed: ${e.message}`, "err");
        }
      });
      const intentionalBtn = document.createElement("button");
      intentionalBtn.className = "btn btn-ghost btn-xs";
      intentionalBtn.textContent = "Mark intentional";
      intentionalBtn.addEventListener("click", async () => {
        try {
          await API.markIntentional(this.runId, f.id);
          toast(`Marked ${f.id} intentional`, "ok");
          await this.render(this.runId);
        } catch (e) {
          toast(`Mark intentional failed: ${e.message}`, "err");
        }
      });
      actions.append(deferBtn, intentionalBtn);
    }
    return actions;
  },
};
