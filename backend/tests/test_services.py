"""Tests for profiler, dataset service, planner schema, redaction, diff (TASK-052)."""
import os
import time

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
from app.services.diff import compute_diff
from app.services.profiler import profile
from app.services.redaction import Pseudonymizer, data_block, redact_for_llm, sanitize_for_prompt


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
        assert list(loaded.columns) == ["a", "b"]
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