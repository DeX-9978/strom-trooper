"""coerce_numeric — convert numeric-looking strings to canonical numbers.

Params: columns (list[str], required), errors ("coerce"|"flag", default "flag"),
strip_currency (bool, default True)
Confidence: medium — non-numeric values become null (coerce) or are flagged.
"""
from __future__ import annotations

import re
from typing import Optional

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True},
    "errors": {"type": "enum", "options": ["coerce", "flag"], "default": "flag"},
    "strip_currency": {"type": "boolean", "default": True},
}

_CLEAN = re.compile(r"[$,€£]|\b(?:usd|eur|gbp)\b", re.IGNORECASE)
# Shorthand magnitudes: "114k" -> 114000, "1.2m" -> 1200000, "3bn" -> 3000000000.
_SUFFIX = re.compile(r"^(?P<num>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>k|m|bn|b)$", re.IGNORECASE)
_MULTIPLIER = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000, "bn": 1_000_000_000}


def _expand_suffix(value: str) -> Optional[str]:
    """Turn a shorthand magnitude into a plain number string, else None."""
    match = _SUFFIX.match(value)
    if not match:
        return None
    scaled = float(match.group("num")) * _MULTIPLIER[match.group("unit").lower()]
    return str(int(scaled)) if scaled == int(scaled) else str(scaled)


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    errors = params.get("errors", "flag")
    strip_currency = params.get("strip_currency", True)
    out = df.copy()
    changed = 0
    failed_examples: list[str] = []
    suffix_parsed = 0
    for col in columns:
        before = out[col]
        s = before.astype("string").str.strip()
        cleaned = s.str.replace(_CLEAN, "", regex=True) if strip_currency else s
        expanded = cleaned.map(lambda v: _expand_suffix(v) if isinstance(v, str) else None)
        suffix_parsed += int(expanded.notna().sum())
        cleaned = cleaned.mask(expanded.notna(), expanded)
        numeric = pd.to_numeric(cleaned, errors="coerce")
        failed = numeric.isna() & s.notna()
        if failed.any():
            failed_examples.extend(str(v) for v in s[failed].head(10))
        after = numeric.map(lambda v: None if pd.isna(v) else (str(int(v)) if v == int(v) else str(v))).astype("string")
        if errors == "flag":
            # Keep the original text for cells that did not parse, so flagging
            # never destroys data. Only "coerce" is allowed to null them.
            after = after.mask(failed, before)
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    stats = finalize_stats(df, out, changed)
    stats["coerce_failures"] = len(failed_examples)
    stats["coerce_failure_examples"] = failed_examples[:10]
    if suffix_parsed:
        stats["suffix_values_expanded"] = suffix_parsed
    if errors == "flag" and failed_examples:
        stats["flagged"] = True
    return out, stats
