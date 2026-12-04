import csv
import io
import math
import zipfile
from collections import defaultdict
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd
from openpyxl.utils.exceptions import InvalidFileException
from config import settings as app_settings
from fastapi import HTTPException, UploadFile
from openpyxl import load_workbook

from .schemas import (
    CleaningOperation,
    CleaningPreviewResponse,
    ColumnQuality,
    DataQualitySummary,
    OperationResult,
)


async def read_dataset_file(
    uploaded_file: UploadFile,
    selected_worksheet: str = "",
) -> pd.DataFrame:
    content = await uploaded_file.read(app_settings.DATASET_MAX_UPLOAD_SIZE + 1)
    if len(content) > app_settings.DATASET_MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=413, detail="Dataset exceeds the upload limit.")
    if not content:
        raise HTTPException(status_code=422, detail="The dataset file is empty.")

    filename = uploaded_file.filename or ""
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    try:
        if extension == "csv":
            dataframe = _read_csv(content)
        elif extension == "xlsx":
            dataframe = _read_workbook(content, selected_worksheet)
        else:
            raise HTTPException(
                status_code=422,
                detail="Only CSV and .xlsx datasets are supported.",
            )
    except HTTPException:
        raise
    except (
        csv.Error,
        UnicodeError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        RuntimeError,
        InvalidFileException,
        OSError,
        zipfile.BadZipFile,
        pd.errors.ParserError,
        pd.errors.EmptyDataError,
    ) as error:
        raise HTTPException(
            status_code=422,
            detail="The dataset is malformed or could not be read.",
        ) from error

    if dataframe.shape[1] == 0:
        raise HTTPException(status_code=422, detail="The dataset has no columns.")
    return dataframe


def _read_csv(content: bytes) -> pd.DataFrame:
    text = None
    encoding = None
    for candidate in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = content.decode(candidate)
            encoding = candidate
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("Unsupported CSV encoding.")

    try:
        delimiter = csv.Sniffer().sniff(
            text[:8192],
            delimiters=",\t;|",
        ).delimiter
    except csv.Error:
        delimiter = ","

    return pd.read_csv(
        io.BytesIO(content),
        sep=delimiter,
        encoding=encoding,
        low_memory=False,
        skip_blank_lines=False,
    )


def _read_workbook(content: bytes, selected_worksheet: str) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if "xl/workbook.xml" not in archive.namelist():
            raise ValueError("Not an Excel workbook.")
        if sum(item.file_size for item in archive.infolist()) > (
            app_settings.DATASET_MAX_UNCOMPRESSED_SIZE
        ):
            raise HTTPException(
                status_code=413,
                detail="Workbook exceeds the processing limit.",
            )

    workbook = load_workbook(
        io.BytesIO(content),
        read_only=True,
        data_only=True,
        keep_links=False,
    )
    try:
        worksheets = workbook.sheetnames
        if not worksheets:
            raise HTTPException(
                status_code=422,
                detail="The workbook does not contain worksheets.",
            )
        if selected_worksheet and selected_worksheet not in worksheets:
            raise HTTPException(
                status_code=422,
                detail="Choose a worksheet from this workbook.",
            )
        if not selected_worksheet and len(worksheets) > 1:
            raise HTTPException(
                status_code=422,
                detail="Select a worksheet before processing this workbook.",
            )
        worksheet = selected_worksheet or worksheets[0]
        dataframe = pd.read_excel(
            io.BytesIO(content),
            sheet_name=worksheet,
            engine="openpyxl",
        )
    finally:
        workbook.close()
    return dataframe


