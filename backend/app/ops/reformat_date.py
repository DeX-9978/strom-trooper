"""reformat_date — parse dates and re-emit in a target format.

Params: columns (list[str], required), target_format (str, default "%Y-%m-%d"),
dayfirst (bool, default False), errors ("coerce"|"flag", default "flag")
Confidence: medium — ambiguous day/month values are flagged in stats
(`ambiguous_count`) rather than silently converted (RISK-007).
"""
from __future__ import annotations

import re
from typing import Any

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True, "help": "Date columns to reformat"},
    "target_format": {"type": "string", "default": "%Y-%m-%d", "help": "Output format, e.g. %Y-%m-%d or YYYY-MM-DD"},
    "dayfirst": {"type": "boolean", "default": False, "help": "Treat 03/04 as 3 April"},
    "errors": {"type": "enum", "options": ["coerce", "flag"], "default": "flag", "help": "Unparseable handling"},
}

_SLASH = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")

# LLMs and users describe date formats in ISO notation ("YYYY-MM-DD"), not
# strftime. Map the common tokens so both spellings work.
_ISO_TOKENS = [
    ("YYYY", "%Y"),
    ("YY", "%y"),
    ("DD", "%d"),
    ("MM", "%m"),
    ("HH", "%H"),
    ("mm", "%M"),
    ("SS", "%S"),
    ("ss", "%S"),
]


def _normalize_format(fmt: str) -> str:
    """Accept ISO-style tokens (YYYY-MM-DD) as well as strftime (%Y-%m-%d)."""
    if "%" in fmt:
        return fmt
    out = fmt
    for token, directive in _ISO_TOKENS:
        out = out.replace(token, directive)
    return out


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    target_format = _normalize_format(params.get("target_format", "%Y-%m-%d"))
    dayfirst = params.get("dayfirst", False)
    errors = params.get("errors", "flag")

    out = df.copy()
    changed = 0
    unparseable: list[str] = []
    ambiguous = 0

    for col in columns:
        before = out[col]
        s = before.astype("string")
        parsed = pd.to_datetime(s, format="mixed", dayfirst=dayfirst, errors="coerce")
        formatted = parsed.dt.strftime(target_format).astype("string")

        # ambiguous slash dates where day/month were swapped relative to a naive US read
        for idx in s.dropna().index:
            v = str(s.loc[idx])
            m = _SLASH.match(v.strip())
            if m:
                a, b = m.group(1), m.group(2)
                if a != b and int(a) <= 12 and int(b) <= 12:
                    ambiguous += 1

        failed = parsed.isna() & s.notna()
        if failed.any():
            unparseable.extend(str(v) for v in s[failed].head(10))

        after = formatted
        if errors == "flag":
            # Keep the original text for cells that did not parse, so flagging
            # never destroys data. Only "coerce" is allowed to null them.
            after = after.mask(failed, before)
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after

    stats = finalize_stats(df, out, changed)
    stats["unparseable_count"] = len(unparseable)
    stats["unparseable_examples"] = unparseable[:10]
    stats["ambiguous_count"] = ambiguous
    if errors == "flag" and unparseable:
        stats["flagged"] = True
    return out, stats
