"""Tests for the run logger, verification checks, recipes, and the API (TASK-055)."""
import asyncio
import io
import json
import time
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.agents.schemas import Finding, Findings, Workflow, WorkflowStep
from app.agents.verification import deterministic_checks
from app.core.llm import LLMError
from app.main import create_app
from app.services.event_bus import LogEvent, bus
from app.services.run_logger import RunLogger, read_run_log


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def _workflow(*steps):
    return Workflow(run_id="r1", steps=[WorkflowStep.model_validate(s) for s in steps])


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
    return base


def _wait_for(client, run_id, statuses, timeout=5.0):
    deadline = time.time() + timeout
    state = {}
    while time.time() < deadline:
        state = client.get(f"/api/runs/{run_id}").json()
        if state.get("status") in statuses:
            return state
        time.sleep(0.05)
    return state


def _wait_settled(client, run_id, timeout=90.0):
    """Wait until the background stage task has finished and the state is stable.

    ``approved`` is both the transient status set by ``POST /plan/approve`` and
    the settled status after a re-plan, so polling status alone is ambiguous.
    """
    from app.api import routes_runs

    deadline = time.time() + timeout
    state = {}
    while time.time() < deadline:
        state = client.get(f"/api/runs/{run_id}").json()
        task = routes_runs._tasks.get(run_id)
        if (task is None or task.done()) and state.get("status") in (
            "planned", "approved", "done", "failed", "cancelled",
        ):
            return state
        time.sleep(0.05)
    return state


def _approve(client, run_id, attempts=40):
    """Approve, retrying while the previous background stage is still winding down."""
    response = None
    for _ in range(attempts):
        response = client.post(f"/api/runs/{run_id}/plan/approve")
        if response.status_code == 200:
            return response
        time.sleep(0.1)
    return response


def _start_run(client, findings, workflow, rules="Trim names."):
    files = {"file": ("t.csv", io.BytesIO(b"name,city\n  a ,NYC\nb,LA\nb,LA\n"), "text/csv")}
    ds = client.post("/api/datasets/upload", files=files).json()
    with patch("app.agents.exploration.explore", return_value=findings), \
         patch("app.agents.planner.plan", return_value=workflow):
        r = client.post("/api/runs", json={
            "dataset_id": ds["dataset_id"], "rules_text": rules,
        })
        assert r.status_code == 200
        run_id = r.json()["run_id"]
        state = _wait_for(client, run_id, ("planned", "failed"))
    return run_id, state


# --- run logger ------------------------------------------------------------


def test_run_logger_writes_json_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        async def scenario():
            logger = RunLogger("rtest")
            await logger.start()
            bus.publish_sync(LogEvent(run_id="rtest", agent="exploration", action="start", detail={"k": 1}))
            await asyncio.sleep(0.05)
            await logger.stop()

        asyncio.run(scenario())
        events = read_run_log("rtest", tail=10)
        assert events, "expected at least one logged event"
        assert events[0]["agent"] == "exploration"
        assert events[0]["detail"] == {"k": 1}
    finally:
        get_settings.cache_clear()


# --- verification checks ---------------------------------------------------


def test_verification_llm_error_gives_not_verified(monkeypatch):
    """An LLM outage must surface as not_verified, never as a silent pass."""
    from app.agents.schemas import Findings
    from app.agents.verification import verify

    monkeypatch.setattr(
        "app.agents.verification.complete_text",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("LLM down")),
    )
    findings = Findings(run_id="r1", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    df = pd.DataFrame({"name": ["a", "b"]})
    report = verify("r1", findings, _workflow(_step()), df, df.copy())

    assert report.overall != "pass"
    assert report.overall in ("not_verified", "partially_verified", "warn", "fail")
    assert any(c["status"] == "not_verified" for c in report.checks)
    assert report.passed is True  # not_verified is not a failure; no conflicts


def test_verification_clean_dataset_passes(monkeypatch):
    from app.agents.schemas import Findings
    from app.agents.verification import verify

    # No findings -> no check-script call; the only LLM call is the review.
    monkeypatch.setattr(
        "app.agents.verification.complete_text",
        lambda *a, **kw: '{"status":"pass","message":"clean","evidence":""}',
    )
    findings = Findings(run_id="r1", findings=[])
    df = pd.DataFrame({"host": ["Human"]})
    report = verify("r1", findings, _workflow(_step()), df, df.copy())

    assert report.overall == "pass"
    assert report.passed is True


def test_verification_overall_partially_verified(monkeypatch):
    """A mix of verified and not_verified checks is partially_verified."""
    from app.agents.schemas import Findings
    from app.agents.verification import verify

    # Check script succeeds for f1; the semantic review call fails, so only
    # the review is not_verified while f1's check is verified.
    responses = iter([
        '{"checks":[{"finding_id":"f1","code":"print(\'RESULT: PASS\')\\ndf_out = df"}]}',
    ])

    def fake_complete_text(*a, **kw):
        return next(responses)

    monkeypatch.setattr("app.agents.verification.complete_text", fake_complete_text)
    findings = Findings(run_id="r1", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
        Finding(id="f2", category="nulls", severity="medium", columns=["name"],
                description="nulls in name"),
    ])
    df = pd.DataFrame({"name": ["a", "b"]})
    report = verify("r1", findings, _workflow(_step()), df, df.copy())

    assert report.overall == "partially_verified"
    assert report.passed is True


