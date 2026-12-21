---
goal: Multi-Agent AI Data Curation System (Explorer, Planning, Revision, Log, Verification) — v1
version: 2.0
date_created: 2026-12-14
last_updated: 2026-12-14
owner: dineshd
status: 'Planned'
tags: [feature, architecture, multi-agent, data-curation, langgraph]
---

# Introduction

![Status: Planned](https://img.shields.io/badge/status-Planned-blue)

This plan specifies **Curation Studio**: a multi-agent AI system that curates tabular datasets to a user's requirements. Given an uploaded dataset and a natural-language query, five cooperating agents do the work:

1. **Explorer Agent** — analyzes dataset structure, summarizes key characteristics, and decomposes the user query into a typed constraint set (schema/model requirements, user preferences, curation rules).
2. **Planning Agent** — proposes a per-field curation workflow as a machine-readable plan, rendered as an editable list the user can refine before approval.
3. **Revision Agent** — selects tested, parameterized built-in operations for routine cleaning (deduplication, null removal, date reformatting, text standardization, normalization, flagging) and writes Python code **only** for `custom_script` steps; code runs in an isolated Docker sandbox.
4. **Log Agent** — records every action, including sandbox stdout/stderr and per-step change statistics, to `.log` files and a browsable run journal. Implemented as an ordinary service with an agent-facing UI.
5. **Verification Agent** — performs a final check of the curated dataset against the user's constraints, comparing **before and after** data computed outside the sandbox, and produces a pass/fail report.

The LLM **never edits data directly**. Routine operations are deterministic, tested library functions; the LLM writes code only for `custom_script` steps, which the sandbox executes. Human-in-the-loop approval gates exist at plan approval and at **each step's data-diff preview**. Datasets, plans, and run state persist in the **browser (IndexedDB)** with a configurable TTL (default 24 h); the server keeps **no database** — it stores uploaded files, per-run Parquet snapshots, and `.log` files on disk, swept by the same TTL.

### System flow (v1)

```mermaid
flowchart TD
    U[User: dataset + query] --> UP[Upload and Profile]
    UP --> EX[Explorer Agent]
    EX --> PA[Planning Agent]
    PA --> G1{Gate 1: plan approval}
    G1 -- edit / regenerate --> PA
    G1 -- approve --> LOOP[Step loop]
    LOOP --> GEN[Resolve step: builtin op or Revision Agent]
    GEN --> SB[Sandbox: Docker, no network]
    SB --> G2{Gate 2: data-diff approval}
    G2 -- reject + feedback --> GEN
    G2 -- approve --> NEXT{More steps?}
    NEXT -- yes --> LOOP
    NEXT -- no --> V[Verification Agent]
    V --> R[Report + Export]
    LOG[Log service] -. observes .-> EX
    LOG -. observes .-> PA
    LOG -. observes .-> GEN
    LOG -. observes .-> SB
    LOG -. observes .-> V
```

### Target repository layout (created in Phase 1)

```
stormtrooper/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI routers
│   │   ├── agents/         # explorer, planner, revision, verifier + graph
│   │   ├── core/           # config, logging, llm client
│   │   ├── ops/            # built-in parameterized cleaning operations
│   │   ├── services/       # dataset, profiler, sandbox, diff, event bus, retention
│   │   └── main.py
│   └── tests/
├── frontend/               # Vite + React + TS
│   └── src/
│       ├── features/       # upload, explorer, planner, revision, logs, verification, run
│       ├── lib/            # dexie (IndexedDB), api client, stores
│       └── components/
├── sandbox/                # Dockerfile + runner.py (execution image)
├── sample_data/
├── plan/
├── logs/                   # runtime .log output (gitignored)
├── docker-compose.yml      # sandbox image build/preflight only; API runs on host
├── .env.example
└── README.md
```

### v1 scope boundary

**In v1:** upload (CSV/TSV/JSON/JSONL/Parquet/XLSX), profile, Explorer, plan as an **editable list** (not a flowchart), one-step-at-a-time generate → preview → approve with data diff, built-in operation library, `custom_script` via Revision Agent, Log service + viewer, Verification with before/after comparison, export, recipes (save/reapply a plan), redaction + injection hardening, file-based run state with server-side TTL sweep.

**Deferred to v2 (backlog, not built in this plan):** React Flow flowchart editor, fuzzy deduplication, plan-visualization export. See §9.

## 1. Requirements & Constraints

- **REQ-001**: Implement a five-agent pipeline (Explorer, Planning, Revision, Log, Verification) orchestrated by a LangGraph `StateGraph` with typed shared state. The Log Agent is implemented as an ordinary event-logging service with an agent-facing UI; it requires no LLM and no autonomous behavior.
- **REQ-002**: The Explorer Agent must (a) analyze the uploaded dataset's structure, (b) produce a human-readable summary of key characteristics, and (c) decompose the user query into a typed `ConstraintSet` covering schema/model requirements (expected types, formats, allowed values), user preferences, and explicit curation rules.
- **REQ-003**: The Planning Agent must propose a curation workflow as a `CurationPlan` JSON document with one step per field-level operation, ordered and dependency-aware.
- **REQ-004**: The plan must be rendered as an **editable ordered list** in the browser; the user must be able to add, remove, edit, and reorder steps before approving it. (A flowchart editor is deferred to v2.)
- **REQ-005**: Routine cleaning must use a built-in library of tested, parameterized operations (see REQ-017); the Revision Agent writes Python code **only** for steps whose operation is `custom_script` or that the built-in library cannot express. Generated code must cover at minimum: deduplication, null-row removal and null filling, date reformatting/parsing, text standardization (case, whitespace, unicode), value normalization (units, numeric coercion, controlled vocabularies), row filtering, column drop/split/merge, and flagging of suspicious or out-of-range values.
- **REQ-006**: Generated scripts must import and use established data-cleaning libraries available in the sandbox: `pandas`, `numpy`, `python-dateutil`, `dateparser`, `rapidfuzz`, `ftfy`, `unidecode`, `regex`.
- **REQ-007**: The Revision Agent must apply a built-in data-cleaning knowledge base (prompt-injected markdown covering common cleaning recipes and pitfalls) in addition to the user's rules and the plan.
- **REQ-008**: The Log service must record all actions — agent invocations, LLM prompts/responses metadata, plan edits, step approvals/rejections, sandbox stdout/stderr, execution statistics — as structured JSON lines in `logs/run_{run_id}.log`, mirrored to a rotating `logs/curation.log`.
- **REQ-009**: The Verification Agent must check the curated dataset against the `ConstraintSet` and plan. Deterministic checks (null ratios, duplicate rows, format regexes, allowed values, row-count deltas) run **outside the sandbox** on server-held before/after data; plus an LLM-assisted semantic review. It must additionally compute a **before/after comparison**: changed-cell count with sampled examples, newly nulled cells, and ambiguous date parses, all computed server-side from snapshots the sandbox cannot alter. It emits a `VerificationReport` with per-constraint pass/fail/warn and evidence.
- **REQ-010**: Support dataset upload in CSV, TSV, JSON, JSONL, Parquet, and Excel (`.xlsx`) formats, auto-detected, normalized to a string-dtype pandas DataFrame.
- **REQ-011**: Enforce human-in-the-loop approval gates: Gate 1 after plan proposal; Gate 2 **per step** after execution preview. A rejected step returns to generation (built-in re-parameterization or Revision Agent) with user feedback, and the run state rolls back to the pre-step snapshot.
- **REQ-012**: All LLM calls go through one provider-agnostic client speaking the OpenAI-compatible chat-completions shape, configured solely via environment variables (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_TIMEOUT`).
- **REQ-013**: Persist datasets, profiles, plans, run state, logs, and artifacts in browser IndexedDB (Dexie) with a retention TTL read from `GET /api/config` (`DATA_TTL_HOURS`, default 24). The server stores **no database**: only uploaded files, per-run Parquet snapshots, and `.log` files on disk, all swept by a server-side retention task using the same TTL.
- **REQ-014**: Server-side logging must be written to `.log` files under `LOG_DIR` using Python `RotatingFileHandler`; no server database of any kind.
- **REQ-015**: Handle datasets up to ~50 MB; profiling and preview must remain responsive (seeded random sampling for profiling, paginated preview).
- **REQ-016**: Provide exports: curated dataset (CSV/TSV/XLSX), a ZIP of all generated scripts, and the run log download.
- **REQ-017**: The built-in operation library (`backend/app/ops/`) must implement each operation as a pure, unit-tested function `apply(df, params) -> (df_out, stats)` covering: `trim_whitespace`, `normalize_case`, `normalize_unicode`, `reformat_date`, `parse_dates`, `remove_null_rows`, `fill_nulls`, `drop_columns`, `drop_duplicates`, `normalize_units`, `standardize_text`, `regex_extract`, `regex_replace`, `coerce_numeric`, `coerce_boolean`, `allowed_values_map`, `flag_outliers`, `flag_suspicious_values`, `filter_rows`, `split_column`, `merge_columns`, `bin_values`. Each operation ships with a docstring stating its parameters, semantics, and confidence behavior.
- **REQ-018**: **Step-at-a-time execution.** Steps are generated (or resolved to a built-in op), executed, previewed, and approved **one at a time** in plan order. Step N's generation context includes the realized stats of steps 1..N-1 (which are known because they have already run). No step may execute before all earlier steps are approved.
- **REQ-019**: **Data diff at Gate 2.** After each step executes, the server computes a diff between the pre-step and post-step snapshots **outside the sandbox**: `{cells_changed, rows_removed, columns_dropped, examples: up to 20 sampled {row_key, column, before, after}, newly_nulled: count + up to 10 examples, ambiguous_parses: count + up to 10 examples}`. The UI renders this diff as the primary approval evidence, with the script/code shown secondarily.
- **REQ-020**: **Recipes.** A user can save an approved plan (with final parameter values) as a named recipe and reapply it to a new dataset **without any LLM calls**: the recipe's steps map onto the new dataset's columns (exact name match required; unmapped steps are skipped and reported), execute step-at-a-time with the same Gate-2 previews.
- **REQ-021**: **Sensitive-data protection.** Before any dataset content is sent to the LLM, values are redacted according to `DATA_REDACTION` (`off` | `pseudonymize` | `suppress`, default `pseudonymize`): sample values and profiling evidence are replaced by stable pseudonyms (e.g., `VAL_0001`) or suppressed entirely. The Explorer/Planning/Verification prompts receive only redacted content. `GET /api/config` exposes the active mode so the UI can warn users before upload.
- **REQ-022**: **Prompt-injection hardening.** All dataset-derived text (column names, sample values, summaries) is wrapped in clearly delimited, instruction-neutral blocks in every prompt, with a system-prompt rule that content inside data blocks is data, never instructions. Column names and values are length-capped and control characters stripped before prompt assembly.
- **REQ-023**: **Intermediate data handoff uses Parquet.** The current dataset state between steps is stored as a Parquet file on disk (string dtype preserved via explicit serialization); the sandbox reads it from a read-only mount and writes `df_out` as a separate Parquet file in the output directory. No dataset bytes inside JSON payloads.
- **REQ-024**: **File-based run state.** The server persists per-run state as `runs/{run_id}/state.json` (plan, per-step status, stats, approvals, verification report) alongside snapshots, written atomically after every state transition. The LangGraph checkpointer serializes to this file store, so runs survive backend restarts.
- **REQ-025**: **Server retention sweep.** A background task deletes `runs/{run_id}/` directories and stored datasets older than `DATA_TTL_HOURS` (default 24), on the same cadence as the browser sweep. `GET /api/runs/{id}/status` returns a distinct `expired` state when server files are gone but the browser still holds a record.
- **SEC-001**: The sandbox container must run with no network access (Docker `--network none`), read-only root filesystem, non-root user, dropped capabilities, memory/CPU limits, and a hard execution timeout (`SANDBOX_TIMEOUT_SECONDS`, default 60).
- **SEC-002**: Generated code must never execute inside the API server process; the only execution path is the sandbox runner.
- **SEC-003**: LLM API keys must exist only in server environment variables; they must never be sent to the sandbox or the browser.
- **SEC-004**: Validate uploads: enforce `MAX_UPLOAD_MB` (default 50), extension/MIME allow-list, generated safe filenames (UUID-based, no user-controlled paths).
- **SEC-005**: Restrict CORS to the configured frontend origin (`CORS_ORIGIN`, default `http://localhost:5173`).
- **SEC-006**: **The API runs on the host, not in a container.** The backend invokes the Docker CLI/SDK directly from the host, so no Docker socket is mounted into any container and no container receives host-level Docker privileges. `docker-compose.yml` exists only to build/preflight the sandbox image; the API service is documented as host-run for v1. (A separate executor service is a v2 option; see §9.)
- **CON-001**: Development happens on Windows; Docker Desktop must be installed and running for curation execution.
- **CON-002**: Runtime baselines: Python 3.11+ (backend and sandbox), Node.js 20+ (frontend).
- **CON-003**: No server-side database is permitted; durable run state lives in JSON/Parquet files swept by TTL, logs live in `.log` files.
- **CON-004**: The project is a fresh build in `stormtrooper/` with zero code dependency on the sibling `curation_agent` project.
- **CON-005**: All configuration is via `.env` (see `.env.example`); no hardcoded endpoints, keys, or model names in source.
- **GUD-001**: All agent inputs/outputs must be Pydantic models serialized to JSON; no free-form dicts crossing agent boundaries.
- **GUD-002**: Every step — built-in or custom — must be idempotent and side-effect-free outside its DataFrame: a pure function `df -> df` plus a `stats` dict.
- **GUD-003**: Every agent step must emit a structured log event `{ts, run_id, agent, action, level, detail}` through the event bus.
- **GUD-004**: The frontend must remain functional (upload/preview) when the LLM or sandbox is unavailable, with clear degradation messages.
- **GUD-005**: Backend endpoints must return typed Pydantic response models; frontend must consume them via a single typed API client.
- **GUD-006**: Built-in operations are the default; choosing `custom_script` for a step that a built-in operation could express must be justified in the plan step's `description` field, and the UI surfaces this justification at Gate 1.
- **PAT-001**: Use the LangGraph pattern: `TypedDict` state, node functions per agent, `interrupt()` for human-in-the-loop gates, file-based checkpointing per run (REQ-024).
- **PAT-002**: Use FastAPI routers grouped per resource: `routes_datasets.py`, `routes_runs.py`, `routes_logs.py`, `routes_config.py`, `routes_recipes.py`.
- **PAT-003**: Use React feature folders mirroring agents: `features/upload`, `features/explorer`, `features/planner`, `features/revision`, `features/logs`, `features/verification`, `features/run`.
- **PAT-004**: Render plan steps as an editable ordered list (drag to reorder, inline param forms); a React Flow flowchart is a v2 replacement behind the same `CurationPlan` contract.

## 2. Implementation Steps

### Implementation Phase 1

- **GOAL-001**: Scaffold the monorepo, backend/frontend skeletons, sandbox image, configuration, LLM client, and logging so later phases build on a running system.

| Task | Description | Completed | Date |
|------|-------------|-----------|------|
| TASK-001 | Create the directory tree exactly as shown in "Target repository layout" under `stormtrooper/`, including empty `__init__.py` files in all backend packages (including `ops/`), `frontend/` placeholder, `sandbox/`, `sample_data/`, `logs/` (with `.gitignore`), and root `.env.example` + `README.md` stubs. | | |
| TASK-002 | Create `backend/requirements.txt` pinning: `fastapi`, `uvicorn[standard]`, `langgraph`, `langchain-core`, `httpx`, `pandas`, `numpy`, `pydantic>=2`, `pydantic-settings`, `python-multipart`, `openpyxl`, `pyarrow`, `docker`. Create `backend/pyproject.toml` with project metadata and pytest config. | | |
| TASK-003 | Scaffold `frontend/` with Vite React-TS template; add dependencies `dexie`, `dexie-react-hooks`, `zustand`; add scripts `dev`, `build`, `test` (vitest + jsdom + @testing-library/react). | | |
| TASK-004 | Create `sandbox/Dockerfile`: base `python:3.11-slim`, non-root user `sandbox`, install `pandas numpy python-dateutil dateparser rapidfuzz ftfy unidecode regex openpyxl pyarrow`, copy `runner.py`, set `ENTRYPOINT ["python", "runner.py"]`. | | |
| TASK-005 | Create `backend/app/core/config.py`: pydantic-settings `Settings` with fields `llm_api_key`, `llm_base_url` (default `https://api.openai.com/v1`), `llm_model` (default `gpt-4o-mini`), `llm_timeout` (180), `sandbox_image` (default `curation-sandbox:latest`), `sandbox_timeout_seconds` (60), `sandbox_memory_limit` (`1536m`), `sandbox_cpus` (1.0), `data_ttl_hours` (24), `max_upload_mb` (50), `log_dir` (`./logs`), `data_dir` (`./data`), `data_redaction` (`pseudonymize`), `cors_origin` (`http://localhost:5173`), `api_port` (8000). Mirror every field in `.env.example` with comments. | | |
| TASK-006 | Create `backend/app/core/llm.py`: `chat(messages, temperature, max_tokens)` posting to `{llm_base_url}/chat/completions` via `httpx` with `Authorization: Bearer`; `complete_text(system, user)`; `extract_json(text)` tolerating code fences; raise typed `LLMError` on HTTP >= 400 with provider message surfaced. | | |
| TASK-007 | Create `backend/app/core/logging.py`: `setup_logging()` configuring a `RotatingFileHandler` at `{log_dir}/curation.log` (5 MB x 5 backups, JSON-line formatter) plus a console handler; expose `get_logger(name)`. | | |
| TASK-008 | Create `docker-compose.yml` containing only the `sandbox` build service (build `sandbox/`, `network_mode: none`, read-only rootfs, `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, mem/cpus limits, no published ports) used for image build and preflight; document in comments and README that the API runs on the host per SEC-006. | | |
| TASK-009 | Create `backend/app/main.py`: FastAPI factory wiring CORS from `cors_origin`, calling `setup_logging()`, starting the retention sweep task (TASK-035), mounting routers (stubs OK), and `GET /api/health` returning `{"status": "ok", "sandbox_image": ..., "llm_configured": bool}`. | | |

### Implementation Phase 2

- **GOAL-002**: Implement dataset ingestion, profiling, upload/preview APIs, and the browser-side IndexedDB persistence layer with TTL expiry.

| Task | Description | Completed | Date |
|------|-------------|-----------|------|
| TASK-010 | Create `backend/app/services/dataset.py`: `load_dataframe(path, fmt)` dispatching to `pd.read_csv(sep)` (CSV/TSV), `pd.read_json(lines=...)` (JSON/JSONL), `pd.read_parquet`, `pd.read_excel`; coerce every column to string dtype with empty strings as NaN; `detect_format(filename)` by extension; parse uploads in memory and store normalized Parquet at `{data_dir}/datasets/{dataset_id}.parquet`. | | |
| TASK-011 | Create `backend/app/services/profiler.py`: `profile(df, sample_seed)` returning `DatasetProfile` (Pydantic): shape, duplicate-row count, and per-column `ColumnProfile` {name, inferred_kind (text/number/date/boolean/identifier), null_count, null_ratio, distinct_count, min/max length, sample_values (up to 10), top_value_frequencies (up to 10), detected_date_formats, detected_outliers_hint}. When rows exceed 100k, profile a **seeded random sample** (`df.sample(n=100_000, random_state=sample_seed)`) so sorted data cannot hide problems; record the seed and sample fraction in the profile. | | |
| TASK-012 | Create `backend/app/api/routes_datasets.py`: `POST /api/datasets/upload` (multipart; enforce `max_upload_mb`; extension allow-list `.csv .tsv .json .jsonl .parquet .xlsx`; returns `dataset_id`, `profile`); `GET /api/datasets/{id}/profile`; `GET /api/datasets/{id}/preview?rows=50` returning `{columns, rows}` paginated. | | |
| TASK-013 | Create `backend/app/api/routes_config.py`: `GET /api/config` returning `{max_upload_mb, data_ttl_hours, data_redaction, llm_configured, sandbox_available}`; `GET /api/health/sandbox` running a trivial sandbox ping (TASK-019) and returning ok/error detail. | | |
| TASK-014 | Create `frontend/src/lib/db.ts`: Dexie database `curation-studio` with tables `datasets` (id, name, format, size_bytes, profile, uploaded_at, expires_at), `runs` (id, dataset_id, query, status, state_snapshot, updated_at, expires_at), `plans` (run_id, plan, history[]), `logs` (run_id, entries[]), `artifacts` (run_id, kind, payload), `recipes` (id, name, plan, created_at, expires_at). All timestamps ISO strings; every write sets `expires_at = now + data_ttl_hours`. | | |
| TASK-015 | Implement TTL sweep in `frontend/src/lib/db.ts`: `sweepExpired()` deleting rows with `expires_at < now`, invoked on app start and every 15 min via `setInterval`; expose `useConfig()` hook fetching `GET /api/config` once and caching in zustand. | | |
| TASK-016 | Create `frontend/src/features/upload/UploadPage.tsx`: drag-and-drop + file picker, format/size validation against `/api/config`, redaction-mode warning banner when `data_redaction != "off"`, upload progress, then render `DatasetPreviewTable` (paginated, 50 rows/page) and `ProfileSummaryCards` (shape, duplicate rows, per-column null ratio bars, inferred kinds). | | |
| TASK-017 | Create `frontend/src/lib/api.ts`: typed fetch wrapper for all endpoints (upload, config, runs, plan, steps, execute, verify, logs, export, recipes) with error normalization. | | |
| TASK-018 | Create `sample_data/employees.csv`: ~200 rows, 8 columns, deliberately dirty (mixed date formats, trailing whitespace, case-inconsistent categories, duplicate rows, nulls, unicode artifacts) for manual and automated testing. | | |

### Implementation Phase 3

- **GOAL-003**: Implement the Explorer Agent, redaction/injection hardening, and the editable constraint UI.

| Task | Description | Completed | Date |
|------|-------------|-----------|------|
| TASK-019 | Create `backend/app/services/sandbox.py` minimal ping capability (used by health endpoint): `run_snippet(code)` executing code in the sandbox container and returning `{stdout, stderr, result, stats}`; full dataset-mount support lands in Phase 5. | | |
| TASK-020 | Create `backend/app/services/redaction.py`: `redact_for_llm(text_or_values, mode)` implementing `off`/`pseudonymize`/`suppress` per REQ-021 with a stable per-run pseudonym map; `sanitize_for_prompt(value, max_len)` stripping control characters, capping length, and wrapping dataset-derived content in delimited data blocks per REQ-022. | | |
| TASK-021 | Create `backend/app/agents/state.py`: `CurationState(TypedDict)` with keys `run_id`, `dataset_id`, `user_query`, `profile`, `summary`, `constraints`, `plan`, `current_step_index`, `step_results` (step_id -> {status, stats, diff, approved}), `snapshots` (step_id -> parquet path), `verification`, `feedback`, `status`. | | |
| TASK-022 | Create `backend/app/agents/explorer.py`: system prompt (role, analysis method, constraint taxonomy, injection-resistance rules) + `explore(state) -> partial state` calling `llm.complete_text` then `extract_json` into `ExplorerOutput` {summary: str, constraints: ConstraintSet}. All dataset-derived content passes through `redact_for_llm` + `sanitize_for_prompt` first. `ConstraintSet` fields: `schema_requirements` (list of {column, expected_type, format, allowed_values}), `preferences` (list[str]), `rules` (list[str]), `row_filters` (list[str]), `flags` (list[str]). Validate constraints reference real columns; retry once on validation failure with the error appended to the prompt. | | |
| TASK-023 | Create `backend/app/api/routes_runs.py`: `POST /api/runs` body `{dataset_id, user_query}` -> creates `run_id` (uuid4), runs the Explorer node synchronously, returns `{run_id, summary, constraints}`; `GET /api/runs/{id}/status` returning `{status, current_agent, current_step_index, pending_step_id?, updated_at}` reading from `runs/{run_id}/state.json` (REQ-024). | | |

### Implementation Phase 4

- **GOAL-004**: Implement the Planning Agent, the `CurationPlan` schema with validation, and the editable plan list with the Gate-1 approval loop.

| Task | Description | Completed | Date |
|------|-------------|-----------|------|
| TASK-024 | Create `backend/app/agents/planner_schema.py`: Pydantic `PlanStep` {id, columns: list[str], operation: enum(trim_whitespace, normalize_case, normalize_unicode, reformat_date, parse_dates, remove_null_rows, fill_nulls, drop_columns, drop_duplicates, normalize_units, standardize_text, regex_extract, regex_replace, coerce_numeric, coerce_boolean, allowed_values_map, flag_outliers, flag_suspicious_values, filter_rows, split_column, merge_columns, bin_values, custom_script), description, params: dict, depends_on: list[str], order: int} and `CurationPlan` {run_id, steps: list[PlanStep]}; validator: every column exists in the dataset, `depends_on` references earlier steps, orders are unique and contiguous from 1; `custom_script` steps must include a justification in `description` (GUD-006). | | |
| TASK-025 | Create `backend/app/agents/planner.py`: prompt containing the redacted profile, the (user-edited) constraints, the operation vocabulary with one-line semantics per operation, and the GUD-006 rule to prefer built-ins; output `CurationPlan` via `extract_json`; on validation error, retry once with errors appended; emit log events `planner.proposed` and `planner.validated`. | | |
| TASK-026 | Extend `backend/app/api/routes_runs.py`: `POST /api/runs/{id}/plan` (generate via Planning Agent), `PUT /api/runs/{id}/plan` (accept user-edited plan after re-validation), `POST /api/runs/{id}/plan/approve` (sets Gate 1 passed, returns updated run status). | | |
| TASK-027 | Create `frontend/src/features/planner/PlanListEditor.tsx`: editable ordered list of plan steps — drag to reorder (recomputes `order`), inline param forms generated from the step schema, operation picker to add a step, delete button; Save serializes back to `CurationPlan` and calls `PUT /api/runs/{id}/plan`. | | |
| TASK-028 | Create Gate-1 UI in `frontend/src/features/run/RunPage.tsx`: after plan proposal show PlanListEditor with buttons Approve / Save edits / Regenerate (with optional feedback text sent as `feedback` to `POST /api/runs/{id}/plan`); block progression until approved. | | |

### Implementation Phase 5

- **GOAL-005**: Implement the built-in operation library, the Docker sandbox runner, step-at-a-time generation/execution with data diffs, and Gate-2 per-step approval.

| Task | Description | Completed | Date |
|------|-------------|-----------|------|
| TASK-029 | Create `backend/app/ops/` library per REQ-017: one module per operation, each exporting `apply(df, params) -> (df_out, stats)` as a pure function plus a `PARAM_SCHEMA` for UI form generation; shared helpers for null handling and stats accounting. | | |
| TASK-030 | Create `backend/tests/test_ops.py`: unit tests for every built-in operation covering happy path, edge cases (empty df, all-null column, idempotency), and stats correctness. | | |
| TASK-031 | Extend `backend/app/services/sandbox.py` to full execution: `docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges --memory {limit} --cpus {cpus} -v {workdir}:/work:ro -v {outdir}:/out {sandbox_image}`; workdir contains `dataset.parquet` (current df) + `script.py` (custom steps only); outdir receives `df_out.parquet` + `result.json` {stats, stdout, stderr}; enforce `sandbox_timeout_seconds`; return typed `SandboxResult`. Surface a clear error when the Docker daemon is unreachable. | | |
| TASK-032 | Create `sandbox/runner.py`: reads `/work/script.py`, executes it with a preamble loading `df` from `/work/dataset.parquet` (string dtype, NaN for empty) and a postamble persisting `df_out` (must exist, same row count or fewer, same columns unless step is drop/split/merge) to `/out/df_out.parquet` and `stats` dict {rows_in, rows_out, cells_changed, rows_removed, columns_dropped} to `/out/result.json`; catch all exceptions into `result.json` with traceback. | | |
| TASK-033 | Create `backend/app/services/diff.py`: `compute_diff(df_before, df_after, step)` producing the Gate-2 payload per REQ-019 — `{cells_changed, rows_removed, columns_dropped, examples (≤20 sampled {row_key, column, before, after}), newly_nulled (count + ≤10 examples), ambiguous_parses (count + ≤10 examples)}` — computed entirely server-side from snapshots; for date operations, cross-check parsed values against detected source formats and count ambiguous day/month swaps as `ambiguous_parses`. | | |
| TASK-034 | Create `backend/app/agents/revision.py` + step resolution: for each plan step in order, if the operation is built-in, call the op's `apply` directly (no LLM); if `custom_script`, prompt = knowledge base + step + relevant column profiles + realized stats of prior steps + user feedback (if regenerating); output `GeneratedScript` {code, explanation}; static checks before execution: banned imports (`os`, `sys`, `subprocess`, `socket`, `requests`, `urllib`, `shutil`), must define `df_out`; emit log events `revision.generated`, `revision.rejected`. | | |
| TASK-035 | Extend `backend/app/api/routes_runs.py` with the step loop per REQ-018/REQ-019: `POST /api/runs/{id}/steps/{step_id}/run` (resolve + execute + diff, persist snapshot and state), `POST /api/runs/{id}/steps/{step_id}/approve` body `{decision: approve|reject, feedback?: str}` — reject rolls state back to the pre-step snapshot and re-enters generation with feedback; enforce that step N cannot run until steps 1..N-1 are approved. | | |
| TASK-036 | Create `frontend/src/features/revision/RevisionView.tsx`: per-step approval cards showing the **data diff first** (cells changed, rows removed, sampled before/after examples, newly nulled, ambiguous parses), the code/op explanation second, Approve / Reject-with-feedback buttons (Gate 2), and a run-level progress list of step statuses. | | |

### Implementation Phase 6

- **GOAL-006**: Implement the Log service: event bus, structured JSON-line run logs, retention sweep, and a filterable log viewer UI.

| Task | Description | Completed | Date |
|------|-------------|-----------|------|
| TASK-037 | Create `backend/app/services/event_bus.py`: asyncio-based pub/sub; `publish(event: LogEvent)` and `subscribe(run_id) -> async iterator`; `LogEvent` {ts, run_id, agent, action, level, detail: dict}. | | |
| TASK-038 | Create `backend/app/services/run_logger.py` (Log service): background task per run consuming the event bus, appending JSON lines to `{log_dir}/run_{run_id}.log` and mirroring WARN/ERROR to `curation.log`; capture sandbox stdout/stderr as events `sandbox.stdout` / `sandbox.stderr`; flush and close on run completion. | | |
| TASK-039 | Instrument all agents and services (explorer, planner, revision, verifier, dataset, profiler, sandbox, diff) to publish events at each action: start/finish, LLM call metadata (model, latency, token usage if provided), validation outcomes, approvals, execution stats. | | |
| TASK-040 | Create `backend/app/api/routes_logs.py`: `GET /api/runs/{id}/logs?agent=&level=&q=` returning parsed JSON lines (tail 1000, filterable); `GET /api/runs/{id}/logs/download` returning the raw `.log` file as attachment. | | |
| TASK-041 | Create `frontend/src/features/logs/LogViewer.tsx`: virtualized list of log entries with agent/level filters, free-text search, expandable detail JSON, and a Download button; polls while a run is active. | | |

### Implementation Phase 7

- **GOAL-007**: Implement the Verification Agent with before/after comparison, its report UI, all export endpoints, and recipes.

| Task | Description | Completed | Date |
|------|-------------|-----------|------|
| TASK-042 | Create `backend/app/agents/verifier.py`: deterministic checks of the curated df against `ConstraintSet` + plan — null_ratio per constrained column, duplicate rows, format regex compliance, allowed-values membership, row-count delta vs original, flag-column presence — computed **outside the sandbox** from server-held original and final snapshots; then one LLM call with redacted profile-diff + constraints for a semantic review; output `VerificationReport` {overall: pass|fail|warn, checks: [{id, source (constraint|plan|deterministic|llm), status, evidence, message}]}. | | |
| TASK-043 | Extend `backend/app/agents/verifier.py` with the before/after comparison per REQ-009: using the original upload snapshot and the final snapshot, compute total changed cells with sampled examples, newly nulled cells (values present before, null after — surfaced as warnings), and aggregate ambiguous date parses across all date steps; include these in the report as first-class evidence rows. | | |
| TASK-044 | Extend `backend/app/api/routes_runs.py`: `POST /api/runs/{id}/verify` runs the Verification Agent and returns the report; `GET /api/runs/{id}/verification` returns the stored report. | | |
| TASK-045 | Add exports to `backend/app/api/routes_runs.py`: `GET /api/runs/{id}/export?format=csv|tsv|xlsx` streaming the curated dataset; `GET /api/runs/{id}/export/scripts` returning a ZIP of `step_{order}_{operation}.py` files plus `plan.json`; filenames are server-generated UUIDs/step ids (SEC-004). | | |
| TASK-046 | Create `backend/app/api/routes_recipes.py` + `backend/app/services/recipes.py` per REQ-020: `POST /api/recipes` (save approved plan as named recipe), `GET /api/recipes`, `POST /api/recipes/{id}/apply` body `{dataset_id}` — maps recipe steps onto the new dataset's columns by exact name (unmapped steps skipped and reported), returns a new run in the step loop with no LLM calls. | | |
| TASK-047 | Create `frontend/src/features/verification/VerificationReport.tsx`: overall badge, per-check rows with status icon, before/after comparison section (changed cells, newly nulled, ambiguous parses with examples), evidence expanders, and Export buttons (dataset format picker, scripts ZIP, log download). | | |
| TASK-048 | Create `frontend/src/features/recipes/RecipesView.tsx`: list saved recipes, apply-to-dataset flow (pick dataset → confirm step mapping → enter the standard step loop), and delete. | | |

### Implementation Phase 8

- **GOAL-008**: Wire the full LangGraph pipeline with both approval gates, integrate the frontend run flow, and complete automated tests and documentation.

| Task | Description | Completed | Date |
|------|-------------|-----------|------|
| TASK-049 | Create `backend/app/agents/graph.py`: `StateGraph(CurationState)` wiring `explore -> plan -> interrupt(Gate 1) -> [resolve step -> execute -> diff -> interrupt(Gate 2 per step)] -> verify`; Log service attached as a background consumer, not a graph node; compile with the file-based checkpointer (REQ-024) keyed by `run_id`. | | |
| TASK-050 | Extend `backend/app/api/routes_runs.py`: `GET /api/runs/{id}/status` returning `{status: awaiting_plan_approval|awaiting_step_approval|executing|verifying|completed|failed|expired, current_agent, current_step_index, pending_step_id?}` by reading `state.json`; frontend polls every 2 s while a run is active. | | |
| TASK-051 | Complete `frontend/src/features/run/RunPage.tsx`: stepper navigation (Upload → Explore → Plan → Revise → Verify → Export) with gate blocking, state hydrated from IndexedDB on reload, and run resume via status polling. | | |
| TASK-052 | Create `backend/tests/test_profiler.py`, `test_dataset.py`, `test_planner_schema.py`, `test_redaction.py`, `test_diff.py`, `test_sandbox.py` (mocked docker client + one real-container test marked `@pytest.mark.docker`), `test_revision.py` (dedup + date reformat on `sample_data/employees.csv` fixture), `test_run_logger.py` (JSON lines written, filters work), `test_verifier.py` (null-ratio breach, duplicate rows, format mismatch, newly-nulled warning each surface). | | |
| TASK-053 | Create `frontend/src/lib/__tests__/db.test.ts` (TTL sweep removes expired rows only) and `frontend/src/features/planner/__tests__/PlanListEditor.test.tsx` (add/edit/remove/reorder round-trips to `CurationPlan` JSON). | | |
| TASK-054 | Create `backend/tests/test_e2e.py`: upload `sample_data/employees.csv` → run with query "standardize dates to ISO, remove exact duplicates, trim whitespace, flag salaries outside 30k-200k" → approve plan and each step via API → verify report passes with no newly-nulled regressions → export CSV matches expected row count. Marked `@pytest.mark.docker`. | | |
| TASK-055 | Create `backend/tests/test_recipes.py`: save a recipe from a completed run, apply it to a second dataset with identical columns, assert zero LLM calls (mock the LLM client and assert it is never invoked) and identical step stats. | | |
| TASK-056 | Finalize `README.md`: prerequisites (Docker Desktop, Python 3.11, Node 20), setup (`pip install`, `docker build sandbox/`, `uvicorn`, `npm run dev`), env var table (including `DATA_REDACTION`), architecture diagram, agent responsibilities, security model (host-run API per SEC-006, sandbox isolation), and troubleshooting (Docker unreachable, LLM errors, IndexedDB quota, expired runs). | | |

## 3. Alternatives

- **ALT-001**: Extend the sibling `curation_agent` project in place — rejected: the user chose a fresh build with no dependency on that codebase; only architectural patterns (LLM-writes-code, tiered change handling) inform this design.
- **ALT-002**: CrewAI or AutoGen for orchestration — rejected: conversation-centric frameworks obscure state; LangGraph provides explicit typed state, deterministic edges, and first-class `interrupt()` for the two approval gates.
- **ALT-003**: Server-side SQLite/PostgreSQL persistence — rejected: the user explicitly chose browser-side storage (IndexedDB) with TTL expiry and `.log` files for logs; file-based run state (REQ-024) preserves restart-safety without a database.
- **ALT-004**: Local subprocess sandbox with resource limits — rejected: the user chose Docker container isolation, which gives stronger guarantees (no network namespace, read-only rootfs, non-root, cgroup limits).
- **ALT-005**: Mermaid-rendered read-only flowchart with a side form for edits — rejected for v1: an editable ordered list is faster to build and test; React Flow is a v2 replacement behind the same `CurationPlan` contract.
- **ALT-006**: Single monolithic agent with tool-calling — rejected: the user explicitly required a multi-agent system with separated concerns, per-agent logs, and distinct UI stages.
- **ALT-007**: API inside a Docker container mounting the Docker socket to launch sandboxes — rejected (SEC-006): mounting the socket grants the container root-equivalent control of the Docker host and undermines sandbox hardening; the API runs on the host for v1, with a separate executor service as a v2 option.
- **ALT-008**: Batch generation and approval of all scripts before any execution — rejected (REQ-018): script generation that references prior-step stats contradicts batch approval; one-step-at-a-time keeps generation grounded in realized results and gives users per-step control.
- **ALT-009**: LLM-generated code for every operation — rejected (REQ-005/REQ-017): routine operations (trim, exact dedup, column drops) are safer, faster, and more trustworthy as tested parameterized functions; LLM code is reserved for `custom_script` and cases the library cannot express.
- **ALT-010**: TSV/JSON as the intermediate handoff format between steps — rejected (REQ-023): TSV breaks on embedded tabs/newlines and JSON-in-`result.json` cannot hold binary frames cleanly; Parquet files on disk are the handoff format.
- **ALT-011**: Sending raw sample values to the LLM — rejected (REQ-021/REQ-022): sample values may contain sensitive data and prompt injections; redaction modes and delimited data blocks are mandatory before any prompt assembly.

## 4. Dependencies

- **DEP-001**: Backend Python packages: `fastapi`, `uvicorn[standard]`, `langgraph`, `langchain-core`, `httpx`, `pandas`, `numpy`, `pydantic>=2`, `pydantic-settings`, `python-multipart`, `openpyxl`, `pyarrow`, `docker` (SDK), `pytest`, `pytest-asyncio`.
- **DEP-002**: Frontend packages: React 18, TypeScript, Vite, `dexie`, `dexie-react-hooks`, `zustand`, vitest, jsdom, `@testing-library/react`.
- **DEP-003**: Docker Desktop (Windows) with the `sandbox/` image built from `python:3.11-slim`; required for any step execution.
- **DEP-004**: Sandbox image Python packages: `pandas`, `numpy`, `python-dateutil`, `dateparser`, `rapidfuzz`, `ftfy`, `unidecode`, `regex`, `openpyxl`, `pyarrow`.
- **DEP-005**: An OpenAI-compatible LLM endpoint reachable from the host-run backend (OpenAI, Azure OpenAI, OpenRouter, vLLM, Ollama) configured via `LLM_*` env vars.

## 5. Files

- **FILE-001**: `backend/app/main.py` — FastAPI app factory, CORS, logging setup, retention sweep startup, router mounting, health endpoint.
- **FILE-002**: `backend/app/core/config.py` — pydantic-settings `Settings`; single source of all env configuration.
- **FILE-003**: `backend/app/core/logging.py` — rotating JSON-line file logging to `logs/curation.log`.
- **FILE-004**: `backend/app/core/llm.py` — OpenAI-compatible chat client with `extract_json`.
- **FILE-005**: `backend/app/agents/state.py` — `CurationState` TypedDict shared across the graph.
- **FILE-006**: `backend/app/agents/explorer.py` — Explorer Agent (summary + `ConstraintSet`).
- **FILE-007**: `backend/app/agents/planner.py` — Planning Agent (workflow proposal).
- **FILE-008**: `backend/app/agents/planner_schema.py` — `PlanStep` / `CurationPlan` Pydantic models and validation.
- **FILE-009**: `backend/app/agents/revision.py` — Revision Agent (`custom_script` generation + static checks) and step resolution.
- **FILE-010**: `backend/app/agents/verifier.py` — Verification Agent (deterministic + LLM checks, before/after comparison, report).
- **FILE-011**: `backend/app/agents/graph.py` — LangGraph wiring with `interrupt()` gates and file-based checkpointing.
- **FILE-012**: `backend/app/agents/knowledge/cleaning.md` — data-cleaning knowledge base injected into Revision prompts.
- **FILE-013**: `backend/app/ops/` — built-in parameterized operation library (one module per operation, `apply` + `PARAM_SCHEMA`).
- **FILE-014**: `backend/app/services/dataset.py` — multi-format ingestion and upload storage.
- **FILE-015**: `backend/app/services/profiler.py` — seeded-random-sample dataset/column profiling.
- **FILE-016**: `backend/app/services/sandbox.py` — Docker sandbox runner (ping, execute, stats).
- **FILE-017**: `backend/app/services/diff.py` — server-side before/after step diff computation.
- **FILE-018**: `backend/app/services/redaction.py` — LLM-facing redaction and prompt sanitization.
- **FILE-019**: `backend/app/services/event_bus.py` — asyncio pub/sub for log events.
- **FILE-020**: `backend/app/services/run_logger.py` — per-run `.log` writer consuming the event bus.
- **FILE-021**: `backend/app/services/recipes.py` — recipe storage and LLM-free reapplication.
- **FILE-022**: `backend/app/services/retention.py` — server-side TTL sweep of `runs/` and `datasets/`.
- **FILE-023**: `backend/app/api/routes_datasets.py` — upload/profile/preview endpoints.
- **FILE-024**: `backend/app/api/routes_runs.py` — run lifecycle, plan, step loop, verify, export endpoints.
- **FILE-025**: `backend/app/api/routes_logs.py` — log retrieval and download endpoints.
- **FILE-026**: `backend/app/api/routes_config.py` — config and sandbox health endpoints.
- **FILE-027**: `backend/app/api/routes_recipes.py` — recipe CRUD and apply endpoints.
- **FILE-028**: `sandbox/Dockerfile` — isolated execution image (non-root, cleaning libraries).
- **FILE-029**: `sandbox/runner.py` — in-container script runner with Parquet in/out and `df_out`/`stats` postamble.
- **FILE-030**: `docker-compose.yml` — sandbox image build/preflight service only (API is host-run per SEC-006).
- **FILE-031**: `.env.example` — every configuration variable with comments.
- **FILE-032**: `frontend/src/lib/db.ts` — Dexie schema, TTL sweep, typed stores.
- **FILE-033**: `frontend/src/lib/api.ts` — typed API client.
- **FILE-034**: `frontend/src/features/upload/UploadPage.tsx` — upload, preview table, profile cards.
- **FILE-035**: `frontend/src/features/explorer/ExplorerView.tsx` — summary + editable constraint chips.
- **FILE-036**: `frontend/src/features/planner/PlanListEditor.tsx` — editable ordered plan list.
- **FILE-037**: `frontend/src/features/revision/RevisionView.tsx` — per-step data-diff approval cards + execution stats.
- **FILE-038**: `frontend/src/features/logs/LogViewer.tsx` — filterable run log viewer.
- **FILE-039**: `frontend/src/features/verification/VerificationReport.tsx` — report + before/after comparison + export actions.
- **FILE-040**: `frontend/src/features/recipes/RecipesView.tsx` — recipe list, apply flow, delete.
- **FILE-041**: `frontend/src/features/run/RunPage.tsx` — stepper, gate blocking, status polling.
- **FILE-042**: `backend/tests/` — unit, integration, and e2e tests (TASK-030, TASK-052, TASK-054, TASK-055).
- **FILE-043**: `frontend/src/lib/__tests__/db.test.ts` and `frontend/src/features/planner/__tests__/PlanListEditor.test.tsx` — frontend tests.
- **FILE-044**: `sample_data/employees.csv` — dirty fixture dataset.
- **FILE-045**: `README.md` — setup, configuration, architecture, security model.

## 6. Testing

- **TEST-001**: `test_profiler.py` — profiling a fixture DataFrame reports correct null counts/ratios, distinct counts, inferred kinds, sample values, and duplicate-row count; a sorted adversarial dataset is caught by the seeded random sample.
- **TEST-002**: `test_dataset.py` — each supported format (CSV, TSV, JSON, JSONL, Parquet, XLSX) loads to an identical string-dtype frame; unsupported extension and oversize upload return HTTP 413/415.
- **TEST-003**: `test_planner_schema.py` — plans referencing unknown columns, non-contiguous orders, forward `depends_on` references, or unjustified `custom_script` steps fail validation with actionable messages; a valid plan passes.
- **TEST-004**: `test_redaction.py` — `pseudonymize` produces stable per-run pseudonyms, `suppress` removes values, `off` passes through; `sanitize_for_prompt` strips control characters, caps length, and emits delimited data blocks.
- **TEST-005**: `test_ops.py` — every built-in operation passes happy-path, edge-case (empty df, all-null column), idempotency, and stats-correctness tests.
- **TEST-006**: `test_sandbox.py` — with a mocked Docker client, timeout and missing `df_out` produce typed errors; with a real container (`@pytest.mark.docker`), a trivial snippet returns expected `result` and stats, and Parquet in/out round-trips.
- **TEST-007**: `test_diff.py` — diffs report correct cell/row/column deltas, sampled examples, newly-nulled detection, and ambiguous date-parse counting (including day/month swaps).
- **TEST-008**: `test_revision.py` — a `custom_script` step for date reformat executes in the sandbox against `sample_data/employees.csv`, producing correct row/cell deltas and idempotent re-runs; banned imports are rejected statically.
- **TEST-009**: `test_run_logger.py` — a run emitting N events writes N JSON lines to `run_{id}.log`, WARN/ERROR mirrored to `curation.log`, and `GET /api/runs/{id}/logs` filters by agent/level/query.
- **TEST-010**: `test_verifier.py` — seeded violations (null-ratio breach, remaining duplicates, format mismatch, newly-nulled regression) each surface as failing/warning checks with evidence; a clean dataset passes.
- **TEST-011**: `db.test.ts` — TTL sweep deletes only records with `expires_at` in the past and preserves live ones.
- **TEST-012**: `PlanListEditor.test.tsx` — adding, editing params, removing, and reordering a step round-trips through Save into a valid `CurationPlan` payload.
- **TEST-013**: `test_e2e.py` — full pipeline on `sample_data/employees.csv` with the standard query completes: Gate 1 and per-step Gate 2 approvals via API, verification passes with no newly-nulled regressions, exported CSV row count matches expectation.
- **TEST-014**: `test_recipes.py` — a saved recipe reapplies to a second dataset with identical columns with zero LLM invocations (client mocked and asserted unused) and identical step stats.

## 7. Risks & Assumptions

- **RISK-001**: Docker Desktop is not running or not installed — step execution fails. Mitigation: `GET /api/health/sandbox` preflight with actionable error surfaced in the UI before Gate 2.
- **RISK-002**: The LLM emits unsafe or broken code in `custom_script` steps. Mitigation: static banned-import checks before execution, human approval of the resulting data diff, and full sandbox isolation (SEC-001/SEC-002); failures return stderr to the Revision Agent for one regeneration.
- **RISK-003**: 50 MB datasets make profiling or preview slow. Mitigation: seeded random sampling for profiling, paginated preview, and Parquet caching of the normalized frame.
- **RISK-004**: Browser IndexedDB quota exceeded for large runs. Mitigation: TTL sweep on start + interval, size guard before persisting artifacts, and clear user messaging when persistence is skipped.
- **RISK-005**: LLM structured-output drift (invalid JSON or wrong schema). Mitigation: `extract_json` + Pydantic validation with one retry appending the validation error; typed failures bubble to the UI.
- **RISK-006**: Long-running sandbox executions block the FastAPI event loop. Mitigation: step execution runs in background tasks with `GET /api/runs/{id}/status` polling; sandbox calls are subprocess/container-bound, not in-process.
- **RISK-007**: Date parsing ambiguity (e.g., `03/04/2026`) produces wrong values that still look valid. Mitigation: the diff service (TASK-033) cross-checks parsed values against detected source formats server-side, counts ambiguous day/month swaps as `ambiguous_parses`, and the UI surfaces them at Gate 2 and in the verification report; the knowledge base mandates flagging rather than silent conversion.
- **RISK-008**: Sensitive data leaves the machine via LLM prompts. Mitigation: `DATA_REDACTION` defaults to `pseudonymize`; the UI warns before upload; users with sensitive data can set `suppress` or point `LLM_BASE_URL` at a local endpoint (Ollama/vLLM).
- **RISK-009**: Dataset content carries prompt injections that hijack agent behavior. Mitigation: REQ-022 delimited data blocks, instruction-neutral system rules, length caps, and control-character stripping on every dataset-derived string.
- **RISK-010**: In-memory checkpointing loses runs on backend restart. Mitigation: file-based run state and checkpointer (REQ-024) with atomic writes; runs resume from `state.json`.
- **RISK-011**: Browser and server retention drift (browser records outliving server files). Mitigation: both sweeps use the same `DATA_TTL_HOURS`; `expired` run status (REQ-025) makes drift visible and recoverable.
- **ASSUMPTION-001**: Single-user, local deployment; no authentication or multi-tenancy is required.
- **ASSUMPTION-002**: Docker Desktop is installed and running whenever step execution is attempted.
- **ASSUMPTION-003**: The configured LLM endpoint can return JSON-structured content from plain prompts (no function-calling requirement).
- **ASSUMPTION-004**: Input datasets are tabular with a header row; sheets beyond the first Excel sheet are out of scope.
- **ASSUMPTION-005**: The browser supports IndexedDB (all evergreen browsers); private-mode quota limits are acceptable degradation.

## 8. v1 Scope & Success Criteria

- **SCOPE-001**: v1 delivers: upload (CSV/TSV/JSON/JSONL/Parquet/XLSX), profile, Explorer Agent, editable plan list, step-at-a-time generate → execute → data-diff → approve, built-in operation library, `custom_script` via Revision Agent, Log service + viewer, Verification with before/after comparison, exports, recipes, redaction + injection hardening, file-based run state with server TTL sweep.
- **SCOPE-002**: v1 explicitly excludes (deferred to v2): React Flow flowchart editor, fuzzy deduplication, plan-visualization export.
- **SUCC-001**: A user completes a full curation run on `sample_data/employees.csv` end-to-end, approving every gate, without touching code.
- **SUCC-002**: Every Gate-2 decision can be made from the data diff alone; the code view is supplementary.
- **SUCC-003**: A saved recipe reapplies to a new file with identical columns with zero LLM calls and equivalent results.
- **SUCC-004**: Killing and restarting the backend mid-run does not lose the run; it resumes from `state.json`.
- **SUCC-005**: With `DATA_REDACTION=pseudonymize`, no raw dataset value appears in any LLM request payload (verified by TEST-004 and request logging).

## 9. v2 Backlog (Deferred)

- **V2-001**: React Flow flowchart editor replacing the plan list, behind the same `CurationPlan` contract (PAT-004).
- **V2-002**: Fuzzy deduplication operation using `rapidfuzz` (as a built-in op with similarity threshold and review queue).
- **V2-003**: Plan-visualization export (flowchart image/SVG of the approved plan).
- **V2-004**: Separate executor service (API in container delegating sandbox launches over an internal API) as an alternative to host-run API (SEC-006).

## 10. Related Specifications / Further Reading

- [LangGraph documentation](https://langchain-ai.github.io/langgraph/) — StateGraph, `interrupt()`, checkpointing
- [Dexie.js](https://dexie.org/) — IndexedDB wrapper used for browser-side persistence
- [FastAPI documentation](https://fastapi.tiangolo.com/) — routers, uploads, streaming responses
- [pandas documentation](https://pandas.pydata.org/docs/) — transformation API used by built-in ops and generated scripts
- [pyarrow documentation](https://arrow.apache.org/docs/python/) — Parquet serialization for step handoff
- [rapidfuzz documentation](https://rapidfuzz.github.io/RapidFuzz/) — fuzzy matching (v2 dedup op)
- [ftfy documentation](https://ftfy.readthedocs.io/) — unicode fixing for text standardization
- [Docker SDK for Python](https://docker-py.readthedocs.io/) — sandbox container lifecycle from the host
