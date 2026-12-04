from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .visualization_schemas import VisualizationRequest


ReportSection = Literal[
    "executive_summary",
    "dataset_overview",
    "data_quality",
    "version_comparison",
    "descriptive_statistics",
    "categorical_analysis",
    "correlation_analysis",
    "group_by_analysis",
    "outlier_analysis",
    "time_series_analysis",
    "visualizations",
    "ai_insights",
    "recommendations",
    "limitations",
]


class ReportVisualizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=160)
    configuration: VisualizationRequest


class ReportDataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sections: list[ReportSection] = Field(default_factory=list, max_length=14)
    visualizations: list[ReportVisualizationRequest] = Field(
        default_factory=list,
        max_length=12,
    )
    time_series_period: Literal["day", "week", "month", "quarter", "year"] = "month"
    time_series_aggregation: Literal[
        "sum", "mean", "median", "count", "min", "max", "std"
    ] = "sum"

    @field_validator("sections")
    @classmethod
    def validate_unique_sections(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Report sections must be unique.")
        return value
