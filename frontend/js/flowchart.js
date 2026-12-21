/* Hand-rolled vertical SVG flowchart for the proposed workflow. */
const Flowchart = {
  NODE_W: 260,
  NODE_H: 52,
  GAP: 30,
  PAD: 12,

  render(container, steps, selectedId, onSelect) {
    container.replaceChildren();
    if (!steps || !steps.length) {
      container.innerHTML = '<p class="empty">No workflow yet.</p>';
      return;
    }

    const ordered = [...steps].sort((a, b) => a.order - b.order);
    const width = this.PAD * 2 + this.NODE_W;
    const height = this.PAD * 2 + ordered.length * this.NODE_H + (ordered.length - 1) * this.GAP;

    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("width", String(width));
    svg.setAttribute("height", String(height));
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

    ordered.forEach((step, i) => {
      const x = this.PAD;
      const y = this.PAD + i * (this.NODE_H + this.GAP);

      if (i > 0) {
        const line = document.createElementNS("http://www.w3.org/2000/svg", "path");
        const y0 = y - this.GAP;
        const xMid = x + this.NODE_W / 2;
        line.setAttribute("d", `M ${xMid} ${y0} L ${xMid} ${y}`);
        line.setAttribute("class", "fc-edge" + (step.status === "done" ? " done" : ""));
        svg.appendChild(line);
        const arrow = document.createElementNS("http://www.w3.org/2000/svg", "path");
        arrow.setAttribute("d", `M ${xMid - 4} ${y - 6} L ${xMid} ${y} L ${xMid + 4} ${y - 6}`);
        arrow.setAttribute("class", "fc-arrow" + (step.status === "done" ? " done" : ""));
        svg.appendChild(arrow);
      }

      const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
      g.setAttribute("class", "fc-node" + (step.id === selectedId ? " selected" : ""));
      g.setAttribute("tabindex", "0");
      g.setAttribute("role", "button");
      g.setAttribute("aria-label", `Step ${step.order}: ${step.description || step.operation}`);
      g.dataset.status = step.status || "pending";
      g.dataset.id = step.id;

      const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      rect.setAttribute("x", String(x));
      rect.setAttribute("y", String(y));
      rect.setAttribute("width", String(this.NODE_W));
      rect.setAttribute("height", String(this.NODE_H));
      rect.setAttribute("rx", "7");

      const badge = document.createElementNS("http://www.w3.org/2000/svg", "text");
      badge.setAttribute("class", "fc-order");
      badge.setAttribute("x", String(x + 10));
      badge.setAttribute("y", String(y + 20));
      badge.textContent = `${step.order}.`;

      const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
      label.setAttribute("x", String(x + 28));
      label.setAttribute("y", String(y + 20));
      label.textContent = truncate(step.description || step.operation, 30);

      const op = document.createElementNS("http://www.w3.org/2000/svg", "text");
      op.setAttribute("class", "fc-op");
      op.setAttribute("x", String(x + 28));
      op.setAttribute("y", String(y + 38));
      op.textContent = truncate(step.operation, 34);

      g.append(rect, badge, label, op);
      g.addEventListener("click", () => onSelect(step.id));
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(step.id);
        }
      });
      svg.appendChild(g);
    });

    container.appendChild(svg);
  },
};

function truncate(text, max) {
  const s = String(text || "");
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}
