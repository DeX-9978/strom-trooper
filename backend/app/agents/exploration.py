"""Exploration Agent: find every discrepancy in the dataset (REQ-002).

Two LLM passes:

1. Propose candidate findings plus short validation scripts.
2. Confirm or drop each candidate after the scripts have run in the sandbox.

The sandbox is what makes the findings trustworthy: the LLM proposes, Python
verifies against the real data.
"""
from __future__ import annotations

import json
from typing import Any

import pandas as pd

from app.agents.schemas import Finding, Findings
from app.core.llm import LLMError, complete_text, extract_json
from app.curation.findings import Finding as CurationFinding, Observation
from app.ops.registry import OPERATION_NAMES
from app.services.event_bus import LogEvent, bus
from app.services.redaction import (
    DATA_BLOCK_RULE,
    Pseudonymizer,
    data_block,
    redact_for_llm,
    sanitize_for_prompt,
)
from app.services.scripts import run_validation

MAX_VALIDATION_SCRIPTS = 5

SYSTEM_PROMPT = """You are the Exploration Agent in a data-curation pipeline.

You receive a dataset profile and the user's curation rules. Your job is to find
every discrepancy that the rules and general data-quality practice say must be fixed.

Look for:
- nulls: missing values that should be filled or removed
- duplicates: exact or key-level duplicate rows
- format: inconsistent casing, whitespace, date formats, units, encodings
- type: values that are not the type the column should hold
- outliers: statistically implausible values
- domain: values that are invalid for the column's real-world domain
- rule: anything the user's rules explicitly forbid

For each finding give concrete evidence from the profile (counts, ratios, sample
values). Do not invent problems you cannot support.

The user's rules are the master rule for this session. They override general
practice in both directions:
- If a rule explicitly permits a condition (for example "leave nulls in notes
  as-is"), that condition is NOT a finding. Do not report it, and do not report it
  as a lower severity either.
- If a rule explicitly requires something, report any deviation from it even when
  the dataset otherwise looks healthy.
- Only report a condition the rules are silent about when it is a genuine
  data-quality defect worth fixing.

A rule can also be impossible to satisfy because the dataset does not have the
column it talks about. Report that as a finding with `"actionable": false` and
explain in `note` what the user must decide (add the column, or drop the rule).
Never invent a column, and never propose a step that fabricates data to satisfy
such a rule. A non-actionable finding is reported to the user but is not expected
to be fixed by the workflow.

You may also write short validation scripts to check a hypothesis against the real
data. Scripts run in a locked-down sandbox with a DataFrame named `df` (all columns
are pandas string dtype, missing values are None). A script MUST end with
`df_out = df` and should `print()` its result. Only pandas and numpy are available.
Write at most {max_scripts} scripts, and only when the profile alone is not enough.

Operation vocabulary available to the planner (use for suggested_operation):
{operations}

{data_block_rule}

Output STRICT JSON only:
{{
  "summary": "one paragraph on dataset health",
  "findings": [
    {{"id": "F-001", "category": "nulls", "severity": "high", "columns": ["email"],
      "description": "...", "evidence": "412 of 5000 rows (8.2%) are null",
      "rule_ref": "rule text this comes from, or null",
      "suggested_operation": "fill_nulls",
      "actionable": true, "note": ""}}
  ],
  "validation_scripts": [
    {{"finding_id": "F-001", "purpose": "...", "code": "print(...)\\ndf_out = df"}}
  ]
}}
"""

CONFIRM_PROMPT = """You are the Exploration Agent reviewing your own candidate findings.

Each candidate below is followed by the output of the validation script you wrote
for it (or "no script" when you did not write one). Keep a finding only if the
evidence holds. Drop it if the script contradicts it or the evidence is too weak to
act on. You may correct the evidence text and severity.

Also confirm `actionable`: a finding is NOT actionable when no cleaning step could
resolve it - typically a rule that constrains a column the dataset does not have.
Keep such a finding (the user needs to know) but set `"actionable": false` and give
a short `note` saying what the user must decide.

{data_block_rule}

Output STRICT JSON only:
{{"findings": [{{"id": "F-001", "keep": true, "severity": "high", "evidence": "...",
  "actionable": true, "note": ""}}]}}
"""


def _redaction_mode() -> str:
    from app.core.config import get_settings

    return get_settings().data_redaction


