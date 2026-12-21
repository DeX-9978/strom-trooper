/* App wiring: session selection, pipeline polling, stage rendering. */
const App = {
  session: null,
  pollTimer: null,
  lastStatus: null,
  lastStage: null,

  async init() {
    Health.init();
    Scripts.init();
    Chat.init((workflow) => this.applyWorkflow(workflow));
    Workflow.init((session) => this.approve(session));
    Dataset.init((session, rules) => this.startRun(session, rules));
    SessionList.init((session) => this.selectSession(session));
    Explorer.init();
    FindingsPanel.init();
    ProvenancePanel.init();
    ReferencesPanel.init();
    ReferencesPanel.render();

    document.querySelectorAll(".tab").forEach((tab) => {
      tab.addEventListener("click", () => this.switchTab(tab.dataset.tab));
    });

    this.initMidTabs();
    this.initTheme();
    document.getElementById("action-btn").addEventListener("click", () => {
      if (this.session?.run_id && this.session.workflow) Workflow.approve();
    });
    document.getElementById("cancel-run").addEventListener("click", () => this.cancel());
    window.addEventListener("resize", () => this.drawReroute(this._replanCount || 0));

    const sessions = await Sessions.list();
    if (sessions.length) SessionList.select(sessions[0].id);
  },

  /* Middle column tabs: dataset | rules | workflow | findings | verification.
     Tabs that depend on run output stay disabled until content exists. */
  initMidTabs() {
    document.querySelectorAll(".mid-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        if (!tab.disabled) this.switchMidTab(tab.dataset.midtab);
      });
    });
  },

  switchMidTab(name) {
    document.querySelectorAll(".mid-tab").forEach((t) => {
      const active = t.dataset.midtab === name;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".mid-panel").forEach((p) => {
      p.classList.toggle("hidden", p.id !== `panel-${name}`);
    });
  },

  setMidTabEnabled(name, enabled) {
    const tab = document.querySelector(`.mid-tab[data-midtab="${name}"]`);
    if (!tab) return;
    tab.disabled = !enabled;
    if (!enabled && tab.classList.contains("active")) this.switchMidTab("dataset");
  },

  initTheme() {
    const saved = localStorage.getItem("cs-theme");
    const theme = saved === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    const btn = document.getElementById("theme-toggle");
    if (!btn) return;
    this.syncThemeIcon(theme);
    btn.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("cs-theme", next);
      this.syncThemeIcon(next);
    });
  },

  syncThemeIcon(theme) {
    const btn = document.getElementById("theme-toggle");
    if (!btn) return;
    btn.innerHTML = theme === "light"
      ? '<svg><use href="#i-moon"/></svg>'
      : '<svg><use href="#i-sun"/></svg>';
    btn.title = theme === "light" ? "Switch to dark mode" : "Switch to light mode";
  },

  switchTab(name) {
    document.querySelectorAll(".tab").forEach((t) =>
      t.classList.toggle("active", t.dataset.tab === name));
    document.getElementById("panel-chat").classList.toggle("hidden", name !== "chat");
    document.getElementById("panel-scripts").classList.toggle("hidden", name !== "scripts");
  },

  async selectSession(session) {
    this.stopPolling();
    this.session = session;
    this.lastStatus = null;
    this.lastStage = null;
    this._replanCount = 0;
    this._lastRun = null;
    this._shownRuleConflicts = null;
    this._shownVerification = null;

    document.getElementById("session-title").textContent = session?.name || "No session selected";
    Dataset.load(session);
    Chat.load(session);
    Workflow.load(session, session?.workflow);
    this.surfaceRuleConflicts(session?.workflow);
    this.setStage(session?.stage || "idle");
    this.markAwaiting(session?.stage || "idle", null);
    this.renderFindings(null);
    this.renderVerification(null);
    FindingsPanel.render(null);
    ProvenancePanel.render(null);
    this.setMidTabEnabled("history", false);
    this.updateActionBanner(session?.stage || "idle", null);
    this.updatePipelineLog(session?.stage || "idle", null);
    this.drawReroute(0);

    if (session?.run_id) {
      await this.refreshRun();
      if (!["done", "failed", "cancelled"].includes(this.lastStatus)) this.startPolling();
    } else {
      Scripts.load(null);
    }
  },

  async startRun(session, rules) {
    try {
      const res = await API.createRun(session.dataset_id, session.dataset_name, rules);
      session.run_id = res.run_id;
      session.rules_text = rules;
      session.stage = "exploring";
      session.workflow = null;
      await Sessions.save(session);
      this.session = session;
      this._replanCount = 0;
      this._lastRun = null;
      this._shownRuleConflicts = null;
      this._shownVerification = null;
      this.setStage("exploring");
      Workflow.load(session, null);
      Chat.load(session);
      Scripts.load(null);
      this.renderVerification(null);
      this.updateActionBanner("exploring", null);
      this.updatePipelineLog("exploring", null);
      this.drawReroute(0);
      Dataset.syncRunButton();
      this.startPolling();
      toast("Exploration started", "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  },

  async approve(session) {
    try {
      await API.approve(session.run_id);
      session.stage = "executing";
      await Sessions.save(session);
      this.setStage("executing");
      this.updateActionBanner("executing", null);
      this.startPolling();
      toast("Workflow approved — executing", "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  },

  async cancel() {
    if (!this.session?.run_id) return;
    if (!window.confirm("Stop this run? Completed steps are kept, but the run cannot be resumed.")) return;
    const btn = document.getElementById("cancel-run");
    btn.disabled = true;
    try {
      await API.cancel(this.session.run_id);
      await this.refreshRun();
    } catch (e) {
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
    }
  },

  applyWorkflow(workflow) {
    if (!this.session) return;
    this.session.workflow = workflow;
    Workflow.load(this.session, workflow);
    this.surfaceRuleConflicts(workflow);
  },

  /* Contradictory user rules are flagged by the planner at the plan stage and
     shown in the chat so the user can correct them before approving. */
  surfaceRuleConflicts(workflow) {
    const conflicts = workflow?.rule_conflicts || [];
    const key = `${workflow?.version || 1}:${conflicts.join("|")}`;
    if (!conflicts.length || key === this._shownRuleConflicts) return;
    this._shownRuleConflicts = key;
    Chat.add("warn", "Your rules seem to contradict each other:");
    for (const conflict of conflicts) Chat.add("warn", `• ${conflict}`);
    Chat.add("sys", "Tell the planner in chat how you want to resolve this, or edit the rules and re-run.");
  },

  startPolling() {
    this.stopPolling();
    this.pollTimer = setInterval(() => this.refreshRun(), 1500);
  },

  stopPolling() {
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.pollTimer = null;
  },

  async refreshRun() {
    if (!this.session?.run_id) return;
    let run;
    try {
      run = await API.getRun(this.session.run_id);
    } catch (e) {
      this.stopPolling();
      if (e.status === 404) this.expireRun();
      return;
    }

    const status = run.status || "idle";
    this._lastRun = run;
    this.setStage(status);
    this._replanCount = Number(run.replan_count || 0);
    this.markAwaiting(status, run);

    const incoming = run.workflow;
    if (incoming?.steps?.length) {
      const changed = !this.session.workflow
        || incoming.version !== this.session.workflow.version
        || incoming.steps.length !== this.session.workflow.steps.length;
      if (changed) {
        this.session.workflow = incoming;
        Workflow.load(this.session, incoming);
        this.surfaceRuleConflicts(incoming);
      } else {
        Workflow.setStatuses(incoming.steps);
      }
    }

    if (run.findings?.findings) this.renderFindings(run.findings);
    if (run.script_count !== undefined) Scripts.load(this.session.run_id);
    if (run.verification) this.renderVerification(run.verification);
    if (["executed", "verifying", "done"].includes(status)) {
      FindingsPanel.render(this.session.run_id);
      ProvenancePanel.render(this.session.run_id).then(() => {
        this.setMidTabEnabled("history", ProvenancePanel.entries.length > 0);
      });
    }
    this.drawReroute(this._replanCount);
    this.updateActionBanner(status, run);
    this.updatePipelineLog(status, run);

    if (status !== this.lastStatus) {
      const prev = this.lastStatus;
      this.lastStatus = status;
      this.session.stage = status;
      await Sessions.save(this.session);
      SessionList.refresh();
      this.onStageChange(status, run, prev);
    }
    Dataset.syncRunButton();

    if (["done", "failed", "cancelled"].includes(status)) this.stopPolling();
  },

  onStageChange(status, run, prev) {
    if (status === "planned") {
      toast("Workflow ready for review", "ok");
    } else if (status === "approved") {
      const replanned = Number(run?.replan_count || 0) > 0
        && Number(run?.workflow?.version || 1) > 1
        && prev !== "approved";
      if (replanned) toast("Re-plan complete — review and approve the updated workflow", "ok");
    } else if (status === "verifying") {
      toast("Verifying results…");
    } else if (status === "done") {
      toast(run.error || "Curation complete", run.error ? "err" : "ok");
    } else if (status === "failed") {
      toast(run.error || "Run failed", "err");
    } else if (status === "cancelled") {
      toast("Run stopped", "err");
    }
  },

  /* The server swept this run (TTL) or it was never created. Drop the stale
     pointer so the session does not show a workflow that no longer exists. */
  async expireRun() {
    if (!this.session) return;
    this.session.run_id = null;
    this.session.workflow = null;
    this.session.stage = "idle";
    await Sessions.save(this.session);
    this.lastStage = null;
    this._replanCount = 0;
    this._lastRun = null;
    this.setStage("idle");
    Workflow.load(this.session, null);
    Chat.load(this.session);
    Scripts.load(null);
    this.renderFindings(null);
    this.renderVerification(null);
    FindingsPanel.render(null);
    ProvenancePanel.render(null);
    this.setMidTabEnabled("history", false);
    this.updateActionBanner("idle", null);
    this.updatePipelineLog("idle", null);
    this.drawReroute(0);
    Dataset.syncRunButton();
    toast("This run has expired — upload and run again", "err");
  },

  setStage(status) {
    const badge = document.getElementById("stage-badge");
    badge.textContent = status;
    badge.dataset.stage = status;

    const order = ["exploring", "planned", "approved", "executing", "verifying", "done"];
    // A failed or cancelled run keeps the last reached stage highlighted.
    const stopped = status === "failed" || status === "cancelled";
    const reached = stopped ? this.lastStage || "exploring" : status;
    const current = order.indexOf(reached);
    document.querySelectorAll("#pipeline li").forEach((li) => {
      const idx = order.indexOf(li.dataset.stage);
      let state = "";
      if (current >= 0 && idx < current) state = "done";
      else if (idx === current) state = stopped ? status : "active";
      li.dataset.state = state;
      li.classList.remove("awaiting");
    });
    if (!stopped) this.lastStage = status;
  },

  markAwaiting(status, run) {
    const approved = document.querySelector('#pipeline li[data-stage="approved"]');
    if (!approved) return;
    const pending = status === "planned" || (status === "approved" && Number(run?.replan_count || 0) > 0);
    approved.classList.toggle("awaiting", pending);
  },

  updateActionBanner(status, run) {
    const banner = document.getElementById("action-banner");
    const text = document.getElementById("action-text");
    const btn = document.getElementById("action-btn");
    const needsApproval = status === "planned" || status === "approved";
    const hasWorkflow = !!(run?.workflow?.steps?.length || this.session?.workflow?.steps?.length);
    if (needsApproval && hasWorkflow) {
      const round = Number(run?.workflow?.version || this.session?.workflow?.version || 1);
      text.textContent = round > 1
        ? `Round ${round} re-plan is ready — review the workflow and approve to execute.`
        : "Workflow is ready — review the steps and approve to execute.";
      btn.classList.remove("hidden");
      btn.disabled = false;
      banner.classList.remove("hidden");
      Workflow.setApprovalPending(true);
    } else if (status === "failed") {
      text.textContent = run?.error || "Run failed — check the pipeline log.";
      btn.classList.add("hidden");
      banner.classList.remove("hidden");
      Workflow.setApprovalPending(false);
    } else if (status === "done") {
      text.textContent = run?.error || "Curation complete — download the curated CSV from Verification.";
      btn.classList.add("hidden");
      banner.classList.remove("hidden");
      Workflow.setApprovalPending(false);
    } else if (status === "cancelled") {
      text.textContent = "Run stopped — completed steps are kept. Adjust the rules and run again.";
      btn.classList.add("hidden");
      banner.classList.remove("hidden");
      Workflow.setApprovalPending(false);
    } else {
      banner.classList.add("hidden");
      Workflow.setApprovalPending(false);
    }
    this.syncCancelButton(status);
  },

  syncCancelButton(status) {
    const btn = document.getElementById("cancel-run");
    if (!btn) return;
    const active = !!this.session?.run_id
      && !["done", "failed", "cancelled", "idle"].includes(status);
    btn.classList.toggle("hidden", !active);
  },

  updatePipelineLog(status, run) {
    const log = document.getElementById("pipeline-log");
    if (!log) return;
    if (!this.session?.run_id) {
      this.setPipelineLog(log, "No active run.", "idle", "none");
      return;
    }
    const labels = {
      idle: "Idle",
      exploring: "Exploring the dataset…",
      explored: "Exploration complete — planning…",
      planned: "Workflow ready — waiting for your approval",
      approved: "Approved — starting execution…",
      executing: "Stormtrooper is executing steps…",
      executed: "Execution complete — verifying…",
      verifying: "Verification is running…",
      done: run?.error ? `Finished with issues: ${run.error}` : "Done — curation verified",
      failed: `Failed: ${run?.error || "unknown error"}`,
      cancelled: "Stopped by user — completed steps are kept",
    };
    let line = labels[status] || status;
    if (status === "executing" && run?.workflow?.steps?.length) {
      const steps = run.workflow.steps;
      const done = steps.filter((s) => s.status === "done").length;
      const running = steps.find((s) => s.status === "running");
      line = running
        ? `Stormtrooper: step ${running.order}/${steps.length} — ${running.description || running.operation}`
        : `Stormtrooper: ${done}/${steps.length} steps done`;
    }
    const replanPending = status === "approved" && Number(run?.replan_count || 0) > 0;
    if (replanPending) line = "Re-plan ready — waiting for your approval";
    const running = !replanPending
      && ["exploring", "explored", "approved", "executing", "executed", "verifying"].includes(status);
    const anim = replanPending || status === "planned" ? "blink" : running ? "rolling" : "none";
    this.setPipelineLog(log, line, status, anim);
  },

  setPipelineLog(log, text, status, anim) {
    if (log.dataset.status === status && log.dataset.anim === anim && log.dataset.text === text) return;
    log.dataset.status = status;
    log.dataset.anim = anim;
    log.dataset.text = text;
    if (anim !== "rolling") {
      log.textContent = text;
      return;
    }
    const track = document.createElement("span");
    track.className = "pipeline-log-track";
    const first = document.createElement("span");
    first.className = "pipeline-log-copy";
    first.textContent = text;
    track.appendChild(first);
    log.replaceChildren(track);

    const copyW = first.getBoundingClientRect().width;
    const boxW = log.clientWidth;
    const copies = copyW > 0 && boxW > 0 ? Math.max(3, Math.ceil(boxW / copyW) + 1) : 3;
    for (let i = 1; i < copies; i++) {
      const copy = first.cloneNode(true);
      copy.setAttribute("aria-hidden", "true");
      track.appendChild(copy);
    }
    if (copyW > 0) {
      track.style.setProperty("--shift", `-${copyW}px`);
      track.style.setProperty("--dur", `${Math.max(6, copyW / 38)}s`);
    }
  },

  drawReroute(count) {
    const svg = document.getElementById("pipeline-reroute");
    const wrap = svg?.parentElement;
    if (!svg || !wrap) return;
    svg.replaceChildren();
    if (!count) return;
    const list = document.getElementById("pipeline");
    const items = [...list.querySelectorAll("li")];
    const verify = items.find((li) => li.dataset.stage === "verifying");
    const plan = items.find((li) => li.dataset.stage === "planned");
    if (!verify || !plan) return;
    const wrapRect = wrap.getBoundingClientRect();
    const vRect = verify.getBoundingClientRect();
    const pRect = plan.getBoundingClientRect();
    if (!wrapRect.width || !vRect.height) return;
    const x = wrapRect.width - 6;
    const y1 = vRect.top - wrapRect.top + vRect.height / 2;
    const y2 = pRect.top - wrapRect.top + pRect.height / 2;
    svg.setAttribute("width", String(wrapRect.width));
    svg.setAttribute("height", String(wrapRect.height));
    svg.setAttribute("viewBox", `0 0 ${wrapRect.width} ${wrapRect.height}`);
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", `M ${x} ${y1} C ${x + 18} ${y1}, ${x + 18} ${y2}, ${x} ${y2}`);
    path.setAttribute("class", "reroute-arm");
    svg.appendChild(path);
    const arrow = document.createElementNS("http://www.w3.org/2000/svg", "path");
    arrow.setAttribute("d", `M ${x + 6} ${y2 - 4} L ${x} ${y2} L ${x + 6} ${y2 + 4}`);
    arrow.setAttribute("class", "reroute-arm");
    svg.appendChild(arrow);
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
    label.setAttribute("x", String(x - 2));
    label.setAttribute("y", String((y1 + y2) / 2));
    label.setAttribute("class", "reroute-label");
    label.setAttribute("text-anchor", "end");
    label.textContent = `re-plan ×${count}`;
    svg.appendChild(label);
  },

  renderVerification(verification) {
    const card = document.getElementById("verification-card");
    const statusEl = document.getElementById("verification-status");
    const summary = document.getElementById("verification-summary");
    const explanationEl = document.getElementById("verification-explanation");
    const suggestionsEl = document.getElementById("verification-suggestions");
    const checksEl = document.getElementById("verification-checks");
    const conflictsEl = document.getElementById("verification-conflicts");
    const exportLink = document.getElementById("export-curated");
    if (!verification || !Object.keys(verification).length) {
      this.setMidTabEnabled("verification", false);
      exportLink.classList.add("hidden");
      explanationEl.classList.add("hidden");
      suggestionsEl.classList.add("hidden");
      return;
    }
    this.setMidTabEnabled("verification", true);
    const passed = !!verification.passed;
    statusEl.textContent = passed ? "passed" : "issues found";
    statusEl.dataset.stage = passed ? "done" : "failed";
    summary.textContent = verification.summary || (passed ? "All findings verified as resolved." : "Some findings remain unresolved.");
    this.renderVerificationExplanation(verification);
    checksEl.replaceChildren();
    for (const check of verification.checks || []) {
      const row = document.createElement("div");
      row.className = "verification-check";
      row.dataset.status = check.status || "warn";
      const badge = document.createElement("span");
      badge.className = "vc-status";
      badge.textContent = check.status || "warn";
      const body = document.createElement("div");
      body.className = "vc-body";
      const msg = document.createElement("div");
      msg.textContent = check.message || check.id || "check";
      body.appendChild(msg);
      if (check.evidence) {
        const ev = document.createElement("div");
        ev.className = "vc-evidence";
        ev.textContent = check.evidence;
        body.appendChild(ev);
      }
      row.append(badge, body);
      checksEl.appendChild(row);
    }
    conflictsEl.replaceChildren();
    for (const c of verification.conflicts || []) {
      const row = document.createElement("div");
      row.className = "verification-conflict";
      row.textContent = `${c.finding_id}: ${c.description}${c.evidence ? " — " + c.evidence : ""}`;
      conflictsEl.appendChild(row);
    }
    if (this.session?.run_id) {
      exportLink.href = API.exportUrl(this.session.run_id, "csv");
      exportLink.classList.remove("hidden");
    } else {
      exportLink.classList.add("hidden");
    }
  },

  renderVerificationExplanation(verification) {
    const explanationEl = document.getElementById("verification-explanation");
    const suggestionsEl = document.getElementById("verification-suggestions");
    const explanation = (verification.explanation || "").trim();
    const suggestions = verification.suggestions || [];
    explanationEl.replaceChildren();
    suggestionsEl.replaceChildren();
    if (!explanation && !suggestions.length) {
      explanationEl.classList.add("hidden");
      suggestionsEl.classList.add("hidden");
      return;
    }
    if (explanation) {
      const title = document.createElement("div");
      title.className = "ve-title";
      title.textContent = "Why it failed";
      const body = document.createElement("p");
      body.textContent = explanation;
      explanationEl.append(title, body);
      explanationEl.classList.remove("hidden");
    } else {
      explanationEl.classList.add("hidden");
    }
    if (suggestions.length) {
      const title = document.createElement("div");
      title.className = "ve-title";
      title.textContent = "Suggested corrections";
      const list = document.createElement("ul");
      for (const suggestion of suggestions) {
        const item = document.createElement("li");
        item.textContent = suggestion;
        list.appendChild(item);
      }
      suggestionsEl.append(title, list);
      suggestionsEl.classList.remove("hidden");
    } else {
      suggestionsEl.classList.add("hidden");
    }
    const key = `${verification.run_id || ""}:${explanation}:${suggestions.join("|")}`;
    if (key === this._shownVerification) return;
    this._shownVerification = key;
    if (explanation) Chat.add("warn", `Verification failed: ${explanation}`);
    for (const suggestion of suggestions) Chat.add("sys", `Suggestion: ${suggestion}`);
  },

  renderFindings(findings) {
    const list = document.getElementById("findings-list");
    const items = findings?.findings || [];
    if (!items.length) {
      this.setMidTabEnabled("findings", false);
      return;
    }
    this.setMidTabEnabled("findings", true);
    document.getElementById("findings-count").textContent =
      `${items.length} issue${items.length === 1 ? "" : "s"}`;
    list.replaceChildren();
    for (const f of items) {
      const row = document.createElement("div");
      row.className = "finding";
      row.dataset.sev = f.severity;

      const id = document.createElement("span");
      id.className = "finding-id";
      id.textContent = f.id;

      const body = document.createElement("div");
      body.className = "finding-body";
      const desc = document.createElement("div");
      desc.textContent = f.description;
      body.appendChild(desc);
      if (f.columns?.length) {
        const cols = document.createElement("div");
        cols.className = "finding-cols";
        cols.textContent = f.columns.join(", ");
        body.appendChild(cols);
      }
      if (f.actionable === false) {
        const note = document.createElement("div");
        note.className = "finding-note";
        note.textContent = `Not fixable by the workflow — ${f.note || "needs your decision"}`;
        body.appendChild(note);
      }

      row.append(id, body);
      list.appendChild(row);
    }
  },
};

/* --- toast --------------------------------------------------------------- */

let toastTimer = null;
function toast(message, kind = "") {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.dataset.kind = kind;
  el.classList.remove("hidden");
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), kind === "err" ? 6000 : 3000);
}

document.addEventListener("DOMContentLoaded", () => App.init());
