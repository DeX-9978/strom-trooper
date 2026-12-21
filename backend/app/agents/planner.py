"""Planner Agent: turn findings into an executable workflow (REQ-003, GUD-006).

The planner is the only agent that decides *what* to do. It never touches data:
it emits a ``Workflow`` of steps, each naming a built-in operation (or a
justified ``custom_script``) and the findings it resolves.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from app.agents.schemas import Finding, Findings, Workflow, validate_workflow
from app.core.llm import LLMError, complete_text, extract_json
from app.ops.registry import OPERATION_NAMES, all_param_schemas, get_operation
from app.services.event_bus import LogEvent, bus
from app.services.redaction import DATA_BLOCK_RULE, data_block, sanitize_for_prompt

SYSTEM_PROMPT = """You are the Planner Agent in a data-curation pipeline.

You receive the findings the exploration agent confirmed, the dataset profile, and
the user's curation rules. Produce a workflow that resolves EVERY finding.

Operation vocabulary (use these exact names):
{operations}

Parameter guidance per operation:
{param_schemas}

Rules:
- Steps run in `order`, top to bottom. A step normally does one operation, but you
  MAY combine several related operations into one `custom_script` step when that is
  simpler or more efficient than many tiny steps. Do not split work into more steps
  than needed.
- Every step must list the finding ids it resolves in `addresses`. Every high and
  medium finding must be addressed by at least one step, except findings marked
  `actionable: false` - those cannot be fixed by any cleaning step, so leave them
  out of `addresses` entirely.
- Column convention: put the column(s) a step acts on in the step's `columns` list.
  Operations whose schema has a singular `column` param (allowed_values_map,
  bin_values, filter_rows, flag_outliers, flag_suspicious_values, regex_extract,
  split_column) also accept it in `params.column`; if you use `columns` instead,
  list exactly one column. Never emit `null` for a required param.
- Prefer built-in operations. Use "custom_script" when no built-in operation can
  express the transformation, or when combining several operations into one script
  is clearly better. Put the Python in `script`, and justify it in `description`
  with the word "because".
- custom_script code runs in a sandbox with a DataFrame named `df` (pandas string
  dtype, missing values are None). It must assign `df_out`. Only pandas and numpy
  are available. No imports of os, sys, subprocess, socket, requests, urllib, shutil.
- Every column referenced must exist in the dataset.
- orders must be unique and contiguous starting at 1.
- Order steps so later steps see cleaned input: trim/normalize before deduplicating,
  coerce types before filtering on ranges.
- When filling nulls, the fill value must be valid for that column: use a member of
  the column's allowed value set if it has one, and never fill a numeric or date
  column with a placeholder string like "unknown" - coerce it first, or leave it null.
- Do not add steps that resolve no finding unless they are a prerequisite for one;
  if so, still list the finding they support.
- Write `description` and `notes` in plain, simple English a non-technical user can
  follow. Say what the step does to the data, not how the code works. Avoid jargon.
- Check the user's rules for contradictions (for example: "fill nulls with N/A" vs
  "status must be one of Open/Closed", or two different date formats for the same
  column). If you find any, list each one in `rule_conflicts` as a short plain
  sentence naming the conflicting rules and suggesting how to resolve them (which
  rule to keep or change). If there are none, use an empty list.

{data_block_rule}

Output STRICT JSON only:
{{
  "notes": "one short paragraph in plain English explaining the approach",
  "rule_conflicts": ["short plain sentence describing a contradiction, if any"],
  "steps": [
    {{"id": "step_1", "order": 1, "operation": "trim_whitespace",
      "columns": ["name"], "params": {{}}, "description": "plain-English description",
      "addresses": ["F-001"]}}
  ]
}}
"""

REPAIR_PROMPT = """You are the Planner Agent repairing a workflow that failed verification.

You receive the confirmed findings, the dataset profile, the user's curation rules,
the workflow that was executed, and the verification conflicts it left behind.

Repair the workflow so the conflicts are resolved. Keep every step that already
works; change only what is needed. Do not start from scratch.

