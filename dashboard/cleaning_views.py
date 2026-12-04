from pathlib import PureWindowsPath

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from pydantic import ValidationError

from datasets.models import CleanedDataset, Dataset
from services.analytics_api.schemas import CleaningOperation, CleaningPlanRequest

from .cleaning import CleaningServiceError, request_cleaning_service
from .views import fastapi_is_connected


_SESSION_STATE_KEY = "data_cleaning_state"
_OPERATION_CHOICES = (
    ("drop_missing_rows", "Remove rows with missing values"),
    ("fill_mean", "Fill missing values with the mean"),
    ("fill_median", "Fill missing values with the median"),
    ("fill_mode", "Fill missing values with the mode"),
    ("fill_custom", "Fill missing values with a custom value"),
    ("forward_fill", "Forward fill missing values"),
    ("backward_fill", "Backward fill missing values"),
    ("drop_duplicates", "Remove duplicate rows"),
    ("trim_whitespace", "Trim leading and trailing whitespace"),
    ("text_case", "Change text case"),
    ("replace_value", "Replace a selected value"),
    ("rename_column", "Rename a column"),
    ("drop_column", "Remove a column"),
    ("convert_dtype", "Convert a column data type"),
    ("standardize_dates", "Standardize dates to YYYY-MM-DD"),
    ("remove_outliers", "Remove IQR outlier rows"),
    ("cap_outliers", "Cap IQR outliers"),
    ("drop_empty_rows", "Remove completely empty rows"),
    ("drop_empty_columns", "Remove completely empty columns"),
)
_OPERATION_LABELS = dict(_OPERATION_CHOICES)


def _session_state(request, dataset):
    state = request.session.get(_SESSION_STATE_KEY, {})
    if not isinstance(state, dict) or state.get("dataset_id") != dataset.pk:
        state = {"dataset_id": dataset.pk, "operations": []}
        request.session[_SESSION_STATE_KEY] = state
    state.setdefault("operations", [])
    return state


def _cleaning_operation_from_post(request):
    action = request.POST.get("operation", "")
    payload = {"action": action}
    column_index = request.POST.get("column_index", "")
    if column_index:
        try:
            payload["column_index"] = int(column_index)
        except ValueError as error:
            raise ValueError("Choose a valid dataset column.") from error

    if action == "fill_custom":
        payload["value"] = request.POST.get("custom_value", "")
    elif action == "text_case":
        payload["case"] = request.POST.get("case", "")
    elif action == "replace_value":
        payload["old_value"] = request.POST.get("old_value", "")
        payload["new_value"] = request.POST.get("new_value", "")
    elif action == "rename_column":
        payload["new_name"] = request.POST.get("new_name", "")
    elif action == "convert_dtype":
        payload["target_type"] = request.POST.get("target_type", "")
    elif action == "drop_duplicates":
        payload["keep"] = request.POST.get("keep", "first")

    try:
        operation = CleaningOperation.model_validate(payload)
        CleaningPlanRequest(operations=[operation])
    except ValidationError as error:
        raise ValueError(
            "Review the selected cleaning operation and its required options."
        ) from error
    return operation.model_dump(mode="json", exclude_none=True)


def _describe_operation(operation, column_names):
    description = _OPERATION_LABELS.get(
        operation.get("action"),
        operation.get("action", "Cleaning operation").replace("_", " ").title(),
    )
    index = operation.get("column_index")
    if isinstance(index, int) and 0 <= index < len(column_names):
        description += f" · {column_names[index]}"
    if operation.get("action") == "fill_custom":
        description += f" · value: {operation.get('value', '')}"
    elif operation.get("action") == "text_case":
        description += f" · {operation.get('case', '')}"
    elif operation.get("action") == "replace_value":
        description += (
            f" · {operation.get('old_value', '')} → {operation.get('new_value', '')}"
        )
    elif operation.get("action") == "rename_column":
        description += f" · new name: {operation.get('new_name', '')}"
    elif operation.get("action") == "convert_dtype":
        description += f" · {operation.get('target_type', '')}"
    elif operation.get("action") == "drop_duplicates":
        description += f" · keep {operation.get('keep', 'first')}"
    return {"description": description}


