"""Tests for profiler, dataset service, planner schema, redaction, diff (TASK-052)."""
import io
import os
import time
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from app.services.dataset import (
    DatasetNotFoundError,
    EmptyDatasetError,
    detect_format,
    load_dataframe,
    load_dataset,
    save_dataset,
)
from app.agents.schemas import Finding, Findings, Workflow, WorkflowStep
from app.services.diff import compute_diff
from app.services.profiler import profile
from app.services.redaction import Pseudonymizer, data_block, redact_for_llm, sanitize_for_prompt


def _workflow(*steps):
    return Workflow(run_id="x", steps=[WorkflowStep.model_validate(s) for s in steps])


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


def _client_fixture(tmp_path, monkeypatch):
    """Reuse the API client fixture from test_api_and_agents for export tests."""
    from tests.test_api_and_agents import client as api_client

    yield from api_client._fixture_function(tmp_path, monkeypatch)


client = pytest.fixture(scope="function")(_client_fixture)


def _start_run(client, findings, workflow, rules="Trim names."):
    from tests.test_api_and_agents import _start_run as _api_start_run

    return _api_start_run(client, findings, workflow, rules)


@pytest.fixture
def df():
    return pd.DataFrame({
        "id": ["EMP001", "EMP002", "EMP003"],
        "salary": ["92434", "114000", ""],
        "hired": ["2024-01-15", "2024-02-01", ""],
        "dept": ["ENG", "eng", "OPS"],
    })


def test_detect_format():
    assert detect_format("a.csv") == "csv"
    assert detect_format("a.JSON") == "json"
    assert detect_format("a.parquet") == "parquet"