def test_verification_overall_fail_beats_not_verified(monkeypatch):
    from app.agents.schemas import Findings
    from app.agents.verification import verify

    monkeypatch.setattr(
        "app.agents.verification.complete_text",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("LLM down")),
    )
    findings = Findings(run_id="r1", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    df = pd.DataFrame({"name": ["a", "a"]})
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    report = verify("r1", findings, workflow, df, df.copy())

    assert report.overall == "fail"
    assert report.passed is False


def test_verification_records_execution_status(monkeypatch):
    from app.agents.schemas import Findings
    from app.agents.verification import verify

    # Only the review LLM call happens (no findings); it fails -> not_verified.
    monkeypatch.setattr(
        "app.agents.verification.complete_text",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("LLM down")),
    )
    findings = Findings(run_id="r1", findings=[])
    df = pd.DataFrame({"host": ["Human"]})
    report = verify("r1", findings, _workflow(_step()), df, df.copy(),
                    execution_status="completed")

    assert report.execution_status == "completed"
    # Deterministic checks pass; the failed review is not_verified, so the
    # mix is partially_verified — never "pass".
    assert report.overall == "partially_verified"


def test_deterministic_checks_pass():
    df = pd.DataFrame({"name": ["a", "b"], "salary": ["100", "200"]})
    report = deterministic_checks(df, df.copy(), _workflow(_step()))
    assert all(c["status"] == "pass" for c in report)


def test_mark_missing_columns_marks_finding_non_actionable():
    from app.agents.exploration import _mark_missing_columns

    findings = [
        Finding(
            id="f1",
            category="rule",
            severity="high",
            columns=["email"],
            description="email must be lowercase",
        ),
        Finding(
            id="f2",
            category="nulls",
            severity="high",
            columns=["name"],
            description="nulls in name",
        ),
    ]
    profile = {"columns": [{"name": "name"}, {"name": "salary"}]}
    _mark_missing_columns(findings, profile)

    assert findings[0].actionable is False
    assert "email" in findings[0].note
    assert findings[1].actionable is True


def test_deterministic_checks_fail_on_dupes():
    df = pd.DataFrame({"name": ["a", "a"]})
    workflow = _workflow(_step(operation="drop_duplicates", columns=[]))
    report = deterministic_checks(df, df.copy(), workflow)
    dup = next(c for c in report if c["id"] == "duplicate_rows")
    assert dup["status"] == "fail"


def test_deterministic_checks_warn_on_dupes_without_dedup_step():
    df = pd.DataFrame({"name": ["a", "a"]})
    report = deterministic_checks(df, df.copy(), _workflow(_step()))
    dup = next(c for c in report if c["id"] == "duplicate_rows")
    assert dup["status"] == "warn"


def test_deterministic_checks_flag_missing_flag_column():
    df = pd.DataFrame({"salary": ["1", "2"]})
    workflow = _workflow(_step(
        operation="flag_outliers", columns=["salary"], params={"flag_column": "salary_outlier"}
    ))
    report = deterministic_checks(df, df.copy(), workflow)
    assert any(c["status"] == "fail" and "salary_outlier" in c["evidence"] for c in report)


def test_deterministic_checks_warn_on_small_null_regression():
    before = pd.DataFrame({"name": ["a"] * 100})
    after = before.copy()
    after.loc[:1, "name"] = None  # 2% drift is noise, not data loss
    report = deterministic_checks(before, after, _workflow(_step()))
    assert any(c["id"] == "null_regression_name" and c["status"] == "warn" for c in report)


def test_deterministic_checks_fail_on_large_null_regression():
    before = pd.DataFrame({"name": ["a"] * 100})
    after = before.copy()
    after.loc[:49, "name"] = None  # 50% drift means a step destroyed data
    report = deterministic_checks(before, after, _workflow(_step()))
    assert any(c["id"] == "null_regression_name" and c["status"] == "fail" for c in report)


def test_is_null_finding_detects_null_scope():
    from app.agents.verification import _is_null_finding

    nulls = Finding(
        id="f1", category="nulls", severity="medium", columns=["salary"],
        description="missing values in key columns",
    )
    domain = Finding(
        id="f2", category="domain", severity="high", columns=["status"],
        description="status has 23 distinct values outside the allowed set",
    )
    assert _is_null_finding(nulls) is True
    assert _is_null_finding(domain) is False


def test_null_only_failure_ignores_nulls_outside_allowed_set():
    from app.agents.verification import _null_only_failure

    finding = Finding(
        id="f1", category="domain", severity="high", columns=["status"],
        description="status values outside the allowed set",
    )
    df = pd.DataFrame({"status": ["active", "inactive", None, None]})
    code = (
        "allowed = {'active', 'inactive'}\n"
        "bad = [v for v in df['status'] if v not in allowed]\n"
        "print('RESULT: PASS' if not bad else 'RESULT: FAIL ' + str(bad))\n"
        "df_out = df\n"
    )
    with patch("app.agents.verification.run_validation") as run:
        run.return_value = {"ok": True, "stdout": "RESULT: PASS\n", "stderr": "", "stats": {}}
        assert _null_only_failure(finding, df, code) is True
        # The probe frame must have the nulls dropped, not the whole frame.
        probe = run.call_args.args[0]
        assert len(probe) == 2


def test_null_only_failure_returns_false_when_no_nulls():
    from app.agents.verification import _null_only_failure

    finding = Finding(
        id="f1", category="domain", severity="high", columns=["status"],
        description="status values outside the allowed set",
    )
    df = pd.DataFrame({"status": ["active", "bogus"]})
    with patch("app.agents.verification.run_validation") as run:
        assert _null_only_failure(finding, df, "print('RESULT: FAIL')\ndf_out = df\n") is False
        run.assert_not_called()


# --- API -------------------------------------------------------------------


def test_api_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert "sandbox_image" in body


def test_api_config_lists_operations(client):
    r = client.get("/api/config")
    ops = r.json()["operations"]
    assert len(ops) == 22


