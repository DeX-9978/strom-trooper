"""bin_values — bucket numeric values into labeled bins.

Params: column (str, required), bins (list[num], required — ascending edges),
labels (list[str], required — len(bins)-1), new_column (str, default "{column}_bin")
Confidence: high — additive column; values outside edges become null.
"""
from __future__ import annotations

import re

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "column": {"type": "column", "required": True},
    "bins": {"type": "list", "required": True, "help": "Ascending numeric edges"},
    "labels": {"type": "list", "required": True, "help": "len(bins) - 1 labels"},
    "new_column": {"type": "string", "required": False},
}

_CLEAN = re.compile(r"[$,€£]|\b(?:usd|eur|gbp)\b", re.IGNORECASE)


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    col = params["column"]
    bins = [float(b) for b in params["bins"]]
    labels = params["labels"]
    new_column = params.get("new_column") or f"{col}_bin"
    numeric = pd.to_numeric(
        df[col].astype("string").str.replace(_CLEAN, "", regex=True).str.strip(), errors="coerce"
    )
    binned = pd.cut(numeric, bins=bins, labels=labels, right=True, include_lowest=True)
    out = df.copy()
    out[new_column] = binned.astype("string")
    stats = finalize_stats(df, out, 0)
    stats["binned_count"] = int(binned.notna().sum())
    return out, stats
