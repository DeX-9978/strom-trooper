/* Health checks pinned to the bottom of the left column. */
const Health = {
  els: {},

  init() {
    document.querySelectorAll("#health .health-row").forEach((row) => {
      this.els[row.dataset.check] = row;
    });
    this.check();
    setInterval(() => this.check(), 30000);
  },

  set(name, state, value) {
    const row = this.els[name];
    if (!row) return;
    row.dataset.state = state;
    row.querySelector(".health-value").textContent = value;
  },

  async check() {
    try {
      const h = await API.health();
      this.set("api", "ok", "online");
      this.set("docker", h.docker_available ? "ok" : "err",
        h.docker_available ? "ready" : "unavailable");
      this.set("llm", h.llm_configured ? "ok" : "err",
        h.llm_configured ? "configured" : "no key");
    } catch (e) {
      this.set("api", "err", "offline");
      this.set("docker", "warn", "unknown");
      this.set("llm", "warn", "unknown");
    }
  },
};
