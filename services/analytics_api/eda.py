import math
import re
from typing import Any

import numpy as np
import pandas as pd
from pandas.api.types import (
    is_bool_dtype,
    is_datetime64_any_dtype,
    is_numeric_dtype,
)

from .eda_schemas import (
    BoxPlotSummary,
    CategoricalResult,
    CategoricalSummary,
    CategoryFrequency,
    CorrelationPair,
    CorrelationResult,
    DescriptiveResult,
    EDAColumn,
    EDAInsight,
    EDAOverview,
    EDARequest,
    FullEDAResult,
    GroupByResult,
    GroupByRow,
    NumericStatistics,
    OutlierResult,
    OutlierRow,
    TimeSeriesPoint,
    TimeSeriesResult,
)

_DATE_NAME_HINT = re.compile(r"(date|time|timestamp|_at$|_on$)", re.IGNORECASE)
_DATE_VALUE_HINT = re.compile(
    r"[-/:T]|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b",
    re.IGNORECASE,
)
_IDENTIFIER_NAME = re.compile(
    r"(?:^|_)(?:id|key|uuid|guid)$|^(?:id|uuid|guid)(?:_|$)",
    re.IGNORECASE,
)
_CORRELATION_LIMIT = 30
_CATEGORY_INSIGHT_LIMIT = 50
_OUTLIER_DISPLAY_LIMIT = 100
_GROUP_DISPLAY_LIMIT = 100


class EDAValidationError(ValueError):
    pass


def analyze_overview(dataframe: pd.DataFrame) -> EDAOverview:
    columns = _column_metadata(dataframe)
    numerical = [column.name for column in columns if column.kind == "numerical"]
    categorical = [
        column.name for column in columns if column.kind == "categorical"
    ]
    dates = [column.name for column in columns if column.kind == "date"]
    total_cells = dataframe.shape[0] * dataframe.shape[1]
    missing_values = sum(column.missing_values for column in columns)
    return EDAOverview(
        row_count=int(dataframe.shape[0]),
        column_count=int(dataframe.shape[1]),
        numerical_column_count=len(numerical),
        categorical_column_count=len(categorical),
        date_column_count=len(dates),
        numerical_columns=numerical,
        categorical_columns=categorical,
        date_columns=dates,
        identifier_columns=[
            column.name for column in columns if column.is_identifier
        ],
        missing_values=missing_values,
        duplicate_rows=int(dataframe.duplicated().sum()),
        completeness=(
            round((total_cells - missing_values) * 100 / total_cells, 2)
            if total_cells
            else 100.0
        ),
        memory_bytes=int(dataframe.memory_usage(index=True, deep=True).sum()),
        columns=columns,
    )


def analyze_descriptive_statistics(
    dataframe: pd.DataFrame,
    requested_columns: list[str] | None = None,
) -> DescriptiveResult:
    overview = analyze_overview(dataframe)
    available = overview.numerical_columns
    columns = requested_columns if requested_columns is not None else available
    _validate_selected_columns(columns, available, "numerical")
    identifiers = set(overview.identifier_columns)
    return DescriptiveResult(
        statistics=[
            _numeric_statistics(
                _series_for(dataframe, name),
                name,
                name in identifiers,
            )
            for name in columns
        ],
        available_columns=available,
    )


def analyze_categorical_column(
    dataframe: pd.DataFrame,
    request: EDARequest,
) -> CategoricalResult:
    column = request.column
    if column is None:
        raise EDAValidationError("Select a categorical column.")
    overview = analyze_overview(dataframe)
    _validate_selected_columns(
        [column],
        overview.categorical_columns,
        "categorical",
    )
    column = _categorical_summary(
        _series_for(dataframe, column),
        column,
        column in overview.identifier_columns,
        len(dataframe),
        request.max_categories,
    )
    return CategoricalResult(**column.model_dump())


