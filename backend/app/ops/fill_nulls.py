"""fill_nulls — replace nulls with a constant or forward/back fill.

Params: columns (list[str], required), value (str, optional), method ("constant"|"ffill"|"bfill", default "constant")
Confidence: medium — filling invents data; surfaced in diff as changed cells.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True, "help": "Columns to fill"},
    "method": {"type": "enum", "options": ["constant", "ffill", "bfill"], "default": "constant"},
    "value": {"type": "string", "default": "", "help": "Fill value when method=constant"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    method = params.get("method", "constant")
    value = params.get("value", "")
    out = df.copy()
    changed = 0
    for col in columns:
        before = out[col]
        if method == "ffill":
            after = before.ffill()
        elif method == "bfill":
            after = before.bfill()
        else:
            after = before.fillna(str(value)).astype("string")
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    return out, finalize_stats(df, out, changed)
