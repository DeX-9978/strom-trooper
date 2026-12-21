/* Dataset dropzone, top-N preview, rules input, and the Run button. */
const Dataset = {
  session: null,
  page: 1,
  pageSize: 15,
  totalRows: 0,
  onRun: null,

  init(onRun) {
    this.onRun = onRun;
    this.dropzone = document.getElementById("dropzone");
    this.fileInput = document.getElementById("file-input");
    this.previewWrap = document.getElementById("preview-wrap");
    this.table = document.getElementById("preview-table");
    this.rulesText = document.getElementById("rules-text");
    this.runBtn = document.getElementById("run-btn");

    document.getElementById("browse").addEventListener("click", () => this.fileInput.click());
    this.fileInput.addEventListener("change", () => {
      if (this.fileInput.files[0]) this.upload(this.fileInput.files[0]);
    });

    ["dragenter", "dragover"].forEach((ev) =>
      this.dropzone.addEventListener(ev, (e) => {
        e.preventDefault();
        this.dropzone.classList.add("dragover");
      }));
    ["dragleave", "drop"].forEach((ev) =>
      this.dropzone.addEventListener(ev, (e) => {
        e.preventDefault();
        this.dropzone.classList.remove("dragover");
      }));
    this.dropzone.addEventListener("drop", (e) => {
      const file = e.dataTransfer.files[0];
      if (file) this.upload(file);
    });

    document.getElementById("prev-page").addEventListener("click", () => this.goto(this.page - 1));
    document.getElementById("next-page").addEventListener("click", () => this.goto(this.page + 1));

    const rulesFile = document.getElementById("rules-file");
    document.getElementById("rules-upload").addEventListener("click", () => rulesFile.click());
    rulesFile.addEventListener("change", () => {
      const file = rulesFile.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        this.rulesText.value = String(reader.result || "");
        this.rulesText.dispatchEvent(new Event("input"));
      };
      reader.readAsText(file);
      rulesFile.value = "";
    });

    this.rulesText.addEventListener("input", () => {
      this.syncRunButton();
      this.persistRules();
    });
    this.runBtn.addEventListener("click", () => this.run());
  },

  persistRules() {
    if (!this.session) return;
    clearTimeout(this._rulesTimer);
    this._rulesTimer = setTimeout(async () => {
      if (!this.session) return;
      this.session.rules_text = this.rulesText.value;
      await Sessions.save(this.session);
    }, 400);
  },

  load(session) {
    this.session = session;
    this.page = 1;
    this.rulesText.value = session?.rules_text || "";
    if (session?.dataset_id) {
      this.showDataset(session.dataset_name, session.dataset_rows);
      this.loadPreview();
      Explorer.load(session);
    } else {
      this.previewWrap.classList.add("hidden");
      document.getElementById("dataset-meta").textContent = "";
    }
    this.syncRunButton();
  },

  showDataset(name, rows) {
    document.getElementById("dataset-meta").textContent =
      rows ? `${name} · ${rows.toLocaleString()} rows` : name || "";
  },

  syncRunButton() {
    const stopped = this.session?.stage === "cancelled";
    const hasRun = !!this.session?.run_id && !stopped;
    const ready = !!(this.session?.dataset_id && this.rulesText.value.trim()) && !hasRun;
    this.runBtn.disabled = !ready;
    this.runBtn.classList.toggle("is-running", hasRun);
    document.getElementById("rules-hint").textContent = hasRun
      ? "Run started — follow progress in the pipeline."
      : stopped
        ? "Run stopped — adjust the rules and run again."
        : !this.session?.dataset_id
          ? "Upload a dataset first."
          : this.rulesText.value.trim()
            ? "Ready to run."
            : "Rules are required before running.";
  },

  async upload(file) {
    try {
      toast(`Uploading ${file.name}…`);
      const res = await API.upload(file);
      if (!this.session) {
        const session = Sessions.newRecord(`Session ${new Date().toLocaleString()}`);
        session.rules_text = this.rulesText.value;
        await Sessions.save(session);
        this.session = session;
        if (window.SessionList?.adopt) SessionList.adopt(session);
      }
      this.session.dataset_id = res.dataset_id;
      this.session.dataset_name = res.filename;
      this.session.dataset_rows = res.rows;
      this.session.columns = res.columns;
      this.session.profile = res.profile;
      await Sessions.save(this.session);
      this.page = 1;
      this.showDataset(res.filename, res.rows);
      await this.loadPreview();
      Explorer.load(this.session);
      this.syncRunButton();
      SessionList.refresh();
      toast(`Loaded ${res.rows.toLocaleString()} rows × ${res.columns.length} columns`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  },

  async loadPreview() {
    if (!this.session?.dataset_id) return;
    try {
      const res = await API.preview(this.session.dataset_id, this.page, this.pageSize);
      this.totalRows = res.total_rows;
      this.renderTable(res);
      this.previewWrap.classList.remove("hidden");
    } catch (e) {
      toast(e.message, "err");
    }
  },

  renderTable(res) {
    const thead = document.createElement("thead");
    const hrow = document.createElement("tr");
    for (const col of res.columns) {
      const th = document.createElement("th");
      th.textContent = col;
      hrow.appendChild(th);
    }
    thead.appendChild(hrow);

    const tbody = document.createElement("tbody");
    for (const row of res.rows) {
      const tr = document.createElement("tr");
      for (const cell of row) {
        const td = document.createElement("td");
        td.textContent = cell === null || cell === undefined ? "" : String(cell);
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }

    this.table.replaceChildren(thead, tbody);
    const start = (res.page - 1) * res.page_size + 1;
    const end = Math.min(res.page * res.page_size, res.total_rows);
    document.getElementById("preview-caption").textContent =
      `Rows ${start}–${end} of ${res.total_rows.toLocaleString()}`;
    document.getElementById("page-label").textContent = String(res.page);
    document.getElementById("prev-page").disabled = res.page <= 1;
    document.getElementById("next-page").disabled = end >= res.total_rows;
  },

  goto(page) {
    if (page < 1) return;
    const maxPage = Math.max(1, Math.ceil(this.totalRows / this.pageSize));
    if (page > maxPage) return;
    this.page = page;
    this.loadPreview();
  },

  async run() {
    if (!this.session?.dataset_id) return toast("Upload a dataset first.", "err");
    const rules = this.rulesText.value.trim();
    if (!rules) return toast("Curation rules are required.", "err");

    this.session.rules_text = rules;
    await Sessions.save(this.session);
    this.runBtn.disabled = true;
    try {
      await this.onRun(this.session, rules);
    } finally {
      this.syncRunButton();
    }
  },
};