def analyze_correlations(
    dataframe: pd.DataFrame,
    method: str,
    requested_columns: list[str] | None = None,
    include_identifiers: bool = False,
) -> CorrelationResult:
    overview = analyze_overview(dataframe)
    identifier_columns = set(overview.identifier_columns)
    excluded = [
        column
        for column in overview.numerical_columns
        if column in identifier_columns and not include_identifiers
    ]
    if requested_columns is None:
        columns = [
            column
            for column in overview.numerical_columns
            if include_identifiers or column not in identifier_columns
        ]
    else:
        _validate_selected_columns(
            requested_columns,
            overview.numerical_columns,
            "numerical",
        )
        if not include_identifiers and any(
            column in identifier_columns for column in requested_columns
        ):
            raise EDAValidationError(
                "Enable identifier columns to include them in correlation analysis."
            )
        columns = requested_columns

    truncated = len(columns) > _CORRELATION_LIMIT
    columns = columns[:_CORRELATION_LIMIT]
    matrix: list[list[float | None]] = [
        [None for _ in columns] for _ in columns
    ]
    positive = []
    negative = []
    for row_index, first in enumerate(columns):
        first_values = _finite_numeric(_series_for(dataframe, first))
        for column_index in range(row_index, len(columns)):
            second = columns[column_index]
            second_values = _finite_numeric(_series_for(dataframe, second))
            paired = pd.concat(
                [first_values.rename("first"), second_values.rename("second")],
                axis=1,
            ).dropna()
            coefficient = None
            if (
                len(paired) >= 3
                and paired["first"].nunique() > 1
                and paired["second"].nunique() > 1
            ):
                if method == "spearman":
                    value = paired["first"].rank().corr(
                        paired["second"].rank(),
                        method="pearson",
                    )
                else:
                    value = paired["first"].corr(
                        paired["second"],
                        method="pearson",
                    )
                coefficient = _finite_float(value)
            matrix[row_index][column_index] = coefficient
            matrix[column_index][row_index] = coefficient
            if row_index != column_index and coefficient is not None:
                pair = CorrelationPair(
                    first_column=first,
                    second_column=second,
                    coefficient=coefficient,
                )
                if coefficient >= 0.7:
                    positive.append(pair)
                elif coefficient <= -0.7:
                    negative.append(pair)
    warning = "Correlation describes association and does not establish causation."
    if truncated:
        warning += (
            f" Showing the first {_CORRELATION_LIMIT} selected numerical columns."
        )
    return CorrelationResult(
        method=method,
        columns=columns,
        matrix=matrix,
        strong_positive=positive,
        strong_negative=negative,
        excluded_identifier_columns=excluded,
        warning=warning,
    )


def analyze_group_by(
    dataframe: pd.DataFrame,
    request: EDARequest,
) -> GroupByResult:
    overview = analyze_overview(dataframe)
    group_column = request.group_column
    value_column = request.value_column
    if (
        group_column is None
        or group_column not in [column.name for column in overview.columns]
    ):
        raise EDAValidationError("Choose a valid grouping column.")
    if value_column is None or request.aggregation is None:
        raise EDAValidationError(
            "Select a numerical value column and aggregation method."
        )
    _validate_selected_columns(
        [value_column],
        overview.numerical_columns,
        "numerical value",
    )

    value_series = _finite_numeric(_series_for(dataframe, value_column))
    grouped = value_series.groupby(
        dataframe.iloc[:, _column_position(dataframe, group_column)],
        dropna=False,
        sort=False,
    )
    if request.aggregation == "sum":
        aggregated = grouped.sum(min_count=1)
    else:
        aggregated = getattr(grouped, request.aggregation)()
    aggregated = aggregated.sort_values(
        ascending=request.sort_order == "asc",
        na_position="last",
        kind="stable",
    )
    truncated = len(aggregated) > _GROUP_DISPLAY_LIMIT
    rows = [
        GroupByRow(group=_json_value(group), value=_json_value(value))
        for group, value in aggregated.head(_GROUP_DISPLAY_LIMIT).items()
    ]
    return GroupByResult(
        group_column=group_column,
        value_column=value_column,
        aggregation=request.aggregation,
        sort_order=request.sort_order,
        rows=rows,
        truncated=truncated,
    )


