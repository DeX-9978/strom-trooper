"""normalize_case — standardize text case.

Params: columns (list[str], required), case ("lower"|"upper"|"title", default "lower")
Confidence: high for controlled vocabularies; may merge distinct values (e.g. "NY" vs "ny").
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True, "help": "Columns to normalize"},
    "case": {"type": "enum", "options": ["lower", "upper", "title"], "default": "lower", "help": "Target case"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    case = params.get("case", "lower")
    out = df.copy()
    changed = 0
    for col in columns:
        before = out[col]
        s = before.fillna("").astype("string")
        if case == "lower":
            s = s.str.lower()
        elif case == "upper":
            s = s.str.upper()
        else:
            s = s.str.title()
        after = s.replace("", pd.NA).astype("string")
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    return out, finalize_stats(df, out, changed)
