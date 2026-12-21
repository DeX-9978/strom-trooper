"""drop_duplicates — remove exact duplicate rows.

Params: columns (list[str], optional — subset for duplicate detection; default: all), keep ("first"|"last", default "first")
Confidence: high — exact-match only; fuzzy dedup is a v2 operation.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": False, "help": "Subset for duplicate detection"},
    "keep": {"type": "enum", "options": ["first", "last"], "default": "first"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    subset = params.get("columns") or None
    keep = params.get("keep", "first")
    out = df.drop_duplicates(subset=subset, keep=keep).copy()
    return out, finalize_stats(df, out, 0)