def analyze_outliers(
    dataframe: pd.DataFrame,
    column: str,
    method: str,
) -> OutlierResult:
    overview = analyze_overview(dataframe)
    _validate_selected_columns([column], overview.numerical_columns, "numerical")
    source = _finite_numeric(_series_for(dataframe, column))
    values = source.dropna()
    if method == "iqr":
        q1 = _finite_float(values.quantile(0.25))
        median = _finite_float(values.quantile(0.5))
        q3 = _finite_float(values.quantile(0.75))
        if q1 is None or q3 is None:
            lower = upper = None
        else:
            spread = q3 - q1
            lower = q1 - 1.5 * spread
            upper = q3 + 1.5 * spread
        mask = (
            (source < lower) | (source > upper)
            if lower is not None and upper is not None
            else pd.Series(False, index=source.index)
        )
    else:
        mean = _finite_float(values.mean())
        standard_deviation = _finite_float(values.std(ddof=0))
        if mean is None or standard_deviation is None or standard_deviation == 0:
            lower = upper = None
        else:
            lower = mean - 3 * standard_deviation
            upper = mean + 3 * standard_deviation
        mask = (
            (source < lower) | (source > upper)
            if lower is not None and upper is not None
            else pd.Series(False, index=source.index)
        )
        q1 = _finite_float(values.quantile(0.25))
        median = _finite_float(values.quantile(0.5))
        q3 = _finite_float(values.quantile(0.75))

    positions = np.flatnonzero(mask.fillna(False).to_numpy())
    outliers = []
    for position in positions[:_OUTLIER_DISPLAY_LIMIT]:
        row_values = dataframe.iloc[position].to_dict()
        outliers.append(
            OutlierRow(
                row_number=int(position) + 1,
                value=float(source.iloc[position]),
                values={
                    str(name): _json_value(value)
                    for name, value in row_values.items()
                },
            )
        )
    count = len(positions)
    box_plot = BoxPlotSummary(
        minimum=_finite_float(values.min()) if len(values) else None,
        q1=q1,
        median=median,
        q3=q3,
        maximum=_finite_float(values.max()) if len(values) else None,
    )
    return OutlierResult(
        column=column,
        method=method,
        lower_threshold=_finite_float(lower),
        upper_threshold=_finite_float(upper),
        outlier_count=count,
        outlier_percentage=(
            round(count * 100 / len(values), 2) if len(values) else 0.0
        ),
        analyzed_values=len(values),
        outliers=outliers,
        box_plot=box_plot,
    )


def analyze_time_series(
    dataframe: pd.DataFrame,
    request: EDARequest,
) -> TimeSeriesResult:
    overview = analyze_overview(dataframe)
    date_column = request.date_column
    value_column = request.value_column
    if date_column is None or date_column not in overview.date_columns:
        raise EDAValidationError(
            "Choose a valid date or datetime column from the dataset."
        )
    if value_column is None or request.aggregation is None or request.period is None:
        raise EDAValidationError(
            "Select a numerical value, time period, and aggregation method."
        )
    _validate_selected_columns(
        [value_column],
        overview.numerical_columns,
        "numerical value",
    )
    source_dates = _series_for(dataframe, date_column)
    parsed_dates = _parse_dates(source_dates)
    numeric = _finite_numeric(_series_for(dataframe, value_column))
    usable = parsed_dates.notna() & numeric.notna()
    if not usable.any():
        raise EDAValidationError(
            "The selected date and numerical columns contain no usable paired values."
        )

    frequency = {
        "day": "D",
        "week": "W-MON",
        "month": "MS",
        "quarter": "QS",
        "year": "YS",
    }[request.period]
    frame = pd.DataFrame(
        {
            "date": parsed_dates.loc[usable],
            "value": numeric.loc[usable],
        }
    ).set_index("date")
    grouped = frame["value"].resample(frequency)
    if request.aggregation == "sum":
        aggregated = grouped.sum(min_count=1)
    else:
        aggregated = getattr(grouped, request.aggregation)()
    aggregated = aggregated.dropna()
    points = [
        TimeSeriesPoint(
            period=index.isoformat(),
            value=_json_value(value),
        )
        for index, value in aggregated.items()
    ]
    trend_direction = None
    trend_slope = None
    finite_values = np.asarray(
        [point.value for point in points if point.value is not None],
        dtype=float,
    )
    if len(finite_values) >= 3:
        trend_slope = _finite_float(
            np.polyfit(np.arange(len(finite_values)), finite_values, 1)[0]
        )
        if trend_slope is not None:
            trend_direction = (
                "flat"
                if np.isclose(trend_slope, 0)
                else "increasing"
                if trend_slope > 0
                else "decreasing"
            )
    return TimeSeriesResult(
        date_column=date_column,
        value_column=value_column,
        period=request.period,
        aggregation=request.aggregation,
        points=points,
        excluded_rows=int(len(dataframe) - int(usable.sum())),
        trend_direction=trend_direction,
        trend_slope=trend_slope,
    )


