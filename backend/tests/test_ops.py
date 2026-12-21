"""Tests for the built-in ops library (TASK-030)."""
import pandas as pd
import pytest

from app.ops.params import coerce_params
from app.ops.registry import OPERATION_NAMES, apply_operation, get_operation, is_builtin


@pytest.fixture
def df():
    return pd.DataFrame({
        "name": ["  Alice ", "BOB", "carol", "  Alice ", "Dan"],
        "city": ["NYC", "nyc", "  boston", "NYC", ""],
        "salary": ["$92,434", "114k", "64448 USD", "92434", None],
        "date": ["2024-01-15", "15/01/2024", "03/04/2024", "2024-03-01", "not a date"],
        "active": ["yes", "no", "true", "false", "1"],
    })


def test_registry_has_22_ops():
    assert len(OPERATION_NAMES) == 22
    assert all(is_builtin(op) for op in OPERATION_NAMES)


def test_trim_whitespace(df):
    out, stats = apply_operation("trim_whitespace", df, {"columns": ["name"]})
    assert out["name"].tolist()[0] == "Alice"
    assert stats["cells_changed"] >= 2


def test_normalize_case(df):
    out, _ = apply_operation("normalize_case", df, {"columns": ["name"], "case": "lower"})
    assert out["name"].str.strip().tolist()[:3] == ["alice", "bob", "carol"]


def test_normalize_unicode():
    df = pd.DataFrame({"t": ["cafe\u0301", "na\u00efve"]})
    out, stats = apply_operation("normalize_unicode", df, {"columns": ["t"]})
    assert len(out["t"].iloc[0]) == 4
    assert stats["cells_changed"] >= 1


def test_reformat_date_ambiguous(df):
    out, stats = apply_operation("reformat_date", df, {"columns": ["date"], "target_format": "%Y-%m-%d"})
    assert stats["ambiguous_count"] >= 1
    assert stats["unparseable_count"] >= 1


def test_reformat_date_accepts_iso_style_format():
    """The planner writes YYYY-MM-DD; the op must not emit that literal."""
    frame = pd.DataFrame({"d": ["2019-12-28", "03/04/2020", "Dec 5, 2021"]})
    out, stats = apply_operation(
        "reformat_date",
        frame,
        {"columns": ["d"], "target_format": "YYYY-MM-DD", "dayfirst": True, "errors": "flag"},
    )
    assert out["d"].tolist() == ["2019-12-28", "2020-04-03", "2021-12-05"]
    assert stats["unparseable_count"] == 0


def test_remove_null_rows(df):
    out, stats = apply_operation("remove_null_rows", df, {"columns": ["salary"]})
    assert len(out) == 4
    assert stats["rows_removed"] == 1


def test_fill_nulls(df):
    out, _ = apply_operation("fill_nulls", df, {"columns": ["salary"], "value": "unknown"})
    assert out["salary"].isna().sum() == 0


def test_drop_columns(df):
    out, stats = apply_operation("drop_columns", df, {"columns": ["city"]})
    assert "city" not in out.columns
    assert stats["columns_dropped"] == 1


def test_drop_duplicates():
    df = pd.DataFrame({"a": ["1", "1", "2"]})
    out, stats = apply_operation("drop_duplicates", df, {"columns": ["a"]})
    assert len(out) == 2
    assert stats["rows_removed"] == 1


def test_normalize_units(df):
    out, _ = apply_operation("normalize_units", df, {"columns": ["salary"]})
    vals = pd.to_numeric(out["salary"], errors="coerce")
    assert vals.iloc[0] == 92434
    assert vals.iloc[1] == 114000


def test_coerce_numeric(df):
    out, stats = apply_operation("coerce_numeric", df, {"columns": ["salary"]})
    assert pd.to_numeric(out["salary"], errors="coerce").iloc[0] == 92434
    # Every non-null value in the fixture is parseable, including the '114k' shorthand.
    assert stats["coerce_failures"] == 0
    assert stats["suffix_values_expanded"] == 1


def test_coerce_numeric_flag_preserves_unparseable_values():
    """errors='flag' must never destroy data - only 'coerce' may null it."""
    df = pd.DataFrame({"salary": ["100", "n/a", "200"]})
    out, stats = apply_operation("coerce_numeric", df, {"columns": ["salary"], "errors": "flag"})
    assert out["salary"].tolist() == ["100", "n/a", "200"]
    assert stats["flagged"] is True
    assert stats["coerce_failures"] == 1