def test_api_upload_and_preview(client, tmp_path):
    files = {"file": ("t.csv", io.BytesIO(b"a,b\n1,x\n2,y\n"), "text/csv")}
    r = client.post("/api/datasets/upload", files=files)
    assert r.status_code == 200
    ds = r.json()
    assert (tmp_path / "data" / "datasets" / f"{ds['dataset_id']}.parquet").exists()
    assert not (tmp_path / "data" / "uploads").exists()
    r2 = client.get(f"/api/datasets/{ds['dataset_id']}/preview")
    assert r2.status_code == 200
    assert r2.json()["total_rows"] == 2


def test_api_preview_rejects_invalid_dataset_id(client):
    assert client.get("/api/datasets/not-a-valid-id/preview").status_code == 404


def test_api_upload_rejects_bad_type(client):
    files = {"file": ("t.exe", io.BytesIO(b"MZ"), "application/octet-stream")}
    r = client.post("/api/datasets/upload", files=files)
    assert r.status_code == 415


def test_recipes_zero_llm(client):
    """Recipe apply must never call the LLM (REQ-020)."""
    with patch("app.core.llm.complete_text", side_effect=AssertionError("LLM called")):
        files = {"file": ("t.csv", io.BytesIO(b"name,city\n  a ,NYC\n"), "text/csv")}
        ds = client.post("/api/datasets/upload", files=files).json()
        r = client.post("/api/recipes", json={
            "name": "trim", "steps": [
                {"id": "s1", "order": 1, "operation": "trim_whitespace", "columns": ["name"], "params": {}}
            ]})
        assert r.status_code == 200
        recipe_id = r.json()["recipe_id"]
        result = client.post(f"/api/recipes/{recipe_id}/apply/{ds['dataset_id']}")
        assert result.status_code == 200
        assert result.json()["steps_applied"] == 1


# --- v2 Phase 2: findings / corrections / provenance ------------------------


def _curation_finding(fid="F-001", cid="C-001", mapping=None):
    from app.curation.findings import Correction, Finding as CFinding, Observation

    c = Correction(
        id=cid, finding_id=fid, action="standardize",
        mapping=mapping if mapping is not None else {"human": "Human"},
        reasoning="uniform casing", correction_confidence=0.99,
        affected_record_ids=[], status="pending_review",
    )
    return CFinding(
        id=fid, column="host", issue_type="inconsistent_values",
        observations=[Observation(value="human", count=2)],
        evidence="mixed casing", issue_confidence=0.9, status="open",
        proposed_corrections=[c],
    )


@pytest.fixture
def run_id_with_finding(client):
    """A run whose FindingStore holds one open finding with one correction."""
    from app.curation.store import FindingStore
    from app.core.config import get_settings

    files = {"file": ("t.csv", io.BytesIO(b"host\nhuman\nHUMAN\n"), "text/csv")}
    ds = client.post("/api/datasets/upload", files=files).json()
    r = client.post("/api/runs", json={"dataset_id": ds["dataset_id"], "rules_text": "Standardize host."})
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    store = FindingStore(run_id=run_id, base_dir=get_settings().data_dir)
    store.add(_curation_finding())
    store.persist()
    return run_id


def test_findings_routes_lifecycle(client, run_id_with_finding):
    # list
    r = client.get(f"/api/runs/{run_id_with_finding}/curation-findings")
    assert r.status_code == 200
    findings = r.json()
    fid = findings[0]["id"]
    cid = findings[0]["proposed_corrections"][0]["id"]

    # accept
    r = client.post(f"/api/runs/{run_id_with_finding}/curation-findings/{fid}/corrections/{cid}/accept")
    assert r.status_code == 200
    assert r.json()["status"] == "accepted"

    # reject reverts to open
    r = client.post(f"/api/runs/{run_id_with_finding}/curation-findings/{fid}/corrections/{cid}/reject")
    assert r.json()["status"] == "open"

    # defer
    r = client.post(f"/api/runs/{run_id_with_finding}/curation-findings/{fid}/defer")
    assert r.json()["status"] == "deferred"


@pytest.fixture
def run_id_with_mapping_correction(client):
    """A run with a finding whose correction maps 'human' -> 'Human' and a
    working snapshot that actually contains the value."""
    from app.curation.store import FindingStore
    from app.core.config import get_settings
    from app.services import run_state

    files = {"file": ("t.csv", io.BytesIO(b"host\nhuman\nHUMAN\nhuman\n"), "text/csv")}
    ds = client.post("/api/datasets/upload", files=files).json()
    r = client.post("/api/runs", json={"dataset_id": ds["dataset_id"], "rules_text": "Standardize host."})
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    store = FindingStore(run_id=run_id, base_dir=get_settings().data_dir)
    store.add(_curation_finding())
    store.persist()
    # The run has no workflow yet, so seed the working snapshot directly.
    df = run_state.load_snapshot(run_id, "original")
    run_state.save_snapshot(run_id, "current", df)
    return run_id


def test_correction_preview_returns_affected_rows(client, run_id_with_mapping_correction):
    r = client.get(
        f"/api/runs/{run_id_with_mapping_correction}/curation-findings/F-001/corrections/C-001/preview"
    )
    assert r.status_code == 200
    preview = r.json()
    assert preview["affected_count"] >= 1
    assert len(preview["sample_rows"]) >= 1
    assert all("original_value" in row and "proposed_value" in row for row in preview["sample_rows"])


# --- v2 Phase 2, Task 12: step approval writes provenance -------------------


