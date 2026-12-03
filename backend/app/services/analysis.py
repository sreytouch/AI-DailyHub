"""Controlled data analysis: pandas operations only, never eval, SQL, or generated code."""

import csv
import json
import math
import zipfile
from io import BytesIO, StringIO
from pathlib import Path

import pandas as pd
from fastapi import HTTPException

from app.schemas.ai import AnalysisPlan

MAX_ROWS = 50000
MAX_COLUMNS = 100
MAX_BYTES = 10 * 1024 * 1024


def clean_value(value):
    if isinstance(value, dict):
        return {str(k): clean_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_value(item) for item in value]
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return None
    if hasattr(value, "item"):
        return clean_value(value.item())
    return value


def safe_zip(data: bytes):
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > 2000 or sum(item.file_size for item in members) > 40_000_000:
                raise ValueError("Archive expands beyond the safe processing limit.")
            if any(item.flag_bits & 1 for item in members):
                raise ValueError("Encrypted archives are not supported.")
            return {item.filename for item in members}
    except zipfile.BadZipFile:
        raise ValueError("The upload is not a valid Office document.") from None


def parse_dataset(data: bytes, filename: str) -> pd.DataFrame:
    suffix = Path(filename).suffix.lower()
    try:
        if not data or len(data) > MAX_BYTES:
            raise ValueError("Upload a nonempty dataset no larger than 10 MiB.")
        if suffix == ".csv":
            text = data.decode("utf-8-sig")
            if "\x00" in text:
                raise ValueError("CSV files must contain UTF-8 text, not binary data.")
            header = next(csv.reader(StringIO(text)))
            names = [name.strip() for name in header]
            if len(set(names)) != len(names) or any(not name for name in names):
                raise ValueError("Column names must be unique and nonempty.")
            frame = pd.read_csv(BytesIO(data), nrows=MAX_ROWS + 1)
        elif suffix == ".xlsx":
            if "xl/workbook.xml" not in safe_zip(data):
                raise ValueError("The file is not a valid XLSX workbook.")
            frame = pd.read_excel(BytesIO(data), engine="openpyxl", nrows=MAX_ROWS + 1)
        elif suffix == ".json":

            def unique_object(pairs):
                row = {}
                for key, value in pairs:
                    if key in row:
                        raise ValueError("JSON objects cannot repeat a column name.")
                    row[key] = value
                return row

            rows = json.loads(data, object_pairs_hook=unique_object)
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError("JSON must be an array of row objects.")
            if any(isinstance(value, (dict, list)) for row in rows for value in row.values()):
                raise ValueError("Nested JSON values are not supported. Use flat row objects.")
            frame = pd.DataFrame(rows)
        else:
            raise ValueError("Upload CSV, XLSX, or a JSON array of records.")
        if frame.empty or len(frame) > MAX_ROWS or len(frame.columns) > MAX_COLUMNS:
            raise ValueError(
                f"Use a nonempty dataset with at most {MAX_ROWS:,} rows and {MAX_COLUMNS} columns."
            )
        frame.columns = [str(column).strip() for column in frame.columns]
        if len(set(frame.columns)) != len(frame.columns) or any(
            not col or len(col) > 200 for col in frame.columns
        ):
            raise ValueError("Column names must be unique, nonempty, and at most 200 characters.")
        return frame
    except (
        ValueError,
        UnicodeError,
        pd.errors.ParserError,
        zipfile.BadZipFile,
        OSError,
        StopIteration,
        csv.Error,
    ) as exc:
        raise HTTPException(
            422,
            str(exc)
            if isinstance(exc, ValueError) and len(str(exc)) < 220
            else "Could not read this dataset. Check its format.",
        ) from None


def profile(frame: pd.DataFrame):
    return clean_value(
        {
            "row_count": len(frame),
            "columns": list(frame.columns),
            "preview": frame.head(10).to_dict(orient="records"),
            "missing_values": frame.isna().sum().to_dict(),
            "duplicate_rows": int(frame.duplicated().sum()),
            "statistics": frame.describe(include="all").to_dict(),
        }
    )