def _profile_lines(profile: dict[str, Any], redaction_mode: str) -> list[str]:
    pseudo = Pseudonymizer()
    lines = [
        f"- rows: {profile.get('row_count')}, columns: {profile.get('column_count')}, "
        f"duplicate rows: {profile.get('duplicate_row_count')}"
    ]
    for col in profile.get("columns", []):
        samples = [
            redact_for_llm(sanitize_for_prompt(str(s)), redaction_mode, pseudo)
            for s in col.get("sample_values", [])[:5]
        ]
        desc = (
            f"- column '{col['name']}': kind={col['inferred_kind']}, "
            f"null_ratio={col['null_ratio']}, distinct={col['distinct_count']}, "
            f"samples={json.dumps(samples, ensure_ascii=False)}"
        )
        if col.get("detected_date_formats"):
            desc += f", date_formats={col['detected_date_formats']}"
        if col.get("detected_outliers_hint"):
            desc += f", outliers_hint={json.dumps(col['detected_outliers_hint'])}"
        lines.append(data_block(desc))
    return lines


def _build_propose_prompt(profile: dict[str, Any], rules: str, redaction_mode: str) -> str:
    lines = ["User curation rules (the master rule for this session):"]
    lines.append(data_block(sanitize_for_prompt(rules, max_len=4000)))
    lines.append("")
    lines.append("Dataset profile:")
    lines.extend(_profile_lines(profile, redaction_mode))
    return "\n".join(lines)