@pytest.fixture
def run_with_pending_step(client):
    """A planned run with one pending trim_whitespace step (sandbox faked in-test)."""
    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step(id="s1", order=1, operation="trim_whitespace", columns=["name"]))
    run_id, _ = _start_run(client, findings, workflow)
    state = _wait_settled(client, run_id)
    assert state["status"] == "planned", state.get("error")
    return run_id, "s1"


def test_provenance_written_per_cell_on_approve(client, run_with_pending_step):
    run_id, step_id = run_with_pending_step

    def fake_run_script(frame, code, timeout=None):
        out = frame.copy()
        out["name"] = out["name"].str.strip()
        return out, {"ok": True}, None

    with patch("app.agents.stormtrooper.run_script", side_effect=fake_run_script):
        r = client.post(
            f"/api/runs/{run_id}/steps/{step_id}/approve", json={"decision": "approve"}
        )
    assert r.status_code == 200, r.text

    r = client.get(f"/api/runs/{run_id}/provenance")
    assert r.status_code == 200
    entries = r.json()
    # Each changed cell must have its own entry
    assert len(entries) >= 1
    assert all(e["status"] == "applied" for e in entries)


@pytest.fixture
def run_with_applied_correction(client):
    """A run with one applied provenance entry; the working snapshot holds the
    applied value so the revert must actually write the Parquet."""
    from app.curation.provenance import ProvenanceEntry, ProvenanceStore
    from app.curation.store import FindingStore
    from app.core.config import get_settings
    from app.services import run_state

    files = {"file": ("t.csv", io.BytesIO(b"host\nhuman\nHUMAN\n"), "text/csv")}
    ds = client.post("/api/datasets/upload", files=files).json()
    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step(id="s1", order=1, operation="trim_whitespace", columns=["host"]))
    with patch("app.agents.exploration.explore", return_value=findings), \
         patch("app.agents.planner.plan", return_value=workflow):
        r = client.post("/api/runs", json={
            "dataset_id": ds["dataset_id"], "rules_text": "Standardize host.",
        })
        assert r.status_code == 200
        run_id = r.json()["run_id"]
        assert _wait_settled(client, run_id)["status"] == "planned"

    df = run_state.load_snapshot(run_id, "original")
    record_id = str(df["_rid"].iloc[0])
    df.loc[df["_rid"] == record_id, "host"] = "Human"  # as if the correction ran
    run_state.save_snapshot(run_id, "current", df)

    store = FindingStore(run_id=run_id, base_dir=get_settings().data_dir)
    store.add(_curation_finding())
    store.persist()

    prov = ProvenanceStore(run_id=run_id, base_dir=get_settings().data_dir)
    entry = prov.add(ProvenanceEntry(
        record_id=record_id, column="host",
        original_value="human", applied_value="Human",
        reason="Standardise host terminology", finding_id="F-001",
        correction_id="C-001", run_id=run_id,
        method="deterministic", confidence=1.0, status="applied",
    ))
    return run_id, entry.entry_id, record_id, "host"


def test_provenance_revert_restores_value(client, run_with_applied_correction):
    run_id, entry_id, record_id, column = run_with_applied_correction
    r = client.post(f"/api/runs/{run_id}/provenance/{entry_id}/revert")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "reverted"
    assert body["applied_value"] == "human"

    # The actual working Parquet must hold the restored value.
    from app.services import run_state
    df = run_state.load_snapshot(run_id, "current")
    row = df[df["_rid"] == record_id]
    assert len(row) == 1
    assert str(row.iloc[0][column]) == body["applied_value"]


# --- Task 16: verification checks actual values -----------------------------


def test_verification_detects_unapplied_correction(monkeypatch, tmp_path):
    from app.agents.verification import verify
    from app.curation.store import FindingStore

    monkeypatch.setattr(
        "app.agents.verification.complete_text",
        lambda *a, **kw: '{"status": "pass", "message": "clean", "evidence": ""}',
    )
    finding = _curation_finding()
    finding.status = "applied"
    finding.proposed_corrections[0].status = "applied"
    store = FindingStore(run_id="r1", base_dir=str(tmp_path))
    store.add(finding)

    df = pd.DataFrame({"_rid": ["r_abc"], "host": ["human"]})  # value NOT changed
    report = verify(
        "r1", Findings(run_id="r1"), _workflow(_step(columns=["host"])),
        df, df.copy(), finding_store=store, df_current=df,
    )
    statuses = [c["status"] for c in report.checks]
    # Correction was marked applied but the value is still "human" — must fail.
    assert "fail" in statuses
    assert report.overall == "fail"
    assert not report.passed
    assert any(c.finding_id == "F-001" for c in report.conflicts)


def test_verification_applied_correction_with_changed_value_passes(monkeypatch, tmp_path):
    from app.agents.verification import verify
    from app.curation.store import FindingStore

    monkeypatch.setattr(
        "app.agents.verification.complete_text",
        lambda *a, **kw: '{"status": "pass", "message": "clean", "evidence": ""}',
    )
    finding = _curation_finding()
    finding.status = "applied"
    finding.proposed_corrections[0].status = "applied"
    store = FindingStore(run_id="r1", base_dir=str(tmp_path))
    store.add(finding)

    df = pd.DataFrame({"_rid": ["r_abc"], "host": ["Human"]})  # correction applied
    report = verify(
        "r1", Findings(run_id="r1"), _workflow(_step(columns=["host"])),
        df, df.copy(), finding_store=store, df_current=df,
    )
    assert "fail" not in [c["status"] for c in report.checks]
    assert report.passed