def assess_quality(dataframe: pd.DataFrame) -> DataQualitySummary:
    missing = _dataframe_missing_mask(dataframe)
    total_cells = dataframe.shape[0] * dataframe.shape[1]
    missing_count = int(missing.to_numpy().sum()) if total_cells else 0
    columns = []
    empty_columns = []
    type_candidates = 0

    for index in range(dataframe.shape[1]):
        series = dataframe.iloc[:, index]
        name = str(dataframe.columns[index])
        missing_count_for_column = int(missing.iloc[:, index].sum())
        if len(dataframe) and missing_count_for_column == len(dataframe):
            empty_columns.append(name)

        whitespace_count = sum(
            1
            for value in series
            if isinstance(value, str) and value != value.strip()
        )
        category_variants = _inconsistent_categories(series)
        suggested_type = _suggest_type(series)
        if suggested_type:
            type_candidates += 1
        columns.append(
            ColumnQuality(
                index=index,
                name=name,
                data_type=str(series.dtype),
                missing_values=missing_count_for_column,
                whitespace_values=whitespace_count,
                inconsistent_categories=category_variants,
                outliers=_outlier_count(series),
                suggested_type=suggested_type,
            )
        )

    completeness = (
        round(100 * (total_cells - missing_count) / total_cells, 2)
        if total_cells
        else 0.0
    )
    return DataQualitySummary(
        row_count=len(dataframe),
        column_count=dataframe.shape[1],
        missing_values=missing_count,
        missing_percentage=(
            round(100 * missing_count / total_cells, 2) if total_cells else 0.0
        ),
        duplicate_rows=int(dataframe.duplicated().sum()),
        empty_rows=(
            int(missing.all(axis=1).sum()) if dataframe.shape[1] else 0
        ),
        empty_columns=empty_columns,
        completeness=completeness,
        type_conversion_candidates=type_candidates,
        columns=columns,
    )


def build_recommendations(dataframe: pd.DataFrame):
    quality = assess_quality(dataframe)
    operations = []
    recommendations = []

    if quality.empty_rows:
        operations.append(CleaningOperation(action="drop_empty_rows"))
        recommendations.append(
            {
                "category": "empty_rows",
                "message": f"Remove {quality.empty_rows} completely empty rows.",
            }
        )
    if quality.empty_columns and len(quality.empty_columns) < quality.column_count:
        operations.append(CleaningOperation(action="drop_empty_columns"))
        recommendations.append(
            {
                "category": "empty_columns",
                "message": "Remove completely empty columns: "
                + ", ".join(quality.empty_columns),
            }
        )
    elif quality.empty_columns:
        recommendations.append(
            {
                "category": "empty_columns",
                "message": (
                    "Every column is empty. Removing all columns is disabled; "
                    "review the dataset before cleaning."
                ),
            }
        )
    for column in quality.columns:
        if column.whitespace_values:
            operations.append(
                CleaningOperation(
                    action="trim_whitespace",
                    column_index=column.index,
                )
            )
            recommendations.append(
                {
                    "category": "whitespace",
                    "column_index": column.index,
                    "message": (
                        f"Trim leading or trailing whitespace in "
                        f"{column.name} ({column.whitespace_values} values)."
                    ),
                }
            )
        if column.missing_values:
            treatment = (
                "median"
                if column.suggested_type in {"integer", "float"}
                or pd.api.types.is_numeric_dtype(
                    dataframe.iloc[:, column.index].dtype
                )
                else "mode"
            )
            recommendations.append(
                {
                    "category": "missing_values",
                    "column_index": column.index,
                    "message": (
                        f"{column.name} has {column.missing_values} missing values. "
                        f"Review filling with the {treatment}, a custom value, "
                        "forward/backward fill, or removing affected rows."
                    ),
                }
            )
        if column.suggested_type:
            recommendations.append(
                {
                    "category": "data_type",
                    "column_index": column.index,
                    "message": (
                        f"{column.name} may be consistently interpreted as "
                        f"{column.suggested_type}; review before converting."
                    ),
                }
            )
        if column.outliers:
            recommendations.append(
                {
                    "category": "outliers",
                    "column_index": column.index,
                    "message": (
                        f"{column.name} has {column.outliers} potential IQR outliers. "
                        "Review them; none will be removed automatically."
                    ),
                }
            )
        if column.inconsistent_categories:
            recommendations.append(
                {
                    "category": "categories",
                    "column_index": column.index,
                    "message": (
                        f"{column.name} contains categorical values that differ "
                        "only by case or surrounding whitespace."
                    ),
                }
            )

    proposed, _, _ = apply_operations(dataframe, operations)
    proposed_duplicates = int(proposed.duplicated().sum())
    if proposed_duplicates:
        operations.append(CleaningOperation(action="drop_duplicates"))
        recommendations.append(
            {
                "category": "duplicates",
                "message": (
                    f"Review removal of {proposed_duplicates} duplicate rows "
                    "after the proposed empty-row and whitespace cleanup."
                ),
            }
        )

    return {
        "quality": quality,
        "operations": operations,
        "recommendations": recommendations,
    }


