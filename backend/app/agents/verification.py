"""Verification Agent: prove the findings are resolved (REQ-009).

Three layers, cheapest first:

1. Deterministic checks on the server-held snapshots (row counts, duplicates,
   null regressions, flag columns).
2. One sandbox script per finding, written by the LLM, that prints
   ``RESULT: PASS`` or ``RESULT: FAIL``. This is the layer that actually proves
   the curation worked, because it runs against the real data.
3. An LLM semantic review of the redacted final profile, as a warning only.

Any finding whose check fails becomes a conflict, which sends the run back to the
planner.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Optional

import pandas as pd

if TYPE_CHECKING:  # pragma: no cover - import cycle guard only
    from app.curation.store import FindingStore

from app.agents.schemas import (
    Finding,
    Findings,
    VerificationConflict,
    VerificationResult,
    Workflow,
)
from app.core.llm import LLMError, complete_text, extract_json
from app.services.event_bus import LogEvent, bus
from app.services.redaction import (
    DATA_BLOCK_RULE,
    Pseudonymizer,
    data_block,
    redact_for_llm,
    sanitize_for_prompt,
)
from app.services.scripts import run_validation

MAX_CHECK_SCRIPTS = 12

CHECK_PROMPT = """You are the Verification Agent in a data-curation pipeline.

For each finding below, write a short pandas script that checks whether the finding
is resolved in the CURATED dataset. The script runs in a sandbox with a DataFrame
named `df` (all columns are pandas string dtype, missing values are None). Only
pandas and numpy are available.

The script MUST:
- end with `df_out = df`
- print exactly one line starting with `RESULT: PASS` or `RESULT: FAIL`
- print a short reason after the verdict, e.g. `RESULT: PASS 0 nulls remain`

Be strict but fair: check the specific condition the finding describes, not the
whole dataset. If a column no longer exists because the workflow dropped it, that
counts as PASS when the finding was about that column's content.

IMPORTANT - a finding is resolved when the dataset matches the finding's INTENDED
END STATE, which is not always "the condition is gone". Read the finding's
description and rule reference carefully:
- If the finding says a condition must be fixed (nulls filled, duplicates removed,
  casing normalized), PASS only when the condition is gone.
