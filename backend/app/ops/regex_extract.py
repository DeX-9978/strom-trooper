"""regex_extract — extract the first regex match (or group) into a new column.

Params: column (str, required), pattern (str, required), new_column (str, required)
Confidence: medium — non-matching rows get null in the new column.
"""
from __future__ import annotations

import re

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "column": {"type": "column", "required": True},
    "pattern": {"type": "string", "required": True, "help": "Regex with optional capture group"},
    "new_column": {"type": "string", "required": True},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    col = params["column"]
    pattern = params["pattern"]
    new_col = params["new_column"]
    extracted = df[col].astype("string").str.extract(pattern, expand=False)
    out = df.copy()
    out[new_col] = extracted.astype("string")
    return out, finalize_stats(df, out, int(extracted.notna().sum()))
