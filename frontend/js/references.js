/* References panel (v2 Phase 3, Task 23): upload controlled vocabularies,
   bind them to dataset columns, and inspect entries/bindings. */
const ReferencesPanel = {
  init() {
    this.el = document.getElementById("references-list");
    if (!this.el) return;
    const form = document.getElementById("reference-upload-form");
    if (form) {
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        this.upload();
      });
    }
  },

  async render() {
    if (!this.el) return;
    this.el.replaceChildren();
    let vocabs = [];
    try {
      vocabs = await API.getReferences();
    } catch (e) {
      const err = document.createElement("p");
      err.className = "muted";
      err.textContent = "Could not load references: " + e.message;
      this.el.appendChild(err);
      return;
    }
    if (!vocabs.length) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "No vocabularies uploaded yet.";
      this.el.appendChild(empty);
      return;
    }
    for (const vocab of vocabs) {
      this.el.appendChild(this._card(vocab));
    }
  },

  async upload() {
    const nameInput = document.getElementById("reference-name");
    const fileInput = document.getElementById("reference-file");
    const status = document.getElementById("reference-upload-status");
    const name = (nameInput?.value || "").trim();
    const file = fileInput?.files?.[0];
    if (!name || !file) {
      if (status) status.textContent = "Provide a name and a CSV file.";
      return;
    }
    if (status) status.textContent = "Uploading…";
    try {
      await API.uploadReference(name, file);
      if (status) status.textContent = "Uploaded.";
      nameInput.value = "";
      fileInput.value = "";
      await this.render();
    } catch (e) {
      if (status) status.textContent = "Upload failed: " + e.message;
    }
  },

  async bind(vocabId) {
    const input = document.getElementById(`bind-input-${vocabId}`);
    const column = (input?.value || "").trim();
    if (!column) return;
    try {
      await API.bindVocabToColumn(vocabId, column);
      input.value = "";
      await this.render();
    } catch (e) {
      const err = document.createElement("p");
      err.className = "muted";
      err.textContent = "Bind failed: " + e.message;
      this.el.appendChild(err);
    }
  },

  _card(vocab) {
    const card = document.createElement("div");
    card.className = "card vocab-card";
    card.dataset.vocabId = vocab.id;

    const head = document.createElement("div");
    head.className = "card-head";
    const title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = vocab.name;
    const count = document.createElement("span");
    count.className = "chip";
    count.textContent = `${vocab.entries.length} entries`;
    head.append(title, count);
    card.appendChild(head);

    const body = document.createElement("div");
    body.className = "card-body";

    const bindings = document.createElement("div");
    bindings.className = "vocab-bindings";
    if (vocab.column_bindings?.length) {
      for (const column of vocab.column_bindings) {
        const chip = document.createElement("span");
        chip.className = "chip chip-conf";
        chip.textContent = `⇄ ${column}`;
        bindings.appendChild(chip);
      }
    } else {
      const none = document.createElement("span");
      none.className = "muted";
      none.textContent = "Not bound to any column";
      bindings.appendChild(none);
    }
    body.appendChild(bindings);

    const bindRow = document.createElement("div");
    bindRow.className = "vocab-bind-row";
    const input = document.createElement("input");
    input.type = "text";
    input.id = `bind-input-${vocab.id}`;
    input.placeholder = "Bind column";
    const btn = document.createElement("button");
    btn.className = "btn btn-primary btn-xs";
    btn.textContent = "Bind";
    btn.addEventListener("click", () => this.bind(vocab.id));
    bindRow.append(input, btn);
    body.appendChild(bindRow);

    card.appendChild(body);
    return card;
  },
};