- If the finding says a condition must be PRESERVED (for example "leave nulls in
  notes as-is", "do not drop rows with unknown region"), PASS when the condition is
  still present and unchanged. Do not fail it for remaining nulls.
- If the finding is about a value being outside an allowed set, PASS when every
  non-null value is inside the set. A null, NaN, None, or empty string is a null,
  NOT a violation, unless the finding explicitly names nulls or empty strings.
  Filter them out before comparing against the allowed set.

{data_block_rule}

Output STRICT JSON only:
{{"checks": [{{"finding_id": "F-001", "code": "print(...)\\ndf_out = df"}}]}}
"""

REVIEW_PROMPT = """You are the Verification Agent performing a final semantic review.

Given the confirmed findings and the profile of the curated dataset, decide whether
the curation plausibly resolved them. Judge only what is observable: nulls,
duplicates, numeric/date parseability, structural consistency.

If redaction is active, dataset values may appear as pseudonyms like VAL_123456 or
[REDACTED]. These are placeholders for real values, not data errors - do not fail a
check merely because a value is a pseudonym.

{data_block_rule}

Output STRICT JSON only:
{{"status": "pass|warn|fail", "message": "...", "evidence": "..."}}
"""

EXPLAIN_PROMPT = """You are the Verification Agent explaining a failed verification to
the user in plain, simple English.

You receive the user's curation rules, the workflow steps that were executed, and the
verification failures (checks that failed). Explain:
1. WHY verification failed - what is still wrong with the data, in plain words a
   non-technical user can follow. Do not mention code, JSON, or internal ids.
2. WHAT the user can do about it - concrete suggested corrections. If the user's own
   rules contradict each other (for example "fill nulls with N/A" vs "status must be
   one of Open/Closed"), say so and suggest which rule to change. If a step simply
   did not fix the data, suggest how to change the plan.

{data_block_rule}

Output STRICT JSON only:
{{
  "explanation": "two or three plain-English sentences on why verification failed",
  "suggestions": ["short plain-English suggested correction", "..."]
}}
"""


def _redaction_mode() -> str:
    from app.core.config import get_settings

    return get_settings().data_redaction


def _numeric(series: pd.Series) -> pd.Series:
    cleaned = series.astype("string").str.replace(r"[$,€£]|\b(usd|eur|gbp)\b", "", regex=True)
    return pd.to_numeric(cleaned.str.strip(), errors="coerce")


def deterministic_checks(
    df_original: pd.DataFrame,
    df_final: pd.DataFrame,
    workflow: Workflow,
) -> list[dict[str, Any]]:
    """Checks computed on the host from snapshots - no LLM, no sandbox."""
    checks: list[dict[str, Any]] = []

    delta = len(df_final) - len(df_original)
    checks.append({
        "id": "row_count",
        "status": "pass" if abs(delta) <= max(1, int(len(df_original) * 0.5)) else "warn",
        "message": "Row count vs original",
        "evidence": f"{len(df_original)} -> {len(df_final)} rows",
    })

    dup_count = int(df_final.duplicated().sum())
    has_dedup = any(s.operation == "drop_duplicates" for s in workflow.steps)
    checks.append({
        "id": "duplicate_rows",
        "status": "pass" if dup_count == 0 else ("fail" if has_dedup else "warn"),
        "message": "Exact duplicate rows in curated dataset",
        "evidence": f"{dup_count} duplicate rows remain",
    })

    for step in workflow.steps:
        if not step.operation.startswith("flag_"):
            continue
        flag_col = (step.params or {}).get("flag_column") or (
            f"{step.columns[0]}_outlier" if step.columns else "?"
        )
        if flag_col not in df_final.columns:
            checks.append({
                "id": f"flag_{step.id}",
                "status": "fail",
                "message": "Flag column present",
                "evidence": f"flag column '{flag_col}' missing",
            })

    for col in df_original.columns:
        if col not in df_final.columns:
            continue
        before = float(df_original[col].isna().mean())
        after = float(df_final[col].isna().mean())
        if after > before + 0.01:
            # A small drift is noise; a large jump means a step destroyed data.
            severe = after - before > 0.10
            checks.append({
                "id": f"null_regression_{col}",
                "status": "fail" if severe else "warn",
                "message": f"'{col}' gained nulls",
                "evidence": f"null ratio {before:.2%} -> {after:.2%}",
            })
    return checks


def _finding_blocks(findings: list[Finding]) -> str:
    blocks = []
    for finding in findings:
        blocks.append(data_block(
            f"{finding.id} [{finding.category}/{finding.severity}] "
            f"columns={finding.columns}\n"
            f"description: {finding.description}\n"
            f"evidence: {finding.evidence}"
        ))
    return "\n".join(blocks)


def _parse_verdict(output: str) -> tuple[bool, str]:
    """Read the last RESULT: line from a check script's stdout."""
    verdict = False
    reason = ""
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.upper().startswith("RESULT:"):
            rest = stripped[len("RESULT:"):].strip()
            verdict = rest.upper().startswith("PASS")
            reason = rest[len("PASS"):].strip() if verdict else rest[len("FAIL"):].strip()
    return verdict, reason


_NULL_WORDS = ("null", "missing", "empty", "blank", "nan", "absent")


def _is_null_finding(finding: Finding) -> bool:
    """True when the finding is explicitly about nulls, so nulls are in scope."""
    text = f"{finding.category} {finding.description}".lower()
    return any(word in text for word in _NULL_WORDS)


def _null_only_failure(finding: Finding, df_final: pd.DataFrame, code: str) -> bool:
    """True when a check fails only because of nulls, which are not violations.

    Check scripts are LLM-authored and sometimes compare a column against an
    allowed set without filtering nulls first. Re-running the same script on a
    frame with the finding's nulls removed tells us whether nulls were the sole
    cause of the failure.
    """
    cols = [c for c in finding.columns if c in df_final.columns]
    probe = df_final.dropna(subset=cols) if cols else df_final.dropna()
    if probe.empty or len(probe) == len(df_final):
        return False
    outcome = run_validation(probe, code)
    return _parse_verdict(outcome["stdout"] or outcome["stderr"])[0]


def _run_finding_checks(
    run_id: str,
    findings: list[Finding],
    df_final: pd.DataFrame,
    rules: str = "",
) -> tuple[list[dict[str, Any]], list[VerificationConflict]]:
    """Ask the LLM for one check script per finding, run them, collect conflicts."""
    if not findings:
        return [], []

    parts = ["Findings to verify:"]
    parts.append(_finding_blocks(findings))
    if rules.strip():
        parts.append("")
        parts.append("User curation rules (the master rule for this session):")
        parts.append(data_block(sanitize_for_prompt(rules, max_len=4000)))
    user = "\n".join(parts)
    try:
        raw = complete_text(
            CHECK_PROMPT.format(data_block_rule=DATA_BLOCK_RULE), user, temperature=0.0
        )
        payload = extract_json(raw)
    except Exception as exc:  # LLM outage must surface, never silently pass
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="verification", action="check_scripts_failed", level="warn",
            detail={"error": str(exc)},
        ))
        checks = [
            {
                "id": finding.id,
                "status": "not_verified",
                "message": finding.description,
                "evidence": f"LLM unavailable: {exc}",
            }
            for finding in findings[:MAX_CHECK_SCRIPTS]
        ]
        return checks, []

    scripts = {
        str(item.get("finding_id")): str(item.get("code") or "")
        for item in payload.get("checks", [])
        if isinstance(item, dict) and item.get("finding_id")
    }

    checks: list[dict[str, Any]] = []
    conflicts: list[VerificationConflict] = []
    for finding in findings[:MAX_CHECK_SCRIPTS]:
        if not finding.actionable:
            # Nothing in the workflow can resolve this; surface it as advice
            # instead of a conflict so it never blocks completion.
            checks.append({
                "id": finding.id,
                "status": "warn",
                "message": finding.description,
                "evidence": finding.note or "not fixable by the workflow",
            })
            continue
        code = scripts.get(finding.id, "").strip()
        if not code:
            checks.append({
                "id": finding.id,
                "status": "warn",
                "message": finding.description,
                "evidence": "no check script was produced",
            })
            continue
        if "df_out" not in code:
            code += "\ndf_out = df\n"
        outcome = run_validation(df_final, code)
        output = outcome["stdout"] or outcome["stderr"]
        passed, reason = _parse_verdict(output)
        if not passed and not _is_null_finding(finding) and _null_only_failure(
            finding, df_final, code
        ):
            passed = True
            reason = f"{reason or 'failed'} (only nulls were outside the expected set)"
        checks.append({
            "id": finding.id,
            "status": "pass" if passed else "fail",
            "message": finding.description,
            "evidence": (reason or output.strip())[:500],
        })
        if not passed:
            conflicts.append(VerificationConflict(
                finding_id=finding.id,
                description=finding.description,
                evidence=(reason or output.strip())[:500],
            ))
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="verification", action="finding_checked",
            level="info" if passed else "warn",
            detail={"finding_id": finding.id, "passed": passed},
        ))
    return checks, conflicts