def test_verification_flags_open_finding_not_resolved(monkeypatch, tmp_path):
    from app.agents.verification import verify
    from app.curation.store import FindingStore

    monkeypatch.setattr(
        "app.agents.verification.complete_text",
        lambda *a, **kw: '{"status": "pass", "message": "clean", "evidence": ""}',
    )
    store = FindingStore(run_id="r1", base_dir=str(tmp_path))
    store.add(_curation_finding())  # status "open"

    df = pd.DataFrame({"_rid": ["r_abc"], "host": ["human"]})
    report = verify(
        "r1", Findings(run_id="r1"), _workflow(_step(columns=["host"])),
        df, df.copy(), finding_store=store, df_current=df,
    )
    ids = [c["id"] for c in report.checks]
    assert "not_resolved_F-001" in ids
    # Open findings warn but do not fail the run.
    assert "fail" not in [c["status"] for c in report.checks]


# --- run lifecycle ---------------------------------------------------------


def test_create_run_requires_rules(client):
    files = {"file": ("t.csv", io.BytesIO(b"a\n1\n"), "text/csv")}
    ds = client.post("/api/datasets/upload", files=files).json()
    r = client.post("/api/runs", json={"dataset_id": ds["dataset_id"], "rules_text": "  "})
    assert r.status_code == 422


def test_create_run_requires_dataset(client):
    r = client.post("/api/runs", json={"dataset_id": "nope", "rules_text": "dedupe"})
    assert r.status_code == 404


def test_create_run_reaches_planned(client):
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, state = _start_run(client, findings, workflow, "Remove duplicate rows.")

    assert state["status"] == "planned", state.get("error")
    assert state["workflow"]["steps"][0]["operation"] == "drop_duplicates"
    assert state["findings"]["findings"][0]["id"] == "f1"


def test_get_run_404(client):
    assert client.get("/api/runs/missing").status_code == 404


def test_update_plan_rejects_unaddressed_finding(client):
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, _ = _start_run(client, findings, workflow, "Remove duplicate rows.")

    bad = {"workflow": {"run_id": run_id, "steps": [
        _step(operation="drop_duplicates", columns=[], addresses=[]),
    ]}}
    r = client.put(f"/api/runs/{run_id}/plan", json=bad)
    assert r.status_code == 422
    assert any("not addressed" in e for e in r.json()["detail"]["errors"])


def test_update_plan_accepts_valid_workflow(client):
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, _ = _start_run(client, findings, workflow, "Remove duplicate rows.")

    edited = {"workflow": {"run_id": run_id, "steps": [
        _step(operation="drop_duplicates", columns=[], addresses=["f1"],
              description="Drop exact duplicate rows"),
    ]}}
    r = client.put(f"/api/runs/{run_id}/plan", json=edited)
    assert r.status_code == 200
    assert r.json()["workflow"]["steps"][0]["description"] == "Drop exact duplicate rows"


def test_plan_chat_requires_message(client):
    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step())
    run_id, _ = _start_run(client, findings, workflow)
    r = client.post(f"/api/runs/{run_id}/plan/chat", json={"message": ""})
    assert r.status_code == 422


def test_plan_chat_revises_workflow(client):
    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step())
    run_id, _ = _start_run(client, findings, workflow)

    revised = _workflow(_step(description="Trim whitespace on both sides"))
    with patch("app.agents.planner.revise", return_value=(revised, "Updated the description.")):
        r = client.post(f"/api/runs/{run_id}/plan/chat", json={"message": "be clearer"})

    assert r.status_code == 200
    assert r.json()["reply"] == "Updated the description."
    assert r.json()["workflow"]["steps"][0]["description"] == "Trim whitespace on both sides"


def test_plan_chat_reports_planner_failure_as_conflict(client):
    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step())
    run_id, _ = _start_run(client, findings, workflow)

    with patch("app.agents.planner.revise", side_effect=LLMError("coverage lost")):
        r = client.post(f"/api/runs/{run_id}/plan/chat", json={"message": "drop it"})

    assert r.status_code == 409
    assert "coverage" in r.json()["detail"]


def test_export_report(client):
    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step())
    run_id, _ = _start_run(client, findings, workflow)

    r = client.get(f"/api/runs/{run_id}/export/report")
    assert r.status_code == 200
    assert json.loads(r.content)["run_id"] == run_id


def test_export_unknown_kind(client):
    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step())
    run_id, _ = _start_run(client, findings, workflow)
    assert client.get(f"/api/runs/{run_id}/export/bogus").status_code == 404


def test_approve_runs_pipeline_to_done(client):
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, state = _start_run(client, findings, workflow, "Remove duplicate rows.")
    assert state["status"] == "planned"

    from app.agents.schemas import VerificationResult

    passed = VerificationResult(run_id=run_id, passed=True, summary="all good")
    with patch("app.agents.verification.verify", return_value=passed):
        r = client.post(f"/api/runs/{run_id}/plan/approve")
        assert r.status_code == 200
        state = _wait_for(client, run_id, ("done", "failed"), timeout=90)

    assert state["status"] == "done", state.get("error")
    assert state["verification"]["passed"] is True
    assert state["script_count"] == 1
    assert state["scripts"][0]["operation"] == "drop_duplicates"
    assert "code" not in state["scripts"][0]

    scripts = client.get(f"/api/runs/{run_id}/scripts").json()["scripts"]
    assert "apply_operation" in scripts[0]["code"]

    csv = client.get(f"/api/runs/{run_id}/export/csv")
    assert csv.status_code == 200
    assert csv.content.decode().count("\n") == 3  # header + 2 unique rows


