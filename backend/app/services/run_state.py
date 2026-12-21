"""File-based run state store (REQ-024, CON-003).

The server keeps no database: per-run state lives in runs/{run_id}/state.json,
written atomically after every state transition. Snapshots are Parquet files.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from app.core.config import get_settings
from app.services.dataset import runs_root


def run_dir(run_id: str) -> Path:
    d = runs_root() / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_path(run_id: str) -> Path:
    return run_dir(run_id) / "state.json"


def _read_text(path: Path) -> str:
    """Read a file, retrying briefly.

    On Windows a concurrent ``os.replace`` can make an in-flight read fail with
    PermissionError, so retry instead of surfacing a spurious error.
    """
    for attempt in range(20):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.02)
    raise AssertionError("unreachable")


def load_state(run_id: str) -> Optional[dict[str, Any]]:
    p = state_path(run_id)
    if not p.exists():
        return None
    try:
        return json.loads(_read_text(p))
    except json.JSONDecodeError:
        return None


def _atomic_replace(tmp_name: str, target: Path) -> None:
    """os.replace with retries.

    On Windows a concurrent reader holding the destination open makes
    os.replace fail with PermissionError, so retry briefly before giving up.
    """
    for attempt in range(20):
        try:
            os.replace(tmp_name, target)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.02)


def save_state(run_id: str, state: dict[str, Any]) -> None:
    """Atomic write: temp file + os.replace (REQ-024)."""
    p = state_path(run_id)
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, default=str, indent=2)
        _atomic_replace(tmp_name, p)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def save_snapshot(run_id: str, step_id: str, df: pd.DataFrame) -> Path:
    """Persist a dataset snapshot as Parquet with string dtype preserved (REQ-023)."""
    path = run_dir(run_id) / f"snapshot_{step_id}.parquet"
    out = df.copy()
    for col in out.columns:
        out[col] = out[col].astype("string")
    out.to_parquet(path, index=False)
    return path


def load_snapshot(run_id: str, step_id: str) -> Optional[pd.DataFrame]:
    path = run_dir(run_id) / f"snapshot_{step_id}.parquet"
    if not path.exists():
        return None
    df = pd.read_parquet(path)
    for col in df.columns:
        df[col] = df[col].astype("string")
    return df


def original_snapshot(run_id: str) -> Optional[pd.DataFrame]:
    return load_snapshot(run_id, "original")


def final_snapshot(run_id: str) -> Optional[pd.DataFrame]:
    state = load_state(run_id)
    if not state:
        return None
    return load_snapshot(run_id, "current")


# --- Artefacts produced by the agents -------------------------------------


def _read_json(path: Path) -> Optional[Any]:
    if not path.exists():
        return None
    try:
        return json.loads(_read_text(path))
    except json.JSONDecodeError:
        return None


def _write_json(path: Path, payload: Any) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, default=str, indent=2)
        _atomic_replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def findings_path(run_id: str) -> Path:
    return run_dir(run_id) / "findings.json"


def load_findings(run_id: str) -> Optional[dict[str, Any]]:
    return _read_json(findings_path(run_id))


def save_findings(run_id: str, payload: dict[str, Any]) -> None:
    _write_json(findings_path(run_id), payload)


def workflow_path(run_id: str) -> Path:
    return run_dir(run_id) / "workflow.json"


def load_workflow(run_id: str) -> Optional[dict[str, Any]]:
    return _read_json(workflow_path(run_id))


def save_workflow(run_id: str, payload: dict[str, Any]) -> None:
    _write_json(workflow_path(run_id), payload)


def scripts_path(run_id: str) -> Path:
    return run_dir(run_id) / "scripts.json"


def load_scripts(run_id: str) -> list[dict[str, Any]]:
    return _read_json(scripts_path(run_id)) or []


def append_script(run_id: str, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Append one executed-script record and return the full list."""
    entries = load_scripts(run_id)
    entries.append(entry)
    _write_json(scripts_path(run_id), entries)
    return entries


def verification_path(run_id: str) -> Path:
    return run_dir(run_id) / "verification.json"


def load_verification(run_id: str) -> Optional[dict[str, Any]]:
    return _read_json(verification_path(run_id))


def save_verification(run_id: str, payload: dict[str, Any]) -> None:
    _write_json(verification_path(run_id), payload)
