"""Seeded-random-sample dataset/column profiling (TASK-011, REQ-015)."""
from __future__ import annotations

import re
from typing import Any, Literal, Optional

import pandas as pd
from pydantic import BaseModel, Field

PROFILE_SAMPLE_ROWS = 100_000

# --- kind inference -----------------------------------------------------------

_NUM_RE = re.compile(r"^[+-]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?([eE][+-]?\d+)?$")
_MONEY_RE = re.compile(r"^[$€£]\s?\d{1,3}(,\d{3})*(\.\d+)?$|^\d+(\.\d+)?\s?(usd|eur|gbp|k|m)$", re.IGNORECASE)
_DATE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$"          # ISO
    r"|^\d{1,2}/\d{1,2}/\d{2,4}$"                               # slash dates (ambiguous)
    r"|^\d{1,2}-[A-Za-z]{3,9}-\d{2,4}$"                         # 04-Mar-2024
    r"|^\d{8}$"                                                  # 20240304
    r"|^[A-Za-z]{3,9} \d{1,2},? \d{4}$"                          # March 04, 2024
)
_BOOL_RE = re.compile(r"^(true|false|yes|no|y|n|t|f|0|1)$", re.IGNORECASE)
_ID_RE = re.compile(r"^[A-Za-z]{2,6}[-_]?\d{3,}$")

DATE_FORMAT_HINTS = [
    ("%Y-%m-%d", r"^\d{4}-\d{2}-\d{2}$"),
    ("%m/%d/%Y", r"^\d{1,2}/\d{1,2}/\d{4}$"),
    ("%d-%b-%Y", r"^\d{1,2}-[A-Za-z]{3}-\d{4}$"),
    ("%Y%m%d", r"^\d{8}$"),
    ("%B %d, %Y", r"^[A-Za-z]{3,9} \d{1,2}, \d{4}$"),
]


class ColumnProfile(BaseModel):
    name: str
    inferred_kind: Literal["text", "number", "date", "boolean", "identifier"]
    null_count: int
    null_ratio: float
    distinct_count: int
    min_length: int
    max_length: int
    sample_values: list[str] = Field(default_factory=list)
    top_value_frequencies: list[dict[str, Any]] = Field(default_factory=list)
    detected_date_formats: list[str] = Field(default_factory=list)
    detected_outliers_hint: list[str] = Field(default_factory=list)
    sample_seed_used: int = 42
    sampled_from_full: bool = False


class DatasetProfile(BaseModel):
    row_count: int
    column_count: int
    duplicate_row_count: int
    columns: list[ColumnProfile]
    sample_seed: int
    sample_fraction: float = 1.0
    profiled_row_count: int
    exact_null_counts: dict[str, int] = Field(default_factory=dict)
    relationships: list[dict[str, Any]] = Field(default_factory=list)


def _infer_kind(s: pd.Series, sample_seed: int = 42) -> str:
    """Kind inference tolerant of a minority of malformed values (TASK-011).

    A column is typed when >=80% of non-null values match the pattern; the
    remaining values are treated as dirty data the curation ops will fix.
    Uses a seeded random sample so sorted/biased row order cannot skew typing.
    """
    non_null = s[~_null_mask(s)]
    if non_null.empty:
        return "text"
    sample = non_null.astype(str).sample(min(1_000, len(non_null)), random_state=sample_seed)
    if sample.str.match(_BOOL_RE).mean() > 0.95:
        return "boolean"
    if sample.str.match(_ID_RE).mean() > 0.9 and sample.nunique() > len(sample) * 0.9:
        return "identifier"
    if sample.str.match(_DATE_RE).mean() > 0.8:
        return "date"
    if (sample.str.match(_NUM_RE) | sample.str.match(_MONEY_RE)).mean() > 0.8:
        return "number"
    return "text"


def _null_mask(s: pd.Series) -> pd.Series:
    """Nulls = pandas NA plus empty/whitespace-only strings (TASK-011)."""
    return s.isna() | s.astype("string").str.strip().eq("").fillna(False)


def _detect_date_formats(s: pd.Series) -> list[str]:
    non_null = s.dropna().astype(str)
    hints: list[str] = []
    for fmt, pattern in DATE_FORMAT_HINTS:
        if non_null.empty:
            break
        if non_null.str.match(pattern).mean() > 0.5:
            hints.append(fmt)
    return hints


