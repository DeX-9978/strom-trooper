"""filter_rows — keep/remove rows matching a condition.

Params: column (str, required), operator ("eq"|"neq"|"contains"|"gt"|"lt"|"gte"|"lte"|"regex", required),
value (str|num, required), action ("keep"|"remove", default "keep")
Confidence: medium — row removal is visible in the diff.
"""
from __future__ import annotations

import re

import pandas as pd

from app.ops.common import finalize_stats

PARAM_SCHEMA = {
    "column": {"type": "column", "required": True},
    "operator": {"type": "enum", "options": ["eq", "neq", "contains", "gt", "lt", "gte", "lte", "regex"], "required": True},
    "value": {"type": "string", "required": True},
    "action": {"type": "enum", "options": ["keep", "remove"], "default": "keep"},
}

_CLEAN = re.compile(r"[$,€£]|\b(?:usd|eur|gbp)\b", re.IGNORECASE)


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    col = params["column"]
    op = params["operator"]
    value = params["value"]
    action = params.get("action", "keep")
    s = df[col].astype("string").str.strip()

    if op == "eq":
        mask = s.str.lower() == str(value).lower()
    elif op == "neq":
        mask = s.str.lower() != str(value).lower()
    elif op == "contains":
        mask = s.str.contains(str(value), case=False, regex=False, na=False)
    elif op == "regex":
        mask = s.str.contains(str(value), regex=True, na=False)
    else:
        numeric = pd.to_numeric(s.str.replace(_CLEAN, "", regex=True), errors="coerce")
        threshold = float(value)
        mask = {"gt": numeric > threshold, "lt": numeric < threshold,
                "gte": numeric >= threshold, "lte": numeric <= threshold}[op]

    if action == "remove":
        mask = ~mask
    out = df[mask.fillna(False)].copy()
    return out, finalize_stats(df, out, 0)
