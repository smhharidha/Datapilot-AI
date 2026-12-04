import os
from pathlib import PureWindowsPath

from django.contrib import messages
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_http_methods

from analytics.models import AnalysisResult
from dashboard.views import fastapi_is_connected

from .forms import DatasetUploadForm
from .models import CleanedDataset, Dataset
from .processing import DatasetValidationError, inspect_uploaded_dataset


def _dataset_display_prefetches(user):
    return (
        Prefetch(
            "cleaned_versions",
            queryset=CleanedDataset.objects.filter(owner=user).order_by(
                "-created_at",
                "-pk",
            ),
            to_attr="owned_cleaned_versions",
        ),
        Prefetch(
            "analysis_results",
            queryset=AnalysisResult.objects.filter(
                owner=user,
                status__in=(
                    AnalysisResult.Status.COMPLETED,
                    AnalysisResult.Status.FAILED,
                ),
            ).order_by("-created_at", "-pk"),
            to_attr="status_analysis_results",
        ),
    )


def _is_ajax(request):
    return request.headers.get("x-requested-with") == "XMLHttpRequest"


def _form_error_message(form):
    return " ".join(
        str(error)
        for errors in form.errors.values()
        for error in errors
    )


@login_required
def dataset_list(request):
    page_obj = Paginator(
        Dataset.objects.filter(owner=request.user).prefetch_related(
            *_dataset_display_prefetches(request.user)
        ),
        10,
    ).get_page(request.GET.get("page"))
    return render(
        request,
        "datasets/list.html",
        {
            "active_section": "datasets",
            "api_connected": fastapi_is_connected(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "page_obj": page_obj,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def upload_dataset(request):
    form = DatasetUploadForm(request.POST or None, request.FILES or None)
    worksheet_names = []

    if request.method == "POST":
        if form.is_valid():
            uploaded_file = form.cleaned_data["file"]
            try:
                inspection = inspect_uploaded_dataset(
                    uploaded_file,
                    form.cleaned_data["selected_worksheet"],
                )
            except DatasetValidationError as error:
                form.add_error("file", str(error))
                worksheet_names = error.worksheets
                if _is_ajax(request):
                    return JsonResponse(
                        {
                            "error": str(error),
                            "worksheets": worksheet_names,
                        },
                        status=error.status_code,
                    )
            else:
                uploaded_file.seek(0)
                original_name = PureWindowsPath(
                    os.path.basename(uploaded_file.name)
                ).name
                dataset = Dataset.objects.create(
                    owner=request.user,
                    name=form.cleaned_data["name"],
                    description=form.cleaned_data["description"].strip(),
                    original_file_name=original_name,
                    file=uploaded_file,
                    file_format=inspection["file_format"],
                    file_size=inspection["file_size"],
                    selected_worksheet=inspection["selected_worksheet"],
                    row_count=inspection["row_count"],
                    column_count=inspection["column_count"],
                    preview_columns=inspection["preview_columns"],
                    preview_data=inspection["preview_data"],
                )
                messages.success(request, "Dataset uploaded successfully.")
                detail_url = reverse(
                    "datasets:detail",
                    kwargs={"pk": dataset.pk},
                )
                if _is_ajax(request):
                    return JsonResponse(
                        {"redirect_url": detail_url},
                        status=201,
                    )
                return redirect(detail_url)
        elif _is_ajax(request):
            return JsonResponse(
                {"error": _form_error_message(form)},
                status=400,
            )

    return render(
        request,
        "datasets/upload.html",
        {
            "active_section": "datasets",
            "api_connected": fastapi_is_connected(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "form": form,
            "worksheet_names": worksheet_names,
            "inspect_url": reverse("datasets:inspect"),
            "dataset_list_url": reverse("datasets:list"),
            "max_upload_size": settings.DATASET_MAX_UPLOAD_SIZE,
        },
    )


@login_required
@require_POST
def inspect_dataset(request):
    uploaded_file = request.FILES.get("file")
    if uploaded_file is None:
        return JsonResponse({"error": "Choose a dataset file first."}, status=400)

    try:
        inspection = inspect_uploaded_dataset(
            uploaded_file,
            request.POST.get("selected_worksheet", ""),
        )
    except DatasetValidationError as error:
        return JsonResponse(
            {"error": str(error), "worksheets": error.worksheets},
            status=error.status_code,
        )

    return JsonResponse(
        {
            "file_name": uploaded_file.name,
            "file_size": inspection["file_size"],
            "file_format": inspection["file_format"],
            "worksheets": inspection["worksheet_names"],
            "requires_worksheet": inspection["requires_worksheet"],
            "message": (
                "Select a worksheet to continue."
                if inspection["requires_worksheet"]
                else "File validated and ready to upload."
            ),
        }
    )


@login_required
def dataset_detail(request, pk):
    dataset = get_object_or_404(
        Dataset.objects.prefetch_related(
            *_dataset_display_prefetches(request.user)
        ),
        pk=pk,
        owner=request.user,
    )
    return render(
        request,
        "datasets/detail.html",
        {
            "active_section": "datasets",
            "api_connected": fastapi_is_connected(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "dataset": dataset,
            "cleaned_versions": dataset.owned_cleaned_versions,
            "latest_cleaned_dataset": dataset.latest_cleaned_version,
        },
    )


@login_required
@require_POST
def delete_dataset(request, pk):
    dataset = get_object_or_404(Dataset, pk=pk, owner=request.user)
    files_to_delete = []
    if dataset.file.name:
        files_to_delete.append((dataset.file.storage, dataset.file.name))
    for cleaned in dataset.cleaned_versions.all():
        if cleaned.file.name:
            files_to_delete.append((cleaned.file.storage, cleaned.file.name))
    with transaction.atomic():
        dataset.delete()
        for storage, file_name in files_to_delete:
            transaction.on_commit(
                lambda storage=storage, file_name=file_name: storage.delete(
                    file_name
                )
            )
    messages.success(request, "Dataset deleted.")
    return redirect("datasets:list")
