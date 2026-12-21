"""drop_columns — remove columns from the dataset.

Params: columns (list[str], required)
Confidence: high — explicit, visible in diff as columns_dropped.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True, "help": "Columns to drop"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    out = df.drop(columns=[c for c in params["columns"] if c in df.columns])
    return out, finalize_stats(df, out, 0)
