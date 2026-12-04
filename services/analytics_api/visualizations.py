import base64
import json
from typing import Any

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import plotly.io as pio

from .eda import analyze_overview
from .visualization_schemas import (
    VisualizationAggregateResult,
    VisualizationChartResult,
    VisualizationColumn,
    VisualizationFilterResult,
    VisualizationPreview,
    VisualizationRecommendation,
    VisualizationRecommendations,
    VisualizationRequest,
)


class VisualizationValidationError(ValueError):
    pass


_MAX_CHART_ROWS = 5000
_MAX_SAMPLE_ROWS = 50000
_MAX_TABLE_ROWS = 500
_COLORS = ["#6259d4", "#8b5cf6", "#32a6c8", "#f0a14a", "#e36c83"]


def recommend_visualizations(
    dataframe: pd.DataFrame,
) -> VisualizationRecommendations:
    overview = analyze_overview(dataframe)
    column_profiles = []
    identifiers = set(overview.identifier_columns)

    for column in overview.columns:
        series = _series_for(dataframe, column.name)
        profile = VisualizationColumn(
            name=column.name,
            kind=column.kind,
            is_identifier=column.is_identifier,
            unique_values=int(series.nunique(dropna=True)),
        )
        if column.kind == "categorical":
            profile.categories = [
                str(value)
                for value in series.astype("string")
                .dropna()
                .value_counts()
                .head(100)
                .index.tolist()
            ]
        elif column.kind == "numerical":
            numeric = _finite_numeric(series).dropna()
            if not numeric.empty:
                profile.minimum = _python_scalar(numeric.min())
                profile.maximum = _python_scalar(numeric.max())
        elif column.kind == "date":
            dates = _parse_dates(series).dropna()
            if not dates.empty:
                profile.minimum = dates.min().isoformat()
                profile.maximum = dates.max().isoformat()
        column_profiles.append(profile)

    categories = [
        column for column in overview.categorical_columns if column not in identifiers
    ]
    numerics = [
        column for column in overview.numerical_columns if column not in identifiers
    ]
    dates = [column for column in overview.date_columns if column not in identifiers]
    recommendations = []

    if categories:
        bar_value = numerics[0] if numerics else None
        bar_aggregation = "sum" if bar_value else "count"
        recommendations.extend(
            [
                VisualizationRecommendation(
                    chart_type="bar",
                    title=(
                        f"{bar_value} by {categories[0]}"
                        if bar_value
                        else f"Records by {categories[0]}"
                    ),
                    x_column=categories[0],
                    y_column=bar_value,
                    aggregation=bar_aggregation,
                    rationale=(
                        "Compare a numerical total across categories."
                        if bar_value
                        else "Compare record counts across categories."
                    ),
                ),
                VisualizationRecommendation(
                    chart_type="donut",
                    title=f"Records by {categories[0]}",
                    x_column=categories[0],
                    aggregation="count",
                    rationale="Show the record share for each category.",
                ),
            ]
        )
    if numerics:
        recommendations.extend(
            [
                VisualizationRecommendation(
                    chart_type="histogram",
                    title=f"Distribution of {numerics[0]}",
                    x_column=numerics[0],
                    rationale="Inspect the distribution of a numerical column.",
                ),
                VisualizationRecommendation(
                    chart_type="box",
                    title=f"Spread of {numerics[0]}",
                    y_column=numerics[0],
                    rationale="Review the spread and potential extremes.",
                ),
            ]
        )
    if len(numerics) >= 2:
        recommendations.append(
            VisualizationRecommendation(
                chart_type="scatter",
                title=f"{numerics[0]} vs {numerics[1]}",
                x_column=numerics[0],
                y_column=numerics[1],
                rationale="Explore the relationship between two numerical columns.",
            )
        )
        recommendations.append(
            VisualizationRecommendation(
                chart_type="heatmap",
                title="Numerical correlation heatmap",
                columns=numerics[:20],
                rationale="Compare pairwise correlations among numerical columns.",
            )
        )
    if dates and numerics:
        recommendations.append(
            VisualizationRecommendation(
                chart_type="line",
                title=f"{numerics[0]} over {dates[0]}",
                x_column=dates[0],
                y_column=numerics[0],
                rationale="Inspect how a numerical column changes over time.",
            )
        )

    return VisualizationRecommendations(
        row_count=len(dataframe),
        columns=column_profiles,
        recommendations=recommendations[:8],
    )