def _apply_cleaned_file(dataset, operations, summary, content):
    cleaned = CleanedDataset(
        owner=dataset.owner,
        original_dataset=dataset,
        file_size=len(content),
        operations=operations,
        summary=summary,
    )
    source_stem = PureWindowsPath(dataset.original_file_name).stem or dataset.name
    filename = f"{source_stem[:180]}_cleaned.csv"
    try:
        with transaction.atomic():
            cleaned.file.save(filename, ContentFile(content), save=False)
            cleaned.save()
            dataset.status = Dataset.Status.CLEANED
            dataset.save(update_fields=["status", "updated_at"])
    except Exception:
        if cleaned.file.name:
            cleaned.file.delete(save=False)
        raise
    return cleaned


@login_required
@require_http_methods(["GET", "POST"])
def cleaning_workspace(request):
    user_datasets = Dataset.objects.filter(owner=request.user).order_by("-uploaded_at")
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
        selected_dataset = get_object_or_404(user_datasets, pk=selected_id)
    elif user_datasets.exists():
        selected_dataset = user_datasets.first()

    if selected_dataset is None:
        if request.method == "POST":
            messages.error(request, "Upload a dataset before using data cleaning.")
            return redirect(reverse("dashboard:cleaning"))
        return _render_cleaning_workspace(request, user_datasets)

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "select":
            return redirect(
                f"{reverse('dashboard:cleaning')}?dataset={selected_dataset.pk}"
            )
        state = _session_state(request, selected_dataset)
        try:
            if action == "recommend":
                result = request_cleaning_service(
                    selected_dataset,
                    "recommendations",
                ).json()
                state["operations"] = [
                    item
                    for item in result["operations"]
                ]
                state["recommendations"] = result["recommendations"]
                state.pop("preview", None)
                messages.success(
                    request,
                    "A proposed cleaning plan is ready for review. "
                    "No data has been changed.",
                )
            elif action == "add_operation":
                operation = _cleaning_operation_from_post(request)
                plan = CleaningPlanRequest(
                    operations=[*state["operations"], operation]
                )
                state["operations"] = [
                    item.model_dump(mode="json", exclude_none=True)
                    for item in plan.operations
                ]
                state.pop("preview", None)
                messages.success(request, "Cleaning operation added to the plan.")
            elif action == "remove_operation":
                index = int(request.POST.get("operation_index", "-1"))
                if index < 0 or index >= len(state["operations"]):
                    raise ValueError("That planned operation is no longer available.")
                state["operations"].pop(index)
                state.pop("preview", None)
                messages.success(request, "Cleaning operation removed from the plan.")
            elif action == "preview":
                if not state["operations"]:
                    raise ValueError("Add at least one operation before previewing.")
                plan = CleaningPlanRequest(operations=state["operations"])
                preview = request_cleaning_service(
                    selected_dataset,
                    "preview",
                    operations=[
                        item.model_dump(mode="json", exclude_none=True)
                        for item in plan.operations
                    ],
                ).json()
                state["preview"] = preview
                messages.success(
                    request,
                    "Preview calculated from your original dataset. "
                    "The original file is unchanged.",
                )
            elif action == "apply":
                if not state.get("preview"):
                    raise ValueError("Preview the proposed changes before applying them.")
                plan = CleaningPlanRequest(operations=state["operations"])
                summary = state["preview"]
                response = request_cleaning_service(
                    selected_dataset,
                    "apply",
                    operations=[
                        item.model_dump(mode="json", exclude_none=True)
                        for item in plan.operations
                    ],
                )
                if not response.content:
                    raise CleaningServiceError(
                        "The analytics service returned an empty cleaned file."
                    )
                if not response.headers.get("content-type", "").startswith("text/csv"):
                    raise CleaningServiceError(
                        "The analytics service did not return a cleaned CSV file."
                    )
                cleaned = _apply_cleaned_file(
                    selected_dataset,
                    state["operations"],
                    summary,
                    response.content,
                )
                state["operations"] = []
                state.pop("preview", None)
                state.pop("recommendations", None)
                request.session[_SESSION_STATE_KEY] = state
                messages.success(request, "A separate cleaned dataset was saved.")
                return redirect(
                    f"{reverse('dashboard:cleaning')}?dataset="
                    f"{selected_dataset.pk}&cleaned={cleaned.pk}"
                )
            elif action == "reset":
                request.session[_SESSION_STATE_KEY] = {
                    "dataset_id": selected_dataset.pk,
                    "operations": [],
                }
                messages.info(
                    request,
                    "The proposed changes were reset. Your original dataset is unchanged.",
                )
            else:
                raise ValueError("Choose a valid cleaning action.")
        except (CleaningServiceError, ValueError) as error:
            messages.error(request, str(error))
        request.session[_SESSION_STATE_KEY] = state
        return redirect(
            f"{reverse('dashboard:cleaning')}?dataset={selected_dataset.pk}"
        )

    return _render_cleaning_workspace(
        request,
        user_datasets,
        selected_dataset=selected_dataset,
    )


