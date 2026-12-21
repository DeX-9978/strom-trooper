"""Sandbox tests: mocked subprocess by default, real Docker behind a marker (TASK-055)."""
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from app.services.sandbox import SandboxResult, docker_available


def test_docker_available_returns_bool():
    assert isinstance(docker_available(), bool)


def test_sandbox_result_model():
    r = SandboxResult(ok=True, stats={"rows_in": 2, "rows_out": 2}, stdout="ok", stderr="")
    assert r.ok and r.stats["rows_out"] == 2


@pytest.mark.docker
def test_sandbox_ping_real():
    if not docker_available():
        pytest.skip("Docker not available")
    from app.services.sandbox import run_snippet

    result = run_snippet("print('ping')")
    assert result.ok
    assert "ping" in result.stdout


@pytest.mark.docker
def test_sandbox_executes_step_real(tmp_path):
    if not docker_available():
        pytest.skip("Docker not available")
    from app.services.sandbox import execute_step

    workdir = tmp_path / "work"
    outdir = tmp_path / "out"
    workdir.mkdir()
    outdir.mkdir()
    df = pd.DataFrame({"a": ["1", " 2 "]})
    df.astype("string").fillna("").to_parquet(workdir / "dataset.parquet")
    (workdir / "script.py").write_text("df_out = df.copy()\n", encoding="utf-8")
    result = execute_step(workdir, outdir)
    assert result.ok
    df_out = pd.read_parquet(outdir / "df_out.parquet")
    assert list(df_out.columns) == ["a"]
    assert len(df_out) == 2