def prepare_visualization_data(
    dataframe: pd.DataFrame,
    request: VisualizationRequest,
) -> tuple[pd.DataFrame, str | None]:
    filtered, applied_filter = _filter_dataframe(dataframe, request)
    return filtered, applied_filter


def visualization_preview(dataframe: pd.DataFrame) -> VisualizationPreview:
    return _dataframe_preview(dataframe, limit=25)


def filter_visualization_data(
    dataframe: pd.DataFrame,
    request: VisualizationRequest,
) -> VisualizationFilterResult:
    filtered, applied_filter = prepare_visualization_data(dataframe, request)
    preview = _dataframe_preview(filtered, limit=25)
    return VisualizationFilterResult(
        rows_before=len(dataframe),
        rows_after=len(filtered),
        filtered=applied_filter is not None,
        applied_filter=applied_filter,
        preview=preview,
    )


def aggregate_visualization_data(
    dataframe: pd.DataFrame,
    request: VisualizationRequest,
) -> VisualizationAggregateResult:
    filtered, _ = prepare_visualization_data(dataframe, request)
    kinds = _column_kinds(dataframe)
    overview = analyze_overview(dataframe)
    filtered = _normalize_chart_data(filtered, request, kinds)
    x_column, y_column = _required_columns(request)
    if x_column is None:
        raise VisualizationValidationError(
            "Choose a chart with an X-axis before requesting a group summary."
        )
    _validate_chart_configuration(
        request,
        kinds,
        set(overview.identifier_columns),
        x_column,
        y_column,
    )
    if request.chart_type in {"bar", "horizontal_bar"}:
        aggregated, is_aggregated, _ = _bar_data(
            filtered,
            request,
            x_column,
            y_column,
        )
        aggregation = (
            request.aggregation
            if request.aggregation != "none"
            else "count"
            if is_aggregated
            else "none"
        )
    elif request.chart_type in {"pie", "donut"}:
        aggregated, _ = _pie_data(
            filtered,
            request,
            x_column,
            y_column,
        )
        aggregation = (
            "count"
            if y_column is None or request.aggregation == "count"
            else request.aggregation
            if request.aggregation != "none"
            else "sum"
        )
        is_aggregated = True
    elif request.chart_type in {"line", "area"}:
        aggregated, is_aggregated, _ = _line_data(
            filtered,
            request,
            x_column,
            y_column,
        )
        aggregation = request.aggregation
    else:
        raise VisualizationValidationError(
            "Aggregation preview is available for bar, pie, line, and area charts."
        )
    result_y_column = (
        "Count"
        if y_column is None or request.aggregation == "count"
        else y_column
    )
    if request.sort_order != "none" and result_y_column in aggregated.columns:
        aggregated = aggregated.sort_values(
            result_y_column,
            ascending=request.sort_order == "asc",
            kind="stable",
        )
    truncated = len(aggregated) > _MAX_TABLE_ROWS
    rows = [
        _json_safe(row)
        for row in aggregated.head(_MAX_TABLE_ROWS).to_dict(orient="records")
    ]
    return VisualizationAggregateResult(
        x_column=x_column,
        y_column=result_y_column,
        aggregation=aggregation,
        rows_before=len(dataframe),
        rows_after=len(filtered),
        rows=rows,
        truncated=truncated,
    )