def preview_cleaning(
    dataframe: pd.DataFrame,
    operations: list[CleaningOperation],
) -> CleaningPreviewResponse:
    before = assess_quality(dataframe)
    cleaned, affected_cells, results = apply_operations(dataframe, operations)
    return CleaningPreviewResponse(
        before=before,
        after=assess_quality(cleaned),
        original_preview=_preview_rows(dataframe),
        cleaned_preview=_preview_rows(cleaned),
        affected_cells=affected_cells,
        operations_performed=results,
    )


def apply_operations(
    dataframe: pd.DataFrame,
    operations: list[CleaningOperation],
):
    cleaned = dataframe.copy(deep=True)
    original_column_ids = list(range(cleaned.shape[1]))
    affected_cell_ids = set()
    results = []

    for operation in operations:
        action = operation.action
        row_count_before = len(cleaned)
        column_count_before = cleaned.shape[1]
        position = _resolve_column(operation, original_column_ids)
        cells_changed = 0
        description = action.replace("_", " ").capitalize()

        if action in {"drop_missing_rows", "drop_empty_rows"}:
            missing = _dataframe_missing_mask(cleaned)
            if action == "drop_empty_rows":
                rows_to_drop = missing.all(axis=1)
                description = "Removed completely empty rows"
            elif position is None:
                rows_to_drop = missing.any(axis=1)
                description = "Removed rows containing missing values"
            else:
                rows_to_drop = missing.iloc[:, position]
                description = (
                    "Removed rows with missing values in "
                    f"{cleaned.columns[position]}"
                )
            removed_rows = int(rows_to_drop.sum())
            affected_cell_ids.update(
                (row_id, column_id)
                for row_id in cleaned.index[rows_to_drop]
                for column_id in original_column_ids
            )
            cleaned = cleaned.loc[~rows_to_drop]
            cells_changed = removed_rows * column_count_before
            if action == "drop_empty_rows":
                description = f"Removed {removed_rows} completely empty rows"
            elif position is None:
                description = f"Removed {removed_rows} rows containing missing values"
            else:
                description = (
                    f"Removed {removed_rows} rows missing "
                    f"{cleaned.columns[position]}"
                )

        elif action == "drop_duplicates":
            duplicate_rows = cleaned.duplicated(keep=operation.keep)
            removed_rows = int(duplicate_rows.sum())
            affected_cell_ids.update(
                (row_id, column_id)
                for row_id in cleaned.index[duplicate_rows]
                for column_id in original_column_ids
            )
            cleaned = cleaned.loc[~duplicate_rows]
            cells_changed = removed_rows * column_count_before
            description = (
                f"Removed {removed_rows} duplicate rows (kept {operation.keep})"
            )

        elif action == "drop_empty_columns":
            empty_mask = (
                _dataframe_missing_mask(cleaned).all(axis=0)
                if len(cleaned)
                else pd.Series(False, index=range(cleaned.shape[1]))
            )
            removed_positions = [
                index for index, is_empty in enumerate(empty_mask) if is_empty
            ]
            if len(removed_positions) == cleaned.shape[1]:
                raise ValueError("Cleaning cannot remove every dataset column.")
            if removed_positions:
                removed_column_ids = [
                    original_column_ids[index] for index in removed_positions
                ]
                affected_cell_ids.update(
                    (row_id, column_id)
                    for row_id in cleaned.index
                    for column_id in removed_column_ids
                )
                keep_positions = [
                    index
                    for index in range(cleaned.shape[1])
                    if index not in removed_positions
                ]
                cells_changed = row_count_before * len(removed_positions)
                cleaned = cleaned.iloc[:, keep_positions]
                original_column_ids = [
                    original_column_ids[index] for index in keep_positions
                ]
            description = f"Removed {len(removed_positions)} completely empty columns"

        elif action == "drop_column":
            if cleaned.shape[1] <= 1:
                raise ValueError("Cleaning must leave at least one dataset column.")
            name = str(cleaned.columns[position])
            affected_cell_ids.update(
                (row_id, original_column_ids[position])
                for row_id in cleaned.index
            )
            keep_positions = [
                index for index in range(cleaned.shape[1]) if index != position
            ]
            cells_changed = row_count_before
            cleaned = cleaned.iloc[:, keep_positions]
            original_column_ids.pop(position)
            description = f"Removed column {name}"

        elif action == "rename_column":
            new_name = (operation.new_name or "").strip()
            if new_name in [
                str(name)
                for index, name in enumerate(cleaned.columns)
                if index != position
            ]:
                raise ValueError("The new column name must be unique.")
            old_name = str(cleaned.columns[position])
            names = list(cleaned.columns)
            names[position] = new_name
            cleaned.columns = names
            description = f"Renamed column {old_name} to {new_name}"

        elif action == "trim_whitespace":
            positions = (
                [position]
                if position is not None
                else [
                    index
                    for index in range(cleaned.shape[1])
                    if pd.api.types.is_object_dtype(cleaned.iloc[:, index].dtype)
                    or pd.api.types.is_string_dtype(cleaned.iloc[:, index].dtype)
                ]
            )
            for column_position in positions:
                source = cleaned.iloc[:, column_position].copy()
                trimmed = source.map(
                    lambda value: value.strip()
                    if isinstance(value, str)
                    else value
                )
                cells_changed += _record_series_changes(
                    affected_cell_ids,
                    source,
                    trimmed,
                    original_column_ids[column_position],
                )
                cleaned.isetitem(column_position, trimmed)
            description = (
                "Trimmed leading and trailing whitespace"
                if position is None
                else f"Trimmed whitespace in {cleaned.columns[position]}"
            )

        elif action in {"fill_mean", "fill_median", "fill_mode", "fill_custom"}:
            source = cleaned.iloc[:, position].copy()
            missing = _missing_mask(source)
            usable = source.mask(missing)
            if action in {"fill_mean", "fill_median"}:
                numeric = pd.to_numeric(usable, errors="coerce")
                if numeric.notna().sum() != usable.notna().sum():
                    raise ValueError(
                        "Mean and median filling require a numeric column."
                    )
                if numeric.notna().sum() == 0:
                    raise ValueError("There are no numeric values to calculate.")
                fill_value = (
                    numeric.mean() if action == "fill_mean" else numeric.median()
                )
            elif action == "fill_mode":
                modes = usable.mode(dropna=True)
                if modes.empty:
                    raise ValueError("There are no values available for mode filling.")
                fill_value = modes.iloc[0]
            else:
                fill_value = _coerce_custom_value(
                    operation.value,
                    source,
                )
            filled = source.mask(missing, fill_value)
            cells_changed = _record_series_changes(
                affected_cell_ids,
                source,
                filled,
                original_column_ids[position],
            )
            cleaned.isetitem(position, filled)
            description = (
                f"Filled {cells_changed} missing values in "
                f"{cleaned.columns[position]} using {action.replace('fill_', '')}"
            )

        elif action in {"forward_fill", "backward_fill"}:
            source = cleaned.iloc[:, position].copy()
            normalized = source.mask(_missing_mask(source), np.nan)
            filled = normalized.ffill() if action == "forward_fill" else normalized.bfill()
            cells_changed = _record_series_changes(
                affected_cell_ids,
                source,
                filled,
                original_column_ids[position],
            )
            cleaned.isetitem(position, filled)
            description = (
                f"Applied {action.replace('_', ' ')} to {cleaned.columns[position]}"
            )

        elif action == "text_case":
            source = cleaned.iloc[:, position].copy()
            method = {
                "upper": str.upper,
                "lower": str.lower,
                "title": str.title,
            }[operation.case]
            updated = source.map(
                lambda value: method(value) if isinstance(value, str) else value
            )
            cells_changed = _record_series_changes(
                affected_cell_ids,
                source,
                updated,
                original_column_ids[position],
            )
            cleaned.isetitem(position, updated)
            description = (
                f"Converted {cleaned.columns[position]} text to "
                f"{operation.case} case"
            )

        elif action == "replace_value":
            source = cleaned.iloc[:, position].copy()
            old_value, new_value = _replacement_values(
                source,
                operation.old_value,
                operation.new_value,
            )
            updated = source.map(
                lambda value: new_value
                if _values_equal(value, old_value)
                else value
            )
            cells_changed = _record_series_changes(
                affected_cell_ids,
                source,
                updated,
                original_column_ids[position],
            )
            cleaned.isetitem(position, updated)
            description = (
                f"Replaced selected values in {cleaned.columns[position]}"
            )

        elif action == "convert_dtype":
            source = cleaned.iloc[:, position].copy()
            updated = _convert_series(source, operation.target_type)
            cells_changed = _record_series_changes(
                affected_cell_ids,
                source,
                updated,
                original_column_ids[position],
            )
            cleaned.isetitem(position, updated)
            description = (
                f"Converted {cleaned.columns[position]} to {operation.target_type}"
            )

        elif action == "standardize_dates":
            source = cleaned.iloc[:, position].copy()
            parsed = _parse_dates(source)
            updated = parsed.dt.strftime("%Y-%m-%d")
            cells_changed = _record_series_changes(
                affected_cell_ids,
                source,
                updated,
                original_column_ids[position],
            )
            cleaned.isetitem(position, updated)
            description = (
                f"Standardized dates in {cleaned.columns[position]} to YYYY-MM-DD"
            )

        elif action in {"remove_outliers", "cap_outliers"}:
            source = cleaned.iloc[:, position].copy()
            numeric = _numeric_column(source)
            lower, upper = _iqr_bounds(numeric)
            outlier_mask = ((numeric < lower) | (numeric > upper)).fillna(False)
            if action == "remove_outliers":
                removed_rows = int(outlier_mask.sum())
                affected_cell_ids.update(
                    (row_id, column_id)
                    for row_id in cleaned.index[outlier_mask]
                    for column_id in original_column_ids
                )
                cleaned = cleaned.loc[~outlier_mask]
                cells_changed = removed_rows * column_count_before
                description = (
                    f"Removed {removed_rows} IQR outlier rows from "
                    f"{cleaned.columns[position]}"
                )
            else:
                capped = numeric.clip(lower=lower, upper=upper)
                cells_changed = _record_series_changes(
                    affected_cell_ids,
                    source,
                    capped,
                    original_column_ids[position],
                )
                cleaned.isetitem(position, capped)
                description = (
                    f"Capped {cells_changed} IQR outliers in "
                    f"{cleaned.columns[position]}"
                )

        results.append(
            OperationResult(
                action=action,
                description=description,
                affected_cells=cells_changed,
            )
        )

    return cleaned, len(affected_cell_ids), results