def analyze_full(
    dataframe: pd.DataFrame,
    request: EDARequest,
) -> FullEDAResult:
    overview = analyze_overview(dataframe)
    identifiers = set(overview.identifier_columns)
    statistics = analyze_descriptive_statistics(dataframe).statistics
    category_summaries = [
        _categorical_summary(
            _series_for(dataframe, column),
            column,
            column in identifiers,
            len(dataframe),
            8,
        )
        for column in overview.categorical_columns
    ]
    correlation = analyze_correlations(
        dataframe,
        method="pearson",
        include_identifiers=request.include_identifiers,
    )
    insights, recommendations = _statistical_insights(
        dataframe,
        overview,
        statistics,
        correlation,
        category_summaries,
        include_identifiers=request.include_identifiers,
    )
    return FullEDAResult(
        overview=overview,
        numerical_statistics=statistics,
        categorical_summary=category_summaries,
        correlation=correlation,
        insights=insights,
        recommendations=recommendations,
    )


def _column_metadata(dataframe: pd.DataFrame) -> list[EDAColumn]:
    columns = []
    row_count = len(dataframe)
    for position, raw_name in enumerate(dataframe.columns):
        name = str(raw_name)
        series = dataframe.iloc[:, position]
        missing = _missing_mask(series)
        missing_count = int(missing.sum())
        if _is_date_column(name, series):
            kind = "date"
        elif is_numeric_dtype(series.dtype) and not is_bool_dtype(series.dtype):
            kind = "numerical"
        else:
            kind = "categorical"
        columns.append(
            EDAColumn(
                name=name,
                kind=kind,
                is_identifier=_is_identifier(name, series),
                missing_values=missing_count,
                missing_percentage=(
                    round(missing_count * 100 / row_count, 2)
                    if row_count
                    else 0.0
                ),
            )
        )
    return columns


def _is_date_column(name: str, series: pd.Series) -> bool:
    if is_datetime64_any_dtype(series.dtype):
        return True
    if is_numeric_dtype(series.dtype):
        return False
    values = series.loc[~_missing_mask(series)].astype(str)
    if values.empty:
        return False
    sample = values.head(30)
    has_date_hint = bool(_DATE_NAME_HINT.search(name)) or bool(
        sample.str.contains(_DATE_VALUE_HINT).any()
    )
    if not has_date_hint:
        return False
    parsed = pd.to_datetime(values, format="mixed", errors="coerce", utc=True)
    return bool(len(parsed) and parsed.notna().mean() >= 0.8)


def _is_identifier(name: str, series: pd.Series) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if _IDENTIFIER_NAME.search(normalized) or normalized in {"id", "uuid", "guid"}:
        return True
    values = series.loc[~_missing_mask(series)]
    return (
        len(values) >= 20
        and values.nunique(dropna=True) / len(values) >= 0.98
        and is_numeric_dtype(series.dtype)
        and not is_bool_dtype(series.dtype)
    )


def _numeric_statistics(
    series: pd.Series,
    name: str,
    is_identifier: bool,
) -> NumericStatistics:
    values = _finite_numeric(series).dropna()
    count = len(values)
    mean = _finite_float(values.mean()) if count else None
    median = _finite_float(values.median()) if count else None
    mode_values = values.mode(dropna=True)
    mode = _json_value(mode_values.iloc[0]) if not mode_values.empty else None
    minimum = _finite_float(values.min()) if count else None
    maximum = _finite_float(values.max()) if count else None
    q1 = _finite_float(values.quantile(0.25)) if count else None
    q3 = _finite_float(values.quantile(0.75)) if count else None
    standard_deviation = (
        _finite_float(values.std(ddof=1)) if count >= 2 else None
    )
    variance = _finite_float(values.var(ddof=1)) if count >= 2 else None
    return NumericStatistics(
        column=name,
        is_identifier=is_identifier,
        count=count,
        mean=mean,
        median=median,
        mode=mode,
        minimum=minimum,
        maximum=maximum,
        range=(
            _finite_float(maximum - minimum)
            if minimum is not None and maximum is not None
            else None
        ),
        sum=_finite_float(values.sum()) if count else None,
        standard_deviation=standard_deviation,
        variance=variance,
        q1=q1,
        q3=q3,
        iqr=(
            _finite_float(q3 - q1)
            if q1 is not None and q3 is not None
            else None
        ),
        skewness=(
            _finite_float(values.skew())
            if count >= 3 and values.nunique() > 1
            else None
        ),
        kurtosis=(
            _finite_float(values.kurt())
            if count >= 4 and values.nunique() > 1
            else None
        ),
    )