def generate_visualization(
    dataframe: pd.DataFrame,
    request: VisualizationRequest,
) -> VisualizationChartResult:
    overview = analyze_overview(dataframe)
    kinds = {item.name: item.kind for item in overview.columns}
    x_column, y_column = _required_columns(request)
    _validate_chart_configuration(
        request,
        kinds,
        set(overview.identifier_columns),
        x_column,
        y_column,
    )
    filtered, applied_filter = prepare_visualization_data(dataframe, request)
    filtered = _normalize_chart_data(filtered, request, kinds)

    notices = []
    if applied_filter:
        notices.append(applied_filter)
    sampled = False
    top_n_applied = False
    aggregated = False
    chart_data = filtered
    title = request.title.strip() or _default_title(request, x_column, y_column)

    if filtered.empty:
        figure = go.Figure()
        figure.add_annotation(
            text="No rows match the selected filters.",
            x=0.5,
            y=0.5,
            xref="paper",
            yref="paper",
            showarrow=False,
            font={"color": "#65708a", "size": 15},
        )
    elif request.chart_type in {"bar", "horizontal_bar"}:
        chart_data, aggregated, aggregate_label = _bar_data(
            filtered,
            request,
            x_column,
            y_column,
        )
        if aggregate_label:
            notices.append(aggregate_label)
        chart_data, top_n_applied = _limit_categories(
            chart_data,
            request,
            x_column,
            y_column,
            aggregate=aggregated,
            is_categorical=kinds[x_column] == "categorical",
        )
        chart_data = _sort_chart_data(chart_data, request, x_column, y_column)
        if not aggregated and len(chart_data) > _MAX_CHART_ROWS:
            chart_data = chart_data.sample(_MAX_CHART_ROWS, random_state=42)
            sampled = True
        if top_n_applied:
            notices.append(f"Limited to the top {request.top_n} categories.")
        if sampled:
            notices.append(
                f"Sampled {len(chart_data):,} rows to keep the chart responsive."
            )
        chart_y_column = (
            "Count"
            if y_column is None or request.aggregation == "count"
            else y_column
        )
        if request.chart_type == "horizontal_bar":
            figure = px.bar(
                chart_data,
                x=chart_y_column,
                y=x_column,
                color=request.color_column,
                orientation="h",
                title=title,
                labels={x_column: x_column, chart_y_column: chart_y_column},
                color_discrete_sequence=_COLORS,
            )
        else:
            figure = px.bar(
                chart_data,
                x=x_column,
                y=chart_y_column,
                color=request.color_column,
                title=title,
                labels={x_column: x_column, chart_y_column: chart_y_column},
                color_discrete_sequence=_COLORS,
            )
    elif request.chart_type in {"line", "area"}:
        chart_data, aggregated, aggregate_label = _line_data(
            filtered,
            request,
            x_column,
            y_column,
        )
        if aggregate_label:
            notices.append(aggregate_label)
        chart_data = _sort_chart_data(chart_data, request, x_column, y_column)
        if not aggregated and len(chart_data) > _MAX_CHART_ROWS:
            chart_data = chart_data.sample(_MAX_CHART_ROWS, random_state=42)
            chart_data = _sort_chart_data(chart_data, request, x_column, y_column)
            sampled = True
            notices.append(
                f"Sampled {len(chart_data):,} rows to keep the chart responsive."
            )
        chart_function = px.line if request.chart_type == "line" else px.area
        chart_y_column = (
            "Count" if request.aggregation == "count" else y_column
        )
        figure = chart_function(
            chart_data,
            x=x_column,
            y=chart_y_column,
            color=request.color_column,
            title=title,
            labels={x_column: x_column, chart_y_column: chart_y_column},
            color_discrete_sequence=_COLORS,
        )
    elif request.chart_type in {"pie", "donut"}:
        chart_data, aggregate_label = _pie_data(
            filtered,
            request,
            x_column,
            y_column,
        )
        aggregated = True
        notices.append(aggregate_label)
        chart_data, top_n_applied = _limit_pie_categories(
            chart_data,
            request,
            x_column,
            y_column or "Count",
        )
        if top_n_applied:
            notices.append(
                f"Limited to the top {request.top_n} categories; remaining values "
                "are grouped as Other."
            )
        figure = px.pie(
            chart_data,
            names=x_column,
            values=y_column or "Count",
            hole=0.55 if request.chart_type == "donut" else 0,
            title=title,
            color_discrete_sequence=_COLORS,
        )
    elif request.chart_type == "scatter":
        chart_data = filtered
        if len(chart_data) > _MAX_CHART_ROWS:
            chart_data = chart_data.sample(_MAX_CHART_ROWS, random_state=42)
            sampled = True
            notices.append(
                f"Sampled {len(chart_data):,} rows to keep the chart responsive."
            )
        figure = px.scatter(
            chart_data,
            x=x_column,
            y=y_column,
            color=request.color_column,
            title=title,
            labels={x_column: x_column, y_column: y_column},
            color_discrete_sequence=_COLORS,
        )
    elif request.chart_type == "histogram":
        chart_data = filtered
        if len(chart_data) > _MAX_SAMPLE_ROWS:
            chart_data = chart_data.sample(_MAX_SAMPLE_ROWS, random_state=42)
            sampled = True
            notices.append(
                f"Sampled {len(chart_data):,} rows to keep the chart responsive."
            )
        figure = px.histogram(
            chart_data,
            x=x_column,
            color=request.color_column,
            title=title,
            labels={x_column: x_column},
            color_discrete_sequence=_COLORS,
        )
    elif request.chart_type == "box":
        chart_data = filtered
        if len(chart_data) > _MAX_SAMPLE_ROWS:
            chart_data = chart_data.sample(_MAX_SAMPLE_ROWS, random_state=42)
            sampled = True
            notices.append(
                f"Sampled {len(chart_data):,} rows to keep the chart responsive."
            )
        figure = px.box(
            chart_data,
            x=x_column,
            y=y_column,
            color=request.color_column,
            title=title,
            labels={name: name for name in (x_column, y_column) if name},
            color_discrete_sequence=_COLORS,
        )
    else:
        figure, chart_data = _correlation_figure(filtered, request, title)
        if not request.columns:
            notices.append(
                "Correlation includes numerical columns and excludes likely "
                "identifiers by default."
            )

    figure.update_layout(
        template="plotly_white",
        font={"family": "Inter, Segoe UI, sans-serif", "color": "#34405b"},
        title={"text": title, "x": 0.02, "xanchor": "left"},
        margin={"l": 52, "r": 30, "t": 70, "b": 55},
        autosize=True,
        legend={"orientation": "h", "y": -0.2},
    )
    figure.update_xaxes(showgrid=True, gridcolor="#edf0f5", automargin=True)
    figure.update_yaxes(showgrid=True, gridcolor="#edf0f5", automargin=True)
    figure_json = json.loads(pio.to_json(figure, validate=True, remove_uids=True))
    figure_json = _expand_plotly_arrays(figure_json)

    if not notices:
        notices.append("All displayed values are calculated from the selected dataset.")
    if len(filtered) == 0:
        notices.append("Adjust or reset the filter to display chart data.")

    return VisualizationChartResult(
        chart_type=request.chart_type,
        title=title,
        figure=figure_json,
        rows_before=len(dataframe),
        rows_after_filter=len(filtered),
        rows_displayed=len(chart_data),
        filtered=applied_filter is not None,
        aggregated=aggregated,
        sampled=sampled,
        top_n_applied=top_n_applied,
        applied_filter=applied_filter,
        notices=notices,
    )


