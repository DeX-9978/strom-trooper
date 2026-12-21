/* Session list + past runs folder in the left column. */
const SessionList = {
  el: null,
  activeId: null,
  pastOpen: true,

  init(onSelect) {
    this.el = document.getElementById("session-list");
    this.onSelect = onSelect;
    document.getElementById("new-session").addEventListener("click", () => this.create());
    const toggle = document.getElementById("past-runs-toggle");
    toggle.addEventListener("click", () => {
      this.pastOpen = !this.pastOpen;
      toggle.setAttribute("aria-expanded", String(this.pastOpen));
      toggle.querySelector(".chev").textContent = this.pastOpen ? "▾" : "▸";
      document.getElementById("past-runs-list").classList.toggle("hidden", !this.pastOpen);
    });
    this.render();
  },

  async render() {
    const sessions = await Sessions.list();
    if (!sessions.length) {
      this.el.innerHTML = '<p class="empty">No sessions yet.</p>';
    } else {
      this.el.innerHTML = "";
      for (const s of sessions) {
        const item = document.createElement("div");
        item.className = "session-item" + (s.id === this.activeId ? " active" : "");
        item.dataset.id = s.id;

        const body = document.createElement("div");
        body.style.minWidth = "0";
        body.style.flex = "1 1 auto";
        const name = document.createElement("div");
        name.className = "session-name";
        name.textContent = s.name;
        name.title = "Double-click to rename";
        name.addEventListener("dblclick", (e) => {
          e.stopPropagation();
          if (item._clickTimer) { clearTimeout(item._clickTimer); item._clickTimer = null; }
          this.startInlineRename(s.id, name);
        });
        const sub = document.createElement("div");
        sub.className = "session-sub";
        sub.textContent = s.dataset_name || "no dataset";
        body.append(name, sub);

        const del = document.createElement("button");
        del.className = "session-del";
        del.textContent = "×";
        del.title = "Delete session";
        del.addEventListener("click", (e) => {
          e.stopPropagation();
          this.remove(s.id);
        });

        item.append(body, del);
        item.addEventListener("click", () => {
          // Delay selection so a double-click on the name can start inline
          // rename before the list re-renders and destroys the element.
          if (item._clickTimer) clearTimeout(item._clickTimer);
          item._clickTimer = setTimeout(() => {
            item._clickTimer = null;
            this.select(s.id);
          }, 220);
        });
        this.el.appendChild(item);
      }
    }
    this.renderPastRuns(sessions);
  },

  renderPastRuns(sessions) {
    const section = document.getElementById("past-runs");
    const list = document.getElementById("past-runs-list");
    const past = sessions.filter((s) => s.id !== this.activeId && (s.run_id || s.dataset_id));
    if (!past.length) {
      section.classList.add("hidden");
      return;
    }
    section.classList.remove("hidden");
    document.getElementById("past-runs-count").textContent = String(past.length);
    list.innerHTML = "";
    for (const s of past) {
      const row = document.createElement("button");
      row.className = "past-run-item";
      row.title = s.run_id ? `Run ${s.run_id}` : "Dataset only";
      const icon = document.createElement("span");
      icon.className = "past-run-icon";
      icon.textContent = s.run_id ? "▸" : "▫";
      const text = document.createElement("span");
      text.className = "past-run-text";
      const title = document.createElement("span");
      title.className = "past-run-name";
      title.textContent = s.name;
      const meta = document.createElement("span");
      meta.className = "past-run-meta";
      const bits = [s.dataset_name || "no dataset"];
      if (s.stage && s.stage !== "idle") bits.push(s.stage);
      if (s.run_id) bits.push(s.run_id.slice(0, 6));
      meta.textContent = bits.join(" · ");
      text.append(title, meta);
      row.append(icon, text);
      row.addEventListener("click", () => this.select(s.id));
      list.appendChild(row);
    }
  },

  async create() {
    const session = Sessions.newRecord(`Session ${new Date().toLocaleString()}`);
    await Sessions.save(session);
    this.activeId = session.id;
    await this.render();
    this.onSelect(session);
  },

  async adopt(session) {
    this.activeId = session.id;
    await this.render();
    this.onSelect(session);
  },

  async select(id) {
    const session = await Sessions.get(id);
    if (!session) return;
    this.activeId = id;
    await this.render();
    this.onSelect(session);
  },

  startInlineRename(id, nameEl) {
    const input = document.createElement("input");
    input.className = "session-rename-input";
    input.value = nameEl.textContent;
    nameEl.replaceWith(input);
    input.focus();
    input.select();
    let done = false;
    const finish = async (save) => {
      if (done) return;
      done = true;
      const value = input.value.trim();
      if (save && value) {
        const session = await Sessions.get(id);
        if (session) {
          session.name = value;
          await Sessions.save(session);
          if (id === this.activeId) {
            document.getElementById("session-title").textContent = value;
            if (typeof App !== "undefined" && App.session?.id === id) App.session.name = value;
          }
        }
      }
      await this.render();
    };
    input.addEventListener("click", (e) => e.stopPropagation());
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") finish(true);
      else if (e.key === "Escape") finish(false);
    });
    input.addEventListener("blur", () => finish(true));
  },

  async remove(id) {
    if (!confirm("Delete this session? The dataset stays on the server until it expires.")) return;
    await Sessions.remove(id);
    if (this.activeId === id) {
      this.activeId = null;
      this.onSelect(null);
    }
    await this.render();
  },

  async refresh() {
    await this.render();
  },
};
