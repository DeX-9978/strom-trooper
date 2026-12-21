"""allowed_values_map — map raw values onto a controlled vocabulary.

Params: column (str, required), mapping (dict raw->canonical, required),
unmapped ("keep"|"null"|"flag", default "flag")
Confidence: high when the mapping is explicit; unmapped values are reported.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "column": {"type": "column", "required": True},
    "mapping": {"type": "dict", "required": True, "help": "JSON object raw -> canonical"},
    "unmapped": {"type": "enum", "options": ["keep", "null", "flag"], "default": "flag"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    col = params["column"]
    mapping = params["mapping"]
    unmapped_mode = params.get("unmapped", "flag")
    out = df.copy()
    before = out[col]
    s = before.fillna("").astype("string").str.strip()
    lowered = {str(k).lower(): v for k, v in mapping.items()}
    after = s.map(lambda v: lowered.get(v.lower(), None if unmapped_mode == "null" else v)).astype("string")
    unmapped_values = sorted(set(s[~s.str.lower().isin(lowered)].dropna().tolist()))[:10]
    out[col] = after
    changed = int(cells_changed_mask(before, after).sum())
    stats = finalize_stats(df, out, changed)
    stats["unmapped_values"] = unmapped_values
    if unmapped_mode == "flag" and unmapped_values:
        stats["flagged"] = True
    return out, stats