def _column_kinds(dataframe: pd.DataFrame) -> dict[str, str]:
    return {item.name: item.kind for item in analyze_overview(dataframe).columns}


def _normalize_chart_data(dataframe, request, kinds):
    normalized = dataframe.copy()
    selected_columns = {
        column
        for column in (
            request.x_column,
            request.y_column,
            request.color_column,
            *request.columns,
        )
        if column is not None
    }
    for column in selected_columns:
        if kinds.get(column) == "numerical":
            normalized[column] = _finite_numeric(normalized[column])
        elif kinds.get(column) == "date" and column in {
            request.x_column,
            request.y_column,
        }:
            normalized[column] = _parse_dates(normalized[column])
    return normalized


def _required_columns(
    request: VisualizationRequest,
) -> tuple[str | None, str | None]:
    x_column = request.x_column
    y_column = request.y_column
    if request.chart_type == "heatmap":
        return None, None
    if request.chart_type == "box" and x_column is None:
        if y_column is None:
            raise VisualizationValidationError("Choose a numerical value column.")
        return None, y_column
    if x_column is None:
        raise VisualizationValidationError("Choose an X-axis column.")
    if request.chart_type in {"line", "area", "scatter"} and y_column is None:
        raise VisualizationValidationError("Choose a Y-axis column.")
    if request.chart_type == "box" and y_column is None:
        raise VisualizationValidationError("Choose a numerical value column.")
    return x_column, y_column


