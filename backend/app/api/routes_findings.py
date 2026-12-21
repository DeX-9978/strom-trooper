"""Findings routes: the interactive curation review surface (v2 Phase 2, Tasks 9-10).

The v2 curation findings live in a per-run ``FindingStore`` (findings.json),
distinct from the v1 pipeline findings in state.json. These routes expose the
correction lifecycle: accept / reject / modify / defer / mark-intentional, plus
a before/after preview computed against the current working Parquet.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.curation.findings import Correction
from app.curation.store import FindingStore
from app.services import run_state

router = APIRouter(prefix="/api/runs", tags=["findings"])

PREVIEW_SAMPLE_LIMIT = 20


class PreviewRow(BaseModel):
    record_id: str
    column: str
    original_value: Optional[str] = None
    proposed_value: Optional[str] = None


class CorrectionPreview(BaseModel):
    finding_id: str
    correction_id: str
    affected_count: int
    changed_count: int
    sample_rows: list[PreviewRow] = Field(default_factory=list)
    reversible: bool = True


def _store(run_id: str) -> FindingStore:
    return FindingStore(run_id=run_id, base_dir=get_settings().data_dir)


def _finding_or_404(store: FindingStore, finding_id: str):
    finding = store.get(finding_id)
    if finding is None:
        raise HTTPException(status_code=404, detail="Finding not found")
    return finding


def _correction_or_404(finding, correction_id: str) -> Correction:
    for c in finding.proposed_corrections:
        if c.id == correction_id:
            return c
    raise HTTPException(status_code=404, detail="Correction not found")


def _run_state_or_404(run_id: str) -> dict[str, Any]:
    state = run_state.load_state(run_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Run not found or expired")
    return state


@router.get("/{run_id}/curation-findings")
def list_findings(
    run_id: str,
    order: Literal["confidence"] = Query(default="confidence"),
):
    """List v2 curation findings, highest review priority first.

    Priority is the explicit ``review_priority`` score when set, otherwise
    derived from issue confidence (``1 - issue_confidence``); ties break by
    ``issue_type`` alphabetically. Matches ``ckm.prioritised_findings()``.
    """
    store = _store(run_id)
    findings = store.list()
    findings.sort(key=lambda f: (
        -(f.review_priority if f.review_priority is not None else 1.0 - f.issue_confidence),
        f.issue_type,
    ))
    return [f.model_dump() for f in findings]


@router.get("/{run_id}/curation-findings/{finding_id}")
def get_finding(run_id: str, finding_id: str):
    return _finding_or_404(_store(run_id), finding_id).model_dump()


@router.post("/{run_id}/curation-findings/{finding_id}/corrections/{correction_id}/accept")
def accept_correction(run_id: str, finding_id: str, correction_id: str):
    store = _store(run_id)
    finding = _finding_or_404(store, finding_id)
    _correction_or_404(finding, correction_id)
    updated = store.accept_correction(finding_id, correction_id)
    store.persist()
    return updated.model_dump()


@router.post("/{run_id}/curation-findings/{finding_id}/corrections/{correction_id}/reject")
def reject_correction(run_id: str, finding_id: str, correction_id: str):
    store = _store(run_id)
    finding = _finding_or_404(store, finding_id)
    _correction_or_404(finding, correction_id)
    updated = store.reject_correction(finding_id, correction_id)
    store.persist()
    return updated.model_dump()


@router.put("/{run_id}/curation-findings/{finding_id}/corrections/{correction_id}")
def modify_correction(
    run_id: str, finding_id: str, correction_id: str, correction: Correction
):
    """Replace a correction with a caller-supplied full Correction."""
    store = _store(run_id)
    finding = _finding_or_404(store, finding_id)
    _correction_or_404(finding, correction_id)
    if correction.finding_id != finding_id:
        raise HTTPException(
            status_code=422, detail="correction.finding_id must match the URL finding_id"
        )
    updated = store.modify_correction(finding_id, correction_id, correction)
    store.persist()
    return updated.model_dump()


@router.post("/{run_id}/curation-findings/{finding_id}/defer")
def defer_finding(run_id: str, finding_id: str):
    store = _store(run_id)
    _finding_or_404(store, finding_id)
    updated = store.defer(finding_id)
    store.persist()
    return updated.model_dump()


@router.post("/{run_id}/curation-findings/{finding_id}/mark-intentional")
def mark_intentional(run_id: str, finding_id: str):
    store = _store(run_id)
    _finding_or_404(store, finding_id)
    updated = store.mark_intentional(finding_id)
    store.persist()
    return updated.model_dump()


@router.get(
    "/{run_id}/curation-findings/{finding_id}/corrections/{correction_id}/preview"
)
def preview_correction(run_id: str, finding_id: str, correction_id: str):
    """Before/after preview of a mapping correction against the working data."""
    store = _store(run_id)
    finding = _finding_or_404(store, finding_id)
    correction = _correction_or_404(finding, correction_id)

    df = run_state.load_snapshot(run_id, "current")
    if df is None:
        raise HTTPException(status_code=404, detail="No working dataset for this run")
    column = finding.column
    if column not in df.columns:
        raise HTTPException(status_code=409, detail=f"Column '{column}' not in dataset")

    mapping = correction.mapping or {}
    series = df[column]
    sample_rows: list[PreviewRow] = []
    affected = 0
    for original, replacement in mapping.items():
        mask = series.fillna("§NA§").astype(str) == str(original)
        affected += int(mask.sum())
        for rid, before in zip(df.loc[mask, "_rid"], series[mask]):
            if len(sample_rows) < PREVIEW_SAMPLE_LIMIT:
                sample_rows.append(PreviewRow(
                    record_id=str(rid),
                    column=column,
                    original_value=None if pd.isna(before) else str(before),
                    proposed_value=replacement,
                ))

    return CorrectionPreview(
        finding_id=finding_id,
        correction_id=correction_id,
        affected_count=affected,
        changed_count=affected,
        sample_rows=sample_rows,
        reversible=True,
    ).model_dump()
