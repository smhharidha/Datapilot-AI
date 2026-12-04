from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CleaningOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "drop_missing_rows",
        "fill_mean",
        "fill_median",
        "fill_mode",
        "fill_custom",
        "forward_fill",
        "backward_fill",
        "drop_duplicates",
        "trim_whitespace",
        "text_case",
        "replace_value",
        "rename_column",
        "drop_column",
        "convert_dtype",
        "standardize_dates",
        "remove_outliers",
        "cap_outliers",
        "drop_empty_rows",
        "drop_empty_columns",
    ]
    column_index: int | None = Field(default=None, ge=0)
    keep: Literal["first", "last"] = "first"
    value: str | None = None
    old_value: str | None = None
    new_value: str | None = None
    case: Literal["upper", "lower", "title"] | None = None
    new_name: str | None = Field(default=None, max_length=255)
    target_type: Literal["string", "integer", "float", "date", "boolean"] | None = None

    @model_validator(mode="after")
    def validate_action_parameters(self):
        column_optional = {
            "drop_missing_rows",
            "drop_duplicates",
            "trim_whitespace",
            "drop_empty_rows",
            "drop_empty_columns",
        }
        if self.action not in column_optional and self.column_index is None:
            raise ValueError("Choose a column for this cleaning operation.")
        if self.action == "fill_custom" and self.value is None:
            raise ValueError("Enter a custom value to fill missing cells.")
        if self.action == "text_case" and self.case is None:
            raise ValueError("Choose a text case.")
        if self.action == "replace_value" and self.old_value is None:
            raise ValueError("Enter the value to replace.")
        if self.action == "rename_column" and not (self.new_name or "").strip():
            raise ValueError("Enter a new column name.")
        if self.action == "convert_dtype" and self.target_type is None:
            raise ValueError("Choose a target data type.")
        return self


class CleaningPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operations: list[CleaningOperation] = Field(min_length=1, max_length=100)


class ColumnQuality(BaseModel):
    index: int
    name: str
    data_type: str
    missing_values: int
    whitespace_values: int
    inconsistent_categories: list[list[str]]
    outliers: int
    suggested_type: str | None


class DataQualitySummary(BaseModel):
    row_count: int
    column_count: int
    missing_values: int
    missing_percentage: float
    duplicate_rows: int
    empty_rows: int
    empty_columns: list[str]
    completeness: float
    type_conversion_candidates: int
    columns: list[ColumnQuality]


class CleaningRecommendation(BaseModel):
    category: str
    message: str
    column_index: int | None = None


class RecommendationsResponse(BaseModel):
    quality: DataQualitySummary
    operations: list[CleaningOperation]
    recommendations: list[CleaningRecommendation]


class OperationResult(BaseModel):
    action: str
    description: str
    affected_cells: int


class CleaningPreviewResponse(BaseModel):
    before: DataQualitySummary
    after: DataQualitySummary
    original_preview: list[list[Any]]
    cleaned_preview: list[list[Any]]
    affected_cells: int
    operations_performed: list[OperationResult]
