"""Tests for the stormtrooper agent: script rendering, static checks, execution (REQ-005)."""
from unittest.mock import patch

import pandas as pd
import pytest

from app.agents import stormtrooper
from app.agents.schemas import Workflow, WorkflowStep
from app.services import run_state
from app.services.scripts import render_step_script


@pytest.fixture
def run_id(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield "rtest"
    get_settings.cache_clear()


def _step(**overrides):
    base = {
        "id": "s1",
        "order": 1,
        "operation": "trim_whitespace",
        "columns": ["name"],
        "params": {},
        "description": "Trim whitespace",
    }
    base.update(overrides)
    return WorkflowStep.model_validate(base)


# --- script rendering ------------------------------------------------------


def test_render_builtin_script_is_deterministic():
    step = _step()
    code = render_step_script(step.model_dump())
    assert "from app.ops.registry import apply_operation" in code
    assert 'apply_operation("trim_whitespace", df, params)' in code
    assert code == render_step_script(step.model_dump())


def test_render_builtin_script_coerces_params():
    step = _step(operation="filter_rows", columns=["name"], params={"column": "name"})
    code = render_step_script(step.model_dump())
    assert "'column': 'name'" in code


def test_render_builtin_script_uses_python_literals():
    """Params must be Python literals, not JSON (true/false/null are invalid)."""
    step = _step(
        operation="coerce_numeric",
        columns=["salary"],
        params={"errors": "coerce", "strip_currency": True},
    )
    code = render_step_script(step.model_dump())
    assert "True" in code
    assert "true" not in code
    compile(code, "<script>", "exec")


def test_render_custom_script_passthrough():
    step = _step(operation="custom_script", script="df_out = df.head(1)\n")
    assert render_step_script(step.model_dump()) == "df_out = df.head(1)\n"


def test_render_escapes_quotes_in_description():
    step = _step(description='Trim "messy" values')
    code = render_step_script(step.model_dump())
    assert '"""Curation step: Trim \'messy\' values"""' in code


# --- static checks ---------------------------------------------------------


def test_static_check_accepts_clean_script():
    assert stormtrooper.static_check("df_out = df.copy()\n") == []


def test_static_check_rejects_banned_import():
    errors = stormtrooper.static_check("import os\ndf_out = df\n")
    assert any("Banned import: os" in e for e in errors)


def test_static_check_rejects_dunder_import():
    errors = stormtrooper.static_check("m = __import__('os')\ndf_out = df\n")
    assert any("__import__" in e for e in errors)


def test_static_check_rejects_importlib():
    errors = stormtrooper.static_check(
        "import importlib\nm = importlib.import_module('os')\ndf_out = df\n"
    )
    assert any("importlib" in e for e in errors)


def test_static_check_requires_df_out():
    errors = stormtrooper.static_check("x = 1\n")
    assert any("must define df_out" in e for e in errors)


# --- execution -------------------------------------------------------------


def test_execute_runs_every_step(run_id):
    df = pd.DataFrame({"name": ["  a ", "b", "b"]})
    run_state.save_snapshot(run_id, "original", df)
    workflow = Workflow(run_id=run_id, steps=[
        _step(id="s1", order=1, operation="trim_whitespace", columns=["name"]),
        _step(id="s2", order=2, operation="drop_duplicates", columns=[]),
    ])

    def fake_run_script(frame, code, timeout=None):
        if "trim_whitespace" in code:
            out = frame.copy()
            out["name"] = out["name"].str.strip()
        else:
            out = frame.drop_duplicates()
        return out, {"ok": True, "rows_in": len(frame), "rows_out": len(out)}, None

    with patch("app.agents.stormtrooper.run_script", side_effect=fake_run_script):
        df_out, updated = stormtrooper.execute(run_id, workflow, {"columns": []})

    assert [s.status for s in updated.steps] == ["done", "done"]
    assert len(df_out) == 2
    assert list(df_out["name"]) == ["a", "b"]
    scripts = run_state.load_scripts(run_id)
    assert [s["step_id"] for s in scripts] == ["s1", "s2"]
    assert all(s["ok"] for s in scripts)
    assert run_state.load_snapshot(run_id, "current") is not None


def test_execute_can_start_from_current_snapshot(run_id):
    original = pd.DataFrame({"name": ["  a ", "b"]})
    curated = pd.DataFrame({"name": ["a"]})
    run_state.save_snapshot(run_id, "original", original)
    run_state.save_snapshot(run_id, "current", curated)
    workflow = Workflow(run_id=run_id, steps=[
        _step(id="s1", order=1, operation="trim_whitespace", columns=["name"]),
    ])
    seen = {}

    def fake_run_script(frame, code, timeout=None):
        seen["rows"] = len(frame)
        return frame.copy(), {"ok": True}, None

    with patch("app.agents.stormtrooper.run_script", side_effect=fake_run_script):
        df_out, updated = stormtrooper.execute(
            run_id, workflow, {"columns": []}, start_snapshot="current"
        )

    assert seen["rows"] == 1
    assert len(df_out) == 1
    assert updated.steps[0].status == "done"


def test_execute_stops_on_failing_step(run_id):
    df = pd.DataFrame({"name": ["a"]})
    run_state.save_snapshot(run_id, "original", df)
    workflow = Workflow(run_id=run_id, steps=[
        _step(id="s1", order=1),
        _step(id="s2", order=2, operation="drop_duplicates", columns=[]),
    ])

    with patch(
        "app.agents.stormtrooper.run_script",
        return_value=(None, {"ok": False, "error": "boom"}, None),
    ):
        _, updated = stormtrooper.execute(run_id, workflow, {"columns": []})

    assert updated.steps[0].status == "failed"
    assert updated.steps[0].error == "boom"
    assert updated.steps[1].status == "pending"
    scripts = run_state.load_scripts(run_id)
    assert len(scripts) == 1 and scripts[0]["ok"] is False


def test_execute_generates_missing_custom_script(run_id):
    df = pd.DataFrame({"name": ["a"]})
    run_state.save_snapshot(run_id, "original", df)
    workflow = Workflow(run_id=run_id, steps=[
        _step(
            id="s1",
            operation="custom_script",
            description="Use a custom script because the built-ins cannot do this.",
        ),
    ])

    generated = stormtrooper.GeneratedScript(code="df_out = df.copy()\n", explanation="copy")
    with patch("app.agents.stormtrooper.generate_script", return_value=generated), \
         patch(
             "app.agents.stormtrooper.run_script",
             return_value=(df.copy(), {"ok": True}, None),
         ):
        _, updated = stormtrooper.execute(run_id, workflow, {"columns": []})

    assert updated.steps[0].script == "df_out = df.copy()\n"
    assert updated.steps[0].status == "done"


def test_execute_fails_when_script_generation_fails(run_id):
    from app.core.llm import LLMError

    df = pd.DataFrame({"name": ["a"]})
    run_state.save_snapshot(run_id, "original", df)
    workflow = Workflow(run_id=run_id, steps=[
        _step(
            id="s1",
            operation="custom_script",
            description="Use a custom script because the built-ins cannot do this.",
        ),
    ])

    with patch("app.agents.stormtrooper.generate_script", side_effect=LLMError("nope")):
        _, updated = stormtrooper.execute(run_id, workflow, {"columns": []})

    assert updated.steps[0].status == "failed"
    assert "nope" in updated.steps[0].error
