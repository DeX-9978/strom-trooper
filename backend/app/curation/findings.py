"""Curation Finding/Correction models (v2 Phase 1, Task 4).

These are the v2 curation-domain models, distinct from the v1 pipeline
``app.agents.schemas.Finding``. ``issue_confidence`` is the confidence that
the problem is real; ``correction_confidence`` on each ``Correction`` is
independent — the confidence that this particular remedy is appropriate.
"""
from __future__ import annotations

from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

CorrectionStatus = Literal["pending_review", "accepted", "rejected", "modified", "applied", "reverted"]
FindingStatus = Literal["open", "accepted", "rejected", "deferred", "intentional", "applied"]
IssueType = Literal[
    "inconsistent_values", "invalid_vocabulary_value", "non_canonical_value",
    "missing_value", "format_violation", "outlier", "duplicate",
    "cross_column_violation", "other",
]


class Observation(BaseModel):
    value: Optional[str] = None
    count: int


class Correction(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    finding_id: str
    action: str
    mapping: Optional[dict[str, str]] = None
    reasoning: str
    correction_confidence: float
    affected_record_ids: list[str] = Field(default_factory=list)
    status: CorrectionStatus = "pending_review"


class Finding(BaseModel):
    id: str
    column: str
    issue_type: IssueType
    observations: list[Observation] = Field(default_factory=list)
    evidence: str = ""
    issue_confidence: float
    review_priority: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Explicit review-priority score (v2 Phase 3, Task 24); "
        "falls back to 1 - issue_confidence when absent.",
    )
    status: FindingStatus = "open"
    proposed_corrections: list[Correction] = Field(default_factory=list)
