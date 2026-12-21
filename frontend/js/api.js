/* Typed fetch wrapper with error normalization. */
async function apiFetch(path, options = {}) {
  const opts = { headers: {}, ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
    opts.headers["Content-Type"] = "application/json";
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch (e) {
    throw new Error("Network error: is the API running?");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const payload = await res.json();
      detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
    } catch (_) { /* non-JSON error */ }
    const err = new Error(`HTTP ${res.status}: ${detail}`);
    err.status = res.status;
    throw err;
  }
  if (res.status === 204) return null;
  const ct = res.headers.get("content-type") || "";
  return ct.includes("application/json") ? res.json() : res.text();
}

const API = {
  getConfig: () => apiFetch("/api/config"),
  health: () => apiFetch("/api/health"),
  healthSandbox: () => apiFetch("/api/health/sandbox"),

  upload: (file) => {
    const fd = new FormData();
    fd.append("file", file);
    return apiFetch("/api/datasets/upload", { method: "POST", body: fd });
  },
  preview: (datasetId, page = 1, pageSize = 15) =>
    apiFetch(`/api/datasets/${datasetId}/preview?page=${page}&page_size=${pageSize}`),

  createRun: (datasetId, datasetName, rulesText) =>
    apiFetch("/api/runs", {
      method: "POST",
      body: { dataset_id: datasetId, dataset_name: datasetName, rules_text: rulesText },
    }),
  getRun: (runId) => apiFetch(`/api/runs/${runId}`),
  findings: (runId) => apiFetch(`/api/runs/${runId}/findings`),
  plan: (runId) => apiFetch(`/api/runs/${runId}/plan`, { method: "POST" }),
  saveWorkflow: (runId, workflow) =>
    apiFetch(`/api/runs/${runId}/plan`, { method: "PUT", body: { workflow } }),
  chat: (runId, message) =>
    apiFetch(`/api/runs/${runId}/plan/chat`, { method: "POST", body: { message } }),
  approve: (runId) => apiFetch(`/api/runs/${runId}/plan/approve`, { method: "POST" }),
  execute: (runId) => apiFetch(`/api/runs/${runId}/execute`, { method: "POST" }),
  cancel: (runId) => apiFetch(`/api/runs/${runId}/cancel`, { method: "POST" }),
  scripts: (runId) => apiFetch(`/api/runs/${runId}/scripts`),
  verify: (runId) => apiFetch(`/api/runs/${runId}/verify`, { method: "POST" }),
  logs: (runId, tail = 40) => apiFetch(`/api/logs/${runId}?tail=${tail}`),
  exportUrl: (runId, kind) => `/api/runs/${runId}/export/${kind}`,

  /* ── Phase 2: curation UX ─────────────────────────────────── */
  getProfile: (datasetId) => apiFetch(`/api/datasets/${datasetId}/profile`),

  getFindings: (runId) => apiFetch(`/api/runs/${runId}/curation-findings`),
  acceptCorrection: (runId, findingId, correctionId) =>
    apiFetch(`/api/runs/${runId}/curation-findings/${findingId}/corrections/${correctionId}/accept`, { method: "POST" }),
  rejectCorrection: (runId, findingId, correctionId) =>
    apiFetch(`/api/runs/${runId}/curation-findings/${findingId}/corrections/${correctionId}/reject`, { method: "POST" }),
  modifyCorrection: (runId, findingId, correctionId, correction) =>
    apiFetch(`/api/runs/${runId}/curation-findings/${findingId}/corrections/${correctionId}`, { method: "PUT", body: correction }),
  deferFinding: (runId, findingId) =>
    apiFetch(`/api/runs/${runId}/curation-findings/${findingId}/defer`, { method: "POST" }),
  markIntentional: (runId, findingId) =>
    apiFetch(`/api/runs/${runId}/curation-findings/${findingId}/mark-intentional`, { method: "POST" }),
  getCorrectionPreview: (runId, findingId, correctionId) =>
    apiFetch(`/api/runs/${runId}/curation-findings/${findingId}/corrections/${correctionId}/preview`),

  getProvenance: (runId) => apiFetch(`/api/runs/${runId}/provenance`),
  revertEntry: (runId, entryId) =>
    apiFetch(`/api/runs/${runId}/provenance/${entryId}/revert`, { method: "POST" }),

  /* ── Phase 3: references ──────────────────────────────────── */
  uploadReference: (name, file) => {
    const fd = new FormData();
    fd.append("name", name);
    fd.append("file", file);
    return apiFetch("/api/references", { method: "POST", body: fd });
  },
  bindVocabToColumn: (vocabId, column) =>
    apiFetch(`/api/references/${vocabId}/bind?column=${encodeURIComponent(column)}`, { method: "POST" }),
  getReferences: () => apiFetch("/api/references"),
  lookupValue: (vocabId, value) =>
    apiFetch(`/api/references/${vocabId}/lookup?value=${encodeURIComponent(value)}`),
};
