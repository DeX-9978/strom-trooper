"""trim_whitespace — strip leading/trailing whitespace (incl. tabs) from values.

Params: columns (list[str], required)
Confidence: high — lossless for display purposes; never nulls a non-null value.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True, "help": "Columns to trim"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    out = df.copy()
    changed = 0
    for col in columns:
        before = out[col]
        after = before.fillna("").astype("string").str.strip().replace("", pd.NA).astype("string")
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    return out, finalize_stats(df, out, changed)
