"""Run routes: the curation pipeline (REQ-018).

Long stages (explore / plan / execute / verify) run in a worker thread and return
immediately; the UI polls ``GET /api/runs/{run_id}`` for progress.
"""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from typing import Any, Callable

import pandas as pd
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse

from app.agents import orchestrator
from app.agents.schemas import Findings, Workflow, validate_workflow
from app.services import run_state
from app.services.dataset import DatasetNotFoundError, load_dataset, strip_rid
from app.services.profiler import profile
from app.services.run_logger import RunLogger

router = APIRouter(prefix="/api/runs", tags=["runs"])

_tasks: dict[str, asyncio.Task] = {}


# --- helpers ---------------------------------------------------------------


def _load_dataset(dataset_id: str) -> pd.DataFrame:
    try:
        return load_dataset(dataset_id)
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Dataset not found") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not parse dataset: {exc}") from exc


def _state_or_404(run_id: str) -> dict[str, Any]:
    state = run_state.load_state(run_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Run not found or expired")
    return state


def _reject_if_cancelled(state: dict[str, Any]) -> None:
    if state.get("status") == "cancelled":
        raise HTTPException(status_code=409, detail="Run was cancelled")


async def _ensure_idle(run_id: str, timeout: float = 30.0) -> None:
    """Wait for any in-flight stage to finish before starting the next one.

    The UI polls state, so it can see ``planned`` a moment before the previous
    stage task has fully unwound. Waiting is friendlier than a 409 and removes
    the race entirely.
    """
    existing = _tasks.get(run_id)
    if existing is None or existing.done():
        return
    try:
        await asyncio.wait_for(asyncio.shield(existing), timeout=timeout)
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=409, detail="A stage is already running for this run"
        ) from None
    except Exception:  # noqa: BLE001 - the stage records its own failure
        pass


async def _spawn(run_id: str, fn: Callable[..., Any], *args: Any) -> None:
    """Run a blocking pipeline stage off the event loop, logging as it goes."""
    await _ensure_idle(run_id)

    async def runner() -> None:
        logger = RunLogger(run_id)
        await logger.start()
        try:
            await asyncio.to_thread(fn, *args)
        except Exception as exc:  # noqa: BLE001
            orchestrator.fail(run_id, str(exc))
        finally:
            await logger.stop()

    _tasks[run_id] = asyncio.create_task(runner())


def _findings(state: dict[str, Any]) -> Findings:
    payload = state.get("findings") or {}
    return Findings.model_validate(payload) if payload else Findings(run_id=state["run_id"])


def _workflow(state: dict[str, Any]) -> Workflow:
    payload = state.get("workflow") or {}
    if not payload:
        raise HTTPException(status_code=409, detail="Run has no workflow yet")
    return Workflow.model_validate(payload)


def _summary(state: dict[str, Any]) -> dict[str, Any]:
    """State payload for the UI: everything except the bulky script bodies."""
    scripts = run_state.load_scripts(state["run_id"])
    return {
        **state,
        "script_count": len(scripts),
        "scripts": [
            {k: v for k, v in s.items() if k != "code"} for s in scripts
        ],
    }


# --- endpoints -------------------------------------------------------------


@router.post("")
async def create_run(payload: dict):
    dataset_id = payload.get("dataset_id")
    rules = (payload.get("rules_text") or "").strip()
    if not dataset_id:
        raise HTTPException(status_code=422, detail="dataset_id is required")
    if not rules:
        raise HTTPException(status_code=422, detail="rules_text is required")

    df = _load_dataset(dataset_id)
    prof = profile(df)
    state = orchestrator.create_run(
        dataset_id=dataset_id,
        dataset_name=payload.get("dataset_name") or dataset_id,
        rules=rules,
        profile=prof.model_dump(),
        df=df,
    )
    run_id = state["run_id"]
    await _spawn(run_id, orchestrator.explore_and_plan, run_id)
    return {"run_id": run_id, "status": "exploring"}


@router.get("/{run_id}")
def get_run(run_id: str):
    return _summary(_state_or_404(run_id))


@router.get("/{run_id}/findings")
def get_findings(run_id: str):
    state = _state_or_404(run_id)
    return _findings(state).model_dump()


@router.post("/{run_id}/plan")
async def create_plan(run_id: str):
    state = _state_or_404(run_id)
    _reject_if_cancelled(state)
    if not state.get("findings"):
        raise HTTPException(status_code=409, detail="Exploration has not finished yet")
    await _spawn(run_id, orchestrator.plan, run_id)
    return {"run_id": run_id, "status": "planning"}

