"""remove_null_rows — drop rows where any/all/selected columns are null.

Params: columns (list[str], optional — default: any column), how ("any"|"all", default "any")
Confidence: high — row removal is visible in the diff; no value mutation.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": False, "help": "Null check columns (default: all)"},
    "how": {"type": "enum", "options": ["any", "all"], "default": "any", "help": "Drop if any/all are null"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params.get("columns") or list(df.columns)
    how = params.get("how", "any")
    subset = df[columns]
    mask = subset.isna().any(axis=1) if how == "any" else subset.isna().all(axis=1)
    out = df[~mask].copy()
    return out, finalize_stats(df, out, 0)
