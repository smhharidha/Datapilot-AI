import hmac
import io
import logging

from config import settings as app_settings
from config.settings import FASTAPI_INTERNAL_TOKEN
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .cleaning import (
    apply_operations,
    assess_quality,
    build_recommendations,
    preview_cleaning,
    read_dataset_file,
)
from .assistant import run_assistant_chat, test_assistant_connection
from .assistant_schemas import (
    AssistantChatRequest,
    AssistantChatResponse,
    AssistantConnectionTestResponse,
    AssistantStatusResponse,
)
from .report_schemas import ReportDataRequest
from .eda import (
    EDAValidationError,
    analyze_categorical_column,
    analyze_correlations,
    analyze_descriptive_statistics,
    analyze_full,
    analyze_group_by,
    analyze_outliers,
    analyze_overview,
    analyze_time_series,
)
from .eda_schemas import (
    CategoricalResult,
    CorrelationResult,
    DescriptiveResult,
    EDAOverview,
    EDARequest,
    FullEDAResult,
    GroupByResult,
    OutlierResult,
    TimeSeriesResult,
)
from .schemas import (
    CleaningPlanRequest,
    CleaningPreviewResponse,
    DataQualitySummary,
    RecommendationsResponse,
)
from .visualization_schemas import (
    VisualizationAggregateResult,
    VisualizationChartResult,
    VisualizationFilterResult,
    VisualizationPreview,
    VisualizationRecommendations,
    VisualizationRequest,
)
from .visualizations import (
    VisualizationValidationError,
    aggregate_visualization_data,
    filter_visualization_data,
    generate_visualization,
    recommend_visualizations,
    visualization_preview,
)

app = FastAPI(
    title="DataPilot AI Analytics API",
    description="Data processing and analytics service for DataPilot AI.",
    version="0.1.0",
)
logger = logging.getLogger(__name__)


@app.get("/health", tags=["health"])
def health_check():
    return {"status": "ok", "service": "datapilot-analytics-api"}


def require_internal_service(
    token: str | None = Header(default=None, alias="X-DataPilot-Internal-Token"),
):
    if not FASTAPI_INTERNAL_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="Internal analytics authentication is not configured.",
        )
    if token is None or not hmac.compare_digest(token, FASTAPI_INTERNAL_TOKEN):
        raise HTTPException(status_code=401, detail="Invalid internal service token.")


def _parse_cleaning_plan(operations: str) -> CleaningPlanRequest:
    try:
        return CleaningPlanRequest.model_validate_json(operations)
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail="The cleaning operation plan is invalid.",
        ) from error


def _cleaning_error_response(error: Exception):
    raise HTTPException(status_code=422, detail=str(error)) from error


def _parse_eda_request(options: str, expected_type: str) -> EDARequest:
    try:
        request = EDARequest.model_validate_json(options)
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail="The exploratory analysis options are invalid.",
        ) from error
    if request.analysis_type != expected_type:
        raise HTTPException(
            status_code=422,
            detail="The analysis options do not match this endpoint.",
        )
    return request


def _eda_error_response(error: Exception):
    raise HTTPException(status_code=422, detail=str(error)) from error


def _parse_visualization_request(options: str) -> VisualizationRequest:
    try:
        return VisualizationRequest.model_validate_json(options)
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail="The visualization options are invalid.",
        ) from error


def _parse_assistant_request(options: str) -> AssistantChatRequest:
    try:
        return AssistantChatRequest.model_validate_json(options)
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail="The assistant message or conversation history is invalid.",
        ) from error


def _parse_report_request(options: str) -> ReportDataRequest:
    try:
        return ReportDataRequest.model_validate_json(options)
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail="The report analysis options are invalid.",
        ) from error


def _visualization_error_response(error: Exception):
    raise HTTPException(status_code=422, detail=str(error)) from error


