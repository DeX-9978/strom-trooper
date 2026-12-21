"""Shared helpers for built-in operations: null handling and stats accounting (TASK-029)."""
from __future__ import annotations

from typing import Any

import pandas as pd


def empty_stats(df_in: pd.DataFrame) -> dict[str, Any]:
    return {
        "rows_in": int(len(df_in)),
        "rows_out": int(len(df_in)),
        "cells_changed": 0,
        "rows_removed": 0,
        "columns_dropped": 0,
    }


def finalize_stats(df_in: pd.DataFrame, df_out: pd.DataFrame, cells_changed: int) -> dict[str, Any]:
    rows_removed = max(0, len(df_in) - len(df_out))
    columns_dropped = max(0, len(df_in.columns) - len(df_out.columns))
    return {
        "rows_in": int(len(df_in)),
        "rows_out": int(len(df_out)),
        "cells_changed": int(cells_changed),
        "rows_removed": rows_removed,
        "columns_dropped": columns_dropped,
    }


def cells_changed_mask(before: pd.Series, after: pd.Series) -> pd.Series:
    """Boolean mask of positions whose value changed (NaN-safe)."""
    return before.fillna("§NA§").astype(str) != after.fillna("§NA§").astype(str)


def to_string_series(s: pd.Series) -> pd.Series:
    return s.astype("string")


NA_FILL_TOKENS = {"", "na", "n/a", "none", "null", "-", "—", "nan"}
