"""Log routes: filtered JSON lines + download (TASK-048)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse

from app.services.run_logger import read_run_log

router = APIRouter(prefix="/api/logs", tags=["logs"])


@router.get("/{run_id}")
def get_logs(run_id: str, agent: str | None = None, level: str | None = None,
             action: str | None = None, tail: int = 1000):
    events = read_run_log(run_id, tail=tail)
    if agent:
        events = [e for e in events if e.get("agent") == agent]
    if level:
        events = [e for e in events if e.get("level") == level]
    if action:
        events = [e for e in events if e.get("action") == action]
    return {"run_id": run_id, "count": len(events), "events": events}


@router.get("/{run_id}/download")
def download_logs(run_id: str):
    from app.core.config import get_settings

    path = Path(get_settings().log_dir) / f"run_{run_id}.log"
    if not path.exists():
        raise HTTPException(status_code=404, detail="No log file for this run")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/plain")
