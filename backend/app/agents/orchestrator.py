"""Curation pipeline orchestrator (REQ-018).

A plain state machine, not a graph framework. Stages:

    idle -> exploring -> planned -> approved -> executing -> verifying -> done
                            ^                                  |
                            +---------- replan (max 2) --------+

One approval gate: the workflow. Everything else runs to completion.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from app.agents import exploration, planner, stormtrooper, verification
from app.agents.schemas import Findings, Workflow
from app.agents.state import CurationState
from app.core.llm import LLMError
from app.services import run_state
from app.services.event_bus import LogEvent, bus

MAX_REPLANS = 2

STAGES = ["exploring", "planned", "approved", "executing", "verifying", "done"]

TERMINAL_STATUSES = ("done", "failed", "cancelled")


def _log(run_id: str, agent: str, action: str, detail: dict[str, Any] | None = None,
         level: str = "info") -> None:
    bus.publish_sync(LogEvent(run_id=run_id, agent=agent, action=action, level=level,
                              detail=detail or {}))


def _ckm_store(run_id: str) -> Any:
    """CKM store for a run, or None when the CKM file does not exist yet."""
    from app.curation.ckm_store import CKMStore
    from app.core.config import get_settings

    store = CKMStore(run_id=run_id, base_dir=get_settings().data_dir)
    if store.load() is None:
        return None
    return store


def _save(state: CurationState) -> CurationState:
    run_id = state["run_id"]
    if state.get("status") != "cancelled":
        disk = run_state.load_state(run_id)
        if disk and disk.get("status") == "cancelled":
            # A cancel request won the race with this stage; keep the run cancelled.
            state["status"] = "cancelled"
            state["error"] = disk.get("error") or "Cancelled by user"
    run_state.save_state(run_id, dict(state))
    return state


def is_cancelled(run_id: str) -> bool:
    """True once the user has stopped this run (checked between stages/steps)."""
    state = run_state.load_state(run_id)
    return bool(state and state.get("status") == "cancelled")


def load(run_id: str) -> Optional[CurationState]:
    state = run_state.load_state(run_id)
    return state  # type: ignore[return-value]


def create_run(
    dataset_id: str,
    dataset_name: str,
    rules: str,
    profile: dict[str, Any],
    df: Any,
) -> CurationState:
    """Create the run, persist the original snapshot, and start exploration."""
    run_id = uuid.uuid4().hex[:12]
    state: CurationState = {
        "run_id": run_id,
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "rules": rules,
        "profile": profile,
        "findings": {},
        "workflow": {},
        "verification": {},
        "replan_count": 0,
        "status": "idle",
        "error": "",
    }
    run_state.save_snapshot(run_id, "original", df)
    run_state.save_snapshot(run_id, "current", df)
    _save(state)
    _log(run_id, "orchestrator", "created", {"dataset_id": dataset_id})
    return state


def fail(run_id: str, message: str) -> None:
    """Record an unexpected stage failure so the UI can surface it."""
    state = load(run_id)
    if state is None or state.get("status") == "cancelled":
        return
    state["status"] = "failed"
    state["error"] = message
    _save(state)
    _log(run_id, "orchestrator", "failed", {"error": message}, "error")


def cancel(run_id: str) -> CurationState:
    """Stop an active run. Workers check this flag between stages and steps."""
    state = _require(run_id)
    if state.get("status") == "cancelled":
        return state
    if state.get("status") in ("done", "failed"):
        raise ValueError(f"Run status '{state.get('status')}' cannot be cancelled")
    previous = state.get("status")
    state["status"] = "cancelled"
    state["error"] = "Cancelled by user"
    _save(state)
    _log(run_id, "orchestrator", "cancelled", {"stage": previous}, "warn")
    return state


def explore(run_id: str) -> CurationState:
    """Stage 1: exploration agent finds every discrepancy."""
    state = _require(run_id)
    if state.get("status") == "cancelled":
        return state
    state["status"] = "exploring"
    state["error"] = ""
    _save(state)
    df = run_state.original_snapshot(run_id)
    if df is None:
        raise RuntimeError(f"No original snapshot for run {run_id}")
    try:
        findings = exploration.explore(
            run_id, state["profile"], state["rules"], df,
            ckm_store=_ckm_store(run_id),
        )
    except LLMError as exc:
        state["status"] = "failed"
        state["error"] = str(exc)
        _save(state)
        raise
    if is_cancelled(run_id):
        return _require(run_id)
    state["findings"] = findings.model_dump()
    run_state.save_findings(run_id, findings.model_dump())
    state["status"] = "explored"
    _save(state)
    return state


def plan(run_id: str, conflicts: Optional[list[dict[str, Any]]] = None) -> CurationState:
    """Stage 2: planner agent proposes a workflow from the findings.

    ``conflicts`` is set on a re-plan so the planner repairs the workflow that
    failed verification instead of starting over blind.
    """
    state = _require(run_id)
    if state.get("status") == "cancelled":
        return state
    findings = _findings(state)
    version = int(state.get("replan_count", 0)) + 1
    previous = _workflow(state) if conflicts else None
    _log(run_id, "orchestrator", "plan_start", {"version": version, "conflicts": len(conflicts or [])})
    try:
        workflow = planner.plan(
            run_id,
            state["profile"],
            findings,
            state["rules"],
            version=version,
            conflicts=conflicts,
            previous=previous,
            ckm_store=_ckm_store(run_id),
        )
    except LLMError as exc:
        state["status"] = "failed"
        state["error"] = str(exc)
        _save(state)
        raise
    if is_cancelled(run_id):
        return _require(run_id)
    workflow.version = version
    state["workflow"] = workflow.model_dump()
    run_state.save_workflow(run_id, workflow.model_dump())
    # A re-plan round hands control back to the user at the approval gate.
    state["status"] = "approved" if conflicts is not None else "planned"
    _save(state)
    return state


def save_workflow(run_id: str, workflow: dict[str, Any]) -> CurationState:
    """Persist a user-edited workflow (validated by the caller)."""
    state = _require(run_id)
    if state.get("status") == "cancelled":
        raise ValueError("Run was cancelled")
    state["workflow"] = workflow
    run_state.save_workflow(run_id, workflow)
    _save(state)
    return state


def chat(run_id: str, message: str) -> tuple[CurationState, str]:
    """Stage 2b: planner revises the workflow from user feedback."""
    state = _require(run_id)
    if state.get("status") == "cancelled":
        raise ValueError("Run was cancelled")
    findings = _findings(state)
    workflow = _workflow(state)
    _log(run_id, "orchestrator", "revise_start", {"message": message[:200]})
    try:
        revised, reply = planner.revise(
            run_id, state["profile"], findings, state["rules"], workflow, message
        )
    except LLMError as exc:
        _log(run_id, "orchestrator", "revise_failed", {"error": str(exc)}, level="error")
        raise ValueError(
            "The planner could not apply that change without dropping coverage of a "
            f"finding. Try rephrasing, or edit the steps directly. ({exc})"
        ) from exc
    state["workflow"] = revised.model_dump()
    run_state.save_workflow(run_id, revised.model_dump())
    state["status"] = "planned"
    _save(state)
    _log(run_id, "orchestrator", "revise_finished",
         {"steps": len(revised.steps), "version": revised.version})
    return state, reply


def approve(run_id: str) -> CurationState:
    """Stage 3: the user approves the workflow."""
    state = _require(run_id)
    if state.get("status") == "cancelled":
        raise ValueError("Run was cancelled")
    if not state.get("workflow"):
        raise ValueError("No workflow to approve")
    state["status"] = "approved"
    _save(state)
    _log(run_id, "orchestrator", "approved", {"steps": len(state["workflow"].get("steps", []))})
    return state


def execute(run_id: str) -> CurationState:
    """Stage 4: stormtrooper agent runs every step in the sandbox."""
    state = _require(run_id)
    if state.get("status") == "cancelled":
        return state
    if state.get("status") not in ("approved", "planned"):
        raise ValueError(f"Run status '{state.get('status')}' cannot execute")
    state["status"] = "executing"
    state["error"] = ""
    _save(state)
    workflow = _workflow(state)
    # A re-plan round continues from the previous round's curated output.
    start_snapshot = "current" if int(state.get("replan_count", 0)) > 0 else "original"
    df, workflow = stormtrooper.execute(
        run_id, workflow, state["profile"], start_snapshot=start_snapshot
    )
    state["workflow"] = workflow.model_dump()
    run_state.save_workflow(run_id, workflow.model_dump())
    if is_cancelled(run_id):
        # Keep the partial progress (completed steps) visible on the cancelled run.
        _save(state)
        return _require(run_id)
    failed = [s for s in workflow.steps if s.status == "failed"]
    if failed:
        state["status"] = "failed"
        state["error"] = f"Step '{failed[0].id}' failed: {failed[0].error}"
        _save(state)
        return state
    state["status"] = "executed"
    _save(state)
    return state


def verify(run_id: str) -> CurationState:
    """Stage 5: verification agent checks every finding; conflicts re-plan."""
    state = _require(run_id)
    if state.get("status") == "cancelled":
        return state
    if state.get("status") not in ("executed", "verifying"):
        raise ValueError(f"Run status '{state.get('status')}' cannot verify")
    state["status"] = "verifying"
    _save(state)

    df_original = run_state.original_snapshot(run_id)
    df_final = run_state.load_snapshot(run_id, "current")
    if df_original is None or df_final is None:
        raise RuntimeError(f"Missing snapshots for run {run_id}")

    from app.curation.store import FindingStore
    from app.core.config import get_settings

    result = verification.verify(
        run_id,
        _findings(state),
        _workflow(state),
        df_original,
        df_final,
        rules=state.get("rules", ""),
        finding_store=FindingStore(run_id=run_id, base_dir=get_settings().data_dir),
        df_current=df_final,
        ckm_store=_ckm_store(run_id),
    )
    if is_cancelled(run_id):
        return _require(run_id)
    state["verification"] = result.model_dump()
    run_state.save_verification(run_id, result.model_dump())

    if result.passed:
        state["status"] = "done"
        _save(state)
        return state

    replans = int(state.get("replan_count", 0))
    if replans >= MAX_REPLANS:
        state["status"] = "done"
        state["error"] = (
            f"{len(result.conflicts)} finding(s) still unresolved after {replans} re-plan(s)."
        )
        _save(state)
        _log(run_id, "orchestrator", "replan_exhausted", {"conflicts": len(result.conflicts)}, "warn")
        return state

    state["replan_count"] = replans + 1
    state["status"] = "planned"
    _save(state)
    _log(run_id, "orchestrator", "replan", {"conflicts": len(result.conflicts), "attempt": replans + 1})
    return plan(run_id, conflicts=[c.model_dump() for c in result.conflicts])


def explore_and_plan(run_id: str) -> CurationState:
    """Stage 1+2: explore, then plan. Runs as one background task."""
    state = explore(run_id)
    if state.get("status") in ("failed", "cancelled"):
        return state
    return plan(run_id)


def execute_and_verify(run_id: str) -> CurationState:
    """Stage 4+5: execute, then verify (which may re-plan). One background task."""
    state = execute(run_id)
    if state.get("status") in ("failed", "cancelled"):
        return state
    return verify(run_id)


def _require(run_id: str) -> CurationState:
    state = load(run_id)
    if state is None:
        raise KeyError(f"Run {run_id} not found or expired")
    return state


def _findings(state: CurationState) -> Findings:
    payload = state.get("findings") or {}
    if not payload:
        return Findings(run_id=state["run_id"])
    return Findings.model_validate(payload)


def _workflow(state: CurationState) -> Workflow:
    payload = state.get("workflow") or {}
    if not payload:
        raise ValueError("Run has no workflow yet")
    return Workflow.model_validate(payload)
