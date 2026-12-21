"""parse_dates — parse mixed-format date strings into ISO 8601.

Params: columns (list[str], required), dayfirst (bool, default False)
Confidence: medium — see reformat_date; ambiguous parses are counted in stats.
"""
from __future__ import annotations

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True, "help": "Date columns to parse"},
    "dayfirst": {"type": "boolean", "default": False, "help": "Treat 03/04 as 3 April"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    params = {**params, "target_format": "%Y-%m-%d"}
    from app.ops.reformat_date import apply as reformat_apply

    return reformat_apply(df, params)
