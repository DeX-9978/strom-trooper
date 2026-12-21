"""CurationKnowledgeModel (CKM) — the canonical curation state for a run.

The CKM is the single source of truth for what the curation system knows about
a dataset: its columns, the findings raised against them, the corrections
proposed, and the execution history. All state changes go through explicit
operations on the model; every mutation increments ``ckm_revision`` so that
concurrent writers can detect stale revisions.

The model is a plain Pydantic model so it round-trips losslessly through JSON
(``model_validate_json(model_dump_json(ckm)) == ckm``).
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.curation.findings import Correction, Finding, FindingStatus
from app.curation.provenance import ProvenanceEntry


class CrossColumnRuleRef(BaseModel):
    """Structured reference to a cross-column rule attached to a column.

    Stored on :class:`ColumnDefinition` as a declarative reference — never as
    executable code. The rule is resolved to a concrete
    :class:`~app.curation.cross_column.CrossColumnRule` at verification time
    via the rule-type handler registry.
    """

    rule_id: str
    description: str
    rule_type: str = ""
    columns: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    severity: Literal["error", "warn", "info"] = "warn"


class ColumnDefinition(BaseModel):
    """A single column of the dataset as understood by the curation system."""

    name: str
    description: str = ""
    expected_type: Optional[str] = None
    allowed_values: list[str] = Field(default_factory=list)
    regex_constraint: Optional[str] = None
    is_unique: bool = False
    cross_column_rules: list[CrossColumnRuleRef] = Field(default_factory=list)


class CurationKnowledgeModel(BaseModel):
    """Canonical curation state for one run.

    Holds the dataset entity, column definitions, findings, corrections and
    the curation (provenance) history. Mutations are explicit methods that
    each bump ``ckm_revision``; queries never do.
    """

    run_id: str
    dataset_entity: str
    columns: list[ColumnDefinition] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    corrections: list[Correction] = Field(default_factory=list)
    curation_history: list[ProvenanceEntry] = Field(default_factory=list)
    schema_version: str = "1.0"
    ckm_revision: int = 0

    # ------------------------------------------------------------------
    # Mutations (each bumps ckm_revision)
    # ------------------------------------------------------------------

    def add_finding(self, finding: Finding) -> None:
        """Add a finding; idempotent on ``finding.id``."""
        if any(f.id == finding.id for f in self.findings):
            return
        self.findings.append(finding)
        self.ckm_revision += 1

    def update_finding(self, finding_id: str, **kwargs) -> Finding:
        """Update fields of a finding in place; raises KeyError if absent."""
        for i, f in enumerate(self.findings):
            if f.id == finding_id:
                updated = f.model_copy(update=kwargs)
                self.findings[i] = updated
                self.ckm_revision += 1
                return updated
        raise KeyError(f"finding {finding_id!r} not found")

    def resolve_finding(self, finding_id: str, status: FindingStatus) -> Finding:
        """Set a finding's status (accepted / deferred / intentional / ...)."""
        return self.update_finding(finding_id, status=status)

    def add_correction(self, correction: Correction) -> None:
        """Add a correction; idempotent on ``correction.id``."""
        if any(c.id == correction.id for c in self.corrections):
            return
        self.corrections.append(correction)
        self.ckm_revision += 1

    def update_correction(self, correction_id: str, **kwargs) -> Correction:
        """Update fields of a correction in place; raises KeyError if absent."""
        for i, c in enumerate(self.corrections):
            if c.id == correction_id:
                updated = c.model_copy(update=kwargs)
                self.corrections[i] = updated
                self.ckm_revision += 1
                return updated
        raise KeyError(f"correction {correction_id!r} not found")

    def record_execution_result(self, entry: ProvenanceEntry) -> None:
        """Append a provenance entry to the curation history."""
        self.curation_history.append(entry)
        self.ckm_revision += 1

    # ------------------------------------------------------------------
    # Queries (never bump ckm_revision)
    # ------------------------------------------------------------------

    def get_column(self, name: str) -> ColumnDefinition | None:
        for col in self.columns:
            if col.name == name:
                return col
        return None

    def get_finding(self, finding_id: str) -> Finding | None:
        for f in self.findings:
            if f.id == finding_id:
                return f
        return None

    def prioritised_findings(self) -> list[Finding]:
        """Findings sorted by review priority, most important first.

        Priority is ``review_priority`` when set, otherwise derived from
        uncertainty as ``1.0 - issue_confidence``. Ties break by issue type
        alphabetically for deterministic ordering.
        """
        def _priority(f: Finding) -> float:
            if f.review_priority is not None:
                return f.review_priority
            return 1.0 - f.issue_confidence

        return sorted(
            self.findings,
            key=lambda f: (-_priority(f), f.issue_type),
        )