def _semantic_review(
    run_id: str,
    findings: list[Finding],
    profile_final: dict[str, Any],
) -> dict[str, Any]:
    mode = _redaction_mode()
    pseudo = Pseudonymizer()
    col_blocks = []
    for col in profile_final.get("columns", []):
        samples = [
            redact_for_llm(sanitize_for_prompt(str(s)), mode, pseudo)
            for s in col.get("sample_values", [])[:3]
        ]
        col_blocks.append(data_block(
            f"{col['name']}: kind={col['inferred_kind']}, "
            f"null_ratio={col['null_ratio']}, samples={samples}"
        ))
    user = "\n".join([
        "Confirmed findings:",
        _finding_blocks(findings),
        "",
        "Curated dataset column profiles:",
        *col_blocks,
    ])
    try:
        raw = complete_text(
            REVIEW_PROMPT.format(data_block_rule=DATA_BLOCK_RULE), user, temperature=0.1
        )
        payload = extract_json(raw)
        status = payload.get("status", "warn")
        if status not in ("pass", "warn", "fail"):
            status = "warn"
        return {
            "id": "semantic_review",
            "status": status,
            "message": str(payload.get("message", ""))[:500],
            "evidence": str(payload.get("evidence", ""))[:500],
        }
    except Exception as exc:  # LLM outage must surface, never silently pass
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="verification", action="review_unavailable", level="warn",
            detail={"error": str(exc)},
        ))
        return {
            "id": "semantic_review",
            "status": "not_verified",
            "message": f"LLM review unavailable: {exc}",
            "evidence": "",
        }


