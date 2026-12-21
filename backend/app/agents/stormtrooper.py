"""Stormtrooper Agent: execute an approved workflow (REQ-005, REQ-007, REQ-018).

Every step runs as a Python script inside the Docker sandbox - built-in operations
included. The agent's only LLM use is authoring ``custom_script`` steps.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import pandas as pd
from pydantic import BaseModel

from app.agents.schemas import Workflow, WorkflowStep
from app.core.llm import LLMError, complete_text, extract_json
from app.services import run_state
from app.services.diff import compute_diff
from app.services.event_bus import LogEvent, bus
from app.services.redaction import DATA_BLOCK_RULE, data_block, sanitize_for_prompt
from app.services.scripts import render_step_script, run_script

KNOWLEDGE_PATH = Path(__file__).resolve().parent / "knowledge" / "cleaning.md"

BANNED_IMPORTS = {"os", "sys", "subprocess", "socket", "requests", "urllib", "shutil"}
_IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
_DUNDER_IMPORT_RE = re.compile(r"__import__\s*\(", re.MULTILINE)
_IMPORTLIB_RE = re.compile(r"importlib\s*\.\s*import_module\s*\(", re.MULTILINE)


class GeneratedScript(BaseModel):
    code: str
    explanation: str = ""


def load_knowledge_base() -> str:
    return KNOWLEDGE_PATH.read_text(encoding="utf-8")


def static_check(code: str) -> list[str]:
    """Defense-in-depth checks before execution (RISK-002).

    Docker isolation (--network none, read-only fs, non-root, cgroup limits) is the
    primary security boundary; these checks catch obvious mistakes early.
    """
    errors: list[str] = []
    for match in _IMPORT_RE.finditer(code):
        root = match.group(1).split(".")[0]
        if root in BANNED_IMPORTS:
            errors.append(f"Banned import: {root}")
    if _DUNDER_IMPORT_RE.search(code):
        errors.append("__import__() is not allowed; use standard import statements")
    if _IMPORTLIB_RE.search(code):
        errors.append("importlib.import_module() is not allowed; use standard import statements")
    if "df_out" not in code:
        errors.append("Script must define df_out")
    return errors


def _relevant_columns(step: WorkflowStep, profile: dict[str, Any]) -> list[dict[str, Any]]:
    cols = set(step.columns)
    matched = [c for c in profile.get("columns", []) if c.get("name") in cols]
    return matched or profile.get("columns", [])


def generate_script(
    run_id: str,
    step: WorkflowStep,
    profile: dict[str, Any],
    prior_stats: dict[str, Any],
) -> GeneratedScript:
    """Author the Python for a custom_script step."""
    user_prompt = "\n".join([
        "Knowledge base:",
        data_block(load_knowledge_base()),
        "",
        f"Step to implement: {step.model_dump_json()}",
        "",
        "Relevant column profiles: "
        f"{data_block(str(_relevant_columns(step, profile)))}",
        "",
        f"Realized stats of prior steps: {data_block(str(prior_stats))}",
        "",
        'Output STRICT JSON only: {"code": "...python source...", "explanation": "..."}',
        "The code runs with `df` preloaded (string dtype, None for missing). "
        "It must define `df_out`.",
    ])
    system = (
        "You are the Stormtrooper Agent. You write ONE pandas script for a data-curation "
        "step. The step may combine several related operations, so implement everything "
        "the step description asks for in this single script. The script must be pure "
        "(no I/O beyond the provided df) and define df_out. "
        + DATA_BLOCK_RULE
    )
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="stormtrooper", action="generate_script",
        detail={"step_id": step.id},
    ))
    raw = complete_text(system, user_prompt, temperature=0.1)
    payload = extract_json(raw)
    script = GeneratedScript(
        code=str(payload.get("code", "")),
        explanation=str(payload.get("explanation", "")),
    )
    errors = static_check(script.code)
    if errors:
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="stormtrooper", action="script_rejected", level="warn",
            detail={"step_id": step.id, "errors": errors},
        ))
        raise LLMError(f"Generated script failed static checks: {'; '.join(errors)}")
    return script


def _record_script(
    run_id: str,
    step: WorkflowStep,
    code: str,
    stats: dict[str, Any],
    ok: bool,
    error: Optional[str] = None,
    diff: Optional[dict[str, Any]] = None,
) -> None:
    run_state.append_script(run_id, {
        "step_id": step.id,
        "order": step.order,
        "operation": step.operation,
        "description": step.description,
        "columns": step.columns,
        "addresses": step.addresses,
        "code": code,
        "ok": ok,
        "stats": stats,
        "error": error,
        "diff": diff,
    })


def execute(
    run_id: str,
    workflow: Workflow,
    profile: dict[str, Any],
    start_snapshot: str = "original",
) -> tuple[pd.DataFrame, Workflow]:
    """Run every step in order. Returns the curated DataFrame and the updated workflow.

    A failing step marks itself ``failed`` and stops the run; the caller decides
    whether to surface it to the user or re-plan. ``start_snapshot`` lets a
    re-plan round continue from the previous round's curated output instead of
    starting over from the raw upload.
    """
    df = run_state.load_snapshot(run_id, start_snapshot)
    if df is None:
        raise RuntimeError(f"No {start_snapshot} snapshot for run {run_id}")

    run_state.save_snapshot(run_id, "current", df)
    prior_stats: dict[str, Any] = {}

    def _cancelled() -> bool:
        state = run_state.load_state(run_id)
        return bool(state and state.get("status") == "cancelled")

    for step in sorted(workflow.steps, key=lambda s: s.order):
        if _cancelled():
            bus.publish_sync(LogEvent(
                run_id=run_id, agent="stormtrooper", action="cancelled", level="warn",
                detail={"step_id": step.id},
            ))
            return df, workflow
        step.status = "running"
        step.error = None
        run_state.save_workflow(run_id, workflow.model_dump())
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="stormtrooper", action="step_start",
            detail={"step_id": step.id, "operation": step.operation, "order": step.order},
        ))

        if step.operation == "custom_script" and not (step.script or "").strip():
            try:
                generated = generate_script(run_id, step, profile, prior_stats)
                step.script = generated.code
            except LLMError as exc:
                step.status = "failed"
                step.error = str(exc)
                _record_script(run_id, step, "", {}, False, str(exc))
                run_state.save_workflow(run_id, workflow.model_dump())
                bus.publish_sync(LogEvent(
                    run_id=run_id, agent="stormtrooper", action="step_failed", level="error",
                    detail={"step_id": step.id, "error": str(exc)},
                ))
                return df, workflow
            if _cancelled():
                step.status = "pending"
                run_state.save_workflow(run_id, workflow.model_dump())
                bus.publish_sync(LogEvent(
                    run_id=run_id, agent="stormtrooper", action="cancelled", level="warn",
                    detail={"step_id": step.id},
                ))
                return df, workflow

        code = render_step_script(step.model_dump())
        df_before = df.copy()
        run_state.save_snapshot(run_id, f"pre_{step.order}", df_before)

        df_out, stats, _ = run_script(df, code)
        if _cancelled():
            # The step finished in the sandbox after the user stopped the run;
            # keep its output so the snapshot stays consistent, but stop here.
            if df_out is not None:
                step.status = "done"
                step.stats = stats
                df = df_out
                run_state.save_snapshot(run_id, "current", df)
                run_state.save_snapshot(run_id, f"post_{step.order}", df)
                diff = compute_diff(df_before, df, step.model_dump(), id_col="_rid")
                _record_script(run_id, step, code, stats, True, diff=diff.model_dump())
            else:
                step.status = "pending"
            run_state.save_workflow(run_id, workflow.model_dump())
            bus.publish_sync(LogEvent(
                run_id=run_id, agent="stormtrooper", action="cancelled", level="warn",
                detail={"step_id": step.id},
            ))
            return df, workflow
        if df_out is None:
            step.status = "failed"
            step.error = str(stats.get("error", "sandbox execution failed"))[:2000]
            step.stats = stats
            _record_script(run_id, step, code, stats, False, step.error)
            run_state.save_workflow(run_id, workflow.model_dump())
            bus.publish_sync(LogEvent(
                run_id=run_id, agent="stormtrooper", action="step_failed", level="error",
                detail={"step_id": step.id, "error": step.error},
            ))
            return df, workflow

        step.status = "done"
        step.stats = stats
        prior_stats[step.id] = stats
        df = df_out
        run_state.save_snapshot(run_id, "current", df)
        run_state.save_snapshot(run_id, f"post_{step.order}", df)

        diff = compute_diff(df_before, df, step.model_dump(), id_col="_rid")
        _record_script(run_id, step, code, stats, True, diff=diff.model_dump())
        run_state.save_workflow(run_id, workflow.model_dump())
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="stormtrooper", action="step_done",
            detail={"step_id": step.id, "stats": stats},
        ))

    bus.publish_sync(LogEvent(
        run_id=run_id, agent="stormtrooper", action="finished",
        detail={"steps": len(workflow.steps), "rows": len(df)},
    ))
    return df, workflow
