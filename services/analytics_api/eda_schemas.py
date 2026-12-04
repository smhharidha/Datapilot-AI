from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Aggregation = Literal["sum", "mean", "median", "count", "min", "max", "std"]


class EDARequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_type: Literal[
        "full",
        "descriptive",
        "categorical",
        "correlation",
        "group_by",
        "outlier",
        "time_series",
    ]
    include_identifiers: bool = False
    columns: list[str] | None = Field(default=None, max_length=30)
    column: str | None = Field(default=None, min_length=1, max_length=255)
    max_categories: int = Field(default=25, ge=1, le=50)
    method: Literal["pearson", "spearman", "iqr", "zscore"] | None = None
    group_column: str | None = Field(default=None, min_length=1, max_length=255)
    value_column: str | None = Field(default=None, min_length=1, max_length=255)
    aggregation: Aggregation | None = None
    sort_order: Literal["asc", "desc"] = "desc"
    date_column: str | None = Field(default=None, min_length=1, max_length=255)
    period: Literal["day", "week", "month", "quarter", "year"] | None = None

    @model_validator(mode="after")
    def validate_analysis_options(self):
        if self.columns is not None and len(set(self.columns)) != len(self.columns):
            raise ValueError("Selected columns must be unique.")
        if self.analysis_type == "categorical" and self.column is None:
            raise ValueError("Select a categorical column.")
        if self.analysis_type == "outlier":
            if self.column is None:
                raise ValueError("Select a numerical column.")
            if self.method not in {"iqr", "zscore"}:
                raise ValueError("Choose the IQR or Z-score outlier method.")
        if self.analysis_type == "correlation":
            if self.method not in {"pearson", "spearman"}:
                raise ValueError("Choose Pearson or Spearman correlation.")
        if self.analysis_type == "group_by":
            if self.group_column is None or self.value_column is None:
                raise ValueError("Select a grouping and numerical value column.")
            if self.aggregation is None:
                raise ValueError("Choose a group-by aggregation method.")
        if self.analysis_type == "time_series":
            if self.date_column is None or self.value_column is None:
                raise ValueError("Select a date and numerical value column.")
            if self.period is None or self.aggregation is None:
                raise ValueError("Choose a time period and aggregation method.")
        return self


class EDAColumn(BaseModel):
    name: str
    kind: Literal["numerical", "categorical", "date"]
    is_identifier: bool
    missing_values: int
    missing_percentage: float


class EDAOverview(BaseModel):
    row_count: int
    column_count: int
    numerical_column_count: int
    categorical_column_count: int
    date_column_count: int
    numerical_columns: list[str]
    categorical_columns: list[str]
    date_columns: list[str]
    identifier_columns: list[str]
    missing_values: int
    duplicate_rows: int
    completeness: float
    memory_bytes: int
    columns: list[EDAColumn]


class NumericStatistics(BaseModel):
    column: str
    is_identifier: bool
    count: int
    mean: float | None
    median: float | None
    mode: Any = None
    minimum: float | None
    maximum: float | None
    range: float | None
    sum: float | None
    standard_deviation: float | None
    variance: float | None
    q1: float | None
    q3: float | None
    iqr: float | None
    skewness: float | None
    kurtosis: float | None


class CategoryFrequency(BaseModel):
    value: Any
    count: int
    percentage: float


class CategoricalSummary(BaseModel):
    column: str
    is_identifier: bool
    unique_values: int
    missing_values: int
    missing_percentage: float
    most_frequent: CategoryFrequency | None
    least_frequent: list[CategoryFrequency]
    distribution: list[CategoryFrequency]
    other_count: int
    other_percentage: float
    high_cardinality: bool


class CorrelationPair(BaseModel):
    first_column: str
    second_column: str
    coefficient: float


class CorrelationResult(BaseModel):
    method: Literal["pearson", "spearman"]
    columns: list[str]
    matrix: list[list[float | None]]
    strong_positive: list[CorrelationPair]
    strong_negative: list[CorrelationPair]
    excluded_identifier_columns: list[str]
    warning: str


class EDAInsight(BaseModel):
    category: str
    message: str


class FullEDAResult(BaseModel):
    overview: EDAOverview
    numerical_statistics: list[NumericStatistics]
    categorical_summary: list[CategoricalSummary]
    correlation: CorrelationResult
    insights: list[EDAInsight]
    recommendations: list[EDAInsight]


class DescriptiveResult(BaseModel):
    statistics: list[NumericStatistics]
    available_columns: list[str]


class CategoricalResult(CategoricalSummary):
    pass


class GroupByRow(BaseModel):
    group: Any
    value: float | int | None


class GroupByResult(BaseModel):
    group_column: str
    value_column: str
    aggregation: Aggregation
    sort_order: Literal["asc", "desc"]
    rows: list[GroupByRow]
    truncated: bool


class OutlierRow(BaseModel):
    row_number: int
    value: float
    values: dict[str, Any]


class BoxPlotSummary(BaseModel):
    minimum: float | None
    q1: float | None
    median: float | None
    q3: float | None
    maximum: float | None


class OutlierResult(BaseModel):
    column: str
    method: Literal["iqr", "zscore"]
    lower_threshold: float | None
    upper_threshold: float | None
    outlier_count: int
    outlier_percentage: float
    analyzed_values: int
    outliers: list[OutlierRow]
    box_plot: BoxPlotSummary


class TimeSeriesPoint(BaseModel):
    period: str
    value: float | None


class TimeSeriesResult(BaseModel):
    date_column: str
    value_column: str
    period: Literal["day", "week", "month", "quarter", "year"]
    aggregation: Aggregation
    points: list[TimeSeriesPoint]
    excluded_rows: int
    trend_direction: Literal["increasing", "decreasing", "flat"] | None
    trend_slope: float | None