When a fix can be made inside a step that already works (for example, widening a
step's columns, changing its params, or extending its custom_script), edit that
existing step in place instead of adding a new step. Only add a new step when no
existing step can reasonably absorb the change.

Operation vocabulary (use these exact names):
{operations}

Parameter guidance per operation:
{param_schemas}

Rules:
- Steps run in `order`, top to bottom. A step normally does one operation, but you
  MAY combine several related operations into one `custom_script` step when that is
  simpler or more efficient than many tiny steps. Do not split work into more steps
  than needed.
- Every step must list the finding ids it resolves in `addresses`. Every high and
  medium finding must be addressed by at least one step, except findings marked
  `actionable: false` - those cannot be fixed by any cleaning step, so leave them
  out of `addresses` entirely.
- Column convention: put the column(s) a step acts on in the step's `columns` list.
  Operations whose schema has a singular `column` param (allowed_values_map,
  bin_values, filter_rows, flag_outliers, flag_suspicious_values, regex_extract,
  split_column) also accept it in `params.column`; if you use `columns` instead,
  list exactly one column. Never emit `null` for a required param.
- Prefer built-in operations. Use "custom_script" when no built-in operation can
  express the transformation, or when combining several operations into one script
  is clearly better. Put the Python in `script`, and justify it in `description`
  with the word "because".
- custom_script code runs in a sandbox with a DataFrame named `df` (pandas string
  dtype, missing values are None). It must assign `df_out`. Only pandas and numpy
  are available. No imports of os, sys, subprocess, socket, requests, urllib, shutil.
- Every column referenced must exist in the dataset.
- orders must be unique and contiguous starting at 1.
- Order steps so later steps see cleaned input: trim/normalize before deduplicating,
  coerce types before filtering on ranges.
- When filling nulls, the fill value must be valid for that column: use a member of
  the column's allowed value set if it has one, and never fill a numeric or date
  column with a placeholder string like "unknown" - coerce it first, or leave it null.
- Do not add steps that resolve no finding unless they are a prerequisite for one;
  if so, still list the finding they support.
- A conflict that says a condition is still present means the workflow did not fix
  it. Strengthen the step that addresses that finding (edit it in place if it
  already exists).
- A conflict that says a column gained nulls means a coercion step destroyed data.
  Use `errors: "flag"` instead of `errors: "coerce"`, or fill the nulls you created.
- Write `description` and `notes` in plain, simple English a non-technical user can
  follow. Say what the step does to the data, not how the code works. Avoid jargon.
- If the user's rules contradict each other, list each contradiction in
  `rule_conflicts` as a short plain sentence naming the conflicting rules and
  suggesting how to resolve them. If there are none, use an empty list.

{data_block_rule}

Output STRICT JSON only:
{{
  "notes": "one short paragraph in plain English explaining the repair",
  "rule_conflicts": ["short plain sentence describing a contradiction, if any"],
  "steps": [
    {{"id": "step_1", "order": 1, "operation": "trim_whitespace",
      "columns": ["name"], "params": {{}}, "description": "plain-English description",
      "addresses": ["F-001"]}}
  ]
}}
"""

REVISE_PROMPT = """You are the Planner Agent revising a workflow after user feedback.
Apply the user's feedback to the workflow. Keep every step that still resolves a
finding; add, remove, reorder, or re-parameterise steps as needed.

When the requested change can be made inside a step that already works (for example,
widening a step's columns, changing its params, or extending its custom_script), edit
that existing step in place instead of adding a new step. Only add a new step when no
existing step can reasonably absorb the change.

COVERAGE IS MANDATORY: the revised workflow must still resolve every high and medium
finding that is marked `actionable: true`. Before you answer, check each finding id
against the `addresses` lists in your steps. If you remove or replace a step, another
step must take over its finding ids. Never drop a finding from coverage just because
the user asked for something else - add the user's change on top of the existing
coverage. Findings marked `actionable: false` cannot be fixed by any step; leave them
out of `addresses`.

Column convention: put the column(s) a step acts on in the step's `columns` list.
Operations whose schema has a singular `column` param also accept it in
`params.column`; if you use `columns` instead, list exactly one column. Never emit
`null` for a required param.

Steps run in `order`, top to bottom. A step normally does one operation, but you MAY
combine several related operations into one `custom_script` step when that is simpler
or more efficient than many tiny steps. Do not split work into more steps than needed.
Prefer built-in operations; use "custom_script" when no built-in operation can express
the transformation, or when combining several operations into one script is clearly
better. Put the Python in `script`, and justify it in `description` with the word
"because". custom_script code runs in a sandbox with a DataFrame named `df` (pandas
string dtype, missing values are None). It must assign `df_out`. Only pandas and numpy
are available. No imports of os, sys, subprocess, socket, requests, urllib, shutil.

Write `description`, `notes`, and `reply` in plain, simple English a non-technical
user can follow. Say what the step does to the data, not how the code works. Avoid
jargon. If the user's rules contradict each other, list each contradiction in
`rule_conflicts` as a short plain sentence naming the conflicting rules and
suggesting how to resolve them; otherwise use an empty list.

Operation vocabulary (use these exact names):
{operations}

Parameter guidance per operation:
{param_schemas}

{data_block_rule}

Output STRICT JSON only:
{{
  "reply": "one or two sentences telling the user what you changed",
  "notes": "updated approach paragraph in plain English",
  "rule_conflicts": ["short plain sentence describing a contradiction, if any"],
  "steps": [ ... same shape as before ... ]
}}
"""


def _operation_lines() -> str:
    return "\n".join(f"- {name}" for name in OPERATION_NAMES)


def _param_lines() -> str:
    lines = []
    for name, schema in all_param_schemas().items():
        parts = []
        for key, spec in schema.items():
            kind = spec.get("type", "any")
            if kind == "column":
                label = "column name (required)" if spec.get("required") else "column name"
            elif kind == "columns":
                label = "list of column names" + (" (required)" if spec.get("required") else "")
            elif kind == "enum":
                label = f"one of {spec.get('options')}"
            else:
                label = kind + (" (required)" if spec.get("required") else "")
            if spec.get("help"):
                label += f" — {spec['help']}"
            parts.append(f"{key}: {label}")
        lines.append(f"- {name}: {', '.join(parts) if parts else 'no params'}")
    return "\n".join(lines)


def _system(template: str) -> str:
    return template.format(
        operations=_operation_lines(),
        param_schemas=_param_lines(),
        data_block_rule=DATA_BLOCK_RULE,
    )


def _finding_lines(findings: list[Finding]) -> list[str]:
    lines = []
    for finding in findings:
        text = (
            f"{finding.id} [{finding.category}/{finding.severity}] "
            f"columns={finding.columns}\n"
            f"description: {finding.description}\n"
            f"evidence: {finding.evidence}"
        )
        if finding.rule_ref:
            text += f"\nrule: {finding.rule_ref}"
        if finding.suggested_operation:
            text += f"\nsuggested_operation: {finding.suggested_operation}"
        if not finding.actionable:
            text += "\nactionable: false - no cleaning step can resolve this"
            if finding.note:
                text += f"\nnote: {finding.note}"
        lines.append(data_block(text))
    return lines


def _column_lines(profile: dict[str, Any]) -> list[str]:
    lines = []
    for col in profile.get("columns", []):
        desc = (
            f"'{col['name']}': kind={col['inferred_kind']}, "
            f"null_ratio={col['null_ratio']}, distinct={col['distinct_count']}"
        )
        if col.get("detected_date_formats"):
            desc += f", date_formats={col['detected_date_formats']}"
        lines.append(data_block(desc))
    return lines


def _build_prompt(
    profile: dict[str, Any],
    findings: list[Finding],
    rules: str,
    feedback: str = "",
) -> str:
    lines = ["User curation rules (the master rule for this session):"]
    lines.append(data_block(sanitize_for_prompt(rules, max_len=4000)))
    lines.append("")
    lines.append(f"Confirmed findings ({len(findings)}):")
    lines.extend(_finding_lines(findings))
    lines.append("")
    lines.append("Dataset columns:")
    lines.extend(_column_lines(profile))
    if feedback:
        lines.append("")
        lines.append("User feedback on the previous workflow:")
        lines.append(data_block(sanitize_for_prompt(feedback, max_len=2000)))
    return "\n".join(lines)


def _workflow_block(workflow: Optional[Workflow]) -> str:
    if workflow is None:
        return "(no previous workflow)"
    return data_block(
        json.dumps(
            [
                {
                    "id": s.id,
                    "order": s.order,
                    "operation": s.operation,
                    "columns": s.columns,
                    "params": s.params,
                    "description": s.description,
                    "addresses": s.addresses,
                }
                for s in workflow.steps
            ],
            ensure_ascii=False,
            indent=2,
        )
    )


def _build_repair_prompt(
    profile: dict[str, Any],
    findings: list[Finding],
    rules: str,
    conflicts: list[dict[str, Any]],
    previous: Optional[Workflow],
) -> str:
    lines = _build_prompt(profile, findings, rules).splitlines()
    lines.append("")
    lines.append("Workflow that was executed:")
    lines.append(_workflow_block(previous))
    lines.append("")
    lines.append(f"Verification conflicts ({len(conflicts)}) - these must be resolved:")
    for conflict in conflicts:
        lines.append(data_block(
            f"{conflict.get('finding_id', '?')}: {conflict.get('description', '')}\n"
            f"observed: {conflict.get('evidence', '')}"
        ))
    return "\n".join(lines)


def _normalize_step(step: dict[str, Any]) -> None:
    """Make ``columns`` and a singular ``column`` param agree.

    LLMs routinely emit one or the other (or ``"column": null``). Normalising here
    keeps the workflow self-consistent for validation, the sandbox, and the UI.
    """
    params = step.get("params")
    params = {k: v for k, v in params.items() if v is not None} if isinstance(params, dict) else {}
    columns = step.get("columns")
    columns = [c for c in columns if isinstance(c, str) and c] if isinstance(columns, list) else []

    operation = step.get("operation")
    if isinstance(operation, str) and operation != "custom_script":
        try:
            schema = get_operation(operation)["param_schema"]
        except KeyError:
            schema = {}
        if "column" in schema:
            if not params.get("column") and columns:
                params["column"] = columns[0]
            elif params.get("column") and not columns:
                columns = [params["column"]]
        elif "columns" in schema:
            if not params.get("columns") and columns:
                params["columns"] = list(columns)
            elif params.get("columns") and not columns:
                columns = list(params["columns"])

    step["params"] = params
    step["columns"] = columns


def _parse_workflow(payload: dict[str, Any], run_id: str, version: int) -> Workflow:
    steps = payload.get("steps", [])
    for index, step in enumerate(steps, start=1):
        if isinstance(step, dict):
            step.setdefault("id", f"step_{index}")
            step.setdefault("order", index)
            _normalize_step(step)
    raw_conflicts = payload.get("rule_conflicts") or []
    if isinstance(raw_conflicts, str):
        raw_conflicts = [raw_conflicts]
    rule_conflicts = [
        str(item).strip()[:500]
        for item in raw_conflicts
        if isinstance(item, (str, int, float)) and str(item).strip()
    ][:10]
    return Workflow.model_validate(
        {
            "run_id": run_id,
            "version": version,
            "steps": steps,
            "notes": str(payload.get("notes", ""))[:4000],
            "rule_conflicts": rule_conflicts,
        }
    )


def _generate(
    run_id: str,
    system: str,
    user: str,
    dataset_columns: list[str],
    findings: list[Finding],
    version: int,
    temperature: float,
    attempts: int = 2,
) -> tuple[Workflow, dict[str, Any]]:
    """Call the LLM, validate, retry with the errors appended."""
    errors: list[str] = []
    for attempt in range(attempts):
        prompt = user if attempt == 0 else (
            user + "\n\nYour previous workflow failed validation - fix these errors:\n"
            + "\n".join(f"- {e}" for e in errors)
        )
        try:
            raw = complete_text(system, prompt, temperature=temperature)
            payload = extract_json(raw)
        except LLMError as exc:
            bus.publish_sync(LogEvent(
                run_id=run_id, agent="planner", action="llm_error", level="error",
                detail={"error": str(exc), "attempt": attempt + 1},
            ))
            raise
        if not isinstance(payload, dict):
            errors = ["Response was not a JSON object."]
            continue
        try:
            workflow = _parse_workflow(payload, run_id, version)
        except Exception as exc:  # noqa: BLE001 - pydantic detail is the message
            errors = [f"Schema error: {exc}"]
            bus.publish_sync(LogEvent(
                run_id=run_id, agent="planner", action="schema_error", level="warn",
                detail={"error": str(exc), "attempt": attempt + 1},
            ))
            continue
        errors = validate_workflow(workflow, dataset_columns, findings)
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="planner", action="proposed",
            detail={"attempt": attempt + 1, "steps": len(workflow.steps), "errors": len(errors)},
        ))
        if not errors:
            return workflow, payload
    raise LLMError(
        f"Planner produced an invalid workflow after {attempts} attempts: "
        + ("; ".join(errors) or "unknown")
    )


def plan(
    run_id: str,
    profile: dict[str, Any],
    findings: Findings,
    rules: str,
    version: int = 1,
    conflicts: Optional[list[dict[str, Any]]] = None,
    previous: Optional[Workflow] = None,
    ckm_store: Any = None,
) -> Workflow:
    """Produce a workflow for a run.

    On a re-plan, pass ``conflicts`` (the verification failures) and ``previous``
    (the workflow that failed). The planner then repairs that workflow instead of
    starting over, which is both cheaper and far more likely to converge.

    When ``ckm_store`` is provided, the canonical CKM's prioritised findings are
    appended to the prompt so the planner plans against the latest evidence.
    """
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="planner", action="start",
        detail={"findings": len(findings.findings), "version": version,
                "conflicts": len(conflicts or [])},
    ))
    dataset_columns = [c["name"] for c in profile.get("columns", [])]
    if conflicts:
        system = _system(REPAIR_PROMPT)
        user = _build_repair_prompt(profile, findings.findings, rules, conflicts, previous)
    else:
        system = _system(SYSTEM_PROMPT)
        user = _build_prompt(profile, findings.findings, rules)
    user += _build_ckm_block(run_id, ckm_store)
    workflow, _ = _generate(
        run_id=run_id,
        system=system,
        user=user,
        dataset_columns=dataset_columns,
        findings=findings.findings,
        version=version,
        temperature=0.2,
    )
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="planner", action="finished",
        detail={"steps": len(workflow.steps), "version": workflow.version},
    ))
    return workflow


def revise(
    run_id: str,
    profile: dict[str, Any],
    findings: Findings,
    rules: str,
    workflow: Workflow,
    message: str,
) -> tuple[Workflow, str]:
    """Apply user feedback to an existing workflow. Returns (workflow, reply)."""
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="planner", action="revise_start",
        detail={"message": message[:200]},
    ))
    dataset_columns = [c["name"] for c in profile.get("columns", [])]
    user = _build_prompt(profile, findings.findings, rules, feedback=message)
    user += "\n\nCurrent workflow:\n" + data_block(
        json.dumps(
            [
                {
                    "id": s.id,
                    "order": s.order,
                    "operation": s.operation,
                    "columns": s.columns,
                    "params": s.params,
                    "description": s.description,
                    "addresses": s.addresses,
                }
                for s in workflow.steps
            ],
            ensure_ascii=False,
            indent=2,
        )
    )
    revised, payload = _generate(
        run_id=run_id,
        system=_system(REVISE_PROMPT),
        user=user,
        dataset_columns=dataset_columns,
        findings=findings.findings,
        version=workflow.version + 1,
        temperature=0.2,
        attempts=3,
    )
    reply = str(payload.get("reply") or "").strip()[:1000] or "Workflow updated."
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="planner", action="revise_finished",
        detail={"steps": len(revised.steps), "version": revised.version},
    ))
    return revised, reply


def _build_ckm_block(run_id: str, ckm_store: Any) -> str:
    """Render the CKM's prioritised findings as a prompt block (may be empty)."""
    if ckm_store is None:
        return ""
    try:
        ckm = ckm_store.load()
    except Exception:  # noqa: BLE001 - a missing CKM must not break planning
        return ""
    if ckm is None:
        return ""
    prioritised = ckm.prioritised_findings()
    if not prioritised:
        return ""
    lines = [
        "Knowledge model findings (prioritised by review priority, "
        "highest first):"
    ]
    for finding in prioritised:
        priority = (
            finding.review_priority
            if finding.review_priority is not None
            else 1.0 - finding.issue_confidence
        )
        lines.append(
            f"- [{finding.id}] {finding.column or '(dataset)'}: "
            f"{finding.issue_type} (priority {priority:.2f}, "
            f"confidence {finding.issue_confidence:.2f})"
        )
        if finding.evidence:
            lines.append(f"  evidence: {finding.evidence[:200]}")
    return "\n\n" + "\n".join(lines)


class PlannerAgent:
    """Class facade over :func:`plan` for programmatic use."""

    def run(self, run_id: str, profile: dict[str, Any], findings: Findings,
            rules: str, ckm_store: Any = None, **kwargs: Any) -> Workflow:
        return plan(run_id, profile, findings, rules, ckm_store=ckm_store, **kwargs)
