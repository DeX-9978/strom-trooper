/* Planner chat: user feedback revises the workflow. */
const Chat = {
  session: null,
  onWorkflow: null,

  init(onWorkflow) {
    this.onWorkflow = onWorkflow;
    this.log = document.getElementById("chat-log");
    this.input = document.getElementById("chat-input");
    document.getElementById("chat-form").addEventListener("submit", (e) => {
      e.preventDefault();
      this.send();
    });
    this.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        this.send();
      }
    });
  },

  load(session) {
    this.session = session;
    this.log.replaceChildren();
    if (!session?.run_id) {
      this.log.innerHTML = '<p class="empty">Ask the planner to change the workflow.</p>';
      return;
    }
    this.add("sys", "Ask the planner to change the workflow.");
  },

  add(kind, text) {
    const empty = this.log.querySelector(".empty");
    if (empty) empty.remove();
    const el = document.createElement("div");
    el.className = `msg ${kind}`;
    el.textContent = text;
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    return el;
  },

  async send() {
    const message = this.input.value.trim();
    if (!message) return;
    if (!this.session?.run_id) return toast("Run the pipeline first.", "err");
    if (this.session.stage === "cancelled") {
      return toast("This run was stopped — start a new run to revise the plan.", "err");
    }

    this.input.value = "";
    this.add("user", message);
    const pending = this.add("agent", "");
    pending.classList.add("thinking");
    const dots = document.createElement("span");
    dots.className = "thinking-dots";
    dots.innerHTML = "<i>.</i><i>.</i><i>.</i>";
    const label = document.createElement("span");
    label.className = "thinking-label";
    label.textContent = "Planner is thinking";
    pending.append(label, dots);

    try {
      const res = await API.chat(this.session.run_id, message);
      pending.classList.remove("thinking");
      pending.textContent = res.reply || "Workflow updated.";
      this.session.workflow = res.workflow;
      await Sessions.save(this.session);
      this.onWorkflow(res.workflow);
    } catch (e) {
      pending.classList.remove("thinking");
      pending.textContent = `Error: ${e.message}`;
      pending.classList.add("sys");
    }
  },
};