def _categorical_summary(
    series: pd.Series,
    name: str,
    is_identifier: bool,
    row_count: int,
    max_categories: int,
) -> CategoricalSummary:
    missing_count = int(_missing_mask(series).sum())
    values = series.loc[~_missing_mask(series)]
    frequencies = values.value_counts(dropna=True, sort=True)
    total = int(frequencies.sum())

    def item(value, count):
        return CategoryFrequency(
            value=_json_value(value),
            count=int(count),
            percentage=round(int(count) * 100 / total, 2) if total else 0.0,
        )

    displayed = frequencies.head(max_categories)
    least = frequencies.sort_values(kind="stable").head(5)
    other_count = int(total - displayed.sum())
    return CategoricalSummary(
        column=name,
        is_identifier=is_identifier,
        unique_values=int(frequencies.size),
        missing_values=missing_count,
        missing_percentage=(
            round(missing_count * 100 / row_count, 2) if row_count else 0.0
        ),
        most_frequent=(
            item(frequencies.index[0], frequencies.iloc[0])
            if len(frequencies)
            else None
        ),
        least_frequent=[
            item(value, count) for value, count in least.items()
        ],
        distribution=[
            item(value, count) for value, count in displayed.items()
        ],
        other_count=other_count,
        other_percentage=round(other_count * 100 / total, 2) if total else 0.0,
        high_cardinality=len(frequencies) > max_categories,
    )