def test_load_csv_string_dtype(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("a,b\n1,2024-01-01\n2,\n", encoding="utf-8")
    df = load_dataframe(p, "csv")
    assert str(df["a"].dtype) == "string"
    assert pd.isna(df["b"].iloc[1])


def test_save_dataset_stores_parquet_without_uploads_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        dataset_id, df, fmt = save_dataset("t.csv", b"a,b\n1,x\n2,\n")
        assert fmt == "csv"
        assert len(df) == 2
        assert (tmp_path / "data" / "datasets" / f"{dataset_id}.parquet").exists()
        assert not (tmp_path / "data" / "uploads").exists()
        loaded = load_dataset(dataset_id)
        assert list(loaded.columns) == ["_rid", "a", "b"]
        assert str(loaded["a"].dtype) == "string"
        assert pd.isna(loaded["b"].iloc[1])
    finally:
        get_settings.cache_clear()


def test_save_dataset_rejects_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        with pytest.raises(EmptyDatasetError):
            save_dataset("t.csv", b"a,b\n")
        assert not (tmp_path / "data" / "datasets").exists()
    finally:
        get_settings.cache_clear()


def test_load_dataset_rejects_invalid_id(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        for bad in ("nope", "../etc", "0" * 31, "g" * 32):
            with pytest.raises(DatasetNotFoundError):
                load_dataset(bad)
    finally:
        get_settings.cache_clear()


def test_retention_sweeps_datasets(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings
    from app.services.retention import sweep_once

    get_settings.cache_clear()
    try:
        dataset_id, _df, _fmt = save_dataset("t.csv", b"a\n1\n")
        path = tmp_path / "data" / "datasets" / f"{dataset_id}.parquet"
        old = time.time() - 48 * 3600
        os.utime(path, (old, old))
        removed = sweep_once()
        assert removed["datasets"] == 1
        assert not path.exists()
    finally:
        get_settings.cache_clear()


def test_profile_kinds(df):
    prof = profile(df)
    kinds = {c.name: c.inferred_kind for c in prof.columns}
    assert kinds["id"] == "identifier"
    assert kinds["salary"] == "number"
    assert kinds["hired"] == "date"


def test_profile_null_ratio(df):
    prof = profile(df)
    salary = next(c for c in prof.columns if c.name == "salary")
    assert salary.null_ratio == pytest.approx(1 / 3)


def test_redaction_pseudonymize_stable():
    p = Pseudonymizer()
    a = redact_for_llm("Alice Smith", "pseudonymize", p)
    b = redact_for_llm("Alice Smith", "pseudonymize", p)
    assert a == b and a != "Alice Smith"


def test_redaction_suppress():
    assert redact_for_llm("Alice Smith", "suppress", Pseudonymizer()) == "[REDACTED]"


def test_redaction_off_passthrough():
    assert redact_for_llm("Alice Smith", "off", Pseudonymizer()) == "Alice Smith"


def test_sanitize_strips_control_chars():
    assert sanitize_for_prompt("ok\x00\x1fvalue") == "okvalue"


def test_data_block_delimiters():
    block = data_block("hello")
    assert block.startswith("<<<DATA_BEGIN>>>") and block.endswith("<<<DATA_END>>>")


def test_diff_cells_changed(df):
    df2 = df.copy()
    df2.loc[0, "dept"] = "Engineering"
    diff = compute_diff(df, df2, {"steps": []})
    assert diff.cells_changed == 1
    assert diff.examples[0].before == "ENG"


def test_diff_newly_nulled(df):
    df2 = df.copy()
    df2.loc[0, "salary"] = None
    diff = compute_diff(df, df2, {"steps": []})
    assert diff.newly_nulled.count == 1


def test_diff_rows_removed(df):
    df2 = df.iloc[1:].copy()
    diff = compute_diff(df, df2, {"steps": []})
    assert diff.rows_removed == 1


# --- _rid persistent record identity (v2 Phase 1, Task 1) -------------------


def test_load_dataframe_injects_rid(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("a,b\n1,x\n2,y\n", encoding="utf-8")
    df = load_dataframe(p, "csv")
    assert "_rid" in df.columns
    assert df.columns[0] == "_rid"
    assert len(df["_rid"]) == 2
    assert df["_rid"].nunique() == 2
    assert all(str(v).startswith("r_") for v in df["_rid"])


def test_load_dataframe_preserves_existing_rid(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("_rid,a\nr_existing,1\n", encoding="utf-8")
    df = load_dataframe(p, "csv")
    assert list(df["_rid"]) == ["r_existing"]


def test_rid_survives_parquet_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        dataset_id, df, _fmt = save_dataset("t.csv", b"a,b\n1,x\n2,y\n")
        loaded = load_dataset(dataset_id)
        assert "_rid" in loaded.columns
        assert list(loaded["_rid"]) == list(df["_rid"])
    finally:
        get_settings.cache_clear()


def test_strip_rid_removes_only_rid():
    from app.services.dataset import strip_rid

    df = pd.DataFrame({"_rid": ["r_1", "r_2"], "a": ["1", "2"]})
    out = strip_rid(df)
    assert list(out.columns) == ["a"]
    assert list(out["a"]) == ["1", "2"]
    # original frame untouched
    assert "_rid" in df.columns


def test_strip_rid_noop_without_rid():
    from app.services.dataset import strip_rid

    df = pd.DataFrame({"a": ["1"]})
    out = strip_rid(df)
    assert list(out.columns) == ["a"]


def test_export_strips_rid(client):
    from tests.test_api_and_agents import _start_run as _api_start_run
    from tests.test_api_and_agents import _wait_settled as _api_wait_settled

    findings = Findings(run_id="x", findings=[
        Finding(id="f1", category="duplicates", severity="high", description="dupes"),
    ])
    workflow = _workflow(_step(operation="drop_duplicates", columns=[], addresses=["f1"]))
    run_id, _state = _api_start_run(client, findings, workflow, "Remove duplicate rows.")
    assert client.post(f"/api/runs/{run_id}/plan/approve").status_code == 200
    state = _api_wait_settled(client, run_id)
    assert state["status"] == "done", state.get("error")

    # Exported CSV must not contain the internal _rid column.
    r = client.get(f"/api/runs/{run_id}/export/csv")
    assert r.status_code == 200
    header = r.content.decode("utf-8-sig").splitlines()[0]
    assert "_rid" not in header
    assert "name" in header and "city" in header

    for kind in ("csv", "tsv", "xlsx"):
        r = client.get(f"/api/runs/{run_id}/export/{kind}")
        assert r.status_code == 200
        if kind == "csv":
            header = r.content.decode("utf-8").splitlines()[0]
            assert header == "name,city"
        elif kind == "tsv":
            header = r.content.decode("utf-8").splitlines()[0]
            assert header == "name\tcity"
        else:
            buf = io.BytesIO(r.content)
            df = pd.read_excel(buf, engine="openpyxl")
            assert list(df.columns) == ["name", "city"]


# --- identity-aware diff (v2 Phase 1, Task 2) --------------------------------


def test_diff_row_removal_identity():
    before = pd.DataFrame({"_rid": ["r0", "r1", "r2"], "host": ["Human", "human", "Avian"]})
    after = pd.DataFrame({"_rid": ["r0", "r2"], "host": ["Human", "Avian"]})
    diff = compute_diff(before, after, {"operation": "filter_rows", "columns": ["host"]})
    assert diff.rows_removed == 1
    assert diff.rows_added == 0
    # human → Avian misattribution must NOT occur
    assert diff.cells_changed == 0


def test_diff_row_addition():
    before = pd.DataFrame({"_rid": ["r0"], "host": ["Human"]})
    after = pd.DataFrame({"_rid": ["r0", "r1"], "host": ["Human", "Avian"]})
    diff = compute_diff(before, after, {"operation": "custom_script", "columns": []})
    assert diff.rows_added == 1
    assert diff.rows_removed == 0
    assert diff.cells_changed == 0


def test_diff_cell_change_on_matched_records():
    before = pd.DataFrame({"_rid": ["r0", "r1"], "host": ["human", "Avian"]})
    after = pd.DataFrame({"_rid": ["r0", "r1"], "host": ["Human", "Avian"]})
    diff = compute_diff(before, after, {"operation": "normalize_case", "columns": ["host"]})
    assert diff.cells_changed == 1
    assert diff.rows_removed == 0


# --- profiler exact statistics (v2 Phase 1, Task 3) --------------------------


def test_profiler_null_count_on_full_frame():
    # 200k rows, all nulls in first 100k — sample-based profiler would see 100% null
    vals = [None] * 100_000 + ["x"] * 100_000
    df = pd.DataFrame({"host": vals})
    p = profile(df, sample_seed=42)
    col = next(c for c in p.columns if c.name == "host")
    assert col.null_count == 100_000
    assert abs(col.null_ratio - 0.5) < 0.01
    assert p.exact_null_counts["host"] == 100_000


def test_profiler_kind_inference_avoids_sorted_bias():
    vals = [None] * 500 + ["Human"] * 300 + ["Avian"] * 200
    df = pd.DataFrame({"host": vals})
    p = profile(df)
    col = next(c for c in p.columns if c.name == "host")
    assert col.inferred_kind == "text"
    assert col.distinct_count >= 2


def test_profiler_relationship_uses_seeded_sample(monkeypatch):
    # Relationship analysis must use df.sample(), not df.iloc
    calls = []
    original_sample = pd.DataFrame.sample

    def spy_sample(self, *a, **kw):
        calls.append(kw.get("random_state"))
        return original_sample(self, *a, **kw)

    monkeypatch.setattr(pd.DataFrame, "sample", spy_sample)
    df = pd.DataFrame({"a": range(20_000), "b": range(20_000)})
    profile(df, sample_seed=7)
    assert 7 in calls


def test_diff_employees_identity_safe():
    # End-to-end smoke: _rid identity survives load -> diff, so removing the
    # first row is one removal with zero cell changes (v2 Phase 1, Task 7).
    csv_path = Path(__file__).resolve().parents[2] / "sample_data" / "employees.csv"
    df = load_dataframe(csv_path, "csv")
    df_after = df.iloc[1:].copy()
    diff = compute_diff(df, df_after, {"operation": "filter_rows", "columns": []})
    assert diff.rows_removed == 1
    assert diff.rows_added == 0
    assert diff.cells_changed == 0