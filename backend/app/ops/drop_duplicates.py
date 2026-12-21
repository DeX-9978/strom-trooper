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
    # _rid is a unique per-row identity column; including it in the default
    # subset would make dedup a silent no-op (v2 Phase 1, Task 1).
    subset = params.get("columns") or [c for c in df.columns if c != "_rid"]
    keep = params.get("keep", "first")
    out = df.drop_duplicates(subset=subset, keep=keep).copy()
    return out, finalize_stats(df, out, 0)
