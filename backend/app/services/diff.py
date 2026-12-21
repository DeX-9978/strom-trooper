"""Server-side before/after step diff computation (TASK-033, REQ-019, RISK-007)."""
from __future__ import annotations

import random
import re
from typing import Any, Optional

import pandas as pd
from pydantic import BaseModel, Field

from app.services.profiler import DATE_FORMAT_HINTS

MAX_EXAMPLES = 20
MAX_NULL_EXAMPLES = 10
MAX_AMBIGUOUS_EXAMPLES = 10

_SLASH_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


class DiffExample(BaseModel):
    row_key: str
    column: str
    before: Optional[str] = None
    after: Optional[str] = None


class DiffGroup(BaseModel):
    count: int
    examples: list[DiffExample] = Field(default_factory=list)


class StepDiff(BaseModel):
    cells_changed: int
    rows_removed: int
    rows_added: int = 0
    columns_dropped: list[str] = Field(default_factory=list)
    examples: list[DiffExample] = Field(default_factory=list)
    newly_nulled: DiffGroup
    ambiguous_parses: DiffGroup


def _row_key(df: pd.DataFrame, idx: Any) -> str:
    return f"row#{idx}"


def _is_slash_date(value: str) -> bool:
    return bool(_SLASH_DATE.match(value.strip()))


def _slash_date_ambiguous(before: str, after: Optional[str]) -> bool:
    """A day/month swap occurred if the two slash components were swapped in the output."""
    m = _SLASH_DATE.match(before.strip())
    if not m:
        return False
    a, b = m.group(1), m.group(2)
    if a == b:
        return False
    return bool(after and f"{b}/{a}" in after)


def compute_diff(
    df_before: pd.DataFrame,
    df_after: pd.DataFrame,
    step: dict[str, Any],
    id_col: str = "_rid",
) -> StepDiff:
    """Compute the Gate-2 payload entirely server-side from snapshots (REQ-019).

    When ``id_col`` is present in both frames, records are matched by identity
    so removed/added rows are counted separately and cells are compared only
    between matched records (v2 Phase 1, Task 2). Otherwise falls back to the
    legacy positional comparison.
    """
    if id_col in df_before.columns and id_col in df_after.columns:
        return _identity_diff(df_before, df_after, step, id_col)
    return _positional_diff(df_before, df_after, step)


def _identity_diff(
    df_before: pd.DataFrame,
    df_after: pd.DataFrame,
    step: dict[str, Any],
    id_col: str,
) -> StepDiff:
    rng = random.Random(42)
    operation = step.get("operation", "")
    columns = step.get("columns", [])

    before_ids = set(df_before[id_col])
    after_ids = set(df_after[id_col])
    rows_removed = len(before_ids - after_ids)
    rows_added = len(after_ids - before_ids)

    before_cols, after_cols = list(df_before.columns), list(df_after.columns)
    columns_dropped = [c for c in before_cols if c not in after_cols and c != id_col]

    common_cols = [c for c in before_cols if c in after_cols and c != id_col]

    cells_changed = 0
    changed_examples: list[DiffExample] = []
    newly_nulled_examples: list[DiffExample] = []
    newly_nulled_count = 0
    ambiguous_examples: list[DiffExample] = []
    ambiguous_count = 0

    matched = df_before.merge(df_after, on=id_col, how="inner", suffixes=("_before", "_after"))
    if matched.empty:
        return StepDiff(
            cells_changed=0,
            rows_removed=rows_removed,
            rows_added=rows_added,
            columns_dropped=columns_dropped,
            examples=[],
            newly_nulled=DiffGroup(count=0, examples=[]),
            ambiguous_parses=DiffGroup(count=0, examples=[]),
        )

    for col in common_cols:
        if columns and col not in columns and operation not in (
            "drop_duplicates", "remove_null_rows", "filter_rows", "custom_script",
        ):
            continue
        before_s = matched[f"{col}_before"]
        after_s = matched[f"{col}_after"]
        mask_changed = before_s.fillna("§NA§").astype(str) != after_s.fillna("§NA§").astype(str)
        col_changed = int(mask_changed.sum())
        cells_changed += col_changed

        idxs = list(before_s[mask_changed].index)
        rng.shuffle(idxs)
        for idx in idxs:
            before_v = before_s.iloc[idx]
            after_v = after_s.iloc[idx]
            ex = DiffExample(
                row_key=str(matched[id_col].iloc[idx]),
                column=str(col),
                before=None if pd.isna(before_v) else str(before_v),
                after=None if pd.isna(after_v) else str(after_v),
            )
            if len(changed_examples) < MAX_EXAMPLES:
                changed_examples.append(ex)
            # newly nulled: value present before, null after
            if pd.notna(before_v) and pd.isna(after_v):
                newly_nulled_count += 1
                if len(newly_nulled_examples) < MAX_NULL_EXAMPLES:
                    newly_nulled_examples.append(ex)
            # ambiguous date parses (day/month swaps in slash dates)
            if operation in ("reformat_date", "parse_dates", "custom_script") and isinstance(before_v, str):
                if _slash_date_ambiguous(before_v, None if pd.isna(after_v) else str(after_v)):
                    ambiguous_count += 1
                    if len(ambiguous_examples) < MAX_AMBIGUOUS_EXAMPLES:
                        ambiguous_examples.append(ex)

    return StepDiff(
        cells_changed=cells_changed,
        rows_removed=rows_removed,
        rows_added=rows_added,
        columns_dropped=columns_dropped,
        examples=changed_examples,
        newly_nulled=DiffGroup(count=newly_nulled_count, examples=newly_nulled_examples),
        ambiguous_parses=DiffGroup(count=ambiguous_count, examples=ambiguous_examples),
    )