def _statistical_insights(
    dataframe: pd.DataFrame,
    overview: EDAOverview,
    statistics: list[NumericStatistics],
    correlation: CorrelationResult,
    categorical_summary: list[CategoricalSummary],
    include_identifiers: bool,
):
    identifiers = set(overview.identifier_columns)
    usable_stats = [
        statistic
        for statistic in statistics
        if include_identifiers or statistic.column not in identifiers
    ]
    insights = []
    recommendations = []

    for column in overview.columns:
        if column.missing_percentage >= 20:
            insights.append(
                EDAInsight(
                    category="missing_values",
                    message=(
                        f"{column.name} has {column.missing_values} missing "
                        f"values ({column.missing_percentage:.2f}%)."
                    ),
                )
            )
            recommendations.append(
                EDAInsight(
                    category="data_quality",
                    message=(
                        f"Review missing-value handling for {column.name}; "
                        "no values were changed by this analysis."
                    ),
                )
            )

    relative_variability = []
    for statistic in usable_stats:
        if (
            statistic.mean is not None
            and statistic.mean > 0
            and statistic.standard_deviation is not None
        ):
            relative_variability.append(
                (
                    statistic.standard_deviation / statistic.mean,
                    statistic.column,
                )
            )
        if statistic.skewness is not None and abs(statistic.skewness) >= 1:
            insights.append(
                EDAInsight(
                    category="distribution",
                    message=(
                        f"{statistic.column} has a skewness of "
                        f"{statistic.skewness:.3f} (absolute skewness at least 1)."
                    ),
                )
            )
        outlier_result = analyze_outliers(dataframe, statistic.column, "iqr")
        if outlier_result.outlier_count:
            insights.append(
                EDAInsight(
                    category="outliers",
                    message=(
                        f"{outlier_result.outlier_count} potential IQR outliers "
                        f"were detected in {statistic.column}."
                    ),
                )
            )
            recommendations.append(
                EDAInsight(
                    category="outliers",
                    message=(
                        f"Review the potential outliers in {statistic.column}; "
                        "they were not modified."
                    ),
                )
            )

    if relative_variability:
        value, column_name = max(relative_variability)
        insights.append(
            EDAInsight(
                category="variability",
                message=(
                    f"{column_name} has the greatest relative variability "
                    f"(standard deviation / absolute mean = {value:.3f}) among "
                    "comparable numerical columns."
                ),
            )
        )

    for pair in correlation.strong_positive + correlation.strong_negative:
        direction = "positive" if pair.coefficient > 0 else "negative"
        insights.append(
            EDAInsight(
                category="correlation",
                message=(
                    f"{pair.first_column} and {pair.second_column} have a strong "
                    f"{direction} correlation (r = {pair.coefficient:.3f}). "
                    "This does not establish causation."
                ),
            )
        )
        if abs(pair.coefficient) >= 0.9:
            recommendations.append(
                EDAInsight(
                    category="correlation",
                    message=(
                        f"Review the strong relationship between "
                        f"{pair.first_column} and {pair.second_column}; "
                        "correlation does not establish causation."
                    ),
                )
            )

    category_lookup = {
        item.column: item for item in categorical_summary
    }
    highest_aggregate = None
    numerical_columns = [
        statistic.column for statistic in usable_stats
    ][:10]
    categorical_columns = [
        column
        for column in overview.categorical_columns
        if include_identifiers or column not in identifiers
    ][:5]
    for category in categorical_columns:
        profile = category_lookup[category]
        if profile.unique_values > _CATEGORY_INSIGHT_LIMIT:
            continue
        grouping = dataframe.iloc[
            :,
            _column_position(dataframe, category),
        ]
        for numerical in numerical_columns:
            values = _finite_numeric(_series_for(dataframe, numerical))
            totals = values.groupby(grouping, dropna=False, sort=False).sum(
                min_count=1
            )
            totals = totals.dropna()
            if totals.empty:
                continue
            value = _finite_float(totals.max())
            if value is not None and (
                highest_aggregate is None or value > highest_aggregate[0]
            ):
                highest_aggregate = (
                    value,
                    category,
                    totals.idxmax(),
                    numerical,
                )
    if highest_aggregate:
        value, category, group, numerical = highest_aggregate
        insights.append(
            EDAInsight(
                category="grouped_value",
                message=(
                    f"The largest observed {numerical} sum is {value:g} for "
                    f"{category} = {_json_value(group)}."
                ),
            )
        )

    for date_column in overview.date_columns[:2]:
        parsed_dates = _parse_dates(_series_for(dataframe, date_column))
        for statistic in usable_stats[:5]:
            numeric = _finite_numeric(_series_for(dataframe, statistic.column))
            usable = parsed_dates.notna() & numeric.notna()
            if int(usable.sum()) < 3:
                continue
            monthly = pd.DataFrame(
                {
                    "date": parsed_dates.loc[usable],
                    "value": numeric.loc[usable],
                }
            ).set_index("date")["value"].resample("MS").sum(min_count=1).dropna()
            if len(monthly) < 3:
                continue
            slope = _finite_float(
                np.polyfit(np.arange(len(monthly)), monthly.to_numpy(), 1)[0]
            )
            if slope is None:
                continue
            if slope > 0:
                direction = "increasing"
            elif slope < 0:
                direction = "decreasing"
            else:
                direction = "flat"
            insights.append(
                EDAInsight(
                    category="time_trend",
                    message=(
                        f"Monthly sums for {statistic.column} have a "
                        f"{direction} linear trend across {date_column} "
                        f"(slope {slope:.3f} per month)."
                    ),
                )
            )
            break

    return insights, recommendations


def _validate_selected_columns(
    requested: list[str | None],
    available: list[str],
    description: str,
):
    for column in requested:
        if column is None or column not in available:
            raise EDAValidationError(
                f"Choose a valid {description} column."
            )


def _series_for(dataframe: pd.DataFrame, name: str) -> pd.Series:
    return dataframe.iloc[:, _column_position(dataframe, name)]


def _column_position(dataframe: pd.DataFrame, name: str) -> int:
    for position, column in enumerate(dataframe.columns):
        if str(column) == name:
            return position
    raise EDAValidationError(f"Column {name!r} does not exist in this dataset.")


def _finite_numeric(series: pd.Series) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")
    return numeric.replace([np.inf, -np.inf], np.nan)


def _missing_mask(series: pd.Series) -> pd.Series:
    return series.isna() | series.map(
        lambda value: isinstance(value, str) and not value.strip()
    )


def _parse_dates(series: pd.Series) -> pd.Series:
    values = series.mask(_missing_mask(series))
    try:
        return pd.to_datetime(
            values,
            format="mixed",
            errors="coerce",
            utc=True,
        )
    except (TypeError, ValueError, OverflowError) as error:
        raise EDAValidationError("The selected column cannot be parsed as dates.") from error


def _finite_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _json_value(value: Any):
    if value is None:
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, (float, np.floating)):
        return _finite_float(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if pd.isna(value):
        return None
    if isinstance(value, (str, bool)):
        return value
    return str(value)
