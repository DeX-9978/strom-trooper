"""regex_replace — replace regex matches with a replacement string.

Params: columns (list[str], required), pattern (str, required), replacement (str, default "")
Confidence: medium — depends on pattern specificity.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True},
    "pattern": {"type": "string", "required": True},
    "replacement": {"type": "string", "default": ""},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    pattern = params["pattern"]
    replacement = params.get("replacement", "")
    out = df.copy()
    changed = 0
    for col in columns:
        before = out[col]
        after = before.astype("string").str.replace(pattern, replacement, regex=True).replace("", pd.NA).astype("string")
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    return out, finalize_stats(df, out, changed)