def test_replan_passes_conflicts_to_planner(client):
    """A verification conflict must reach the planner, not trigger a blind re-plan."""
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, state = _start_run(client, findings, workflow, "Remove duplicate rows.")
    assert state["status"] == "planned"

    from app.agents.schemas import VerificationConflict, VerificationResult

    failed = VerificationResult(
        run_id=run_id,
        passed=False,
        conflicts=[VerificationConflict(
            finding_id="f1", description="dupes", evidence="2 duplicate rows remain",
        )],
        summary="1 finding(s) still unresolved.",
    )
    repaired = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    with patch("app.agents.verification.verify", return_value=failed), \
         patch("app.agents.planner.plan", return_value=repaired) as plan_mock:
        r = client.post(f"/api/runs/{run_id}/plan/approve")
        assert r.status_code == 200
        state = _wait_settled(client, run_id)

    assert state["status"] == "approved", state.get("error")
    assert state["replan_count"] == 1
    assert state["workflow"]["version"] == 2
    kwargs = plan_mock.call_args.kwargs
    assert kwargs["conflicts"][0]["finding_id"] == "f1"
    assert kwargs["previous"] is not None
    assert kwargs["previous"].steps[0].operation == "drop_duplicates"


def test_replan_executes_from_curated_snapshot(client):
    """Round 2 must continue from round 1's curated output, not the raw upload."""
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, state = _start_run(client, findings, workflow, "Remove duplicate rows.")
    assert state["status"] == "planned"

    from app.agents import stormtrooper
    from app.agents.schemas import VerificationConflict, VerificationResult

    failed = VerificationResult(
        run_id=run_id,
        passed=False,
        conflicts=[VerificationConflict(finding_id="f1", description="dupes")],
        summary="1 finding(s) still unresolved.",
    )
    repaired = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    with patch("app.agents.verification.verify", return_value=failed), \
         patch("app.agents.planner.plan", return_value=repaired):
        assert _approve(client, run_id).status_code == 200
        state = _wait_settled(client, run_id)
    assert state["status"] == "approved"
    assert state["replan_count"] == 1

    real_execute = stormtrooper.execute
    snapshots = []

    def spy(run_id_, workflow_, profile_, start_snapshot="original"):
        snapshots.append(start_snapshot)
        return real_execute(run_id_, workflow_, profile_, start_snapshot=start_snapshot)

    passed = VerificationResult(run_id=run_id, passed=True, summary="All findings verified as resolved.")
    with patch("app.agents.stormtrooper.execute", side_effect=spy), \
         patch("app.agents.verification.verify", return_value=passed):
        assert _approve(client, run_id).status_code == 200
        state = _wait_for(client, run_id, ("done", "failed"), timeout=90)

    assert snapshots == ["current"]
    assert state["status"] == "done"


def test_replan_exhausted_marks_done_with_error(client):
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, state = _start_run(client, findings, workflow, "Remove duplicate rows.")
    assert state["status"] == "planned"

    from app.agents.orchestrator import MAX_REPLANS
    from app.agents.schemas import VerificationConflict, VerificationResult

    failed = VerificationResult(
        run_id=run_id,
        passed=False,
        conflicts=[VerificationConflict(finding_id="f1", description="dupes")],
        summary="1 finding(s) still unresolved.",
    )
    with patch("app.agents.verification.verify", return_value=failed), \
         patch("app.agents.planner.plan", return_value=workflow):
        # Each approval re-executes and re-verifies; the loop stops once the
        # re-plan budget is spent and the run is closed out with an error.
        for _ in range(MAX_REPLANS + 1):
            assert _approve(client, run_id).status_code == 200
            state = _wait_settled(client, run_id)
            if state["status"] not in ("planned", "approved"):
                break

    assert state["status"] == "done"
    assert state["replan_count"] == MAX_REPLANS
    assert "re-plan" in (state.get("error") or "")


# --- cancellation ----------------------------------------------------------


def test_cancel_unknown_run_returns_404(client):
    assert client.post("/api/runs/nope/cancel").status_code == 404


def test_cancel_done_run_returns_409(client):
    from app.agents import orchestrator
    from app.services import run_state

    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step())
    run_id, _ = _start_run(client, findings, workflow)
    state = run_state.load_state(run_id)
    state["status"] = "done"
    run_state.save_state(run_id, state)

    r = client.post(f"/api/runs/{run_id}/cancel")
    assert r.status_code == 409
    assert orchestrator.load(run_id)["status"] == "done"


def test_cancel_during_execute_stops_remaining_steps(client):
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(
        _step(id="s1", order=1, operation="drop_duplicates", columns=[], addresses=["f1"]),
        _step(id="s2", order=2, operation="trim_whitespace", columns=["name"], addresses=[]),
    )
    run_id, state = _start_run(client, findings, workflow, "Remove duplicate rows.")
    assert state["status"] == "planned"

    calls = []

    def fake_run_script(df, code, timeout=None):
        calls.append(code)
        if len(calls) == 1:
            assert client.post(f"/api/runs/{run_id}/cancel").status_code == 200
        return df.copy(), {"rows": len(df)}, {}

    with patch("app.agents.stormtrooper.run_script", side_effect=fake_run_script), \
         patch("app.agents.verification.verify") as verify_mock:
        assert _approve(client, run_id).status_code == 200
        state = _wait_settled(client, run_id)

    assert state["status"] == "cancelled"
    assert len(calls) == 1
    verify_mock.assert_not_called()
    steps = {s["id"]: s for s in state["workflow"]["steps"]}
    assert steps["s1"]["status"] == "done"
    assert steps["s2"]["status"] == "pending"