def test_coerce_numeric_coerce_nulls_unparseable_values():
    df = pd.DataFrame({"salary": ["100", "n/a", "200"]})
    out, _ = apply_operation("coerce_numeric", df, {"columns": ["salary"], "errors": "coerce"})
    assert out["salary"].isna().tolist() == [False, True, False]


def test_coerce_numeric_expands_magnitude_suffixes():
    """Shorthand like '114k' is a real value, not a parse failure."""
    df = pd.DataFrame({"salary": ["114k", "1.2m", "3bn", "$92,434"]})
    out, stats = apply_operation("coerce_numeric", df, {"columns": ["salary"], "errors": "coerce"})
    assert out["salary"].tolist() == ["114000", "1200000", "3000000000", "92434"]
    assert stats["coerce_failures"] == 0
    assert stats["suffix_values_expanded"] == 3


def test_reformat_date_flag_preserves_unparseable_values():
    df = pd.DataFrame({"date": ["2024-01-15", "not a date"]})
    out, stats = apply_operation("reformat_date", df, {"columns": ["date"], "errors": "flag"})
    assert out["date"].tolist() == ["2024-01-15", "not a date"]
    assert stats["flagged"] is True


def test_coerce_boolean(df):
    out, _ = apply_operation("coerce_boolean", df, {"columns": ["active"]})
    assert out["active"].iloc[0] in (True, "true", "True", 1)


def test_allowed_values_map(df):
    out, stats = apply_operation("allowed_values_map", df,
                                 {"column": "active", "mapping": {"yes": "true", "no": "false", "true": "true", "false": "false", "1": "true"}})
    assert set(out["active"].dropna()) <= {"true", "false"}
    assert stats["unmapped_values"] == []


def test_filter_rows(df):
    out, stats = apply_operation("filter_rows", df, {"column": "city", "operator": "eq", "value": "nyc", "action": "keep"})
    assert len(out) == 3
    assert stats["rows_removed"] == 2


def test_merge_columns(df):
    out, _ = apply_operation("merge_columns", df, {"columns": ["name", "city"], "separator": " ", "new_column": "who"})
    assert "who" in out.columns


def test_split_column(df):
    out, _ = apply_operation("split_column", df, {"column": "name", "delimiter": " ", "new_columns": ["a", "b"]})
    assert "a" in out.columns and "b" in out.columns


def test_bin_values(df):
    out, stats = apply_operation("bin_values", df, {"column": "salary", "bins": [0, 50000, 200000], "labels": ["low", "high"]})
    assert stats["binned_count"] >= 3


def test_unknown_op_raises():
    with pytest.raises(KeyError):
        get_operation("nope")


def test_string_dtype_preserved(df):
    out, _ = apply_operation("trim_whitespace", df, {"columns": ["name"]})
    assert str(out["name"].dtype) == "string"


def test_flag_outliers_accepts_planner_columns_shape():
    """Planner emits columns=[...] with empty params; op needs params["column"] (bug fix)."""
    numeric = pd.DataFrame({"salary": [50000, 52000, 51000, 53000, 114000]})
    coerced = coerce_params("flag_outliers", {}, ["salary"])
    coerced["method"] = "iqr"
    out, stats = apply_operation("flag_outliers", numeric, coerced)
    assert "salary_outlier" in out.columns
    assert stats["flagged_count"] >= 1


def test_coerce_params_single_from_params_columns():
    assert coerce_params("filter_rows", {"columns": ["city"]}, None)["column"] == "city"


def test_coerce_params_single_from_step_columns():
    assert coerce_params("bin_values", {}, ["salary"])["column"] == "salary"


def test_coerce_params_plural_from_column():
    assert coerce_params("trim_whitespace", {"column": "name"}, None)["columns"] == ["name"]


def test_coerce_params_plural_from_step_columns():
    assert coerce_params("trim_whitespace", {}, ["name", "city"])["columns"] == ["name", "city"]


def test_coerce_params_explicit_params_win():
    assert coerce_params("filter_rows", {"column": "salary", "columns": ["city"]}, ["city"])["column"] == "salary"


def test_coerce_params_noop_for_other_keys():
    out = coerce_params("regex_replace", {"pattern": "x", "replacement": "y"}, ["name"])
    assert out == {"pattern": "x", "replacement": "y", "columns": ["name"]}