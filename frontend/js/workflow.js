/* Workflow card: flowchart with click-to-open step details + save/approve. */
const Workflow = {
  session: null,
  workflow: null,
  selectedId: null,
  onApprove: null,

  init(onApprove) {
    this.onApprove = onApprove;
    this.chart = document.getElementById("flowchart");
    this.round = document.getElementById("workflow-round");
    document.getElementById("save-workflow").addEventListener("click", () => this.save());
    document.getElementById("approve-workflow").addEventListener("click", () => this.approve());
  },

  load(session, workflow) {
    this.session = session;
    this.workflow = workflow || null;
    this.selectedId = null;
    this.closeStepModal();
    const hasSteps = !!(this.workflow && this.workflow.steps?.length);
    if (typeof App !== "undefined" && App.setMidTabEnabled) {
      App.setMidTabEnabled("workflow", hasSteps);
    }
    if (!hasSteps) return;
    this.render();
  },

  render() {
    const steps = this.workflow?.steps || [];
    const version = Number(this.workflow?.version || 1);
    if (version > 1) {
      this.round.textContent = `Round ${version} · re-planned`;
      this.round.classList.remove("hidden");
    } else {
      this.round.classList.add("hidden");
    }
    Flowchart.render(
      this.chart,
      steps,
      this.selectedId,
      (id) => this.select(id),
    );
  },

  select(id) {
    const step = (this.workflow?.steps || []).find((s) => s.id === id);
    if (!step) return;
    this.selectedId = id;
    this.markSelected();
    this.openStepModal(step);
  },

  markSelected() {
    this.chart.querySelectorAll(".fc-node").forEach((node) => {
      node.classList.toggle("selected", node.dataset.id === this.selectedId);
    });
  },

  /* ── step detail modal ────────────────────────────────────── */

  ensureModal() {
    let overlay = document.getElementById("step-modal");
    if (overlay) return overlay;

    overlay = document.createElement("div");
    overlay.id = "step-modal";
    overlay.className = "modal-overlay hidden";
    overlay.innerHTML = `
      <div class="modal step-modal" role="dialog" aria-modal="true" aria-label="Step details">
        <div class="modal-head">
          <div class="modal-title-wrap">
            <span class="modal-order"></span>
            <h3 class="modal-title"></h3>
            <span class="step-status modal-status"></span>
          </div>
          <button class="icon-btn modal-close" title="Close (Esc)" aria-label="Close">
            <svg><use href="#i-x"/></svg>
          </button>
        </div>
        <div class="modal-body">
          <p class="modal-desc muted"></p>
          <pre class="modal-error hidden"></pre>
          <dl class="step-detail-grid"></dl>
        </div>
      </div>`;
    document.body.appendChild(overlay);

    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) this.closeStepModal();
    });
    overlay.querySelector(".modal-close").addEventListener("click", () => this.closeStepModal());
    document.addEventListener("keydown", this._escHandler = (e) => {
      if (e.key === "Escape" && !overlay.classList.contains("hidden")) this.closeStepModal();
    });
    return overlay;
  },

  openStepModal(step) {
    const overlay = this.ensureModal();

    overlay.querySelector(".modal-order").textContent = step.order ?? "•";
    overlay.querySelector(".modal-title").textContent = step.description || step.operation || "Step";

    const status = overlay.querySelector(".modal-status");
    const state = step.status || "pending";
    status.dataset.status = state;
    status.textContent = state;

    const desc = overlay.querySelector(".modal-desc");
    if (step.operation) {
      desc.textContent = `Operation: ${step.operation}`;
      desc.classList.remove("hidden");
    } else {
      desc.classList.add("hidden");
    }

    const err = overlay.querySelector(".modal-error");
    if (step.error) {
      err.textContent = step.error;
      err.classList.remove("hidden");
    } else {
      err.classList.add("hidden");
    }

    const grid = overlay.querySelector(".step-detail-grid");
    grid.replaceChildren();
    const add = (label, value) => {
      if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return;
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = Array.isArray(value) ? value.join(", ") : String(value);
      grid.append(dt, dd);
    };
    add("Columns", step.columns);
    add("Addresses", step.addresses);
    add("Params", step.params && Object.keys(step.params).length ? JSON.stringify(step.params, null, 2) : "");
    add("Stats", step.stats && Object.keys(step.stats).length ? JSON.stringify(step.stats, null, 2) : "");

    overlay.classList.remove("hidden");
  },

  closeStepModal() {
    const overlay = document.getElementById("step-modal");
    if (overlay) overlay.classList.add("hidden");
    if (this.selectedId) {
      this.selectedId = null;
      if (this.chart) this.markSelected();
    }
  },

  async save() {
    if (!this.session?.run_id || !this.workflow) return;
    try {
      const res = await API.saveWorkflow(this.session.run_id, this.workflow);
      this.workflow = res.workflow;
      this.session.workflow = res.workflow;
      await Sessions.save(this.session);
      this.render();
      toast("Workflow saved", "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  },

  async approve() {
    if (!this.session?.run_id) return;
    try {
      await this.save();
      await this.onApprove(this.session);
    } catch (e) {
      toast(e.message, "err");
    }
  },

  setStatuses(steps) {
    if (!this.workflow) return;
    const byId = new Map(steps.map((s) => [s.id, s]));
    for (const step of this.workflow.steps) {
      const live = byId.get(step.id);
      if (live) {
        step.status = live.status;
        step.stats = live.stats;
        step.error = live.error;
      }
    }
    this.render();
    if (this.selectedId) {
      const open = this.workflow.steps.find((s) => s.id === this.selectedId);
      const overlay = document.getElementById("step-modal");
      if (open && overlay && !overlay.classList.contains("hidden")) this.openStepModal(open);
    }
  },

  setApprovalPending(pending) {
    const btn = document.getElementById("approve-workflow");
    if (!btn) return;
    btn.disabled = !pending;
    btn.classList.toggle("pulse", pending);
  },
};