def _resolve_column(
    operation: CleaningOperation,
    original_column_ids: list[int],
) -> int | None:
    if operation.column_index is None:
        return None
    try:
        return original_column_ids.index(operation.column_index)
    except ValueError as error:
        raise ValueError("The selected column is no longer available.") from error


def _dataframe_missing_mask(dataframe: pd.DataFrame) -> pd.DataFrame:
    mask = dataframe.isna().copy()
    for index in range(dataframe.shape[1]):
        mask.iloc[:, index] = _missing_mask(dataframe.iloc[:, index])
    return mask


def _missing_mask(series: pd.Series) -> pd.Series:
    return series.isna() | series.map(
        lambda value: isinstance(value, str) and not value.strip()
    )


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        missing = pd.isna(value)
        return bool(missing)
    except (TypeError, ValueError):
        return False


def _inconsistent_categories(series: pd.Series) -> list[list[str]]:
    variants = defaultdict(set)
    values = [value for value in series if isinstance(value, str)]
    if len(set(values)) > 200:
        return []
    for value in values:
        normalized = value.strip().casefold()
        if normalized:
            variants[normalized].add(value)
    return [
        sorted(group)[:5]
        for group in variants.values()
        if len(group) > 1
    ][:10]


def _suggest_type(series: pd.Series) -> str | None:
    if pd.api.types.is_numeric_dtype(series.dtype) or pd.api.types.is_datetime64_any_dtype(
        series.dtype
    ):
        return None
    values = series.mask(_missing_mask(series)).dropna()
    if values.empty:
        return None
    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.notna().mean() >= 0.8:
        return "integer" if (numeric.dropna() % 1 == 0).all() else "float"
    dates = pd.to_datetime(values, errors="coerce", format="mixed")
    if dates.notna().mean() >= 0.8:
        return "date"
    return None


