# Curation Studio

Multi-agent AI data curation for tabular datasets. Upload a CSV/TSV/JSON/JSONL/Parquet/XLSX
file, describe your curation rules in plain language, and four cooperating agents do the work:

| Agent | Role |
|---|---|
| **Exploration** | Profiles the dataset, reads your rules, and reports every discrepancy — validating findings by running Python in the sandbox |
| **Planner** | Turns the findings into an editable workflow of tool calls and generated scripts that covers every finding |
| **Stormtrooper** | Executes the approved workflow, running every step as a Python script in the sandbox |
| **Verification** | Re-checks the curated dataset against the findings; conflicts route back to the Planner |

The LLM **decides**, Python **executes**. Every cleaning step — even deduplication or
capitalization — runs as a generated Python script inside an isolated Docker sandbox
(no network, read-only rootfs, non-root, resource limits, hard timeout). The LLM never
touches your data directly.

**One human-in-the-loop gate:** approve the workflow. You can chat with the Planner to
revise it first, and every executed script stays visible in the session.

## Prerequisites

- **Docker Desktop** (Windows/macOS/Linux) — running, for step execution
- **Python 3.11+** — backend and sandbox
- A browser with IndexedDB (all evergreen browsers) — the frontend is plain HTML/CSS/JS,
  served by the backend; no Node.js build step is required

## Setup

```bash
# 1. Python environment (from backend/)
cd backend
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt

# 2. Configuration
copy ..\.env.example ..\.env      # then edit: set LLM_API_KEY at minimum

# 3. Sandbox image (build context is the repo root)
docker build -t curation-sandbox:latest -f sandbox/Dockerfile .
#    (or: docker compose build sandbox   from the repo root)

# 4. Run the API (serves the frontend at http://localhost:8000)
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://localhost:8000** — upload `sample_data/employees.csv` and try:

> standardize dates to ISO, remove exact duplicates, trim whitespace, flag salaries outside 30k-200k

## Configuration

All configuration is via `.env` (see [.env.example](.env.example)); no hardcoded endpoints,
keys, or model names in source.

| Variable | Default | Purpose |
|---|---|---|
| `LLM_API_KEY` | — | LLM provider key (server-side only, SEC-003) |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible endpoint (Ollama/vLLM work too) |
| `LLM_MODEL` | `gpt-4o-mini` | Model name |
| `LLM_TIMEOUT` | `180` | Per-request timeout (s) |
| `LLM_REASONING_EFFORT` | — | Reasoning effort for reasoning models (`low`/`medium`/`high`); empty = not sent |
| `SANDBOX_IMAGE` | `curation-sandbox:latest` | Sandbox image built from `sandbox/` |
| `SANDBOX_TIMEOUT_SECONDS` | `60` | Hard per-step execution timeout |
| `SANDBOX_MEMORY_LIMIT` | `1536m` | Container memory limit |
| `SANDBOX_CPUS` | `1.0` | Container CPU limit |
| `DATA_TTL_HOURS` | `24` | Retention for browser (IndexedDB) and server files |
| `MAX_UPLOAD_MB` | `50` | Upload size limit |
| `LOG_DIR` | `./logs` | `.log` file directory |
| `DATA_DIR` | `./data` | Normalized datasets, Parquet snapshots, run state |
| `DATA_REDACTION` | `pseudonymize` | `off` \| `pseudonymize` \| `suppress` — values sent to the LLM |
| `CORS_ORIGIN` | `http://localhost:5173,http://localhost:8000` | Allowed browser origins |
| `API_PORT` | `8000` | API port |

## Architecture

```mermaid
flowchart TD
    U[User: dataset + curation rules] --> UP[Upload and Profile]
    UP --> EX[Exploration Agent]
    EX -->|findings| PA[Planner Agent]
    PA --> WF[Proposed workflow]
    WF --> CHAT{User reviews}
    CHAT -- chat feedback --> PA
    CHAT -- approve --> ST[Stormtrooper Agent]
    ST -->|every step is a sandbox script| SB[Sandbox: Docker, no network]
    SB --> V[Verification Agent]
    V -- conflicts --> PA
    V -- clean --> R[Report + Export]
```

- **Orchestration:** a plain Python state machine — no graph framework
  ([backend/app/agents/orchestrator.py](backend/app/agents/orchestrator.py)). Stages:
  `idle → exploring → explored → planned → approved → executing → executed → verifying → done`,
  with `verifying → planned` capped at `MAX_REPLANS = 2`.
- **Built-in operations:** 22 tested, parameterized cleaning ops
  ([backend/app/ops/](backend/app/ops/)) — the default; `custom_script` requires justification
