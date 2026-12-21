"""Param coercion for built-in operations (bridges planner output to op signatures).

The planner emits every step with a plural `columns` list, but seven built-in ops
(allowed_values_map, bin_values, filter_rows, flag_outliers, flag_suspicious_values,
regex_extract, split_column) operate on a single column and read `params["column"]`.
This module reconciles the two shapes before dispatch so a plan step like
{"columns": ["salary"], "params": {}} executes the same as {"params": {"column": "salary"}}.
"""
from __future__ import annotations


def coerce_params(operation: str, params: dict, columns: list[str] | None = None) -> dict:
    """Return params with singular/plural column keys reconciled.

    Rules (first match wins, existing params always take precedence):
    - op needs "column" but params lack it: use params["columns"][0] if present,
      else step.columns[0] if it names exactly one column.
    - op needs "columns" but params lack it: wrap params["column"] or step.columns.

    A param explicitly set to ``None`` counts as absent, because LLMs routinely
    emit ``"column": null`` alongside a populated ``columns`` list.
    """
    from app.ops.registry import get_operation

    schema = get_operation(operation)["param_schema"]
    out = {k: v for k, v in params.items() if v is not None}
    needs_single = "column" in schema
    needs_plural = "columns" in schema

    if needs_single and "column" not in out:
        candidate = None
        pcols = out.get("columns")
        if isinstance(pcols, list) and pcols:
            candidate = pcols[0]
        elif columns:
            candidate = columns[0]
        if candidate is not None:
            out["column"] = candidate

    if needs_plural and "columns" not in out:
        candidate = None
        if isinstance(out.get("column"), str):
            candidate = [out["column"]]
        elif columns:
            candidate = list(columns)
        if candidate is not None:
            out["columns"] = candidate

    return out


def validate_params(
    operation: str,
    params: dict,
    columns: list[str] | None = None,
    known_columns: list[str] | None = None,
) -> list[str]:
    """Return a list of problems with ``params`` for ``operation`` (empty = valid).

    ``columns`` is the step's own column list, used to fill in a missing
    singular/plural column param. ``known_columns`` is the dataset schema, used to
    reject references to columns that do not exist.

    Catches the mistakes that would otherwise only surface as a sandbox traceback
    mid-execution: missing required params, wrong types, ``None`` inside lists,
    values outside an enum, and unknown column names.
    """
    from app.ops.registry import get_operation

    try:
        schema = get_operation(operation)["param_schema"]
    except KeyError:
        return [f"Unknown operation '{operation}'."]

    resolved = coerce_params(operation, params, columns)
    # Drop the singular/plural alias that coercion reconciled away.
    if "column" in schema and "columns" not in schema:
        resolved.pop("columns", None)
    if "columns" in schema and "column" not in schema:
        resolved.pop("column", None)

    errors: list[str] = []
    for name, spec in schema.items():
        kind = spec.get("type", "any")
        value = resolved.get(name)
        if value is None:
            if spec.get("required"):
                if kind == "column":
                    errors.append(
                        f"'{operation}' requires param 'column'. Set params.column to the "
                        f"column name, or list exactly one column in the step's 'columns'."
                    )
                else:
                    errors.append(f"'{operation}' requires param '{name}'.")
            continue
        if kind == "boolean" and not isinstance(value, bool):
            errors.append(f"'{operation}.{name}' must be a boolean, got {value!r}.")
        elif kind == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            errors.append(f"'{operation}.{name}' must be a number, got {value!r}.")
        elif kind in ("string", "column") and not isinstance(value, str):
            errors.append(f"'{operation}.{name}' must be a string, got {value!r}.")
        elif kind == "column" and known_columns is not None and value not in known_columns:
            errors.append(f"'{operation}.{name}' references unknown column '{value}'.")
        elif kind == "columns":
            if not isinstance(value, list) or not value:
                errors.append(f"'{operation}.{name}' must be a non-empty list of columns.")
            elif any(not isinstance(c, str) for c in value):
                errors.append(f"'{operation}.{name}' must contain only column names.")
            elif known_columns is not None:
                for col in value:
                    if col not in known_columns:
                        errors.append(f"'{operation}.{name}' references unknown column '{col}'.")
        elif kind == "enum" and value not in spec.get("options", []):
            errors.append(
                f"'{operation}.{name}' must be one of {spec.get('options')}, got {value!r}."
            )
        elif kind == "list":
            if not isinstance(value, list):
                errors.append(f"'{operation}.{name}' must be a list, got {value!r}.")
            elif any(item is None for item in value):
                errors.append(f"'{operation}.{name}' must not contain null values.")
        elif kind == "dict" and not isinstance(value, dict):
            errors.append(f"'{operation}.{name}' must be an object, got {value!r}.")

    for name in resolved:
        if name not in schema:
            errors.append(f"'{operation}' has no param '{name}'.")
    return errors