def execute_plan(frame: pd.DataFrame, plan: AnalysisPlan):
    frame = frame.copy()
    for name in [plan.column, plan.group_by, plan.filter.column if plan.filter else None]:
        if name is not None and name not in frame.columns:
            raise HTTPException(422, f"Unknown dataset column: {name[:200]}")
    if plan.filter:
        f = plan.filter
        series = frame[f.column]
        try:
            if f.operator == "contains":
                mask = series.astype(str).str.contains(str(f.value), regex=False, na=False)
            elif f.value is None and f.operator in {"eq", "ne"}:
                mask = series.isna() if f.operator == "eq" else series.notna()
            else:
                mask = {
                    "eq": series.eq,
                    "ne": series.ne,
                    "gt": series.gt,
                    "gte": series.ge,
                    "lt": series.lt,
                    "lte": series.le,
                }[f.operator](f.value)
            frame = frame[mask.fillna(False)]
        except (TypeError, ValueError):
            raise HTTPException(422, "The filter value is incompatible with that column.") from None
    if plan.time_grain:
        if not plan.group_by:
            raise HTTPException(422, "Select a date column as group_by for time grouping.")
        try:
            values = pd.to_datetime(frame[plan.group_by], errors="raise", utc=True, format="mixed")
            frame[plan.group_by] = values.dt.strftime(
                "%Y-%m" if plan.time_grain == "month" else "%Y-%m-%d"
            )
        except (ValueError, TypeError):
            raise HTTPException(422, "The grouping column contains invalid dates.") from None
    operation = plan.operation
    metric = operation if operation != plan.group_by else f"{operation}_value"
    if operation == "missing":
        result = pd.DataFrame(
            {
                "column": frame.columns,
                "missing": frame.isna().sum().values,
                "percentage": frame.isna().mean().fillna(0).values * 100,
            }
        )
    elif operation == "duplicates":
        result = pd.DataFrame(
            [{"duplicate_rows": int(frame.duplicated().sum()), "total_rows": len(frame)}]
        )
    elif operation == "describe":
        if frame.empty:
            result = pd.DataFrame(columns=["statistic", "value"])
        else:
            target = frame[[plan.column]] if plan.column else frame
            label = "statistic" if "statistic" not in target.columns else "statistic_name"
            while label in target.columns:
                label += "_name"
            result = target.describe(include="all").reset_index(names=label)
    elif operation == "count":
        if plan.group_by:
            grouped = frame.groupby(plan.group_by, dropna=False)
            counts = grouped[plan.column].count() if plan.column else grouped.size()
            result = counts.reset_index(name=metric)
        else:
            result = pd.DataFrame(
                [{"count": int(frame[plan.column].count()) if plan.column else len(frame)}]
            )
    else:
        if not plan.column:
            raise HTTPException(422, "This aggregation requires a numeric column.")
        if not pd.api.types.is_numeric_dtype(frame[plan.column]) or pd.api.types.is_bool_dtype(
            frame[plan.column]
        ):
            raise HTTPException(422, "Select a numeric column for this aggregation.")
        if plan.column == plan.group_by:
            raise HTTPException(422, "Choose different aggregation and grouping columns.")
        if plan.group_by:
            grouped = frame.groupby(plan.group_by, dropna=False)[plan.column]
            aggregated = grouped.sum(min_count=1) if operation == "sum" else grouped.agg(operation)
            result = aggregated.reset_index(name=metric)
        else:
            aggregate = (
                frame[plan.column].sum(min_count=1)
                if operation == "sum"
                else getattr(frame[plan.column], operation)()
            )
            result = pd.DataFrame([{operation: aggregate}])
    numeric = list(result.select_dtypes(include="number").columns)
    measure = metric if metric in numeric else (numeric[0] if numeric else None)
    if plan.time_grain and plan.group_by in result.columns:
        result = result.sort_values(plan.group_by, kind="stable")
    elif measure and plan.sort:
        result = result.sort_values(measure, ascending=plan.sort == "asc", kind="stable")
    result = result.head(plan.limit)
    rows = clean_value(result.to_dict(orient="records"))
    columns = list(result.columns)
    x = (
        plan.group_by
        if plan.group_by in columns
        else next(
            (col for col in columns if col not in numeric), columns[0] if columns else "label"
        )
    )
    y = measure or (columns[-1] if columns else "value")
    return {
        "plan": plan.model_dump(mode="json"),
        "result": rows,
        "columns": columns,
        "summary": f"Computed {operation} from {len(frame):,} matching rows; showing {len(rows)} result rows. Missing numeric values are excluded from aggregations.",
        "chart": {"type": "line" if plan.time_grain else "bar", "x": x, "y": y},
        "computed": True,
    }