def _validate_chart_configuration(
    request: VisualizationRequest,
    kinds: dict[str, str],
    identifier_columns: set[str],
    x_column: str | None,
    y_column: str | None,
) -> None:
    selected_columns = [
        column
        for column in (
            request.x_column,
            request.y_column,
            x_column,
            y_column,
            request.color_column,
            request.filter_column,
            *request.columns,
        )
        if column is not None
    ]
    missing_columns = [column for column in selected_columns if column not in kinds]
    if missing_columns:
        raise VisualizationValidationError(
            f"Unknown dataset column: {missing_columns[0]}."
        )

    if request.color_column is not None and request.color_column in {
        x_column,
        y_column,
    }:
        raise VisualizationValidationError(
            "The color column must differ from the selected chart axes."
        )
    if (
        request.chart_type in {"bar", "horizontal_bar"}
        and y_column is None
        and request.aggregation not in {"none", "count"}
    ):
        raise VisualizationValidationError(
            "Choose a numerical value column for this aggregation."
        )
    if (
        request.chart_type in {"bar", "horizontal_bar"}
        and kinds[x_column] == "numerical"
    ):
        raise VisualizationValidationError(
            "Bar charts use a categorical or date column on the X-axis."
        )
    if request.chart_type in {"bar", "horizontal_bar", "line", "area"}:
        if (
            y_column is not None
            and kinds[y_column] != "numerical"
            and request.aggregation != "count"
        ):
            raise VisualizationValidationError(
                "The Y-axis column must contain numerical values unless counting."
            )
    if request.chart_type == "scatter":
        if kinds[x_column] != "numerical" or kinds[y_column] != "numerical":
            raise VisualizationValidationError(
                "Scatter plots require numerical columns on both axes."
            )
        if request.aggregation != "none":
            raise VisualizationValidationError(
                "Scatter plots display individual observations and do not support aggregation."
            )
    if request.chart_type == "histogram":
        if y_column is not None:
            raise VisualizationValidationError(
                "Histograms use a single numerical X-axis column."
            )
        if request.aggregation != "none":
            raise VisualizationValidationError(
                "Histograms do not use an aggregation setting."
            )
    if request.chart_type == "box" and request.aggregation != "none":
        raise VisualizationValidationError(
            "Box plots display individual observations and do not use aggregation."
        )
    if request.chart_type == "histogram" and kinds[x_column] != "numerical":
        raise VisualizationValidationError(
            "Histograms require a numerical X-axis column."
        )
    if request.chart_type == "box" and kinds[y_column] != "numerical":
        raise VisualizationValidationError(
            "Box plots require a numerical value column."
        )
    if request.chart_type in {"pie", "donut"} and kinds[x_column] == "numerical":
        raise VisualizationValidationError(
            "Pie and donut charts require a categorical or date label column."
        )
    if request.chart_type in {"pie", "donut"} and request.color_column is not None:
        raise VisualizationValidationError(
            "Pie and donut charts assign colors to their category labels."
        )
    if (
        request.chart_type in {"pie", "donut"}
        and y_column is None
        and request.aggregation not in {"none", "count"}
    ):
        raise VisualizationValidationError(
            "Choose a numerical value column for this pie-chart aggregation."
        )
    if (
        request.chart_type in {"pie", "donut"}
        and y_column is not None
        and kinds[y_column] != "numerical"
        and request.aggregation != "count"
    ):
        raise VisualizationValidationError(
            "Pie and donut values must be numerical unless counting."
        )
    if request.chart_type == "heatmap":
        if request.x_column or request.y_column or request.color_column:
            raise VisualizationValidationError(
                "Correlation heatmaps use numerical columns instead of chart axes."
            )
        if request.aggregation != "none":
            raise VisualizationValidationError(
                "Correlation heatmaps do not use an aggregation setting."
            )
        eligible = [
            name
            for name, kind in kinds.items()
            if kind == "numerical"
            and (request.include_identifiers or name not in identifier_columns)
        ]
        heatmap_columns = request.columns or eligible
        if len(heatmap_columns) < 2:
            raise VisualizationValidationError(
                "Select at least two numerical columns for a correlation heatmap."
            )
        if any(kinds[name] != "numerical" for name in heatmap_columns):
            raise VisualizationValidationError(
                "Correlation heatmaps only support numerical columns."
            )
        if len(set(heatmap_columns)) != len(heatmap_columns):
            raise VisualizationValidationError(
                "Heatmap columns must be unique."
            )


