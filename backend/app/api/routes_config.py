"""Config + health routes (TASK-044)."""
from __future__ import annotations

from fastapi import APIRouter

from app.core.config import get_settings
from app.ops.registry import all_param_schemas
from app.services.sandbox import docker_available

router = APIRouter(prefix="/api", tags=["config"])


@router.get("/config")
def get_config():
    s = get_settings()
    return {
        "data_ttl_hours": s.data_ttl_hours,
        "max_upload_mb": s.max_upload_mb,
        "data_redaction": s.data_redaction,
        "llm_configured": bool(s.llm_api_key),
        "llm_model": s.llm_model,
        "sandbox_image": s.sandbox_image,
        "operations": all_param_schemas(),
    }


@router.get("/health")
def health():
    s = get_settings()
    return {
        "status": "ok",
        "sandbox_image": s.sandbox_image,
        "llm_configured": bool(s.llm_api_key),
        "docker_available": docker_available(),
    }


@router.get("/health/sandbox")
def health_sandbox():
    from app.services.sandbox import run_snippet

    try:
        result = run_snippet("import pandas as pd; print('ok')")
        return {"status": "ok" if result.ok else "error", "stdout": result.stdout}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "detail": str(exc)}
