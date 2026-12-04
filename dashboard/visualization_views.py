import logging
from pathlib import PureWindowsPath
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from pydantic import ValidationError as PydanticValidationError

from accounts.preferences import preferred_chart_type, preferred_dataset_version
from analytics.models import SavedVisualization
from datasets.models import CleanedDataset, Dataset
from services.analytics_api.visualization_schemas import VisualizationRequest

from .views import fastapi_is_connected
from .visualization_service import (
    VisualizationServiceError,
    request_visualization_service,
)


_AGGREGATION_TITLES = {
    "none": "No aggregation",
    "sum": "Sum",
    "mean": "Mean",
    "median": "Median",
    "count": "Count",
    "min": "Minimum",
    "max": "Maximum",
}
logger = logging.getLogger(__name__)
_SUPPORTED_POST_ACTIONS = {
    "generate",
    "save_new",
    "save_update",
    "rename",
    "delete",
}


def _dataset_queryset(user):
    return Dataset.objects.filter(owner=user).prefetch_related(
        Prefetch(
            "cleaned_versions",
            queryset=CleanedDataset.objects.filter(owner=user).order_by(
                "-created_at",
                "-pk",
            ),
            to_attr="owned_cleaned_versions",
        )
    )


def _resolve_dataset_version(dataset, version_key, default_version=None):
    versions = dataset.owned_cleaned_versions
    if not version_key:
        if default_version == "original":
            version_key = "original"
        else:
            version_key = f"cleaned:{versions[0].pk}" if versions else "original"
    if version_key == "original":
        return (
            "original",
            "Original upload",
            dataset.file,
            PureWindowsPath(dataset.original_file_name or dataset.file.name).name,
            dataset.selected_worksheet,
            None,
        )
    if not version_key.startswith("cleaned:"):
        raise Http404("Choose a valid dataset version.")
    try:
        version_id = int(version_key.split(":", 1)[1])
    except ValueError as error:
        raise Http404("Choose a valid dataset version.") from error
    cleaned = next((item for item in versions if item.pk == version_id), None)
    if cleaned is None:
        raise Http404("Choose a valid dataset version.")
    return (
        f"cleaned:{cleaned.pk}",
        f"Cleaned version · {cleaned.created_at:%b %d, %Y %H:%M}",
        cleaned.file,
        PureWindowsPath(cleaned.file.name).name,
        "",
        cleaned,
    )


def _request_from_post(post_data):
    payload = {
        "chart_type": post_data.get("chart_type", "bar"),
        "x_column": post_data.get("x_column") or None,
        "y_column": post_data.get("y_column") or None,
        "color_column": post_data.get("color_column") or None,
        "aggregation": post_data.get("aggregation", "none"),
        "title": post_data.get("title", ""),
        "filter_column": post_data.get("filter_column") or None,
        "filter_values": post_data.getlist("filter_values"),
        "numeric_min": post_data.get("numeric_min") or None,
        "numeric_max": post_data.get("numeric_max") or None,
        "date_start": post_data.get("date_start") or None,
        "date_end": post_data.get("date_end") or None,
        "sort_order": post_data.get("sort_order", "none"),
        "top_n": post_data.get("top_n") or 30,
        "columns": post_data.getlist("columns"),
        "include_identifiers": post_data.get("include_identifiers") == "on",
    }
    try:
        return VisualizationRequest.model_validate(payload)
    except PydanticValidationError as error:
        details = error.errors()
        message = details[0]["msg"] if details else "Invalid chart configuration."
        raise ValueError(message) from error


def _visualization_redirect(dataset, version_key, saved_chart=None):
    query = {"dataset": dataset.pk, "version": version_key}
    if saved_chart is not None:
        query["saved"] = saved_chart.pk
    return f"{reverse('dashboard:visualizations')}?{urlencode(query)}"