@router.put("/{run_id}/plan")
def update_plan(run_id: str, payload: dict):
    state = _state_or_404(run_id)
    _reject_if_cancelled(state)
    workflow = payload.get("workflow") or payload
    errors = validate_workflow(
        workflow,
        dataset_columns=[c["name"] for c in state["profile"]["columns"]],
        findings=_findings(state).findings,
    )
    if errors:
        raise HTTPException(status_code=422, detail={"errors": errors})
    try:
        updated = orchestrator.save_workflow(run_id, workflow)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"run_id": run_id, "workflow": updated["workflow"]}


@router.post("/{run_id}/plan/chat")
def chat_plan(run_id: str, payload: dict):
    message = (payload.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=422, detail="message is required")
    _state_or_404(run_id)
    try:
        state, reply = orchestrator.chat(run_id, message)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"run_id": run_id, "reply": reply, "workflow": state["workflow"]}


@router.post("/{run_id}/plan/approve")
async def approve_plan(run_id: str):
    state = _state_or_404(run_id)
    _reject_if_cancelled(state)
    if not state.get("workflow"):
        raise HTTPException(status_code=409, detail="No workflow to approve")
    await _ensure_idle(run_id)
    try:
        orchestrator.approve(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await _spawn(run_id, orchestrator.execute_and_verify, run_id)
    return {"run_id": run_id, "status": "executing"}


@router.post("/{run_id}/execute")
async def execute_workflow(run_id: str):
    state = _state_or_404(run_id)
    _reject_if_cancelled(state)
    if not state.get("workflow"):
        raise HTTPException(status_code=409, detail="No workflow to execute")
    await _spawn(run_id, orchestrator.execute, run_id)
    return {"run_id": run_id, "status": "executing"}


@router.post("/{run_id}/cancel")
async def cancel_run(run_id: str):
    _state_or_404(run_id)
    try:
        cancelled = orchestrator.cancel(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"run_id": run_id, "status": cancelled.get("status")}


@router.get("/{run_id}/scripts")
def get_scripts(run_id: str):
    _state_or_404(run_id)
    return {"run_id": run_id, "scripts": run_state.load_scripts(run_id)}


@router.post("/{run_id}/verify")
async def verify_run(run_id: str):
    state = _state_or_404(run_id)
    _reject_if_cancelled(state)
    if state.get("status") not in ("executed", "verifying", "done", "failed"):
        raise HTTPException(status_code=409, detail="Nothing to verify yet")
    await _spawn(run_id, orchestrator.verify, run_id)
    return {"run_id": run_id, "status": "verifying"}


@router.get("/{run_id}/export/{kind}")
def export(run_id: str, kind: str):
    state = _state_or_404(run_id)
    df = run_state.load_snapshot(run_id, "current")
    if df is None:
        raise HTTPException(status_code=404, detail="No curated dataset yet")

    if kind in ("csv", "tsv"):
        sep = "," if kind == "csv" else "\t"
        body = strip_rid(df).fillna("").to_csv(sep=sep, index=False).encode("utf-8")
        return Response(
            body,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="curated_{run_id}.{kind}"'},
        )
    if kind == "xlsx":
        buf = io.BytesIO()
        strip_rid(df).fillna("").to_excel(buf, index=False, engine="openpyxl")
        return Response(
            buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="curated_{run_id}.xlsx"'},
        )
    if kind == "scripts":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for entry in run_state.load_scripts(run_id):
                name = f"{entry.get('order', 0):02d}_{entry.get('step_id', 'step')}.py"
                zf.writestr(name, entry.get("code") or "")
            zf.writestr("workflow.json", json.dumps(state.get("workflow") or {}, indent=2))
        return Response(
            buf.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="scripts_{run_id}.zip"'},
        )
    if kind == "report":
        report = {
            "run_id": run_id,
            "dataset": state.get("dataset_name"),
            "rules": state.get("rules"),
            "status": state.get("status"),
            "findings": state.get("findings"),
            "workflow": state.get("workflow"),
            "verification": state.get("verification"),
        }
        return StreamingResponse(
            io.BytesIO(json.dumps(report, indent=2, default=str).encode("utf-8")),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="report_{run_id}.json"'},
        )
    raise HTTPException(status_code=404, detail=f"Unknown export kind '{kind}'")