def test_cancel_during_explore_skips_plan(client):
    from app.agents import orchestrator

    files = {"file": ("t.csv", io.BytesIO(b"name\n a \n"), "text/csv")}
    ds = client.post("/api/datasets/upload", files=files).json()
    findings = Findings(run_id="x", findings=[])

    def explore_then_cancel(run_id, profile, rules, df, ckm_store=None):
        orchestrator.cancel(run_id)
        return findings

    with patch("app.agents.exploration.explore", side_effect=explore_then_cancel), \
         patch("app.agents.planner.plan") as plan_mock:
        r = client.post("/api/runs", json={
            "dataset_id": ds["dataset_id"], "rules_text": "Trim names.",
        })
        assert r.status_code == 200
        run_id = r.json()["run_id"]
        state = _wait_settled(client, run_id)

    assert state["status"] == "cancelled"
    plan_mock.assert_not_called()


def test_cancelled_run_rejects_mutations(client):
    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, state = _start_run(client, findings, workflow, "Remove duplicate rows.")
    assert state["status"] == "planned"

    r = client.post(f"/api/runs/{run_id}/cancel")
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"

    assert client.post(f"/api/runs/{run_id}/plan").status_code == 409
    assert client.put(
        f"/api/runs/{run_id}/plan", json={"workflow": workflow.model_dump()}
    ).status_code == 409
    assert client.post(
        f"/api/runs/{run_id}/plan/chat", json={"message": "change it"}
    ).status_code == 409
    assert client.post(f"/api/runs/{run_id}/plan/approve").status_code == 409
    assert client.post(f"/api/runs/{run_id}/execute").status_code == 409
    assert client.post(f"/api/runs/{run_id}/verify").status_code == 409
    # Cancelling again is a no-op, not an error.
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 200


def test_fail_does_not_overwrite_cancelled(client):
    from app.agents import orchestrator

    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step())
    run_id, _ = _start_run(client, findings, workflow)

    orchestrator.cancel(run_id)
    orchestrator.fail(run_id, "boom")
    state = orchestrator.load(run_id)
    assert state["status"] == "cancelled"
    assert state["error"] == "Cancelled by user"


def test_stale_worker_save_does_not_overwrite_cancel(client):
    from app.agents import orchestrator

    findings = Findings(run_id="x", findings=[])
    workflow = _workflow(_step())
    run_id, _ = _start_run(client, findings, workflow)

    stale = orchestrator.load(run_id)
    stale["status"] = "executing"
    orchestrator.cancel(run_id)
    orchestrator._save(stale)
    state = orchestrator.load(run_id)
    assert state["status"] == "cancelled"


# --- Task 20: agents read and write the canonical CKM -----------------------


def _propose_payload(finding_id: str, severity: str) -> str:
    return json.dumps({
        "summary": "one format finding",
        "findings": [{
            "id": finding_id,
            "category": "format",
            "severity": severity,
            "columns": ["host"],
            "description": "host values are not canonical",
            "evidence": "human vs Human",
        }],
        "validation_scripts": [],
    })


def test_exploration_updates_ckm_on_second_run(monkeypatch, tmp_path):
    from app.agents.exploration import explore
    from app.curation.ckm_store import CKMStore
    from app.curation.knowledge_model import CurationKnowledgeModel

    store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    store.save(CurationKnowledgeModel(run_id="r1", dataset_entity="d.csv"))

    monkeypatch.setattr(
        "app.agents.exploration.complete_text",
        lambda *a, **kw: "",
    )

    def fake_complete(system, user, temperature=0.0):
        # Calls alternate: propose, confirm, propose, confirm.
        if fake_complete.calls % 2 == 0:
            payload = _propose_payload("F-001", "high" if fake_complete.calls < 2 else "low")
        else:
            payload = json.dumps({"findings": [{"id": "F-001", "keep": True}]})
        fake_complete.calls += 1
        return payload

    fake_complete.calls = 0
    monkeypatch.setattr(
        "app.agents.exploration.complete_text", fake_complete
    )

    df = pd.DataFrame({"host": ["human"]})
    profile = {"columns": [{
        "name": "host", "inferred_kind": "string", "null_ratio": 0.0,
        "distinct_count": 1, "sample_values": ["human"],
    }]}
    explore("r1", profile, "rules", df, ckm_store=store)
    explore("r1", profile, "rules", df, ckm_store=store)

    reloaded = store.load()
    assert reloaded is not None
    assert [f.id for f in reloaded.findings] == ["F-001"]
    # Second run's severity (low) wins — the CKM mirrors the latest evidence.
    assert reloaded.get_finding("F-001").issue_confidence == 0.3
    assert reloaded.ckm_revision >= 1


def test_planner_reads_prioritised_findings(monkeypatch, tmp_path):
    from app.agents.planner import plan
    from app.curation.ckm_store import CKMStore
    from app.curation.findings import Finding as CurationFinding, Observation
    from app.curation.knowledge_model import CurationKnowledgeModel

    store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    ckm = CurationKnowledgeModel(run_id="r1", dataset_entity="d.csv")
    ckm.add_finding(CurationFinding(
        id="F-HIGH", column="host", issue_type="format_violation",
        issue_confidence=0.2,  # derived priority 0.8
        observations=[Observation(value="human", count=1)],
    ))
    ckm.add_finding(CurationFinding(
        id="F-LOW", column="host", issue_type="other",
        issue_confidence=0.9,  # derived priority 0.1
        observations=[Observation(value="x", count=1)],
    ))
    store.save(ckm)

    captured = {}

    def fake_complete(system, user, temperature=0.0):
        captured["prompt"] = user
        return json.dumps({
            "notes": "ok",
            "rule_conflicts": [],
            "steps": [{
                "id": "s1", "order": 1, "operation": "trim_whitespace",
                "columns": ["host"], "params": {}, "description": "Trim",
            }],
        })

    monkeypatch.setattr("app.agents.planner.complete_text", fake_complete)

    profile = {"columns": [{
        "name": "host", "inferred_kind": "string", "null_ratio": 0.0,
        "distinct_count": 1, "sample_values": ["human"],
    }]}
    plan("r1", profile, Findings(run_id="r1"), "rules", ckm_store=store)

    prompt = captured["prompt"]
    assert "F-HIGH" in prompt
    assert "F-LOW" in prompt
    # Higher-priority finding is presented to the LLM first.
    assert prompt.index("F-HIGH") < prompt.index("F-LOW")


