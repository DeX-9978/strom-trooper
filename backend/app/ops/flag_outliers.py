"""flag_outliers — add a boolean flag column for values outside a range or IQR bounds.

Params: column (str, required), method ("range"|"iqr", default "range"), min (num, optional),
max (num, optional), flag_column (str, default "{column}_outlier")
Confidence: high — additive column only; no values are modified.
"""
from __future__ import annotations

import re

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "column": {"type": "column", "required": True},
    "method": {"type": "enum", "options": ["range", "iqr"], "default": "range"},
    "min": {"type": "number", "required": False},
    "max": {"type": "number", "required": False},
    "flag_column": {"type": "string", "required": False, "help": "Default: {column}_outlier"},
}

_CLEAN = re.compile(r"[$,€£]|\b(?:usd|eur|gbp)\b", re.IGNORECASE)


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    col = params["column"]
    method = params.get("method", "range")
    flag_col = params.get("flag_column") or f"{col}_outlier"
    numeric = pd.to_numeric(
        df[col].astype("string").str.replace(_CLEAN, "", regex=True).str.strip(), errors="coerce"
    )
    if method == "iqr":
        q1, q3 = numeric.quantile(0.25), numeric.quantile(0.75)
        iqr = q3 - q1
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    else:
        lo = params.get("min")
        hi = params.get("max")
        lo = float(lo) if lo is not None else float("-inf")
        hi = float(hi) if hi is not None else float("inf")
    is_outlier = numeric.notna() & ((numeric < lo) | (numeric > hi))
    out = df.copy()
    out[flag_col] = is_outlier.map({True: "true", False: "false"}).astype("string")
    stats = finalize_stats(df, out, 0)
    stats["flagged_count"] = int(is_outlier.sum())
    return out, stats
