"""Render workflow steps to sandbox scripts and execute them (REQ-018, REQ-023).

Every curation step - including trivial ones like deduplication - runs as a real
Python script inside the Docker sandbox. Built-in operations get a deterministic
template so the script text is stable and reviewable; only ``custom_script`` steps
carry LLM-authored code.
"""
from __future__ import annotations

import pprint
import shutil
import tempfile
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from app.ops.params import coerce_params
from app.services.sandbox import SandboxError, SandboxResult, execute_step

HEADER = '"""Curation step: {label}"""\n'


def render_step_script(step: dict[str, Any]) -> str:
    """Return the Python source that performs one workflow step."""
    operation = step.get("operation", "")
    label = step.get("description") or operation
    if operation == "custom_script":
        return (step.get("script") or "").strip() + "\n"

    params = coerce_params(operation, step.get("params") or {}, step.get("columns") or [])
    body = (
        HEADER.format(label=label.replace('"', "'"))
        + "from app.ops.registry import apply_operation\n\n"
        # pprint emits Python literals (True/False/None), unlike json.dumps.
        + f"params = {pprint.pformat(params, indent=4, sort_dicts=False, width=100)}\n\n"
        + f'df_out, stats = apply_operation("{operation}", df, params)\n'
    )
    return body


def run_script(
    df: pd.DataFrame,
    code: str,
    timeout: Optional[int] = None,
) -> tuple[Optional[pd.DataFrame], dict[str, Any], SandboxResult]:
    """Execute ``code`` against ``df`` in the sandbox.

    Returns ``(df_out, stats, result)``. ``df_out`` is ``None`` when the script
    failed; ``stats`` then carries an ``error`` key.
    """
    workdir = Path(tempfile.mkdtemp(prefix="sandbox_work_"))
    outdir = Path(tempfile.mkdtemp(prefix="sandbox_out_"))
    try:
        df.astype("string").to_parquet(workdir / "dataset.parquet", index=False)
        (workdir / "script.py").write_text(code, encoding="utf-8")
        try:
            result = execute_step(workdir, outdir, timeout=timeout)
        except SandboxError as exc:
            return None, {"ok": False, "error": str(exc)}, SandboxResult(ok=False, stderr=str(exc))
        if not result.ok:
            detail = (result.result or {}).get("stderr") or result.stderr or "sandbox execution failed"
            return None, {"ok": False, "error": detail}, result
        out_path = outdir / "df_out.parquet"
        if not out_path.exists():
            return None, {"ok": False, "error": "sandbox produced no output dataset"}, result
        df_out = pd.read_parquet(out_path).astype("string")
        return df_out, {"ok": True, **result.stats}, result
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(outdir, ignore_errors=True)


def run_validation(df: pd.DataFrame, code: str, timeout: Optional[int] = None) -> dict[str, Any]:
    """Run a read-only validation script (exploration / verification).

    The script must end with ``df_out = df`` so the runner postamble is satisfied;
    its findings are read from stdout.
    """
    df_out, stats, result = run_script(df, code, timeout=timeout)
    return {
        "ok": df_out is not None,
        "stdout": (result.stdout or "")[-4000:],
        "stderr": (result.stderr or "")[-2000:],
        "stats": stats,
    }
