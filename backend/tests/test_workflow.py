"""Tests for the shared agent schemas and workflow validation (REQ-002, REQ-003)."""
import pytest

from app.agents.schemas import (
    Finding,
    Findings,
    Workflow,
    WorkflowStep,
    operation_names,
    validate_workflow,
)


def _step(**overrides):
    base = {
        "id": "s1",
        "order": 1,
        "operation": "trim_whitespace",
        "columns": ["name"],
        "params": {},
        "description": "Trim stray whitespace",
    }
    base.update(overrides)
    return base


def _workflow(*steps):
    return {"run_id": "r1", "version": 1, "steps": list(steps)}


def test_valid_workflow_has_no_errors():
    wf = _workflow(
        _step(),
        _step(id="s2", order=2, operation="drop_duplicates", columns=[]),
    )
    assert validate_workflow(wf, dataset_columns=["name"]) == []


def test_empty_workflow_rejected():
    assert validate_workflow(_workflow()) == ["Workflow has no steps."]


def test_duplicate_orders_rejected():
    wf = _workflow(_step(), _step(id="s2", order=1))
    errors = validate_workflow(wf)
    assert any("Duplicate step orders" in e for e in errors)


def test_non_contiguous_orders_rejected():
    wf = _workflow(_step(order=1), _step(id="s2", order=3))
    errors = validate_workflow(wf)
    assert any("contiguous" in e for e in errors)


def test_duplicate_ids_rejected():
    wf = _workflow(_step(order=1), _step(order=2))
    errors = validate_workflow(wf)
    assert any("Duplicate step id" in e for e in errors)


def test_unknown_column_rejected():
    wf = _workflow(_step(columns=["nope"]))
    errors = validate_workflow(wf, dataset_columns=["name"])
    assert any("unknown column 'nope'" in e for e in errors)


def test_unknown_operation_rejected():
    with pytest.raises(Exception):
        Workflow.model_validate(_workflow(_step(operation="not_an_op")))


def test_custom_script_requires_code():
    wf = _workflow(_step(operation="custom_script", script="  "))
    errors = validate_workflow(wf)
    assert any("has no script" in e for e in errors)


def test_custom_script_requires_justification():
    wf = _workflow(_step(
        operation="custom_script",
        script="df_out = df\n",
        description="clean it",
    ))
    errors = validate_workflow(wf)
    assert any("justification" in e for e in errors)


def test_custom_script_with_justification_passes():
    wf = _workflow(_step(
        operation="custom_script",
        script="df_out = df\n",
        description="Use a custom script because no built-in op handles this case.",
    ))
    assert validate_workflow(wf) == []


def test_high_severity_finding_must_be_addressed():
    findings = [
        Finding(id="f1", category="nulls", severity="high", description="nulls in name"),
    ]
    wf = _workflow(_step(addresses=[]))
    errors = validate_workflow(wf, findings=findings)
    assert any("'f1' (high) is not addressed" in e for e in errors)


def test_low_severity_finding_may_be_skipped():
    findings = [
        Finding(id="f1", category="format", severity="low", description="cosmetic"),
    ]
    wf = _workflow(_step(addresses=[]))
    assert validate_workflow(wf, findings=findings) == []


def test_non_actionable_finding_needs_no_coverage():
    findings = [
        Finding(
            id="f1",
            category="rule",
            severity="high",
            description="rule constrains a column the dataset lacks",
            actionable=False,
        ),
    ]
    wf = _workflow(_step(addresses=[]))
    assert validate_workflow(wf, findings=findings) == []


def test_addressed_finding_satisfies_coverage():
    findings = [
        Finding(id="f1", category="nulls", severity="high", description="nulls in name"),
    ]
    wf = _workflow(_step(addresses=["f1"]))
    assert validate_workflow(wf, findings=findings) == []


def test_unknown_finding_reference_rejected():
    findings = [
        Finding(id="f1", category="nulls", severity="high", description="nulls in name"),
    ]
    wf = _workflow(_step(addresses=["f1", "ghost"]))
    errors = validate_workflow(wf, findings=findings)
    assert any("unknown finding 'ghost'" in e for e in errors)


def test_operation_names_matches_registry():
    names = operation_names()
    assert "drop_duplicates" in names
    assert "custom_script" in names
    assert names == sorted(names)


# --- param validation ------------------------------------------------------


def test_missing_required_param_rejected():
    wf = _workflow(_step(operation="flag_suspicious_values", columns=["name"], params={}))
    errors = validate_workflow(wf, dataset_columns=["name"])
    assert any("requires param 'patterns'" in e for e in errors)


def test_null_inside_list_param_rejected():
    wf = _workflow(
        _step(
            operation="flag_suspicious_values",
            columns=["name"],
            params={"column": "name", "patterns": [None]},
        )
    )
    errors = validate_workflow(wf, dataset_columns=["name"])
    assert any("must not contain null values" in e for e in errors)


def test_enum_param_outside_options_rejected():
    wf = _workflow(
        _step(
            operation="coerce_numeric",
            columns=["salary"],
            params={"errors": "explode"},
        )
    )
    errors = validate_workflow(wf, dataset_columns=["salary"])
    assert any("must be one of" in e for e in errors)


def test_boolean_param_must_be_bool():
    wf = _workflow(
        _step(
            operation="coerce_numeric",
            columns=["salary"],
            params={"strip_currency": "yes"},
        )
    )
    errors = validate_workflow(wf, dataset_columns=["salary"])
    assert any("must be a boolean" in e for e in errors)


def test_unknown_param_rejected():
    wf = _workflow(_step(params={"nonsense": 1}))
    errors = validate_workflow(wf, dataset_columns=["name"])
    assert any("has no param 'nonsense'" in e for e in errors)


def test_valid_params_accepted():
    wf = _workflow(
        _step(
            operation="coerce_numeric",
            columns=["salary"],
            params={"errors": "coerce", "strip_currency": True},
        )
    )
    assert validate_workflow(wf, dataset_columns=["salary"]) == []


def test_findings_roundtrip():
    payload = {
        "run_id": "r1",
        "summary": "two issues",
        "findings": [
            {"id": "f1", "category": "duplicates", "severity": "high",
             "description": "duplicate rows", "columns": []},
        ],
    }
    findings = Findings.model_validate(payload)
    assert findings.findings[0].severity == "high"
    assert Findings.model_validate(findings.model_dump()) == findings


def test_workflow_step_defaults():
    step = WorkflowStep.model_validate(_step())
    assert step.status == "pending"
    assert step.addresses == []
    assert step.script is None