def _saved_chart(user, saved_id):
    if not saved_id:
        return None
    try:
        saved_id = int(saved_id)
    except (TypeError, ValueError) as error:
        raise Http404("Choose a valid saved visualization.") from error
    return get_object_or_404(
        SavedVisualization.objects.select_related(
            "dataset",
            "cleaned_dataset",
        ),
        pk=saved_id,
        owner=user,
    )


def _chart_filters(configuration):
    return {
        "filter_column": configuration.get("filter_column"),
        "filter_values": configuration.get("filter_values", []),
        "numeric_min": configuration.get("numeric_min"),
        "numeric_max": configuration.get("numeric_max"),
        "date_start": configuration.get("date_start"),
        "date_end": configuration.get("date_end"),
    }


def _chart_aggregation(configuration):
    return {
        "aggregation": configuration.get("aggregation", "none"),
        "sort_order": configuration.get("sort_order", "none"),
        "top_n": configuration.get("top_n", 30),
    }


def _chart_title_warning(title, configuration):
    x_column = configuration.get("x_column")
    if (
        x_column
        and str(x_column).casefold() not in str(title).casefold()
    ):
        return (
            f"This title may be misleading: the chart groups data by "
            f"{x_column}. Consider naming that grouping in the title."
        )
    return ""


def _save_chart(
    *,
    user,
    dataset,
    cleaned_version,
    version_key,
    chart_configuration,
    chart_result,
    name,
    title_is_custom,
    name_is_custom,
    existing=None,
):
    visualization = existing or SavedVisualization(owner=user)
    visualization.dataset = dataset
    visualization.cleaned_dataset = cleaned_version
    visualization.dataset_version = version_key
    visualization.chart_type = chart_configuration["chart_type"]
    chart_configuration = dict(chart_configuration)
    if not title_is_custom:
        chart_configuration["title"] = chart_result.get(
            "title",
            chart_configuration.get("title", ""),
        )
    visualization.configuration = chart_configuration
    visualization.filters = _chart_filters(chart_configuration)
    visualization.aggregation_settings = _chart_aggregation(chart_configuration)
    visualization.title_is_custom = title_is_custom
    visualization.name_is_custom = name_is_custom
    visualization.name = (
        name.strip()[:160]
        if name_is_custom and name.strip()
        else chart_result.get("title", "").strip()[:160]
        or chart_configuration.get("title", "").strip()[:160]
        or "Saved chart"
    )
    visualization.full_clean()
    visualization.save()
    return visualization