def _filter_dataframe(
    dataframe: pd.DataFrame,
    request: VisualizationRequest,
) -> tuple[pd.DataFrame, str | None]:
    has_filter_values = bool(request.filter_values)
    has_numeric_range = (
        request.numeric_min is not None or request.numeric_max is not None
    )
    has_date_range = bool(request.date_start or request.date_end)
    if request.filter_column is None:
        if has_filter_values or has_numeric_range or has_date_range:
            raise VisualizationValidationError(
                "Choose a filter column before setting filter values."
            )
        return dataframe.copy(), None

    if request.filter_column not in dataframe.columns:
        raise VisualizationValidationError(
            f"Unknown filter column: {request.filter_column}."
        )
    kind = _column_kinds(dataframe)[request.filter_column]
    series = _series_for(dataframe, request.filter_column)
    mask = pd.Series(True, index=dataframe.index)
    if kind == "categorical":
        if has_numeric_range or has_date_range:
            raise VisualizationValidationError(
                "Categorical filters use selected category values."
            )
        if not has_filter_values:
            raise VisualizationValidationError(
                "Choose at least one category value to filter."
            )
        mask &= series.astype("string").isin(request.filter_values)
        description = (
            f"{request.filter_column} matches "
            f"{', '.join(request.filter_values[:3])}"
        )
        if len(request.filter_values) > 3:
            description += f" and {len(request.filter_values) - 3} more"
    elif kind == "numerical":
        if has_filter_values or has_date_range:
            raise VisualizationValidationError(
                "Numerical filters use a minimum and/or maximum value."
            )
        if not has_numeric_range:
            raise VisualizationValidationError(
                "Enter a numerical minimum or maximum filter value."
            )
        if (
            request.numeric_min is not None
            and request.numeric_max is not None
            and request.numeric_min > request.numeric_max
        ):
            raise VisualizationValidationError(
                "The numerical minimum cannot exceed its maximum."
            )
        numeric = _finite_numeric(series)
        mask &= numeric.notna()
        if request.numeric_min is not None:
            mask &= numeric >= request.numeric_min
        if request.numeric_max is not None:
            mask &= numeric <= request.numeric_max
        description = f"{request.filter_column} numerical range"
    else:
        if has_filter_values or has_numeric_range:
            raise VisualizationValidationError(
                "Date filters use a start date and/or end date."
            )
        if not has_date_range:
            raise VisualizationValidationError(
                "Enter a start date or end date filter."
            )
        dates = _parse_dates(series)
        mask &= dates.notna()
        if request.date_start:
            start = pd.to_datetime(request.date_start, errors="coerce", utc=True)
            if pd.isna(start):
                raise VisualizationValidationError("Enter a valid filter start date.")
            mask &= dates >= start
        if request.date_end:
            end = pd.to_datetime(request.date_end, errors="coerce", utc=True)
            if pd.isna(end):
                raise VisualizationValidationError("Enter a valid filter end date.")
            end = end + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
            mask &= dates <= end
        description = f"{request.filter_column} date range"

    filtered = dataframe.loc[mask].copy()
    if filtered.empty:
        description += " (no matching rows)"
    return filtered, description


def _bar_data(dataframe, request, x_column, y_column):
    if y_column is None or request.aggregation == "count":
        result = _grouped_values(dataframe, x_column, y_column, "count", request.color_column)
        return result, True, "Grouped records by category using count."
    if request.aggregation != "none":
        result = _grouped_values(
            dataframe,
            x_column,
            y_column,
            request.aggregation,
            request.color_column,
        )
        return result, True, f"Aggregated {y_column} using {request.aggregation}."
    return dataframe.copy(), False, None