def _outlier_hint(s: pd.Series, kind: str) -> list[str]:
    if kind != "number":
        return []
    numeric = pd.to_numeric(
        s.dropna().astype(str).str.replace(r"[$,€£]|\s?(?:usd|eur|gbp)", "", regex=True, case=False).str.strip(),
        errors="coerce",
    ).dropna()
    if len(numeric) < 10:
        return []
    q1, q3 = numeric.quantile(0.25), numeric.quantile(0.75)
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    outliers = numeric[(numeric < lo) | (numeric > hi)]
    return [str(v) for v in outliers.unique()[:5]]


def _find_relationships(df: pd.DataFrame, sample_seed: int = 42) -> list[dict[str, Any]]:
    """Correlation pairs from a seeded random sample (not a head slice)."""
    numeric = pd.DataFrame()
    for col in df.columns:
        numeric[col] = pd.to_numeric(
            df[col].astype("string").str.replace(r"[$,€£]|,(?=\d{3})", "", regex=True).str.strip(),
            errors="coerce",
        )
    numeric = numeric.dropna(axis=1, how="all").dropna(axis=0)
    if numeric.shape[1] < 2 or len(numeric) < 10:
        return []
    sample = numeric.sample(min(10_000, len(numeric)), random_state=sample_seed)
    corr = sample.corr()
    relationships: list[dict[str, Any]] = []
    cols = list(corr.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            r = corr.loc[a, b]
            if pd.notna(r) and abs(r) >= 0.7:
                relationships.append({
                    "columns": [a, b],
                    "correlation": round(float(r), 4),
                })
    return relationships


def profile(df: pd.DataFrame, sample_seed: int = 42) -> DatasetProfile:
    """Profile a string-dtype DataFrame.

    Exact statistics (row count, duplicate count, null counts) are computed on
    the full frame; only inference and analysis use a seeded random sample
    above PROFILE_SAMPLE_ROWS rows (v2 Phase 1, Task 3).
    """
    row_count = len(df)

    # Exact statistics — always on the full frame.
    duplicate_row_count = int(df.duplicated().sum())
    exact_null_counts = {str(col): int(_null_mask(df[col]).sum()) for col in df.columns}

    # Working sample for inference and analysis.
    sampled_from_full = False
    if row_count > PROFILE_SAMPLE_ROWS:
        df_sample = df.sample(n=PROFILE_SAMPLE_ROWS, random_state=sample_seed)
        sample_fraction = PROFILE_SAMPLE_ROWS / row_count
        sampled_from_full = True
    else:
        df_sample = df
        sample_fraction = 1.0

    columns: list[ColumnProfile] = []
    for col in df_sample.columns:
        s = df_sample[col]
        null_mask = _null_mask(s)
        non_null = s[~null_mask]
        kind = _infer_kind(s, sample_seed)
        top = non_null.value_counts().head(10)
        columns.append(
            ColumnProfile(
                name=str(col),
                inferred_kind=kind,
                null_count=exact_null_counts[str(col)],
                null_ratio=round(exact_null_counts[str(col)] / row_count, 6) if row_count else 0.0,
                distinct_count=int(non_null.nunique()),
                min_length=int(non_null.astype(str).str.len().min()) if len(non_null) else 0,
                max_length=int(non_null.astype(str).str.len().max()) if len(non_null) else 0,
                sample_values=[str(v) for v in non_null.sample(min(10, len(non_null)), random_state=sample_seed).tolist()],
                top_value_frequencies=[{"value": str(v), "count": int(c)} for v, c in top.items()],
                detected_date_formats=_detect_date_formats(s) if kind == "date" else [],
                detected_outliers_hint=_outlier_hint(s, kind),
                sample_seed_used=sample_seed,
                sampled_from_full=sampled_from_full,
            )
        )
    return DatasetProfile(
        row_count=row_count,
        column_count=len(df.columns),
        duplicate_row_count=duplicate_row_count,
        columns=columns,
        sample_seed=sample_seed,
        sample_fraction=round(sample_fraction, 4),
        profiled_row_count=len(df_sample),
        exact_null_counts=exact_null_counts,
        relationships=_find_relationships(df, sample_seed),
    )