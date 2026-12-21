"""merge_columns — join columns with a separator into a new column.

Params: columns (list[str], required), separator (str, default " "), new_column (str, required),
drop_source (bool, default False)
Confidence: high — additive unless drop_source is set.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True},
    "separator": {"type": "string", "default": " "},
    "new_column": {"type": "string", "required": True},
    "drop_source": {"type": "boolean", "default": False},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    separator = params.get("separator", " ")
    new_column = params["new_column"]
    drop_source = params.get("drop_source", False)
    merged = (
        df[columns].astype("string")
        .fillna("")
        .agg(separator.join, axis=1)
        .str.strip(separator)
        .replace("", pd.NA)
    )
    out = df.copy()
    out[new_column] = merged.astype("string")
    if drop_source:
        out = out.drop(columns=columns)
    return out, finalize_stats(df, out, 0)