def _render_cleaning_workspace(request, user_datasets, selected_dataset=None):
    state = (
        _session_state(request, selected_dataset)
        if selected_dataset is not None
        else {"operations": []}
    )
    quality = None
    service_error = None
    if selected_dataset is not None:
        try:
            quality = request_cleaning_service(
                selected_dataset,
                "quality",
            ).json()
        except CleaningServiceError as error:
            service_error = str(error)

    display_operations = []
    column_names = (
        [column["name"] for column in quality["columns"]]
        if quality
        else selected_dataset.preview_columns
        if selected_dataset is not None
        else []
    )
    for operation in state.get("operations", []):
        display_operation = dict(operation)
        display_operation.update(_describe_operation(operation, column_names))
        display_operations.append(display_operation)

    cleaned_dataset = None
    cleaned_id = request.GET.get("cleaned")
    if cleaned_id and selected_dataset is not None:
        cleaned_dataset = get_object_or_404(
            CleanedDataset.objects.filter(
                owner=request.user,
                original_dataset=selected_dataset,
            ),
            pk=cleaned_id,
        )
    preview = state.get("preview")
    if cleaned_dataset is not None and preview is None:
        preview = cleaned_dataset.summary

    return render(
        request,
        "dashboard/cleaning.html",
        {
            "active_section": "cleaning",
            "api_connected": fastapi_is_connected(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "datasets": user_datasets,
            "selected_dataset": selected_dataset,
            "quality": quality,
            "service_error": service_error,
            "operations": display_operations,
            "recommendations": state.get("recommendations", []),
            "preview": preview,
            "cleaned_dataset": cleaned_dataset,
            "cleaned_versions": (
                selected_dataset.cleaned_versions.filter(owner=request.user)
                if selected_dataset is not None
                else []
            ),
            "operation_choices": _OPERATION_CHOICES,
            "column_quality": quality["columns"] if quality else [],
        },
    )


@login_required
def download_cleaned_dataset(request, pk):
    cleaned = get_object_or_404(
        CleanedDataset.objects.select_related("original_dataset").filter(
            owner=request.user,
            original_dataset__owner=request.user,
        ),
        pk=pk,
    )
    if not cleaned.file:
        raise Http404("The cleaned dataset file is unavailable.")
    try:
        file_handle = cleaned.file.open("rb")
    except OSError as error:
        raise Http404("The cleaned dataset file is unavailable.") from error
    stem = PureWindowsPath(cleaned.original_dataset.original_file_name).stem
    filename = f"{stem or cleaned.original_dataset.name}_cleaned.csv"
    return FileResponse(file_handle, as_attachment=True, filename=filename)
