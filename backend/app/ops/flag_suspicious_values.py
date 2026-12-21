"""flag_suspicious_values — flag values matching suspicious patterns (emails in name
columns, placeholder tokens, mixed scripts, etc.).

Params: column (str, required), patterns (list[str], required — regexes),
flag_column (str, default "{column}_suspicious")
Confidence: medium — pattern-based; review flagged examples in the diff.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "column": {"type": "column", "required": True},
    "patterns": {"type": "list", "required": True, "help": "Regexes treated as suspicious"},
    "flag_column": {"type": "string", "required": False},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    col = params["column"]
    patterns = params["patterns"]
    flag_col = params.get("flag_column") or f"{col}_suspicious"
    s = df[col].astype("string")
    suspicious = pd.Series(False, index=df.index)
    for pattern in patterns:
        suspicious |= s.str.contains(pattern, regex=True, na=False)
    out = df.copy()
    out[flag_col] = suspicious.map({True: "true", False: "false"}).astype("string")
    stats = finalize_stats(df, out, 0)
    stats["flagged_count"] = int(suspicious.sum())
    return out, stats
