from pathlib import PureWindowsPath

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from pydantic import ValidationError

from analytics.models import AnalysisResult
from accounts.preferences import preferred_dataset_version
from datasets.models import CleanedDataset, Dataset
from services.analytics_api.eda_schemas import EDARequest

from .eda_service import EDAServiceError, request_eda_service
from .views import fastapi_is_connected


_ANALYSIS_ENDPOINTS = {
    "full": "full",
    "descriptive": "descriptive",
    "categorical": "categorical",
    "correlation": "correlation",
    "group_by": "group-by",
    "outlier": "outliers",
    "time_series": "time-series",
}
_ANALYSIS_TITLES = {
    "full": "Full exploratory analysis",
    "descriptive": "Descriptive statistics",
    "categorical": "Categorical analysis",
    "correlation": "Correlation analysis",
    "group_by": "Group-by analysis",
    "outlier": "Outlier analysis",
    "time_series": "Time series analysis",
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
    if not version_key:
        if default_version == "original":
            version_key = "original"
        else:
            versions = dataset.owned_cleaned_versions
            if versions:
                version = versions[0]
                return (
                    f"cleaned:{version.pk}",
                    f"Cleaned version · {version.created_at:%b %d, %Y %H:%M}",
                    version.file,
                    PureWindowsPath(version.file.name).name,
                    "",
                )
            version_key = "original"

    if version_key == "original":
        filename = dataset.original_file_name or dataset.file.name
        return (
            "original",
            "Original upload",
            dataset.file,
            PureWindowsPath(filename).name,
            dataset.selected_worksheet,
        )

    if version_key.startswith("cleaned:"):
        try:
            cleaned_id = int(version_key.split(":", 1)[1])
        except ValueError as error:
            raise Http404("Choose a valid dataset version.") from error
        version = next(
            (
                item
                for item in dataset.owned_cleaned_versions
                if item.pk == cleaned_id
            ),
            None,
        )
        if version is None:
            raise Http404("Choose a valid dataset version.")
        return (
            f"cleaned:{version.pk}",
            f"Cleaned version · {version.created_at:%b %d, %Y %H:%M}",
            version.file,
            PureWindowsPath(version.file.name).name,
            "",
        )

    raise Http404("Choose a valid dataset version.")


def _analysis_options(post_data, analysis_type):
    payload = {
        "analysis_type": analysis_type,
        "include_identifiers": post_data.get("include_identifiers") == "on",
    }
    if analysis_type in {"descriptive", "correlation"}:
        columns = post_data.getlist("columns")
        if columns:
            payload["columns"] = columns
    if analysis_type == "categorical":
        payload["column"] = post_data.get("column", "")
        payload["max_categories"] = post_data.get("max_categories", "25")
    elif analysis_type == "correlation":
        payload["method"] = post_data.get("method", "pearson")
    elif analysis_type == "group_by":
        payload.update(
            {
                "group_column": post_data.get("group_column", ""),
                "value_column": post_data.get("value_column", ""),
                "aggregation": post_data.get("aggregation", "sum"),
                "sort_order": post_data.get("sort_order", "desc"),
            }
        )
    elif analysis_type == "outlier":
        payload.update(
            {
                "column": post_data.get("column", ""),
                "method": post_data.get("method", "iqr"),
            }
        )
    elif analysis_type == "time_series":
        payload.update(
            {
                "date_column": post_data.get("date_column", ""),
                "value_column": post_data.get("value_column", ""),
                "period": post_data.get("period", "month"),
                "aggregation": post_data.get("aggregation", "sum"),
            }
        )

    try:
        request = EDARequest.model_validate(payload)
    except ValidationError as error:
        details = error.errors()
        message = details[0]["msg"] if details else "Invalid analysis options."
        raise ValueError(message) from error
    return request.model_dump(mode="json", exclude_none=True)


def _analysis_redirect(dataset, version_key, result_id=None):
    query = (
        f"?dataset={dataset.pk}&version={version_key}"
        + (f"&result={result_id}" if result_id else "")
    )
    return f"{reverse('dashboard:exploration')}{query}"


@login_required
@require_http_methods(["GET", "POST"])
def exploratory_analysis(request):
    datasets = list(_dataset_queryset(request.user))
    if request.method == "POST":
        selected_id = request.POST.get("dataset_id")
    else:
        selected_id = request.GET.get("dataset")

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
    elif datasets:
        selected_dataset = datasets[0]

    if request.method == "POST" and selected_dataset is None:
        messages.error(request, "Upload a dataset before running an analysis.")
        return redirect("dashboard:exploration")

    selected_version_key = None
    selected_version_label = None
    selected_file = None
    selected_filename = ""
    selected_worksheet = ""
    if selected_dataset is not None:
        version_value = (
            request.POST.get("version")
            if request.method == "POST"
            else request.GET.get("version")
        )
        (
            selected_version_key,
            selected_version_label,
            selected_file,
            selected_filename,
            selected_worksheet,
        ) = _resolve_dataset_version(
            selected_dataset,
            version_value or preferred_dataset_version(request.user),
        )

    if request.method == "POST":
        analysis_type = request.POST.get("analysis_type", "")
        if analysis_type not in _ANALYSIS_ENDPOINTS:
            messages.error(request, "Choose a valid analysis type.")
            return redirect(
                _analysis_redirect(selected_dataset, selected_version_key)
            )
        try:
            options = _analysis_options(request.POST, analysis_type)
        except ValueError as error:
            messages.error(request, str(error))
            return redirect(
                _analysis_redirect(selected_dataset, selected_version_key)
            )

        result_record = AnalysisResult.objects.create(
            owner=request.user,
            dataset=selected_dataset,
            title=f"{_ANALYSIS_TITLES[analysis_type]} · {selected_dataset.name}",
            analysis_type=analysis_type,
            status=AnalysisResult.Status.PENDING,
            result={
                "version_key": selected_version_key,
                "version_label": selected_version_label,
            },
        )
        try:
            analysis_result = request_eda_service(
                file_field=selected_file,
                file_name=selected_filename,
                selected_worksheet=selected_worksheet,
                endpoint=_ANALYSIS_ENDPOINTS[analysis_type],
                options=options,
            )
        except EDAServiceError as error:
            result_record.status = AnalysisResult.Status.FAILED
            result_record.completed_at = timezone.now()
            result_record.result = {
                "version_key": selected_version_key,
                "version_label": selected_version_label,
                "error": str(error),
            }
            result_record.save(
                update_fields=["status", "completed_at", "result"]
            )
            messages.error(request, str(error))
        else:
            result_record.status = AnalysisResult.Status.COMPLETED
            result_record.completed_at = timezone.now()
            result_record.result = {
                "version_key": selected_version_key,
                "version_label": selected_version_label,
                "source_filename": selected_filename,
                "options": options,
                "analysis": analysis_result,
            }
            result_record.save(
                update_fields=["status", "completed_at", "result"]
            )
            messages.success(request, "Analysis completed and saved.")
        return redirect(
            _analysis_redirect(
                selected_dataset,
                selected_version_key,
                result_record.pk,
            )
        )

    overview = None
    service_error = None
    history = []
    selected_result = None
    if selected_dataset is not None:
        try:
            overview = request_eda_service(
                file_field=selected_file,
                file_name=selected_filename,
                selected_worksheet=selected_worksheet,
                endpoint="overview",
            )
        except EDAServiceError as error:
            service_error = str(error)

        history = list(
            AnalysisResult.objects.filter(
                owner=request.user,
                dataset=selected_dataset,
            ).order_by("-created_at", "-pk")[:30]
        )
        result_id = request.GET.get("result")
        if result_id:
            try:
                result_id = int(result_id)
            except ValueError as error:
                raise Http404("Choose a valid analysis result.") from error
            selected_result = get_object_or_404(
                AnalysisResult.objects.filter(
                    owner=request.user,
                    dataset=selected_dataset,
                ),
                pk=result_id,
            )

    cleaned_versions = (
        selected_dataset.owned_cleaned_versions
        if selected_dataset is not None
        else []
    )
    for version in cleaned_versions:
        version.eda_selection_key = f"cleaned:{version.pk}"

    return render(
        request,
        "dashboard/eda.html",
        {
            "active_section": "exploration",
            "api_connected": fastapi_is_connected(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "datasets": datasets,
            "selected_dataset": selected_dataset,
            "cleaned_versions": cleaned_versions,
            "selected_version_key": selected_version_key,
            "selected_version_label": selected_version_label,
            "selected_filename": selected_filename,
            "overview": overview,
            "service_error": service_error,
            "analysis_history": history,
            "selected_result": selected_result,
            "selected_result_data": (
                selected_result.result
                if selected_result is not None
                and isinstance(selected_result.result, dict)
                else None
            ),
            "analysis_types": _ANALYSIS_TITLES,
        },
    )
