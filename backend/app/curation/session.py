"""CurationSession — shared container separating execution from verification
state (v2 Phase 1, Task 5).

``execution_status`` tracks whether the pipeline ran; ``verification_status``
tracks what the verification agent concluded. They are structurally
independent: a session can be ``execution_status="completed"`` and
``verification_status="partially_verified"`` at the same time.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from app.curation.findings import Finding

ExecutionStatus = Literal["pending", "running", "completed", "failed"]
VerificationStatus = Literal["pass", "fail", "warn", "not_verified", "partially_verified"]


def _has_open_findings(findings: list[Finding]) -> bool:
    return any(f.status in ("open", "deferred") for f in findings)


class CurationSession(BaseModel):
    session_id: str
    dataset_id: str
    dataset_entity: str
    execution_status: ExecutionStatus = "pending"
    verification_status: Optional[VerificationStatus] = None
    findings: list[Finding] = Field(default_factory=list)
    run_id: Optional[str] = None

    @model_validator(mode="after")
    def _check_verification_consistency(self) -> "CurationSession":
        if self.verification_status == "pass" and _has_open_findings(self.findings):
            raise ValueError(
                "verification_status cannot be 'pass' while findings are open or deferred"
            )
        return self

    def update_execution(self, status: ExecutionStatus) -> None:
        self.execution_status = status

    def update_verification(self, status: VerificationStatus) -> None:
        if status == "pass" and _has_open_findings(self.findings):
            raise ValueError(
                "verification_status cannot be 'pass' while findings are open or deferred"
            )
        self.verification_status = status
