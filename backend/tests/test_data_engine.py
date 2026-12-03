"""Real arithmetic and hostile uploads exercise the allowlisted analysis engine."""

import json
import zipfile
from io import BytesIO

import pandas as pd
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.ai import AnalysisPlan
from app.services.analysis import clean_value, execute_plan, parse_dataset, profile, safe_zip


@pytest.fixture
def sales():
    return parse_dataset(
        b"category,sales,date\nA,20,2026-01-02\nB,30,2026-01-08\nA,10,2026-02-10\nB,,2026-02-11\n",
        "sales.csv",
    )


def test_profile_uses_real_rows_and_missing_values(sales):
    result = profile(sales)
    assert result["row_count"] == 4
    assert result["missing_values"] == {"category": 0, "sales": 1, "date": 0}
    assert result["statistics"]["sales"]["mean"] == 20
    assert result["preview"][-1]["sales"] is None
    assert result["duplicate_rows"] == 0
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(
    ("operation", "expected"),
    [("sum", 60), ("mean", 20), ("median", 20), ("min", 10), ("max", 30), ("count", 3)],
)
def test_scalar_numeric_results(sales, operation, expected):
    result = execute_plan(sales, AnalysisPlan(operation=operation, column="sales"))
    assert result["computed"] is True
    assert result["result"] == [{operation: expected}]
    json.dumps(result, allow_nan=False)


def test_grouping_and_filtered_results_do_not_change_source(sales):
    original = sales.copy(deep=True)
    result = execute_plan(
        sales,
        AnalysisPlan(
            operation="sum",
            column="sales",
            group_by="category",
            filter={"column": "sales", "operator": "gt", "value": 10},
        ),
    )
    assert result["result"] == [{"category": "B", "sum": 30.0}, {"category": "A", "sum": 20.0}]
    pd.testing.assert_frame_equal(sales, original)


def test_grouped_count_distinguishes_rows_from_present_values(sales):
    all_rows = execute_plan(sales, AnalysisPlan(operation="count", group_by="category"))
    present_values = execute_plan(
        sales, AnalysisPlan(operation="count", column="sales", group_by="category")
    )
    assert all_rows["result"] == [{"category": "A", "count": 2}, {"category": "B", "count": 2}]
    assert present_values["result"] == [
        {"category": "A", "count": 2},
        {"category": "B", "count": 1},
    ]


def test_missing_percentages_and_duplicate_count(sales):
    result = execute_plan(sales, AnalysisPlan(operation="missing"))
    assert {row["column"]: row["percentage"] for row in result["result"]}["sales"] == 25
    duplicated = pd.concat([sales, sales.iloc[:1]], ignore_index=True)
    assert execute_plan(duplicated, AnalysisPlan(operation="duplicates"))["result"] == [
        {"duplicate_rows": 1, "total_rows": 5}
    ]


def test_monthly_chart_is_chronological_even_when_values_decline(sales):
    result = execute_plan(
        sales, AnalysisPlan(operation="sum", column="sales", group_by="date", time_grain="month")
    )
    assert result["result"] == [{"date": "2026-01", "sum": 50.0}, {"date": "2026-02", "sum": 10.0}]
    assert result["chart"] == {"type": "line", "x": "date", "y": "sum"}


@pytest.mark.parametrize("column", ["__class__", "sales; DROP TABLE users", "unknown"])
def test_unrecognized_column_is_not_interpreted(sales, column):
    with pytest.raises(HTTPException) as error:
        execute_plan(sales, AnalysisPlan(operation="sum", column=column))
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"operation": "eval", "column": "sales"},
        {"operation": "count", "code": "import os"},
        {"operation": "count", "limit": 101},
        {"operation": "count", "limit": 0},
        {"operation": "count", "filter": {"column": "sales", "operator": "__import__", "value": 1}},
    ],
)
def test_only_approved_plan_fields_and_operations(payload):
    with pytest.raises(ValidationError):
        AnalysisPlan.model_validate(payload)


def test_literal_contains_is_not_regular_expression():
    frame = pd.DataFrame({"text": ["a.*", "abc", "a"]})
    result = execute_plan(
        frame,
        AnalysisPlan(
            operation="count", filter={"column": "text", "operator": "contains", "value": ".*"}
        ),
    )
    assert result["result"] == [{"count": 1}]