@app.post(
    "/internal/v1/quality",
    response_model=DataQualitySummary,
    tags=["data-cleaning"],
    dependencies=[Depends(require_internal_service)],
)
async def assess_dataset_quality(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    return assess_quality(dataframe)


@app.post(
    "/internal/v1/recommendations",
    response_model=RecommendationsResponse,
    tags=["data-cleaning"],
    dependencies=[Depends(require_internal_service)],
)
async def recommend_cleaning(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    result = build_recommendations(dataframe)
    return RecommendationsResponse(**result)


@app.post(
    "/internal/v1/preview",
    response_model=CleaningPreviewResponse,
    tags=["data-cleaning"],
    dependencies=[Depends(require_internal_service)],
)
async def preview_dataset_cleaning(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    operations: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    plan = _parse_cleaning_plan(operations)
    try:
        return preview_cleaning(dataframe, plan.operations)
    except (ValueError, TypeError, OverflowError) as error:
        _cleaning_error_response(error)


@app.post(
    "/internal/v1/apply",
    tags=["data-cleaning"],
    dependencies=[Depends(require_internal_service)],
    responses={200: {"content": {"text/csv": {}}}},
)
async def apply_dataset_cleaning(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    operations: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    plan = _parse_cleaning_plan(operations)
    try:
        cleaned, _, _ = apply_operations(dataframe, plan.operations)
    except (ValueError, TypeError, OverflowError) as error:
        _cleaning_error_response(error)

    output = io.StringIO()
    cleaned.to_csv(output, index=False, na_rep="")
    return Response(
        content=output.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="cleaned_dataset.csv"'
        },
    )


@app.post(
    "/internal/v1/eda/overview",
    response_model=EDAOverview,
    tags=["exploratory-analysis"],
    dependencies=[Depends(require_internal_service)],
)
async def dataset_eda_overview(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    return analyze_overview(dataframe)


@app.post(
    "/internal/v1/eda/full",
    response_model=FullEDAResult,
    tags=["exploratory-analysis"],
    dependencies=[Depends(require_internal_service)],
)
async def full_exploratory_analysis(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_eda_request(options, "full")
    try:
        return analyze_full(dataframe, request)
    except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
        _eda_error_response(error)


@app.post(
    "/internal/v1/eda/descriptive",
    response_model=DescriptiveResult,
    tags=["exploratory-analysis"],
    dependencies=[Depends(require_internal_service)],
)
async def descriptive_statistics(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_eda_request(options, "descriptive")
    try:
        return analyze_descriptive_statistics(dataframe, request.columns)
    except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
        _eda_error_response(error)


@app.post(
    "/internal/v1/eda/categorical",
    response_model=CategoricalResult,
    tags=["exploratory-analysis"],
    dependencies=[Depends(require_internal_service)],
)
async def categorical_analysis(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_eda_request(options, "categorical")
    try:
        return analyze_categorical_column(dataframe, request)
    except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
        _eda_error_response(error)


@app.post(
    "/internal/v1/eda/correlation",
    response_model=CorrelationResult,
    tags=["exploratory-analysis"],
    dependencies=[Depends(require_internal_service)],
)
async def correlation_analysis(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_eda_request(options, "correlation")
    try:
        return analyze_correlations(
            dataframe,
            method=request.method,
            requested_columns=request.columns,
            include_identifiers=request.include_identifiers,
        )
    except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
        _eda_error_response(error)


@app.post(
    "/internal/v1/eda/group-by",
    response_model=GroupByResult,
    tags=["exploratory-analysis"],
    dependencies=[Depends(require_internal_service)],
)
async def group_by_analysis(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_eda_request(options, "group_by")
    try:
        return analyze_group_by(dataframe, request)
    except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
        _eda_error_response(error)


@app.post(
    "/internal/v1/eda/outliers",
    response_model=OutlierResult,
    tags=["exploratory-analysis"],
    dependencies=[Depends(require_internal_service)],
)
async def outlier_analysis(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_eda_request(options, "outlier")
    try:
        return analyze_outliers(
            dataframe,
            column=request.column,
            method=request.method,
        )
    except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
        _eda_error_response(error)


@app.post(
    "/internal/v1/eda/time-series",
    response_model=TimeSeriesResult,
    tags=["exploratory-analysis"],
    dependencies=[Depends(require_internal_service)],
)
async def time_series_analysis(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_eda_request(options, "time_series")
    try:
        return analyze_time_series(dataframe, request)
    except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
        _eda_error_response(error)


@app.post(
    "/internal/v1/reports/data",
    tags=["reports"],
    dependencies=[Depends(require_internal_service)],
)
async def prepare_report_data(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_report_request(options)
    sections = set(request.sections)
    overview = analyze_overview(dataframe)
    quality = assess_quality(dataframe)
    result = {
        "overview": overview.model_dump(mode="json"),
        "quality": quality.model_dump(mode="json"),
        "limitations": [],
    }

    eda_sections = {
        "descriptive_statistics",
        "categorical_analysis",
        "correlation_analysis",
        "outlier_analysis",
        "time_series_analysis",
        "recommendations",
    }
    if sections.intersection(eda_sections):
        try:
            result["eda"] = analyze_full(
                dataframe,
                EDARequest(analysis_type="full"),
            ).model_dump(mode="json")
        except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
            _eda_error_response(error)

    if "outlier_analysis" in sections:
        numerical_columns = overview.numerical_columns
        outliers = []
        for column in numerical_columns[:30]:
            try:
                analysis = analyze_outliers(dataframe, column, "iqr")
            except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
                result["limitations"].append(
                    f"Outlier analysis for {column} was unavailable: {error}"
                )
                continue
            summary = analysis.model_dump(mode="json")
            summary.pop("outliers", None)
            outliers.append(summary)
        result["outliers"] = outliers
        result["outliers_truncated"] = len(numerical_columns) > 30

    if "time_series_analysis" in sections:
        time_series = []
        pairs = [
            (date_column, value_column)
            for date_column in overview.date_columns
            for value_column in overview.numerical_columns
        ]
        for date_column, value_column in pairs[:12]:
            options = EDARequest(
                analysis_type="time_series",
                date_column=date_column,
                value_column=value_column,
                period=request.time_series_period,
                aggregation=request.time_series_aggregation,
            )
            try:
                result_item = analyze_time_series(dataframe, options)
            except (EDAValidationError, ValueError, TypeError, OverflowError) as error:
                result["limitations"].append(
                    f"Time-series analysis for {value_column} by {date_column} "
                    f"was unavailable: {error}"
                )
                continue
            time_series.append(result_item.model_dump(mode="json"))
        result["time_series"] = time_series
        result["time_series_truncated"] = len(pairs) > 12

    if "recommendations" in sections:
        recommendations = build_recommendations(dataframe)
        result["cleaning_recommendations"] = jsonable_encoder(
            recommendations["recommendations"]
        )
        if "eda" in result:
            result["eda_recommendations"] = result["eda"]["recommendations"]

    if "visualizations" in sections and request.visualizations:
        chart_results = []
        for selected in request.visualizations:
            try:
                chart = generate_visualization(
                    dataframe,
                    selected.configuration,
                )
            except (
                VisualizationValidationError,
                ValueError,
                TypeError,
                OverflowError,
            ) as error:
                _visualization_error_response(error)
            chart_data = chart.model_dump(mode="json")
            chart_data.update(
                {
                    "id": selected.id,
                    "name": selected.name,
                    "configuration": selected.configuration.model_dump(
                        mode="json"
                    ),
                }
            )
            chart_results.append(chart_data)
        result["visualizations"] = chart_results
    elif "visualizations" in sections:
        result["visualizations"] = []

    return jsonable_encoder(result)


@app.post(
    "/internal/v1/visualizations/recommendations",
    response_model=VisualizationRecommendations,
    tags=["visualizations"],
    dependencies=[Depends(require_internal_service)],
)
async def visualization_recommendations(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    return recommend_visualizations(dataframe)


@app.post(
    "/internal/v1/visualizations/prepare",
    response_model=VisualizationPreview,
    tags=["visualizations"],
    dependencies=[Depends(require_internal_service)],
)
async def prepare_visualization(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    return visualization_preview(dataframe)


@app.post(
    "/internal/v1/visualizations/filter",
    response_model=VisualizationFilterResult,
    tags=["visualizations"],
    dependencies=[Depends(require_internal_service)],
)
async def filter_visualization(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_visualization_request(options)
    try:
        return filter_visualization_data(dataframe, request)
    except (
        VisualizationValidationError,
        ValueError,
        TypeError,
        OverflowError,
    ) as error:
        _visualization_error_response(error)


@app.post(
    "/internal/v1/visualizations/aggregate",
    response_model=VisualizationAggregateResult,
    tags=["visualizations"],
    dependencies=[Depends(require_internal_service)],
)
async def aggregate_visualization(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_visualization_request(options)
    try:
        return aggregate_visualization_data(dataframe, request)
    except (
        VisualizationValidationError,
        ValueError,
        TypeError,
        OverflowError,
    ) as error:
        _visualization_error_response(error)


@app.post(
    "/internal/v1/visualizations/generate",
    response_model=VisualizationChartResult,
    tags=["visualizations"],
    dependencies=[Depends(require_internal_service)],
)
async def create_visualization(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_visualization_request(options)
    logger.info("Visualization generation request accepted.")
    try:
        result = generate_visualization(dataframe, request)
    except (
        VisualizationValidationError,
        ValueError,
        TypeError,
        OverflowError,
    ) as error:
        logger.warning("Visualization generation validation failed.")
        _visualization_error_response(error)
    logger.info(
        "Visualization generation completed: chart_type=%s traces=%s",
        result.chart_type,
        len(result.figure.get("data", [])),
    )
    return result


@app.post(
    "/internal/v1/assistant/chat",
    response_model=AssistantChatResponse,
    tags=["ai-assistant"],
    dependencies=[Depends(require_internal_service)],
)
async def chat_with_dataset_assistant(
    file: UploadFile = File(...),
    selected_worksheet: str = Form(default=""),
    options: str = Form(...),
):
    dataframe = await read_dataset_file(file, selected_worksheet)
    request = _parse_assistant_request(options)
    logger.info("Dataset assistant request accepted.")
    response = await run_in_threadpool(
        run_assistant_chat,
        dataframe,
        request,
    )
    logger.info(
        "Dataset assistant response completed: status=%s observations=%s",
        response.status,
        len(response.observations),
    )
    return response


@app.get(
    "/internal/v1/assistant/status",
    response_model=AssistantStatusResponse,
    tags=["ai-assistant"],
    dependencies=[Depends(require_internal_service)],
)
def assistant_status():
    return AssistantStatusResponse(
        configured=bool(app_settings.GROQ_API_KEY),
        model=app_settings.GROQ_MODEL,
    )


@app.post(
    "/internal/v1/assistant/test-connection",
    response_model=AssistantConnectionTestResponse,
    tags=["ai-assistant"],
    dependencies=[Depends(require_internal_service)],
)
async def assistant_connection_test():
    return await run_in_threadpool(test_assistant_connection)
