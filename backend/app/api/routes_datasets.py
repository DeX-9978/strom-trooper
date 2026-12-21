"""Dataset routes: upload, profile, preview (TASK-045)."""
from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.core.config import get_settings
from app.services.dataset import (
    ALLOWED_EXTENSIONS,
    DatasetNotFoundError,
    EmptyDatasetError,
    UnsupportedFormatError,
    load_dataset,
    save_dataset,
)
from app.services.profiler import profile

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


@router.post("/upload")
async def upload_dataset(file: UploadFile = File(...)):
    settings = get_settings()
    ext = "." + (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}")
    content = await file.read()
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.max_upload_mb} MB limit")
    try:
        dataset_id, df, _fmt = save_dataset(file.filename, content)
    except UnsupportedFormatError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except EmptyDatasetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not parse dataset: {exc}") from exc
    prof = profile(df)
    return {
        "dataset_id": dataset_id,
        "filename": file.filename,
        "rows": len(df),
        "columns": [c.name for c in prof.columns],
        "profile": prof.model_dump(),
    }


@router.get("/{dataset_id}/profile")
def get_profile(dataset_id: str):
    df = _load(dataset_id)
    return profile(df).model_dump()


@router.get("/{dataset_id}/preview")
def preview(dataset_id: str, page: int = 1, page_size: int = 15):
    df = _load(dataset_id)
    page = max(1, page)
    page_size = min(max(1, page_size), 200)
    start = (page - 1) * page_size
    chunk = df.iloc[start:start + page_size]
    return {
        "page": page,
        "page_size": page_size,
        "total_rows": len(df),
        "columns": list(df.columns),
        "rows": chunk.fillna("").values.tolist(),
    }


def _load(dataset_id: str):
    try:
        return load_dataset(dataset_id)
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Dataset not found") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not parse dataset: {exc}") from exc
