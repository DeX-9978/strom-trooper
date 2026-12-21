"""Typed models shared by the curation agents (GUD-001, REQ-002, REQ-003).

Two artefacts flow through the pipeline:

* ``Findings``  - produced by the exploration agent, consumed by the planner.
* ``Workflow``  - produced by the planner, executed by the stormtrooper agent,
  re-checked by the verification agent.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from app.ops.params import validate_params
from app.ops.registry import OPERATION_NAMES

# v2 curation-domain Finding (Task 4) — distinct from the v1 pipeline Finding
# below; exposed on Findings as `curation_findings` to avoid a name clash.
from app.curation.findings import Finding as CurationFinding

OperationName = Literal[
    "trim_whitespace", "normalize_case", "normalize_unicode", "reformat_date", "parse_dates",
    "remove_null_rows", "fill_nulls", "drop_columns", "drop_duplicates", "normalize_units",
    "standardize_text", "regex_extract", "regex_replace", "coerce_numeric", "coerce_boolean",
    "allowed_values_map", "flag_outliers", "flag_suspicious_values", "filter_rows",
    "split_column", "merge_columns", "bin_values", "custom_script",
]

FindingCategory = Literal["nulls", "duplicates", "format", "type", "outliers", "domain", "rule"]
Severity = Literal["high", "medium", "low"]
StepStatus = Literal["pending", "running", "done", "failed"]


class Finding(BaseModel):
    """One discrepancy the exploration agent found in the dataset."""

    id: str
    category: FindingCategory
    severity: Severity = "medium"
    columns: list[str] = Field(default_factory=list)
    description: str
    evidence: str = ""
    rule_ref: Optional[str] = None
    suggested_operation: Optional[str] = None
    validated: bool = False
    # False when no cleaning step can resolve the finding - for example a rule
    # that constrains a column the dataset does not have. Such findings are
    # reported to the user but never block workflow coverage or verification.
    actionable: bool = True
    note: str = ""


class Findings(BaseModel):
    run_id: str
    findings: list[Finding] = Field(default_factory=list)
    summary: str = ""
    rules: list[str] = Field(default_factory=list)
    # v2 curation findings (Task 4) — richer model with dual confidence and
    # proposed corrections. Additive; existing `findings` shape unchanged.
    curation_findings: list[CurationFinding] = Field(default_factory=list)


class WorkflowStep(BaseModel):
    id: str
    order: int
    operation: OperationName
    columns: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    description: str = ""
    # Finding ids this step resolves. High/medium findings must all be covered.
    addresses: list[str] = Field(default_factory=list)
    # Only used when operation == "custom_script"; rendered scripts are stored
    # on the run, not in the workflow.
    script: Optional[str] = None
    status: StepStatus = "pending"
    stats: Optional[dict[str, Any]] = None
    error: Optional[str] = None


class Workflow(BaseModel):
    run_id: str
    version: int = 1
    steps: list[WorkflowStep] = Field(default_factory=list)
    notes: str = ""
    # Plain-language contradictions the planner spotted in the user's rules.
    rule_conflicts: list[str] = Field(default_factory=list)


class VerificationConflict(BaseModel):
    finding_id: str
    description: str
    evidence: str = ""


class VerificationCheck(BaseModel):
    """Result of one deterministic or cross-column check (v2 Phase 3, Task 22)."""

    rule_id: str
    status: Literal["pass", "fail", "warn"] = "pass"
    message: str = ""
    evidence: str = ""


class VerificationResult(BaseModel):
    run_id: str
    passed: bool
    checks: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[VerificationConflict] = Field(default_factory=list)
    summary: str = ""
    # Plain-language explanation of why verification failed and how to fix it.
    explanation: str = ""
    suggestions: list[str] = Field(default_factory=list)
    # Five-value verification verdict (v2 Phase 1, Task 6). `passed` keeps its
    # v1 meaning (no fails, no conflicts) so the orchestrator is unaffected.
    overall: Literal["pass", "fail", "warn", "not_verified", "partially_verified"] = "pass"
    # Execution outcome recorded separately from verification (v2 Phase 1).
    execution_status: Literal["pending", "running", "completed", "failed"] = "completed"


def _coerce(model: type[BaseModel], value: Any) -> tuple[Any, list[str]]:
    if isinstance(value, model):
        return value, []
    try:
        return model.model_validate(value), []
    except ValidationError as exc:
        return None, [f"Invalid {model.__name__}: {exc}"]


def validate_workflow(
    workflow: "Workflow | dict[str, Any]",
    dataset_columns: Optional[list[str]] = None,
    findings: Optional[list[Finding]] = None,
) -> list[str]:
    """Return a list of validation errors (empty = valid).

    Enforces the structural rules the executor relies on, plus coverage: every
    high/medium finding must be addressed by at least one step.
    """
    workflow, errors = _coerce(Workflow, workflow)
    if workflow is None:
        return errors

    steps = workflow.steps
    if not steps:
        return ["Workflow has no steps."]

    orders = [s.order for s in steps]
    if len(set(orders)) != len(orders):
        errors.append("Duplicate step orders in workflow.")
    if sorted(orders) != list(range(1, len(steps) + 1)):
        errors.append(f"Step orders must be unique and contiguous from 1; got {sorted(orders)}.")

    seen_ids: set[str] = set()
    for step in sorted(steps, key=lambda s: s.order):
        if step.id in seen_ids:
            errors.append(f"Duplicate step id: {step.id}")
        seen_ids.add(step.id)
        if dataset_columns is not None:
            for col in step.columns:
                if col not in dataset_columns:
                    errors.append(f"Step '{step.id}' references unknown column '{col}'.")
        if step.operation == "custom_script":
            if not (step.script or "").strip():
                errors.append(f"Step '{step.id}' uses custom_script but has no script.")
            justification = (step.description or "").strip()
            if len(justification) < 20 or "because" not in justification.lower():
                errors.append(
                    f"Step '{step.id}' uses custom_script without justification in its "
                    "description (GUD-006): state why a built-in operation cannot express it."
                )
        else:
            for problem in validate_params(
                step.operation, step.params, step.columns, dataset_columns
            ):
                errors.append(f"Step '{step.id}': {problem}")

    if findings:
        addressed = {fid for step in steps for fid in step.addresses}
        known = {f.id for f in findings}
        for fid in sorted(addressed - known):
            errors.append(f"Step addresses unknown finding '{fid}'.")
        for finding in findings:
            if not finding.actionable:
                continue
            if finding.severity in ("high", "medium") and finding.id not in addressed:
                errors.append(
                    f"Finding '{finding.id}' ({finding.severity}) is not addressed by any step."
                )
    return errors


def operation_names() -> list[str]:
    """The tool vocabulary offered to the planner.

    ``custom_script`` is a workflow-level pseudo-operation (the stormtrooper agent
    authors the code), so it is not in the ops registry but is still offered.
    """
    return sorted(set(OPERATION_NAMES) | {"custom_script"})