@login_required
@require_http_methods(["GET", "POST"])
def visualization_workspace(request):
    datasets = list(_dataset_queryset(request.user))
    saved_charts = list(
        SavedVisualization.objects.filter(owner=request.user)
        .select_related("dataset", "cleaned_dataset")
        .order_by("-updated_at", "-pk")[:24]
    )
    saved_chart = None
    chart_error = None
    chart_result = None
    chart_configuration = {}

    action = request.POST.get("action", "") if request.method == "POST" else ""
    if request.method == "POST":
        logger.info("Visualization form submitted: action=%s", action or "missing")
    saved_id = (
        request.POST.get("saved_id")
        if request.method == "POST"
        else request.GET.get("saved")
    )

    if action in {"rename", "delete"}:
        saved_chart = _saved_chart(request.user, saved_id)
        destination = _visualization_redirect(
            saved_chart.dataset,
            saved_chart.dataset_version,
        )
        if action == "delete":
            saved_chart.delete()
            messages.success(request, "Saved visualization deleted.")
            return redirect(destination)
        new_name = request.POST.get("chart_name", "").strip()
        if not new_name:
            messages.error(request, "Enter a name for this visualization.")
        elif len(new_name) > 160:
            messages.error(request, "Visualization names must be 160 characters or fewer.")
        else:
            saved_chart.name = new_name
            saved_chart.name_is_custom = True
            saved_chart.save(
                update_fields=["name", "name_is_custom", "updated_at"]
            )
            messages.success(request, "Visualization renamed.")
            return redirect(
                _visualization_redirect(
                    saved_chart.dataset,
                    saved_chart.dataset_version,
                    saved_chart,
                )
            )

    if request.method == "POST" and action not in _SUPPORTED_POST_ACTIONS:
        logger.warning("Visualization form action was missing or unsupported.")
        try:
            chart_configuration = _request_from_post(request.POST).model_dump(
                mode="json"
            )
        except ValueError:
            chart_error = "The chart action was not received. Review the configuration and try again."
        else:
            chart_error = "The chart action was not received. Please generate the chart again."

    if request.method == "GET" and request.GET.get("saved"):
        saved_chart = _saved_chart(request.user, request.GET.get("saved"))

    if request.method == "POST" and action in {"generate", "save_update"} and saved_id:
        saved_chart = _saved_chart(request.user, saved_id)

    selected_id = (
        request.POST.get("dataset_id")
        if request.method == "POST"
        else request.GET.get("dataset")
    )
    if saved_chart is not None and (
        request.method == "GET" or not selected_id
    ):
        selected_id = saved_chart.dataset_id
    selected_dataset = None
    if selected_id:
        try:
            selected_id = int(selected_id)
        except (TypeError, ValueError) as error:
            raise Http404("Choose a valid dataset.") from error
        selected_dataset = next(
            (dataset for dataset in datasets if dataset.pk == selected_id),
            None,
        )
        if selected_dataset is None:
            raise Http404("Choose a valid dataset.")
    elif datasets and request.method == "GET":
        selected_dataset = datasets[0]

    selected_version_key = None
    selected_version_label = None
    selected_file = None
    selected_filename = ""
    selected_worksheet = ""
    cleaned_version = None
    if selected_dataset is not None:
        version_value = (
            request.POST.get("version")
            if request.method == "POST"
            else request.GET.get("version")
        )
        if saved_chart is not None and (
            request.method == "GET" or not version_value
        ):
            version_value = saved_chart.dataset_version
        (
            selected_version_key,
            selected_version_label,
            selected_file,
            selected_filename,
            selected_worksheet,
            cleaned_version,
        ) = _resolve_dataset_version(
            selected_dataset,
            version_value or preferred_dataset_version(request.user),
        )

    if (
        request.method == "GET"
        and saved_chart is None
        and not request.GET.get("chart_type")
    ):
        chart_configuration = {"chart_type": preferred_chart_type(request.user)}
    if request.method == "GET" and request.GET.get("chart_type"):
        try:
            chart_configuration = _request_from_post(request.GET).model_dump(
                mode="json"
            )
        except ValueError:
            chart_error = "The suggested chart configuration is invalid. Choose another recommendation."

    if request.method == "POST" and action in {"generate", "save_new", "save_update"}:
        if selected_dataset is None:
            chart_error = "Upload a dataset before creating a visualization."
        else:
            try:
                parsed_configuration = _request_from_post(request.POST)
            except ValueError as error:
                logger.warning("Visualization configuration validation failed.")
                chart_error = str(error)
            else:
                chart_configuration = parsed_configuration.model_dump(mode="json")
                logger.info("Visualization configuration validated.")
                logger.info("Sending chart generation request to FastAPI.")
                try:
                    chart_result = request_visualization_service(
                        file_field=selected_file,
                        file_name=selected_filename,
                        selected_worksheet=selected_worksheet,
                        endpoint="generate",
                        options=chart_configuration,
                    )
                except VisualizationServiceError as error:
                    logger.warning("FastAPI chart generation failed.")
                    chart_error = str(error)
                else:
                    trace_count = len(chart_result.get("figure", {}).get("data", []))
                    logger.info(
                        "FastAPI chart response received: traces=%s",
                        trace_count,
                    )
                    if action in {"save_new", "save_update"}:
                        try:
                            saved_chart = _save_chart(
                                user=request.user,
                                dataset=selected_dataset,
                                cleaned_version=cleaned_version,
                                version_key=selected_version_key,
                                chart_configuration=chart_configuration,
                                chart_result=chart_result,
                                name=request.POST.get("chart_name", ""),
                                title_is_custom=(
                                    request.POST.get("title_is_custom") == "true"
                                ),
                                name_is_custom=(
                                    request.POST.get("chart_name_is_custom")
                                    == "true"
                                ),
                                existing=(
                                    saved_chart if action == "save_update" else None
                                ),
                            )
                        except ValidationError as error:
                            chart_error = "; ".join(error.messages)
                        else:
                            messages.success(
                                request,
                                "Visualization saved successfully.",
                            )
                            return redirect(
                                _visualization_redirect(
                                    selected_dataset,
                                    selected_version_key,
                                    saved_chart,
                                )
                            )
    elif request.method == "GET" and saved_chart is not None:
        chart_configuration = saved_chart.configuration
        try:
            chart_result = request_visualization_service(
                file_field=selected_file,
                file_name=selected_filename,
                selected_worksheet=selected_worksheet,
                endpoint="generate",
                options=chart_configuration,
            )
        except VisualizationServiceError as error:
            chart_error = str(error)
    elif (
        request.method == "GET"
        and request.GET.get("generate") == "1"
        and selected_dataset is not None
        and chart_configuration
        and chart_error is None
    ):
        try:
            chart_result = request_visualization_service(
                file_field=selected_file,
                file_name=selected_filename,
                selected_worksheet=selected_worksheet,
                endpoint="generate",
                options=chart_configuration,
            )
        except VisualizationServiceError as error:
            chart_error = str(error)

    recommendations = None
    recommendation_error = None
    if selected_dataset is not None:
        try:
            recommendations = request_visualization_service(
                file_field=selected_file,
                file_name=selected_filename,
                selected_worksheet=selected_worksheet,
                endpoint="recommendations",
            )
        except VisualizationServiceError as error:
            recommendation_error = str(error)

    cleaned_versions = (
        selected_dataset.owned_cleaned_versions if selected_dataset else []
    )
    for version in cleaned_versions:
        version.visualization_selection_key = f"cleaned:{version.pk}"
    logger.info(
        "Rendering visualization workspace: chart_ready=%s error=%s",
        chart_result is not None,
        chart_error is not None,
    )
    return render(
        request,
        "dashboard/visualizations.html",
        {
            "active_section": "visualizations",
            "api_connected": fastapi_is_connected(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "datasets": datasets,
            "selected_dataset": selected_dataset,
            "cleaned_versions": cleaned_versions,
            "selected_version_key": selected_version_key,
            "selected_version_label": selected_version_label,
            "selected_filename": selected_filename,
            "recommendations": recommendations,
            "recommendation_error": recommendation_error,
            "saved_charts": saved_charts,
            "saved_chart": saved_chart,
            "title_is_custom": (
                request.POST.get("title_is_custom") == "true"
                if request.method == "POST"
                else bool(saved_chart and saved_chart.title_is_custom)
            ),
            "chart_name_is_custom": (
                request.POST.get("chart_name_is_custom") == "true"
                if request.method == "POST"
                else bool(saved_chart and saved_chart.name_is_custom)
            ),
            "chart_name_value": (
                request.POST.get("chart_name", "")
                if request.method == "POST"
                else saved_chart.name
                if saved_chart
                else chart_configuration.get("title", "")
            ),
            "preferred_chart_type": preferred_chart_type(request.user),
            "chart_error": chart_error,
            "chart_result": chart_result,
            "chart_configuration": chart_configuration,
            "chart_title_warning": (
                _chart_title_warning(
                    saved_chart.name if saved_chart else chart_result.get("title", ""),
                    chart_configuration,
                )
                if chart_result
                else ""
            ),
            "chart_types": SavedVisualization.ChartType.choices,
            "aggregation_types": _AGGREGATION_TITLES.items(),
        },
    )
