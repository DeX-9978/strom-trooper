"""Run state shared by the curation agents (GUD-001).

The server keeps no database: this dict is persisted to
``data/runs/{run_id}/state.json`` after every transition.
"""
from __future__ import annotations

from typing import Any, TypedDict


class CurationState(TypedDict, total=False):
    run_id: str
    dataset_id: str
    dataset_name: str
    rules: str                       # the master curation rule for the session
    profile: dict[str, Any]          # DatasetProfile.model_dump()
    findings: dict[str, Any]         # Findings.model_dump()
    workflow: dict[str, Any]         # Workflow.model_dump()
    verification: dict[str, Any]     # VerificationResult.model_dump()
    replan_count: int
    status: str
    error: str
