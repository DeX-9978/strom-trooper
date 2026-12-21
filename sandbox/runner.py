"""Sandbox runner: executes inside the locked-down container (SEC-001/002).

Reads /work/dataset.parquet (+ optional /work/script.py), writes
/out/df_out.parquet and /out/result.json. No network, read-only fs,
non-root user.
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

import pandas as pd

# Built-in ops are baked into the image at /app/app/ops so scripts can
# `from app.ops.registry import apply_operation`.
sys.path.insert(0, "/app")

WORK = Path("/work")
OUT = Path("/out")

PREAMBLE = """\
import pandas as pd
import numpy as np
df = pd.read_parquet('/work/dataset.parquet')
df = df.astype('string')
df = df.where(df.notna(), None)
"""

POSTAMBLE = """\
assert df_out is not None, 'df_out was not defined'
assert isinstance(df_out, pd.DataFrame), 'df_out must be a DataFrame'
assert len(df_out) <= len(df), 'df_out has more rows than the input'
"""


def main() -> int:
    result = {"ok": False, "stats": {}, "stdout": "", "stderr": ""}
    script_path = WORK / "script.py"
    code = script_path.read_text(encoding="utf-8-sig") if script_path.exists() else ""
    snippet_mode = not (WORK / "dataset.parquet").exists()
    try:
        import io
        import contextlib

        stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
        namespace: dict = {}
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            if snippet_mode:
                exec(compile(code, "<script>", "exec"), namespace)
            else:
                df = pd.read_parquet(WORK / "dataset.parquet").astype("string")
                df = df.where(df.notna(), None)
                exec(compile(PREAMBLE, "<preamble>", "exec"), namespace)
                if code.strip():
                    exec(compile(code, "<script>", "exec"), namespace)
                exec(compile(POSTAMBLE, "<postamble>", "exec"), namespace)

        if snippet_mode:
            result.update(
                ok=True,
                stdout=stdout_buf.getvalue()[-4000:],
                stderr=stderr_buf.getvalue()[-4000:],
            )
        else:
            df_out = namespace["df_out"].astype("string")
            df_out.to_parquet(OUT / "df_out.parquet", index=False)
            script_stats = namespace.get("stats")
            extra = {k: v for k, v in script_stats.items() if k != "columns_dropped"} \
                if isinstance(script_stats, dict) else {}
            result.update(
                ok=True,
                stats={
                    **extra,
                    "rows_in": len(df),
                    "rows_out": len(df_out),
                    "columns_dropped": sorted(set(df.columns) - set(df_out.columns)),
                },
                stdout=stdout_buf.getvalue()[-4000:],
                stderr=stderr_buf.getvalue()[-4000:],
            )
    except Exception as exc:  # noqa: BLE001
        result["stderr"] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-3000:]}"
        result["stdout"] = result.get("stdout", "")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
