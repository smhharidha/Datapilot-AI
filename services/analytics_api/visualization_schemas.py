from typing import Any, Literal

import math

from pydantic import BaseModel, ConfigDict, Field, field_validator


ChartType = Literal[
    "bar",
    "horizontal_bar",
    "line",
    "pie",
    "donut",
    "scatter",
    "histogram",
    "box",
    "area",
    "heatmap",
]
Aggregation = Literal["none", "sum", "mean", "median", "count", "min", "max"]


class VisualizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chart_type: ChartType = "bar"
    x_column: str | None = Field(default=None, max_length=255)
    y_column: str | None = Field(default=None, max_length=255)
    color_column: str | None = Field(default=None, max_length=255)
    aggregation: Aggregation = "none"
    title: str = Field(default="", max_length=160)
    filter_column: str | None = Field(default=None, max_length=255)
    filter_values: list[str] = Field(default_factory=list, max_length=100)
    numeric_min: float | None = None
    numeric_max: float | None = None
    date_start: str | None = Field(default=None, max_length=40)
    date_end: str | None = Field(default=None, max_length=40)
    sort_order: Literal["none", "asc", "desc"] = "none"
    top_n: int = Field(default=30, ge=1, le=100)
    columns: list[str] = Field(default_factory=list, max_length=30)
    include_identifiers: bool = False

    @field_validator("numeric_min", "numeric_max")
    @classmethod
    def validate_finite_range_value(cls, value):
        if value is not None and not math.isfinite(value):
            raise ValueError("Numerical filter bounds must be finite values.")
        return value


class VisualizationColumn(BaseModel):
    name: str
    kind: Literal["numerical", "categorical", "date"]
    is_identifier: bool
    unique_values: int
    categories: list[str] = Field(default_factory=list)
    minimum: Any = None
    maximum: Any = None


class VisualizationRecommendation(BaseModel):
    chart_type: ChartType
    title: str
    x_column: str | None = None
    y_column: str | None = None
    color_column: str | None = None
    aggregation: Aggregation = "none"
    columns: list[str] = Field(default_factory=list)
    rationale: str


class VisualizationRecommendations(BaseModel):
    row_count: int
    columns: list[VisualizationColumn]
    recommendations: list[VisualizationRecommendation]


class VisualizationPreview(BaseModel):
    row_count: int
    columns: list[str]
    rows: list[dict[str, Any]]


class VisualizationFilterResult(BaseModel):
    rows_before: int
    rows_after: int
    filtered: bool
    applied_filter: str | None
    preview: VisualizationPreview


class VisualizationAggregateResult(BaseModel):
    x_column: str
    y_column: str | None
    aggregation: Aggregation
    rows_before: int
    rows_after: int
    rows: list[dict[str, Any]]
    truncated: bool


class VisualizationChartResult(BaseModel):
    chart_type: ChartType
    title: str
    figure: dict[str, Any]
    rows_before: int
    rows_after_filter: int
    rows_displayed: int
    filtered: bool
    aggregated: bool
    sampled: bool
    top_n_applied: bool
    applied_filter: str | None
    notices: list[str]