def test_verification_accepts_ckm_store(monkeypatch, tmp_path):
    from app.agents.verification import verify
    from app.curation.ckm_store import CKMStore
    from app.curation.knowledge_model import (
        ColumnDefinition,
        CrossColumnRuleRef,
        CurationKnowledgeModel,
    )

    store = CKMStore(run_id="r1", base_dir=str(tmp_path))
    ckm = CurationKnowledgeModel(run_id="r1", dataset_entity="d.csv")
    ckm.columns.append(ColumnDefinition(
        name="host",
        cross_column_rules=[CrossColumnRuleRef(
            rule_id="R-1", description="host implies source",
            rule_type="implies", columns=["host", "source"], severity="warn",
        )],
    ))
    store.save(ckm)

    monkeypatch.setattr(
        "app.agents.verification.complete_text",
        lambda *a, **kw: '{"status": "pass", "message": "clean", "evidence": ""}',
    )

    df = pd.DataFrame({"host": ["human"], "source": ["lab"]})
    report = verify(
        "r1", Findings(run_id="r1"), _workflow(_step(columns=["host"])),
        df, df.copy(), ckm_store=store, df_current=df,
    )
    assert report is not None
    assert report.overall in ("pass", "warn")


# --- Task 21: reference-backed finding generation ---------------------------


def test_explorer_generates_vocab_finding_for_invalid_value(tmp_path):
    from app.agents.exploration import ExplorationAgent
    from app.curation.knowledge_model import CurationKnowledgeModel
    from app.curation.reference_store import ReferenceStore

    csv = tmp_path / "proteins.csv"
    csv.write_text("canonical\nHA\nNA\n")
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("proteins", str(csv))
    store.bind(vocab.id, "protein")

    df = pd.DataFrame({"protein": ["HA", "NA", "INVALID"]})
    ckm = CurationKnowledgeModel(run_id="r1", dataset_entity="d.csv")
    agent = ExplorationAgent()
    findings = agent.check_against_references(df, store, ckm)
    invalid = [f for f in findings if f.issue_type == "invalid_vocabulary_value"]
    assert len(invalid) >= 1
    assert any("INVALID" in str(f.observations) for f in invalid)
    assert ckm.get_finding(invalid[0].id) is not None  # was added to CKM


def test_explorer_generates_non_canonical_finding_for_alias(tmp_path):
    from app.agents.exploration import ExplorationAgent
    from app.curation.knowledge_model import CurationKnowledgeModel
    from app.curation.reference_store import ReferenceStore

    csv = tmp_path / "hosts.csv"
    csv.write_text("canonical,aliases\nHuman,human|Homo sapiens\n")
    store = ReferenceStore(base_dir=str(tmp_path))
    vocab = store.upload("hosts", str(csv))
    store.bind(vocab.id, "host")

    df = pd.DataFrame({"host": ["Homo sapiens", "Human"]})
    ckm = CurationKnowledgeModel(run_id="r1", dataset_entity="d.csv")
    agent = ExplorationAgent()
    findings = agent.check_against_references(df, store, ckm)
    nc = [f for f in findings if f.issue_type == "non_canonical_value"]
    assert len(nc) >= 1
    assert nc[0].proposed_corrections[0].correction_confidence == 0.9


# --- Task 24: review-priority sort on the findings endpoint -----------------


@pytest.fixture
def run_id_with_multiple_findings(client):
    from app.curation.findings import Finding as CurationFinding
    from app.curation.store import FindingStore
    from app.core.config import get_settings

    run_id = "run-priority"
    client.post("/api/runs", json={"name": "priority-sort"})
    store = FindingStore(run_id=run_id, base_dir=get_settings().data_dir)
    store.add(CurationFinding(
        id="F-1", column="host", issue_type="invalid_vocabulary_value",
        issue_confidence=0.9, review_priority=0.9,
    ))
    store.add(CurationFinding(
        id="F-2", column="city", issue_type="missing_value",
        issue_confidence=0.2,
    ))
    store.add(CurationFinding(
        id="F-3", column="city", issue_type="duplicate",
        issue_confidence=0.5,
    ))
    store.add(CurationFinding(
        id="F-4", column="city", issue_type="outlier",
        issue_confidence=0.5,
    ))
    store.persist()
    return run_id


def test_findings_priority_order_uses_review_priority_over_confidence(
    client, run_id_with_multiple_findings
):
    """A finding with low confidence but high review_priority must appear before
    one with high confidence and no explicit priority."""
    # F-1 (confidence=0.9, review_priority=0.9) vs F-2 (confidence=0.2, derived 0.8):
    # F-1 first because its review_priority (0.9) > F-2's derived priority (0.8).
    r = client.get(f"/api/runs/{run_id_with_multiple_findings}/curation-findings")
    findings = r.json()
    assert findings[0]["id"] == "F-1"


def test_findings_confidence_tie_breaks_by_issue_type(
    client, run_id_with_multiple_findings
):
    # Both findings have the same confidence and no review_priority:
    # alphabetically earlier issue_type appears first.
    r = client.get(f"/api/runs/{run_id_with_multiple_findings}/curation-findings")
    findings = r.json()
    types = [f["issue_type"] for f in findings if f["issue_confidence"] == 0.5]
    assert types == sorted(types)