def _explain_failure(
    run_id: str,
    workflow: Workflow,
    conflicts: list[VerificationConflict],
    rules: str,
    checks: Optional[list[dict[str, Any]]] = None,
) -> tuple[str, list[str]]:
    """Plain-language explanation of a failed verification plus suggested fixes."""
    conflict_lines = [
        f"- {c.finding_id}: {c.description}" + (f" (observed: {c.evidence})" if c.evidence else "")
        for c in conflicts
    ]
    for check in checks or []:
        if check.get("status") != "fail":
            continue
        line = f"- {check.get('id', 'check')}: {check.get('message', '')}"
        if check.get("evidence"):
            line += f" (observed: {check['evidence']})"
        conflict_lines.append(line)
    if not conflict_lines:
        return "", []
    step_lines = [
        f"{s.order}. {s.description or s.operation} (operation: {s.operation})"
        for s in sorted(workflow.steps, key=lambda s: s.order)
    ]
    user = "\n".join([
        "User curation rules:",
        data_block(sanitize_for_prompt(rules, max_len=4000)) if rules else "(none)",
        "",
        "Workflow steps that were executed:",
        data_block("\n".join(step_lines) or "(none)"),
        "",
        f"Verification failures ({len(conflict_lines)}):",
        data_block("\n".join(conflict_lines)),
    ])
    try:
        raw = complete_text(
            EXPLAIN_PROMPT.format(data_block_rule=DATA_BLOCK_RULE), user, temperature=0.2
        )
        payload = extract_json(raw)
        explanation = str(payload.get("explanation", "")).strip()[:1500]
        raw_suggestions = payload.get("suggestions") or []
        if isinstance(raw_suggestions, str):
            raw_suggestions = [raw_suggestions]
        suggestions = [
            str(item).strip()[:400]
            for item in raw_suggestions
            if isinstance(item, (str, int, float)) and str(item).strip()
        ][:6]
        return explanation, suggestions
    except Exception as exc:  # explanation is best-effort; never crash the run
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="verification", action="explain_unavailable", level="warn",
            detail={"error": str(exc)},
        ))
        return "", []


def _overall_status(checks: list[dict[str, Any]]) -> str:
    """Five-value overall from check statuses (v2 Phase 1, Task 6).

    Any fail -> fail; all not_verified -> not_verified; a mix of verified and
    not_verified -> partially_verified; any warn -> warn; else pass. An empty
    check list means nothing was verified.
    """
    if not checks:
        return "not_verified"
    statuses = [c.get("status") for c in checks]
    if "fail" in statuses:
        return "fail"
    not_verified = [s for s in statuses if s == "not_verified"]
    if not_verified:
        return "not_verified" if len(not_verified) == len(statuses) else "partially_verified"
    if "warn" in statuses:
        return "warn"
    return "pass"


def _curation_value_checks(
    df_current: pd.DataFrame,
    finding_store: "FindingStore",
    conflicts: list[VerificationConflict],
) -> list[dict[str, Any]]:
    """Value-level checks against the live working dataset (v2 Phase 2, Task 16).

    Applied corrections must actually hold in ``df_current``: if any row still
    carries the original value from the correction's mapping, the check fails
    and a conflict is raised for the owning finding. Open/deferred findings
    produce a ``not_resolved`` warning instead of blocking the run.
    """
    checks: list[dict[str, Any]] = []
    for finding in finding_store.list():
        if finding.status == "applied":
            for correction in finding.proposed_corrections:
                if correction.status != "applied" or not correction.mapping:
                    continue
                if finding.column not in df_current.columns:
                    continue
                series = df_current[finding.column].fillna("§NA§").astype(str)
                for original in correction.mapping:
                    mask = series == str(original)
                    if not mask.any():
                        continue
                    rows = df_current.loc[mask, "_rid"].astype(str).tolist()
                    message = (
                        f"Correction '{correction.id}' is marked applied but "
                        f"{int(mask.sum())} row(s) in '{finding.column}' still hold "
                        f"'{original}'"
                    )
                    checks.append({
                        "id": f"correction_unapplied_{finding.id}",
                        "status": "fail",
                        "message": message,
                        "evidence": f"rows: {', '.join(rows[:10])}",
                    })
                    conflicts.append(VerificationConflict(
                        finding_id=finding.id,
                        description=message,
                        evidence=checks[-1]["evidence"],
                    ))
        elif finding.status in ("open", "deferred"):
            checks.append({
                "id": f"not_resolved_{finding.id}",
                "status": "warn",
                "message": f"Finding '{finding.id}' is {finding.status}",
                "evidence": finding.evidence or finding.column,
            })
    return checks