def _positional_diff(df_before: pd.DataFrame, df_after: pd.DataFrame, step: dict[str, Any]) -> StepDiff:
    """Legacy positional comparison for frames without an identity column."""
    rng = random.Random(42)
    operation = step.get("operation", "")
    columns = step.get("columns", [])

    rows_removed = max(0, len(df_before) - len(df_after))
    before_cols, after_cols = list(df_before.columns), list(df_after.columns)
    columns_dropped = [c for c in before_cols if c not in after_cols]

    common_cols = [c for c in before_cols if c in after_cols]
    n = min(len(df_before), len(df_after))

    cells_changed = 0
    changed_examples: list[DiffExample] = []
    newly_nulled_examples: list[DiffExample] = []
    newly_nulled_count = 0
    ambiguous_examples: list[DiffExample] = []
    ambiguous_count = 0

    b = df_before[common_cols].reset_index(drop=True)
    a = df_after[common_cols].reset_index(drop=True)
    b = b.iloc[:n]
    a = a.iloc[:n]

    for col in common_cols:
        if columns and col not in columns and operation not in (
            "drop_duplicates", "remove_null_rows", "filter_rows", "custom_script",
        ):
            continue
        before_s = b[col]
        after_s = a[col]
        mask_changed = before_s.fillna("§NA§").astype(str) != after_s.fillna("§NA§").astype(str)
        col_changed = int(mask_changed.sum())
        cells_changed += col_changed

        idxs = list(before_s[mask_changed].index)
        rng.shuffle(idxs)
        for idx in idxs:
            before_v = before_s.iloc[idx]
            after_v = after_s.iloc[idx]
            ex = DiffExample(
                row_key=_row_key(df_before, idx),
                column=str(col),
                before=None if pd.isna(before_v) else str(before_v),
                after=None if pd.isna(after_v) else str(after_v),
            )
            if len(changed_examples) < MAX_EXAMPLES:
                changed_examples.append(ex)
            # newly nulled: value present before, null after
            if pd.notna(before_v) and pd.isna(after_v):
                newly_nulled_count += 1
                if len(newly_nulled_examples) < MAX_NULL_EXAMPLES:
                    newly_nulled_examples.append(ex)
            # ambiguous date parses (day/month swaps in slash dates)
            if operation in ("reformat_date", "parse_dates", "custom_script") and isinstance(before_v, str):
                if _slash_date_ambiguous(before_v, None if pd.isna(after_v) else str(after_v)):
                    ambiguous_count += 1
                    if len(ambiguous_examples) < MAX_AMBIGUOUS_EXAMPLES:
                        ambiguous_examples.append(ex)

    return StepDiff(
        cells_changed=cells_changed,
        rows_removed=rows_removed,
        columns_dropped=columns_dropped,
        examples=changed_examples,
        newly_nulled=DiffGroup(count=newly_nulled_count, examples=newly_nulled_examples),
        ambiguous_parses=DiffGroup(count=ambiguous_count, examples=ambiguous_examples),
    )