- **Sandbox:** `sandbox/runner.py` in a hardened container; Parquet in/out; no network.
  `backend/app/ops` is **mounted read-only** at `/app/app/ops`, so an ops edit takes effect
  immediately — no image rebuild. The image also bakes a fallback copy.
- **Security model:** the API runs **on the host** (SEC-006) — no Docker socket is mounted
  anywhere; the sandbox gets no network, no secrets, read-only dataset mount
- **Persistence:** browser IndexedDB holds sessions (dataset id, rules, workflow, stage);
  server keeps **no database** — only files (`datasets/{id}.parquet`, `runs/{id}/state.json`,
  Parquet snapshots, `.log` files) swept by a TTL task

## Agent responsibilities

- **Exploration** — two LLM passes. Pass 1 proposes findings plus up to 5 validation scripts;
  the scripts run in the sandbox; pass 2 keeps or drops each candidate and may correct its
  severity and evidence. A deterministic safety net marks any finding whose columns are absent
  from the dataset as `actionable: false`, so a rule about a missing column never blocks the run.
- **Planner** — `Workflow` JSON: ordered steps, each naming an operation, its params, the
  columns it touches, and the finding ids it `addresses`. Coverage of every actionable
  high/medium finding is validated before the workflow is accepted. A repair prompt handles
  re-plans; a revise prompt handles chat feedback.
- **Stormtrooper** — executes the approved workflow. Every step is rendered to a Python script
  and run in the sandbox; the script, its stats, and the row diff are recorded per step and
  shown in the session's Scripts tab.
- **Verification** — deterministic checks (row count, duplicates, null regressions, flag
  columns) computed on the host, plus one LLM-authored check script per finding run in the
  sandbox, plus an LLM semantic review. Any `fail` becomes a conflict that routes back to the
  Planner with the previous workflow attached.

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/datasets/upload` | Upload + profile a dataset |
| `POST` | `/api/runs` | Create a run (`dataset_id`, `dataset_name`, `rules_text`) |
| `GET` | `/api/runs/{id}` | Poll run state, findings, workflow, scripts |
| `POST` | `/api/runs/{id}/plan` | Re-plan from the current findings |
| `PUT` | `/api/runs/{id}/plan` | Save a hand-edited workflow |
| `POST` | `/api/runs/{id}/plan/chat` | Ask the Planner to revise the workflow |
| `POST` | `/api/runs/{id}/plan/approve` | Approve, then execute and verify |
| `GET` | `/api/runs/{id}/scripts` | Every script executed in the sandbox |
| `GET` | `/api/runs/{id}/export/{kind}` | `csv`, `tsv`, `xlsx`, `scripts`, `report` |

## Frontend

Three columns, vanilla JS, no build step:

- **Left** — sessions list, new session, and the API / Sandbox / LLM health checks pinned at
  the bottom
- **Middle** — dataset upload, top-N row preview, rules textarea (or rules file upload), the
  Run button, the findings list, and the proposed-workflow flowchart with an editable step list
- **Right** — pipeline stage progress, a Planner chat for revising the workflow, and the
  Scripts tab listing every sandbox script executed in the session

## Troubleshooting

- **"Docker unreachable"** — start Docker Desktop, then re-check `GET /api/health`.
  Step execution requires it; upload/preview work without it.
- **LLM errors** — check `LLM_API_KEY`/`LLM_BASE_URL`; with `DATA_REDACTION=pseudonymize`
  (default) raw values never leave the machine. Point `LLM_BASE_URL` at Ollama/vLLM for
  fully-local processing. Without `LLM_API_KEY`, upload/preview and recipes still work, but
  the Exploration/Planner agents return `502 LLM unavailable` — set a key (or a local
  `LLM_BASE_URL`) to run the full pipeline.
- **An ops edit had no effect** — the sandbox mounts `backend/app/ops` read-only, so edits are
  live. If you changed `sandbox/runner.py` or the Dockerfile instead, rebuild:
  `docker build -t curation-sandbox:latest -f sandbox/Dockerfile .`
- **IndexedDB quota** — sessions live in the browser; clearing site data loses them. Private-mode
  windows have small quotas.
- **Expired runs** — server files are swept after `DATA_TTL_HOURS`; the UI shows an
  `expired` status when the browser record outlives them. Re-upload to continue.
- **Backend restart mid-run** — runs resume from `runs/{id}/state.json`; refresh the page.

## Development

```bash
cd backend
pip install -r requirements-dev.txt
pytest                       # unit tests (docker-marked tests skipped unless -m docker)
pytest -m docker             # tests that need the sandbox image
```

## v2 backlog

React Flow flowchart editor, fuzzy deduplication (rapidfuzz), workflow-visualization export,
separate executor service.