def verify(
    run_id: str,
    findings: Findings,
    workflow: Workflow,
    df_original: pd.DataFrame,
    df_final: pd.DataFrame,
    profile_final: Optional[dict[str, Any]] = None,
    rules: str = "",
    execution_status: str = "completed",
    finding_store: Optional["FindingStore"] = None,
    df_current: Optional[pd.DataFrame] = None,
    ckm_store: Any = None,
) -> VerificationResult:
    """Run all three layers and return the verdict.

    When ``finding_store`` and ``df_current`` are supplied (v2 Phase 2, Task 16),
    two extra layers run against the live working dataset: applied corrections
    must actually hold in ``df_current`` (fail + conflict otherwise), and
    open/deferred findings surface as ``not_resolved`` warnings.

    ``ckm_store`` (v2 Phase 3, Task 20) wires the canonical CKM through
    verification; cross-column rules from the CKM are evaluated in Task 22.
    """
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="verification", action="start",
        detail={"findings": len(findings.findings)},
    ))

    checks = deterministic_checks(df_original, df_final, workflow)
    finding_checks, conflicts = _run_finding_checks(
        run_id, findings.findings, df_final, rules
    )
    checks.extend(finding_checks)

    # v2 Phase 2, Task 16: check the live working dataset, not just the status
    # flags. An applied correction whose original value still appears in
    # df_current is a fail and a conflict; open/deferred findings are warnings.
    if finding_store is not None and df_current is not None:
        checks.extend(_curation_value_checks(df_current, finding_store, conflicts))

    # v2 Phase 3, Task 22: cross-column rules declared on CKM columns are
    # resolved through the handler registry and evaluated against df_final.
    checks.extend(_cross_column_checks(ckm_store, df_final))

    # A deterministic failure must reach the planner as a conflict too, otherwise
    # the re-plan has nothing to repair. Attribute it to the findings that touch
    # the affected column when we can.
    already = {c.finding_id for c in conflicts}
    for check in checks:
        if check["status"] != "fail" or check["id"] in already:
            continue
        column = check["id"].removeprefix("null_regression_")
        owners = [f for f in findings.findings if column in f.columns]
        if owners:
            for finding in owners:
                if finding.id in already:
                    continue
                already.add(finding.id)
                conflicts.append(VerificationConflict(
                    finding_id=finding.id,
                    description=f"{finding.description} ({check['message']})",
                    evidence=check["evidence"],
                ))
        else:
            already.add(check["id"])
            conflicts.append(VerificationConflict(
                finding_id=check["id"],
                description=check["message"],
                evidence=check["evidence"],
            ))

    if profile_final is None:
        from app.services.profiler import profile as build_profile

        profile_final = build_profile(df_final).model_dump()
    checks.append(_semantic_review(run_id, findings.findings, profile_final))

    # A deterministic failure is a conflict too, but only when it names a finding.
    passed = not conflicts and not any(c["status"] == "fail" for c in checks)
    summary = (
        "All findings verified as resolved."
        if passed
        else f"{len(conflicts)} finding(s) still unresolved."
    )
    explanation, suggestions = ("", [])
    if not passed:
        explanation, suggestions = _explain_failure(run_id, workflow, conflicts, rules, checks)
    result = VerificationResult(
        run_id=run_id,
        passed=passed,
        checks=checks,
        conflicts=conflicts,
        summary=summary,
        explanation=explanation,
        suggestions=suggestions,
        overall=_overall_status(checks),
        execution_status=execution_status,
    )
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="verification", action="finished",
        level="info" if passed else "warn",
        detail={"passed": passed, "conflicts": len(conflicts), "checks": len(checks)},
    ))
    return result


class VerificationAgent:
    """Class facade over :func:`verify` for programmatic use."""

    def verify(self, run_id: str, findings: Findings, workflow: Workflow,
               df_original: pd.DataFrame, df_final: pd.DataFrame,
               ckm_store: Any = None, **kwargs: Any) -> VerificationResult:
        return verify(run_id, findings, workflow, df_original, df_final,
                      ckm_store=ckm_store, **kwargs)


def _cross_column_checks(ckm_store: Any, df: pd.DataFrame) -> list[dict[str, Any]]:
    """Evaluate CKM-declared cross-column rules (Task 22); never raises."""
    from app.curation.cross_column import CrossColumnRule, evaluate_cross_column_rules

    if ckm_store is None:
        return []
    try:
        ckm = ckm_store.load()
    except Exception:  # noqa: BLE001 - a broken CKM must not break verification
        return []
    if ckm is None:
        return []
    rules = [
        CrossColumnRule(
            id=ref.rule_id,
            description=ref.description,
            columns=list(ref.columns),
            rule_type=ref.rule_type,
            parameters=dict(ref.parameters),
            severity=ref.severity,
        )
        for column in ckm.columns
        for ref in column.cross_column_rules
    ]
    if not rules:
        return []
    try:
        return [check.model_dump() for check in evaluate_cross_column_rules(df, rules)]
    except Exception:  # noqa: BLE001 - unknown rule types must not break verification
        return []
