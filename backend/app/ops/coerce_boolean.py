"""coerce_boolean — map truthy/falsy tokens to true/false.

Params: columns (list[str], required), true_values (list[str], default standard set),
false_values (list[str], default standard set)
Confidence: high for standard tokens; unmapped values become null.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True},
    "true_values": {"type": "list", "default": ["true", "yes", "y", "t", "1"]},
    "false_values": {"type": "list", "default": ["false", "no", "n", "f", "0"]},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    true_values = {v.lower() for v in params.get("true_values", ["true", "yes", "y", "t", "1"])}
    false_values = {v.lower() for v in params.get("false_values", ["false", "no", "n", "f", "0"])}
    out = df.copy()
    changed = 0
    for col in columns:
        before = out[col]
        s = before.fillna("").astype("string").str.strip().str.lower()

        def map_val(v: str) -> str | None:
            if v in true_values:
                return "true"
            if v in false_values:
                return "false"
            return None

        after = s.map(map_val).astype("string")
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    return out, finalize_stats(df, out, changed)
