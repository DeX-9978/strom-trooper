"""Extensible cross-column validation (v2 Phase 3, Task 22).

Cross-column rules are declarative data — a rule names a ``rule_type`` that is
resolved to a handler function through ``RULE_REGISTRY`` at verification time.
Nothing user-authored is ever executed; only registered handlers run.

Built-in handlers:

- ``co_null``: all listed columns are null together (or all populated).
- ``implies``: ``columns[0]`` non-null implies ``columns[1]`` non-null.
- ``mutually_exclusive``: at most one of ``columns`` is non-null per row.
"""
from __future__ import annotations

from typing import Callable, Literal

import pandas as pd
from pydantic import BaseModel, Field

from app.agents.schemas import VerificationCheck


class CrossColumnRule(BaseModel):
    """A declarative cross-column rule resolved via the handler registry."""

    id: str
    description: str
    columns: list[str] = Field(default_factory=list)
    rule_type: str
    parameters: dict = Field(default_factory=dict)
    severity: Literal["error", "warn", "info"] = "warn"


Handler = Callable[[pd.DataFrame, CrossColumnRule], VerificationCheck]

RULE_REGISTRY: dict[str, Handler] = {}


def register_rule(rule_type: str, fn: Handler) -> None:
    """Register a handler for ``rule_type`` (last registration wins)."""
    RULE_REGISTRY[rule_type] = fn


def _check(rule: CrossColumnRule, status: str, message: str,
           evidence: str = "") -> VerificationCheck:
    return VerificationCheck(
        rule_id=rule.id, status=status, message=message, evidence=evidence,
    )


def _co_null(df: pd.DataFrame, rule: CrossColumnRule) -> VerificationCheck:
    mask = df[rule.columns].isna()
    all_null = mask.all(axis=1)
    any_null = mask.any(axis=1)
    bad = int((any_null & ~all_null).sum())
    if bad == 0:
        return _check(rule, "pass", f"co_null holds for {rule.columns}")
    return _check(
        rule, "fail",
        f"{bad} row(s) have some but not all of {rule.columns} null",
        evidence=f"columns={rule.columns}, violating_rows={bad}",
    )


def _implies(df: pd.DataFrame, rule: CrossColumnRule) -> VerificationCheck:
    if len(rule.columns) < 2:
        return _check(rule, "warn", "implies needs at least two columns")
    antecedent, consequent = rule.columns[0], rule.columns[1]
    ant_null = df[antecedent].isna()
    cons_null = df[consequent].isna()
    bad = int((~ant_null & cons_null).sum())
    if bad == 0:
        return _check(
            rule, "pass",
            f"{antecedent} non-null implies {consequent} non-null",
        )
    return _check(
        rule, "fail",
        f"{bad} row(s) have {antecedent} set but {consequent} null",
        evidence=f"antecedent={antecedent}, consequent={consequent}, violating_rows={bad}",
    )


def _mutually_exclusive(df: pd.DataFrame, rule: CrossColumnRule) -> VerificationCheck:
    mask = ~df[rule.columns].isna()
    bad = int((mask.sum(axis=1) > 1).sum())
    if bad == 0:
        return _check(rule, "pass", f"at most one of {rule.columns} is set per row")
    return _check(
        rule, "fail",
        f"{bad} row(s) set more than one of {rule.columns}",
        evidence=f"columns={rule.columns}, violating_rows={bad}",
    )


register_rule("co_null", _co_null)
register_rule("implies", _implies)
register_rule("mutually_exclusive", _mutually_exclusive)


def evaluate_cross_column_rules(df: pd.DataFrame,
                                rules: list[CrossColumnRule]) -> list[VerificationCheck]:
    """Evaluate rules against ``df``; never raises for missing columns.

    A rule whose columns are not all present in ``df`` yields a ``warn`` check
    naming the missing column. An unknown ``rule_type`` raises ``ValueError``.
    """
    checks: list[VerificationCheck] = []
    for rule in rules:
        missing = [c for c in rule.columns if c not in df.columns]
        if missing:
            checks.append(_check(
                rule, "warn",
                f"cross-column rule {rule.id} skipped: missing column(s) "
                f"{', '.join(missing)}",
            ))
            continue
        handler = RULE_REGISTRY.get(rule.rule_type)
        if handler is None:
            raise ValueError(f"Unknown cross-column rule type: {rule.rule_type}")
        checks.append(handler(df, rule))
    return checks
