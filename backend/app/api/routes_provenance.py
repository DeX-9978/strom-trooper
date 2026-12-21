"""v2 Phase 2, Task 12: provenance read + revert endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.core.config import get_settings
from app.curation.provenance import ProvenanceStore
from app.services import run_state

router = APIRouter(prefix="/api/runs", tags=["provenance"])


def _prov_store(run_id: str) -> ProvenanceStore:
    return ProvenanceStore(run_id=run_id, base_dir=get_settings().data_dir)


@router.get("/{run_id}/provenance")
def list_provenance(run_id: str) -> list[dict]:
    return [e.model_dump() for e in _prov_store(run_id).list()]


@router.post("/{run_id}/provenance/{entry_id}/revert")
def revert_provenance(run_id: str, entry_id: str) -> dict:
    store = _prov_store(run_id)
    try:
        entry = store.revert(entry_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Provenance entry not found: {entry_id}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    # Restore the actual working Parquet value for this cell.
    # `entry` is the inverse entry: its applied_value is the pre-correction
    # value being restored (its original_value is the value that was applied).
    df = run_state.load_snapshot(run_id, "current")
    if df is not None and entry.column in df.columns:
        mask = df["_rid"] == entry.record_id
        if mask.any():
            df.loc[mask, entry.column] = entry.applied_value
            run_state.save_snapshot(run_id, "current", df)
    return entry.model_dump()