def _outlier_count(series: pd.Series) -> int:
    if not pd.api.types.is_numeric_dtype(series.dtype):
        values = series.mask(_missing_mask(series)).dropna()
        if values.empty:
            return 0
        numeric = pd.to_numeric(values, errors="coerce")
        if numeric.notna().sum() != len(values):
            return 0
    else:
        numeric = pd.to_numeric(series, errors="coerce").dropna()
    if len(numeric) < 4:
        return 0
    lower, upper = _iqr_bounds(numeric)
    return int(((numeric < lower) | (numeric > upper)).sum())


def _numeric_column(series: pd.Series) -> pd.Series:
    values = series.mask(_missing_mask(series))
    numeric = pd.to_numeric(values, errors="coerce").astype("float64")
    if numeric.notna().sum() != values.notna().sum():
        raise ValueError("Outlier operations require a numeric column.")
    if numeric.notna().sum() == 0:
        raise ValueError("There are no numeric values to process.")
    return numeric


def _iqr_bounds(series: pd.Series):
    first_quartile = series.quantile(0.25)
    third_quartile = series.quantile(0.75)
    spread = third_quartile - first_quartile
    return first_quartile - 1.5 * spread, third_quartile + 1.5 * spread


def _coerce_custom_value(value: Any, series: pd.Series):
    if pd.api.types.is_numeric_dtype(series.dtype):
        try:
            return pd.to_numeric(pd.Series([value]), errors="raise").iloc[0]
        except (TypeError, ValueError) as error:
            raise ValueError("Enter a value compatible with this numeric column.") from error
    return value


