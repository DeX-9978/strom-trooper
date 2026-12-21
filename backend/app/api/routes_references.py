"""Reference vocabulary routes (v2 Phase 3, Task 19)."""
from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from app.curation.reference_store import ReferenceStore
from app.core.config import get_settings

router = APIRouter(prefix="/api/references", tags=["references"])


def _store() -> ReferenceStore:
    return ReferenceStore(base_dir=get_settings().data_dir)


@router.post("")
async def upload_reference(name: str = Form(...), file: UploadFile = File(...)):
    import os
    import tempfile
    from pathlib import Path

    suffix = Path(file.filename or "reference.csv").suffix or ".csv"
    fd, tmp_name = tempfile.mkstemp(suffix=suffix)
    try:
        content = await file.read()
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        vocab = _store().upload(name, tmp_name)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return vocab.model_dump()


@router.post("/{vocab_id}/bind")
def bind_reference(vocab_id: str, column: str):
    try:
        _store().bind(vocab_id, column)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Vocabulary not found") from exc
    vocab = _store().load(vocab_id)
    if vocab is None:
        raise HTTPException(status_code=404, detail="Vocabulary not found")
    return vocab.model_dump()


@router.get("")
def list_references():
    return [v.model_dump() for v in _store().list()]


@router.get("/{vocab_id}/lookup")
def lookup_reference(vocab_id: str, value: str):
    return _store().lookup(vocab_id, value).model_dump()
