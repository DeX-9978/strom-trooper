"""standardize_text — collapse internal whitespace and optionally strip punctuation.

Params: columns (list[str], required), collapse_whitespace (bool, default True),
remove_punctuation (bool, default False)
Confidence: high for whitespace; punctuation removal can merge distinct values.
"""
from __future__ import annotations

import re

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True},
    "collapse_whitespace": {"type": "boolean", "default": True},
    "remove_punctuation": {"type": "boolean", "default": False},
}

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\s]")


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    collapse = params.get("collapse_whitespace", True)
    strip_punct = params.get("remove_punctuation", False)
    out = df.copy()
    changed = 0
    for col in columns:
        before = out[col]
        s = before.fillna("").astype("string")
        if collapse:
            s = s.str.replace(_WS, " ", regex=True).str.strip()
        if strip_punct:
            s = s.str.replace(_PUNCT, "", regex=True)
        after = s.replace("", pd.NA).astype("string")
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    return out, finalize_stats(df, out, changed)