def _replacement_values(series: pd.Series, old_value: str | None, new_value: str | None):
    if pd.api.types.is_numeric_dtype(series.dtype):
        try:
            converted = pd.to_numeric(
                pd.Series([old_value, new_value]),
                errors="raise",
            )
        except (TypeError, ValueError) as error:
            raise ValueError(
                "Enter replacement values compatible with this numeric column."
            ) from error
        return converted.iloc[0], converted.iloc[1]
    return old_value, new_value


def _convert_series(series: pd.Series, target_type: str | None) -> pd.Series:
    missing = _missing_mask(series)
    values = series.mask(missing)
    if target_type == "string":
        return values.astype("string")
    if target_type in {"integer", "float"}:
        converted = pd.to_numeric(values, errors="coerce")
        if converted.notna().sum() != values.notna().sum():
            raise ValueError("Some values cannot be converted to a number.")
        if target_type == "integer":
            non_integer = converted.dropna() % 1 != 0
            if non_integer.any():
                raise ValueError("Some values are not whole numbers.")
            return converted.astype("Int64")
        return converted.astype("Float64")
    if target_type == "date":
        return _parse_dates(values)
    if target_type == "boolean":
        true_values = {"true", "1", "yes", "y"}
        false_values = {"false", "0", "no", "n"}

        def as_boolean(value):
            if _is_missing(value):
                return pd.NA
            if isinstance(value, bool):
                return value
            normalized = str(value).strip().lower()
            if normalized in true_values:
                return True
            if normalized in false_values:
                return False
            raise ValueError("Some values cannot be converted to boolean.")

        return values.map(as_boolean).astype("boolean")
    raise ValueError("Choose a supported target data type.")


def _parse_dates(series: pd.Series) -> pd.Series:
    values = series.mask(_missing_mask(series))
    parsed = pd.to_datetime(values, errors="coerce", format="mixed")
    if parsed.notna().sum() != values.notna().sum():
        raise ValueError("Some values cannot be converted to dates.")
    return parsed


def _record_series_changes(
    affected_cell_ids: set,
    before: pd.Series,
    after: pd.Series,
    column_id: int,
) -> int:
    common_index = before.index.intersection(after.index)
    changed_indices = [
        index
        for index in common_index
        if not _values_equal(before.loc[index], after.loc[index])
    ]
    affected_cell_ids.update(
        (row_id, column_id) for row_id in changed_indices
    )
    return len(changed_indices)


def _values_equal(first: Any, second: Any) -> bool:
    if _is_missing(first) and _is_missing(second):
        return True
    try:
        result = first == second
        return bool(result) if not _is_missing(result) else False
    except (TypeError, ValueError):
        return False


def _preview_rows(dataframe: pd.DataFrame) -> list[list[Any]]:
    return [
        [_json_value(value) for value in row]
        for row in dataframe.head(10).itertuples(index=False, name=None)
    ]


def _json_value(value: Any):
    if _is_missing(value):
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)
