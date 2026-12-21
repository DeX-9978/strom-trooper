"""split_column — split a column by delimiter into new columns.

Params: column (str, required), delimiter (str, default " "), new_columns (list[str], required)
Confidence: high — additive; original column preserved.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "column": {"type": "column", "required": True},
    "delimiter": {"type": "string", "default": " "},
    "new_columns": {"type": "list", "required": True, "help": "Names for the resulting parts"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    col = params["column"]
    delimiter = params.get("delimiter", " ")
    new_columns = params["new_columns"]
    parts = df[col].astype("string").str.split(delimiter, expand=True, regex=False)
    out = df.copy()
    for i, name in enumerate(new_columns):
        out[name] = parts[i].astype("string") if i in parts.columns else pd.NA
    return out, finalize_stats(df, out, 0)
