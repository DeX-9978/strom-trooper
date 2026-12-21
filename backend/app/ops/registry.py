"""Built-in operation registry (TASK-029, REQ-017).

Each operation module exports `apply(df, params) -> (df_out, stats)` and `PARAM_SCHEMA`.
"""
from __future__ import annotations

from importlib import import_module
from typing import Any, Callable

import pandas as pd

OPERATION_NAMES = [
    "trim_whitespace", "normalize_case", "normalize_unicode", "reformat_date", "parse_dates",
    "remove_null_rows", "fill_nulls", "drop_columns", "drop_duplicates", "normalize_units",
    "standardize_text", "regex_extract", "regex_replace", "coerce_numeric", "coerce_boolean",
    "allowed_values_map", "flag_outliers", "flag_suspicious_values", "filter_rows",
    "split_column", "merge_columns", "bin_values",
]

_registry: dict[str, dict[str, Any]] = {}


def get_operation(name: str) -> dict[str, Any]:
    """Return {'apply': callable, 'param_schema': dict} for a built-in operation."""
    if name not in _registry:
        if name not in OPERATION_NAMES:
            raise KeyError(f"Unknown operation: {name}")
        module = import_module(f"app.ops.{name}")
        _registry[name] = {"apply": module.apply, "param_schema": module.PARAM_SCHEMA}
    return _registry[name]


def is_builtin(name: str) -> bool:
    return name in OPERATION_NAMES


def apply_operation(name: str, df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    return get_operation(name)["apply"](df, params)


def all_param_schemas() -> dict[str, dict]:
    return {name: get_operation(name)["param_schema"] for name in OPERATION_NAMES}