def test_empty_filter_and_all_missing_sum_do_not_fabricate_values(sales):
    result = execute_plan(
        sales,
        AnalysisPlan(
            operation="sum",
            column="sales",
            filter={"column": "category", "operator": "eq", "value": "missing"},
        ),
    )
    assert result["result"] == [{"sum": None}]
    frame = pd.DataFrame({"x": [float("nan")]})
    assert execute_plan(frame, AnalysisPlan(operation="sum", column="x"))["result"] == [
        {"sum": None}
    ]


def test_bad_dates_and_nonnumeric_aggregation_are_validation_errors(sales):
    for plan in [
        AnalysisPlan(operation="sum", column="category"),
        AnalysisPlan(operation="sum", column="sales", group_by="category", time_grain="month"),
    ]:
        with pytest.raises(HTTPException) as error:
            execute_plan(sales, plan)
        assert error.value.status_code == 422


def test_json_and_xlsx_uploads_produce_same_actual_data():
    records = [{"category": "A", "sales": 10}, {"category": "B", "sales": 20}]
    frame = parse_dataset(json.dumps(records).encode(), "sales.json")
    output = BytesIO()
    frame.to_excel(output, index=False)
    excel = parse_dataset(output.getvalue(), "sales.xlsx")
    pd.testing.assert_frame_equal(frame, excel)


@pytest.mark.parametrize(
    ("data", "filename"),
    [
        (b"", "empty.csv"),
        (b"binary\x00data", "data.csv"),
        (b"a,a\n1,2", "duplicate.csv"),
        (b" a,a \n1,2", "duplicate.csv"),
        (b"a,\n1,2", "blank.csv"),
        (b'{"rows": []}', "not-array.json"),
        (b'[{"x": [1,2]}]', "nested.json"),
        (b'[{"x": 1, "x": 2}]', "duplicate.json"),
        (b"not a zip", "data.xlsx"),
        (b"a\n1", "data.py"),
        (b"a\n1", "data.xls"),
        (b"[]", "empty.json"),
    ],
)
def test_malformed_and_unsupported_uploads_fail_cleanly(data, filename):
    with pytest.raises(HTTPException) as error:
        parse_dataset(data, filename)
    assert error.value.status_code == 422


def test_limits_bound_dataset_size():
    with pytest.raises(HTTPException):
        parse_dataset(b"x" * (10 * 1024 * 1024 + 1), "large.csv")
    with pytest.raises(HTTPException):
        parse_dataset(b"x\n" + b"1\n" * 50001, "rows.csv")
    with pytest.raises(HTTPException):
        parse_dataset(json.dumps([{f"c{i}": 1 for i in range(101)}]).encode(), "wide.json")


def test_zip_expansion_and_wrong_office_file_are_rejected():
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("huge.txt", b"0" * 40_000_001)
    with pytest.raises(ValueError, match="safe processing"):
        safe_zip(output.getvalue())
    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("word/document.xml", "not an xlsx")
    with pytest.raises(HTTPException):
        parse_dataset(output.getvalue(), "wrong.xlsx")


def test_json_cleaning_never_returns_nonfinite_numbers():
    result = clean_value({"a": float("inf"), "b": float("nan"), "c": pd.NA, "d": pd.NaT})
    assert result == {"a": None, "b": None, "c": None, "d": None}
    json.dumps(result, allow_nan=False)


def test_numeric_group_labels_do_not_replace_computed_chart_values():
    frame = pd.DataFrame({"code": [1, 2, 2], "sales": [100, 20, 30]})
    result = execute_plan(frame, AnalysisPlan(operation="sum", column="sales", group_by="code"))
    assert result["result"] == [{"code": 1, "sum": 100}, {"code": 2, "sum": 50}]
    assert result["chart"]["x"] == "code"
    assert result["chart"]["y"] == "sum"


@pytest.mark.parametrize("operation", ["count", "sum"])
def test_column_named_after_operation_does_not_collide(operation):
    frame = pd.DataFrame({operation: ["A", "A", "B"], "sales": [10, 20, 40]})
    result = execute_plan(
        frame, AnalysisPlan(operation=operation, column="sales", group_by=operation)
    )
    assert result["columns"] == [operation, f"{operation}_value"]
    assert result["chart"]["y"] == f"{operation}_value"


def test_describe_accepts_a_column_named_statistic():
    frame = pd.DataFrame({"statistic": [1, 2, 3]})
    result = execute_plan(frame, AnalysisPlan(operation="describe"))
    assert result["columns"] == ["statistic_name", "statistic"]