def _line_data(dataframe, request, x_column, y_column):
    if request.aggregation == "none":
        result = dataframe.copy()
        if _column_kinds(dataframe).get(x_column) == "date":
            result[x_column] = _parse_dates(result[x_column])
        return result, False, None
    result = _grouped_values(
        dataframe,
        x_column,
        y_column,
        request.aggregation,
        request.color_column,
    )
    if _column_kinds(dataframe).get(x_column) == "date":
        result[x_column] = _parse_dates(result[x_column])
    return (
        result,
        True,
        f"Aggregated {y_column} by {x_column} using {request.aggregation}.",
    )


def _pie_data(dataframe, request, x_column, y_column):
    if y_column is None or request.aggregation == "count":
        return (
            _grouped_values(dataframe, x_column, y_column, "count", None),
            f"Grouped records by {x_column} using count.",
        )
    aggregation = request.aggregation if request.aggregation != "none" else "sum"
    return (
        _grouped_values(dataframe, x_column, y_column, aggregation, None),
        f"Aggregated {y_column} by {x_column} using {aggregation}.",
    )


def _grouped_values(dataframe, x_column, y_column, aggregation, color_column):
    group_columns = [x_column]
    if color_column and color_column not in group_columns:
        group_columns.append(color_column)
    if aggregation == "count":
        if y_column is None:
            result = dataframe.groupby(
                group_columns,
                dropna=False,
                observed=True,
            ).size().rename("Count").reset_index()
        else:
            result = (
                dataframe.groupby(group_columns, dropna=False, observed=True)[
                    y_column
                ]
                .count()
                .rename("Count")
                .reset_index()
            )
        return result
    numeric_dataframe = dataframe.copy()
    numeric_dataframe[y_column] = _finite_numeric(numeric_dataframe[y_column])
    grouped = numeric_dataframe.groupby(
        group_columns,
        dropna=False,
        observed=True,
    )[y_column]
    if aggregation == "sum":
        return grouped.sum(min_count=1).reset_index()
    return grouped.agg(aggregation).reset_index()


def _limit_categories(
    dataframe,
    request,
    x_column,
    y_column,
    *,
    aggregate,
    is_categorical,
):
    if not is_categorical:
        return dataframe, False
    if x_column not in dataframe.columns:
        return dataframe, False
    category_count = int(dataframe[x_column].nunique(dropna=False))
    if category_count <= request.top_n:
        return dataframe, False
    value_column = y_column if y_column in dataframe.columns else "Count"
    if aggregate and value_column in dataframe.columns:
        category_totals = dataframe.groupby(
            x_column,
            dropna=False,
            observed=True,
        )[value_column].sum()
        top_categories = category_totals.nlargest(request.top_n).index
    else:
        top_categories = (
            dataframe[x_column]
            .value_counts(dropna=False)
            .head(request.top_n)
            .index
        )
    return dataframe[dataframe[x_column].isin(top_categories)].copy(), True


def _limit_pie_categories(dataframe, request, x_column, value_column):
    if dataframe[x_column].nunique(dropna=False) <= request.top_n:
        return dataframe, False
    ranked = dataframe.sort_values(
        value_column,
        ascending=False,
        kind="stable",
        na_position="last",
    )
    top = ranked.head(request.top_n).copy()
    remaining = ranked.iloc[request.top_n :][value_column]
    other_value = pd.to_numeric(remaining, errors="coerce").sum()
    other_row = {x_column: "Other (remaining)", value_column: float(other_value)}
    return pd.concat([top, pd.DataFrame([other_row])], ignore_index=True), True


def _sort_chart_data(dataframe, request, x_column, y_column):
    if request.sort_order == "none":
        if x_column in dataframe.columns and request.chart_type in {"line", "area"}:
            try:
                return dataframe.sort_values(x_column, kind="stable")
            except TypeError:
                return dataframe
        return dataframe
    value_column = y_column if y_column in dataframe.columns else "Count"
    sort_column = value_column if value_column in dataframe.columns else x_column
    if sort_column is None:
        return dataframe
    return dataframe.sort_values(
        sort_column,
        ascending=request.sort_order == "asc",
        kind="stable",
        na_position="last",
    )