def _run_validation_scripts(
    run_id: str, df: Any, scripts: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Execute each validation script; return {finding_id: {purpose, ok, output}}."""
    results: dict[str, dict[str, Any]] = {}
    for entry in scripts[:MAX_VALIDATION_SCRIPTS]:
        code = str(entry.get("code") or "").strip()
        finding_id = str(entry.get("finding_id") or "")
        if not code:
            continue
        if "df_out" not in code:
            code += "\ndf_out = df\n"
        outcome = run_validation(df, code)
        results[finding_id] = {
            "purpose": entry.get("purpose", ""),
            "ok": outcome["ok"],
            "output": (outcome["stdout"] or outcome["stderr"] or "").strip()[:1500],
        }
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="exploration", action="validation_script",
            level="info" if outcome["ok"] else "warn",
            detail={"finding_id": finding_id, "ok": outcome["ok"]},
        ))
    return results


def _confirm(
    run_id: str,
    candidates: list[Finding],
    validation: dict[str, dict[str, Any]],
    redaction_mode: str,
) -> list[Finding]:
    """Second pass: keep only findings the evidence supports."""
    if not candidates:
        return []
    blocks = []
    for finding in candidates:
        script = validation.get(finding.id)
        script_text = (
            f"purpose: {script['purpose']}\noutput:\n{script['output']}"
            if script else "no script"
        )
        blocks.append(
            f"### {finding.id} [{finding.category}/{finding.severity}] "
            f"columns={finding.columns}\n"
            f"description: {finding.description}\n"
            f"evidence: {finding.evidence}\n"
            f"validation: {script_text}"
        )
    user = "\n\n".join(blocks)
    try:
        raw = complete_text(
            CONFIRM_PROMPT.format(data_block_rule=DATA_BLOCK_RULE), user, temperature=0.0
        )
        payload = extract_json(raw)
    except LLMError as exc:
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="exploration", action="confirm_failed", level="warn",
            detail={"error": str(exc)},
        ))
        return candidates

    verdicts = {
        str(item.get("id")): item
        for item in payload.get("findings", [])
        if isinstance(item, dict) and item.get("id")
    }
    kept: list[Finding] = []
    for finding in candidates:
        verdict = verdicts.get(finding.id)
        if verdict is None:
            kept.append(finding)
            continue
        if not verdict.get("keep", True):
            continue
        updated = finding.model_copy(deep=True)
        if verdict.get("severity") in ("high", "medium", "low"):
            updated.severity = verdict["severity"]
        if verdict.get("evidence"):
            updated.evidence = str(verdict["evidence"])[:1000]
        if "actionable" in verdict:
            updated.actionable = bool(verdict["actionable"])
        if verdict.get("note"):
            updated.note = str(verdict["note"])[:500]
        kept.append(updated)
    return kept


def _mark_missing_columns(findings: list[Finding], profile: dict[str, Any]) -> None:
    """A finding about a column the dataset lacks can never be fixed by a step."""
    known = {str(col.get("name")) for col in profile.get("columns", [])}
    for finding in findings:
        missing = [c for c in finding.columns if c and c not in known]
        if not missing:
            continue
        finding.actionable = False
        if not finding.note:
            finding.note = (
                f"column(s) {', '.join(missing)} not present in the dataset - "
                "add the column or drop the rule"
            )


def explore(
    run_id: str,
    profile: dict[str, Any],
    rules: str,
    df: Any,
    ckm_store: Any = None,
) -> Findings:
    """Run the exploration agent and return the confirmed findings.

    When ``ckm_store`` is provided, confirmed findings are upserted into the
    canonical CurationKnowledgeModel so later runs and the planner see the
    latest evidence.
    """
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="exploration", action="start",
        detail={"rules_chars": len(rules)},
    ))
    redaction_mode = _redaction_mode()
    system = SYSTEM_PROMPT.format(
        max_scripts=MAX_VALIDATION_SCRIPTS,
        operations="\n".join(f"- {name}" for name in OPERATION_NAMES),
        data_block_rule=DATA_BLOCK_RULE,
    )
    user = _build_propose_prompt(profile, rules, redaction_mode)

    candidates: list[Finding] = []
    summary = ""
    scripts: list[dict[str, Any]] = []
    errors: list[str] = []
    for attempt in range(2):
        prompt = user if attempt == 0 else (
            user + "\n\nYour previous response failed validation - fix these errors:\n"
            + "\n".join(f"- {e}" for e in errors)
        )
        try:
            raw = complete_text(system, prompt, temperature=0.1)
            payload = extract_json(raw)
        except LLMError as exc:
            bus.publish_sync(LogEvent(
                run_id=run_id, agent="exploration", action="llm_error", level="error",
                detail={"error": str(exc), "attempt": attempt + 1},
            ))
            raise
        try:
            candidates = [
                Finding.model_validate(item) for item in payload.get("findings", [])
            ]
            summary = str(payload.get("summary", ""))[:4000]
            scripts = [s for s in payload.get("validation_scripts", []) if isinstance(s, dict)]
            errors = []
            break
        except Exception as exc:  # noqa: BLE001 - pydantic detail is the message
            errors = [str(exc)]
            bus.publish_sync(LogEvent(
                run_id=run_id, agent="exploration", action="validation_error", level="warn",
                detail={"error": str(exc), "attempt": attempt + 1},
            ))

    if errors and not candidates:
        raise LLMError(
            "Exploration output failed validation after retry: " + ("; ".join(errors) or "unknown")
        )

    validation = _run_validation_scripts(run_id, df, scripts)
    confirmed = _confirm(run_id, candidates, validation, redaction_mode)
    for finding in confirmed:
        finding.validated = finding.id in validation and validation[finding.id]["ok"]
    _mark_missing_columns(confirmed, profile)

    if ckm_store is not None:
        _sync_findings_to_ckm(run_id, confirmed, ckm_store)

    result = Findings(run_id=run_id, findings=confirmed, summary=summary, rules=[rules])
    bus.publish_sync(LogEvent(
        run_id=run_id, agent="exploration", action="finished",
        detail={
            "candidates": len(candidates),
            "confirmed": len(confirmed),
            "validated": sum(1 for f in confirmed if f.validated),
        },
    ))
    return result


_SEVERITY_TO_CONFIDENCE = {"high": 0.9, "medium": 0.6, "low": 0.3}


def _stable_hash(text: str) -> str:
    import hashlib

    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]

_CATEGORY_TO_ISSUE_TYPE = {
    "nulls": "missing_value",
    "duplicates": "duplicate",
    "format": "format_violation",
    "outliers": "outlier",
}


def _to_curation_finding(finding: Finding) -> "CurationFinding":
    """Convert an agent-schema finding into a curation-domain finding."""
    from app.curation.findings import Finding as CurationFinding, Observation

    column = finding.columns[0] if finding.columns else ""
    issue_type = _CATEGORY_TO_ISSUE_TYPE.get(finding.category, "other")
    confidence = _SEVERITY_TO_CONFIDENCE.get(finding.severity, 0.6)
    evidence = finding.evidence or finding.description
    return CurationFinding(
        id=finding.id,
        column=column,
        issue_type=issue_type,
        issue_confidence=confidence,
        observations=[Observation(value=(evidence or "")[:200], count=1)],
        evidence=evidence,
    )


def _sync_findings_to_ckm(run_id: str, findings: list[Finding], ckm_store: Any) -> None:
    """Upsert confirmed findings into the canonical CKM.

    ``add_finding`` is idempotent (it ignores an existing id), so a finding
    that already exists is updated instead — the CKM must mirror the latest
    evidence from the most recent exploration run.
    """
    from app.curation.knowledge_model import CurationKnowledgeModel

    def _apply(ckm: CurationKnowledgeModel) -> None:
        for finding in findings:
            curation_finding = _to_curation_finding(finding)
            existing = ckm.get_finding(curation_finding.id)
            if existing is not None:
                ckm.update_finding(
                    curation_finding.id,
                    issue_confidence=curation_finding.issue_confidence,
                    evidence=curation_finding.evidence,
                    observations=curation_finding.observations,
                )
            else:
                ckm.add_finding(curation_finding)

    try:
        ckm_store.update(_apply)
    except Exception as exc:  # noqa: BLE001 - CKM sync must not break exploration
        bus.publish_sync(LogEvent(
            run_id=run_id, agent="exploration", action="ckm_sync_error", level="warn",
            detail={"error": str(exc)},
        ))


class ExplorationAgent:
    """Class facade over :func:`explore` for programmatic use."""

    def run(self, run_id: str, profile: dict[str, Any], rules: str, df: Any,
            ckm_store: Any = None) -> Findings:
        return explore(run_id, profile, rules, df, ckm_store=ckm_store)

    def check_against_references(self, df: Any, reference_store: Any,
                                 ckm: Any) -> list["CurationFinding"]:
        """Check bound column values against reference vocabularies.

        Invalid values become ``invalid_vocabulary_value`` findings (high
        confidence); alias matches become ``non_canonical_value`` findings with
        a proposed standardisation correction. Every finding is added to the
        CKM so the canonical state reflects reference-backed evidence.
        """
        from app.curation.findings import Correction

        produced: list[CurationFinding] = []
        try:
            vocabs = reference_store.list()
        except Exception:  # noqa: BLE001 - reference checks must not break exploration
            return produced
        for vocab in vocabs:
            for column in vocab.column_bindings:
                if column not in getattr(df, "columns", []):
                    continue
                for value in pd.unique(df[column].dropna()):
                    text = str(value)
                    if not text.strip():
                        continue
                    result = reference_store.lookup(vocab.id, text)
                    if not result.found:
                        finding = CurationFinding(
                            id=f"VOC-{vocab.id[:8]}-{column}-{_stable_hash(text)}",
                            column=column,
                            issue_type="invalid_vocabulary_value",
                            issue_confidence=0.95,
                            observations=[Observation(value=text, count=1)],
                            evidence=(
                                f"'{text}' is not in vocabulary '{vocab.name}'"
                            ),
                        )
                        produced.append(finding)
                        ckm.add_finding(finding)
                        continue
                    if result.match_type == "alias":
                        correction_confidence = 0.9
                        issue_confidence = 0.6
                    elif result.match_type == "normalized":
                        correction_confidence = 0.85
                        issue_confidence = 0.6
                    else:
                        continue  # exact match — nothing to report
                    finding = CurationFinding(
                        id=f"VOC-{vocab.id[:8]}-{column}-{_stable_hash(text)}",
                        column=column,
                        issue_type="non_canonical_value",
                        issue_confidence=issue_confidence,
                        observations=[Observation(value=text, count=1)],
                        evidence=(
                            f"'{text}' matches alias of canonical "
                            f"'{result.canonical}' in vocabulary '{vocab.name}'"
                        ),
                        proposed_corrections=[Correction(
                            finding_id="",  # set below once the id is known
                            action="map_value",
                            mapping={text: result.canonical or text},
                            reasoning=(
                                f"Standardise '{text}' to canonical "
                                f"'{result.canonical}'"
                            ),
                            correction_confidence=correction_confidence,
                        )],
                    )
                    finding.proposed_corrections[0].finding_id = finding.id
                    produced.append(finding)
                    ckm.add_finding(finding)
        return produced
