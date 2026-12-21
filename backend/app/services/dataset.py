"""Multi-format dataset ingestion and normalized Parquet storage (TASK-010, REQ-010, SEC-004)."""
from __future__ import annotations

import io
import os
import re
import uuid
from pathlib import Path

import pandas as pd

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger("dataset")

ALLOWED_EXTENSIONS = {".csv", ".tsv", ".json", ".jsonl", ".parquet", ".xlsx"}

FORMAT_BY_EXTENSION = {
    ".csv": "csv",
    ".tsv": "tsv",
    ".json": "json",
    ".jsonl": "jsonl",
    ".parquet": "parquet",
    ".xlsx": "xlsx",
}

_DATASET_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class UnsupportedFormatError(ValueError):
    pass


class DatasetNotFoundError(LookupError):
    pass


class EmptyDatasetError(ValueError):
    pass


def detect_format(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in FORMAT_BY_EXTENSION:
        raise UnsupportedFormatError(
            f"Unsupported extension '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}"
        )
    return FORMAT_BY_EXTENSION[ext]


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Coerce every column to string dtype with empty strings as NaN (REQ-010)."""
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    for col in df.columns:
        s = df[col]
        if pd.api.types.is_string_dtype(s) is False or s.dtype == object:
            s = s.astype("string").fillna("")
        else:
            s = s.astype("string").fillna("")
        s = s.str.replace("\x00", "", regex=False)
        df[col] = s.replace("", pd.NA).astype("string")
    return df


def load_dataframe(source: Path | io.BytesIO, fmt: str) -> pd.DataFrame:
    """Load a file or in-memory buffer into a normalized string-dtype DataFrame.

    Every loaded frame gets a persistent ``_rid`` record identity column
    (v2 Phase 1, Task 1). Existing ``_rid`` values are preserved so parquet
    round-trips keep stable record ids.
    """
    if fmt == "csv":
        df = pd.read_csv(source, dtype=str, keep_default_na=False, na_values=[""], encoding="utf-8-sig")
    elif fmt == "tsv":
        df = pd.read_csv(source, sep="\t", dtype=str, keep_default_na=False, na_values=[""], encoding="utf-8-sig")
    elif fmt == "json":
        df = pd.read_json(source)
    elif fmt == "jsonl":
        df = pd.read_json(source, lines=True)
    elif fmt == "parquet":
        df = pd.read_parquet(source)
    elif fmt == "xlsx":
        df = pd.read_excel(source, sheet_name=0, engine="openpyxl")
    else:
        raise UnsupportedFormatError(f"Unknown format: {fmt}")
    df = _normalize(df)
    if "_rid" not in df.columns:
        df.insert(0, "_rid", [f"r_{uuid.uuid4().hex[:12]}" for _ in range(len(df))])
    return df


def strip_rid(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of ``df`` without the internal ``_rid`` column."""
    return df.drop(columns=["_rid"], errors="ignore").copy()


def save_dataset(filename: str, content: bytes) -> tuple[str, pd.DataFrame, str]:
    """Parse an upload in memory and persist it as normalized Parquet.

    Returns (dataset_id, dataframe, format). Stored under
    {data_dir}/datasets/{dataset_id}.parquet; filenames are UUID-based with no
    user-controlled paths (SEC-004).
    """
    fmt = detect_format(filename)
    df = load_dataframe(io.BytesIO(content), fmt)
    if df.empty:
        raise EmptyDatasetError("Uploaded file contains no rows")
    dataset_id = uuid.uuid4().hex
    root = datasets_root()
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{dataset_id}.parquet"
    tmp = root / f"{dataset_id}.parquet.tmp"
    try:
        df.to_parquet(tmp, index=False)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    logger.info(
        "dataset.stored dataset_id=%s fmt=%s rows=%s bytes=%s",
        dataset_id, fmt, len(df), len(content),
    )
    return dataset_id, df, fmt


def load_dataset(dataset_id: str) -> pd.DataFrame:
    """Load a stored normalized dataset by id."""
    if not _DATASET_ID_RE.fullmatch(dataset_id or ""):
        raise DatasetNotFoundError(dataset_id)
    path = datasets_root() / f"{dataset_id}.parquet"
    if not path.exists():
        raise DatasetNotFoundError(dataset_id)
    df = pd.read_parquet(path)
    for col in df.columns:
        df[col] = df[col].astype("string")
    return df


def datasets_root() -> Path:
    return Path(get_settings().data_dir) / "datasets"


def runs_root() -> Path:
    return Path(get_settings().data_dir) / "runs"