def _correlation_figure(dataframe, request, title):
    overview = analyze_overview(dataframe)
    kinds = {item.name: item.kind for item in overview.columns}
    identifiers = set(overview.identifier_columns)
    columns = request.columns or [
        name
        for name, kind in kinds.items()
        if kind == "numerical"
        and (request.include_identifiers or name not in identifiers)
    ]
    if len(columns) < 2:
        raise VisualizationValidationError(
            "Select at least two numerical columns for a correlation heatmap."
        )
    matrix = dataframe[columns].apply(_finite_numeric).corr()
    z_values = [
        [
            float(value) if pd.notna(value) and np.isfinite(value) else None
            for value in row
        ]
        for row in matrix.to_numpy()
    ]
    figure = go.Figure(
        data=[
            go.Heatmap(
                z=z_values,
                x=columns,
                y=columns,
                zmin=-1,
                zmax=1,
                colorscale=[
                    [0, "#5246bc"],
                    [0.5, "#f7f7fb"],
                    [1, "#31a4c7"],
                ],
                colorbar={"title": "Correlation"},
                hovertemplate=(
                    "%{y} × %{x}<br>Correlation: %{z:.3f}<extra></extra>"
                ),
            )
        ]
    )
    figure.update_layout(title=title, xaxis_title="Numerical columns", yaxis_title="")
    return figure, pd.DataFrame(z_values, index=columns, columns=columns).reset_index()


def _default_title(request, x_column, y_column):
    if request.chart_type == "heatmap":
        return "Correlation heatmap"
    if request.chart_type == "histogram":
        return f"Distribution of {x_column}"
    if request.chart_type == "box":
        title = f"Distribution of {y_column}"
        return f"{title} by {x_column}" if x_column else title
    if not y_column:
        return f"Record count by {x_column}"
    if y_column:
        effective_aggregation = request.aggregation
        if (
            request.chart_type in {"pie", "donut"}
            and effective_aggregation == "none"
        ):
            effective_aggregation = "sum"
        aggregation = {
            "sum": "Sum of",
            "mean": "Average of",
            "median": "Median of",
            "count": "Count of",
            "min": "Minimum of",
            "max": "Maximum of",
            "std": "Standard deviation of",
        }.get(effective_aggregation)
        if aggregation:
            return f"{aggregation} {y_column} by {x_column}"
        return f"{y_column} by {x_column}"
    return f"{request.chart_type.replace('_', ' ').title()} of {x_column}"


def _dataframe_preview(dataframe, *, limit):
    rows = [
        _json_safe(row)
        for row in dataframe.head(limit).to_dict(orient="records")
    ]
    return VisualizationPreview(
        row_count=len(dataframe),
        columns=[str(column) for column in dataframe.columns],
        rows=rows,
    )


def _series_for(dataframe, name):
    matches = [
        index
        for index, column in enumerate(dataframe.columns)
        if str(column) == name
    ]
    if not matches:
        raise VisualizationValidationError(f"Unknown dataset column: {name}.")
    return dataframe.iloc[:, matches[0]]


def _finite_numeric(series):
    values = pd.to_numeric(series, errors="coerce")
    return values.where(np.isfinite(values), np.nan)


def _parse_dates(series):
    try:
        return pd.to_datetime(series, errors="coerce", utc=True, format="mixed")
    except (TypeError, ValueError):
        return pd.to_datetime(series, errors="coerce", utc=True)


def _python_scalar(value):
    if pd.isna(value):
        return None
    result = value.item() if hasattr(value, "item") else value
    if isinstance(result, (float, np.floating)) and not np.isfinite(result):
        return None
    return result


def _json_safe(value: Any):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).isoformat()
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not np.isfinite(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _expand_plotly_arrays(value):
    if isinstance(value, dict):
        if "bdata" in value and "dtype" in value:
            array = np.frombuffer(
                base64.b64decode(value["bdata"]),
                dtype=np.dtype(value["dtype"]),
            )
            shape = value.get("shape")
            if shape:
                if isinstance(shape, str):
                    shape = tuple(int(dimension) for dimension in shape.split(","))
                array = array.reshape(shape)
            return array.tolist()
        return {key: _expand_plotly_arrays(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand_plotly_arrays(item) for item in value]
    return value


