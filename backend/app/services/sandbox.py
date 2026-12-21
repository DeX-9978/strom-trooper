"""Docker sandbox runner (TASK-019, TASK-031, SEC-001, SEC-002, SEC-006).

The API runs on the host and invokes the Docker CLI directly; no Docker socket is
mounted into any container and no container receives host-level privileges.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Optional

import pandas as pd
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger("sandbox")

RUNNER_SCRIPT = Path(__file__).resolve().parent.parent.parent.parent / "sandbox" / "runner.py"
# The ops package is baked into the image, but mounting it read-only keeps the
# container in step with the source tree so an ops edit never needs a rebuild.
OPS_DIR = Path(__file__).resolve().parent.parent / "ops"


class SandboxError(RuntimeError):
    """Typed sandbox failure with actionable detail."""


class SandboxResult(BaseModel):
    ok: bool
    stdout: str = ""
    stderr: str = ""
    result: Any = None
    stats: dict[str, Any] = Field(default_factory=dict)
    df_out_path: Optional[str] = None


def docker_available() -> bool:
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True, timeout=15,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _base_docker_args(workdir: Path, outdir: Path) -> list[str]:
    settings = get_settings()
    return [
        "docker", "run", "--rm",
        "--network", "none",                      # SEC-001: no network
        "--read-only",                            # read-only root filesystem
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",  # writable /tmp for pyarrow temp files
        "--user", "1000:1000",                    # non-root
        "--memory", settings.sandbox_memory_limit,
        "--cpus", str(settings.sandbox_cpus),
        "-v", f"{workdir}:/work:ro",              # read-only dataset mount (REQ-023)
        "-v", f"{outdir}:/out",
        "-v", f"{OPS_DIR}:/app/app/ops:ro",       # keep ops in step with the source tree
        settings.sandbox_image,
    ]


def run_snippet(code: str, timeout: Optional[int] = None) -> SandboxResult:
    """Execute a trivial snippet in the sandbox (health ping / simple tests)."""
    settings = get_settings()
    timeout = timeout or settings.sandbox_timeout_seconds
    with tempfile.TemporaryDirectory(prefix="sandbox_ping_") as tmp:
        workdir = Path(tmp) / "work"
        outdir = Path(tmp) / "out"
        workdir.mkdir()
        outdir.mkdir()
        (workdir / "script.py").write_text(code, encoding="utf-8")
        cmd = _base_docker_args(workdir, outdir)
        return _run_docker(cmd, outdir, timeout)


def execute_step(workdir: Path, outdir: Path, timeout: Optional[int] = None) -> SandboxResult:
    """Execute a dataset step: workdir holds dataset.parquet (+ script.py for custom
    steps); outdir receives df_out.parquet + result.json (TASK-031, REQ-023)."""
    settings = get_settings()
    timeout = timeout or settings.sandbox_timeout_seconds
    cmd = _base_docker_args(workdir, outdir)
    return _run_docker(cmd, outdir, timeout)


def _run_docker(cmd: list[str], outdir: Path, timeout: int) -> SandboxResult:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SandboxError(
            f"Sandbox execution exceeded {timeout}s (SANDBOX_TIMEOUT_SECONDS). "
            "Increase the timeout or simplify the step."
        )
    except OSError as exc:
        raise SandboxError(
            "Docker is unreachable. Start Docker Desktop and verify with `docker info`. "
            f"Detail: {exc}"
        )
    if proc.returncode == 125 and "No such image" in (proc.stderr or ""):
        raise SandboxError(
            f"Sandbox image not found. Build it from the repo root with: "
            f"docker build -t {get_settings().sandbox_image} -f sandbox/Dockerfile ."
        )
    result_path = outdir / "result.json"
    result: Any = None
    if result_path.exists():
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            result = None
    ok = proc.returncode == 0 and result is not None and result.get("error") is None
    return SandboxResult(
        ok=ok,
        stdout=proc.stdout or (result or {}).get("stdout", ""),
        stderr=proc.stderr or (result or {}).get("stderr", ""),
        result=result,
        stats=(result or {}).get("stats", {}),
        df_out_path=str(outdir / "df_out.parquet") if (outdir / "df_out.parquet").exists() else None,
    )
