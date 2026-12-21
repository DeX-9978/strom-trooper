"""normalize_units — convert numeric strings with unit suffixes/prefixes to a canonical unit.

Params: columns (list[str], required), target_unit ("plain_number"|"thousands"|"millions", default "plain_number"),
currency_symbols (bool, default True — strip $/€/£ and USD/EUR/GBP tokens)
Confidence: medium — "64448 USD" and "$64,448" both become 64448; "114k" becomes 114000.
"""
from __future__ import annotations

import re

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True},
    "target_unit": {"type": "enum", "options": ["plain_number", "thousands", "millions"], "default": "plain_number"},
    "currency_symbols": {"type": "boolean", "default": True},
}

_CLEAN = re.compile(r"[$,€£]|\b(?:usd|eur|gbp)\b", re.IGNORECASE)
_K_SUFFIX = re.compile(r"^(-?\d+(?:\.\d+)?)\s?k$", re.IGNORECASE)
_M_SUFFIX = re.compile(r"^(-?\d+(?:\.\d+)?)\s?m$", re.IGNORECASE)


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    target = params.get("target_unit", "plain_number")
    strip_currency = params.get("currency_symbols", True)
    out = df.copy()
    changed = 0
    for col in columns:
        before = out[col]
        s = before.fillna("").astype("string").str.strip()

        def convert(v: str) -> str:
            if not v:
                return v
            cleaned = _CLEAN.sub("", v) if strip_currency else v
            cleaned = cleaned.strip()
            m = _K_SUFFIX.match(cleaned)
            if m:
                return str(float(m.group(1)) * 1_000)
            m = _M_SUFFIX.match(cleaned)
            if m:
                return str(float(m.group(1)) * 1_000_000)
            try:
                n = float(cleaned)
            except ValueError:
                return v
            if target == "thousands":
                return str(n / 1_000)
            if target == "millions":
                return str(n / 1_000_000)
            # plain_number: normalize trailing .0
            return str(int(n)) if n == int(n) else str(n)

        after = s.map(convert).replace("", pd.NA).astype("string")
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    return out, finalize_stats(df, out, changed)
