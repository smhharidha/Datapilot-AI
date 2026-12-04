import logging
from pathlib import PureWindowsPath

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.db.models import Prefetch
from django.http import FileResponse, Http404, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.http import require_http_methods, require_GET

from accounts.preferences import (
    preferred_dataset_version,
    preferred_excel_formats,
    preferred_report_format,
)
from analytics.models import (
    AnalysisResult,
    AssistantConversation,
    SavedVisualization,
)
from datasets.models import CleanedDataset, Dataset

from .excel import build_report_excel
from .models import Report
from .pdf import build_report_pdf
from .services import ReportAnalyticsServiceError, request_report_analytics
from dashboard.views import fastapi_is_connected


logger = logging.getLogger(__name__)

REPORT_FILE_TYPES = {
    Report.ReportFormat.PDF: ("pdf", "application/pdf"),
    Report.ReportFormat.EXCEL: (
        "xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
}


def _build_report_file(
    *,
    report_format,
    title,
    dataset_name,
    version_label,
    report_type,
    sections,
    data,
    date_format="iso",
    number_format="grouped",
):
    if report_format == Report.ReportFormat.PDF:
        return build_report_pdf(
            title=title,
            dataset_name=dataset_name,
            version_label=version_label,
            report_type=report_type,
            sections=sections,
            data=data,
        )
    if report_format == Report.ReportFormat.EXCEL:
        return build_report_excel(
            title=title,
            dataset_name=dataset_name,
            version_label=version_label,
            report_type=report_type,
            sections=sections,
            data=data,
            date_format=date_format,
            number_format=number_format,
        )
    raise ValueError("Choose PDF or Excel as the report format.")


def _report_filename(report, dataset_id=None):
    extension, _ = REPORT_FILE_TYPES[report.report_format]
    parts = [
        slugify(report.title) or "datapilot-report",
        str(dataset_id) if dataset_id else None,
        report.report_type,
    ]
    return "-".join(part for part in parts if part) + f".{extension}"


def _redirect_to_reports():
    return redirect("reports:workspace")


REPORT_SECTIONS = (
    ("executive_summary", "Executive summary"),
    ("dataset_overview", "Dataset overview"),
    ("data_quality", "Data quality assessment"),
    ("version_comparison", "Original vs cleaned comparison"),
    ("descriptive_statistics", "Descriptive statistics"),
    ("categorical_analysis", "Categorical analysis"),
    ("correlation_analysis", "Correlation analysis"),
    ("group_by_analysis", "Group-by analysis"),
    ("outlier_analysis", "Outlier analysis"),
    ("time_series_analysis", "Time-series analysis"),
    ("visualizations", "Saved visualizations"),
    ("ai_insights", "AI insights"),
    ("recommendations", "Recommendations"),
    ("limitations", "Limitations"),
)

DEFAULT_SECTIONS = {
    Report.ReportType.OVERVIEW: [
        "executive_summary",
        "dataset_overview",
        "limitations",
    ],
    Report.ReportType.DATA_QUALITY: [
        "executive_summary",
        "data_quality",
        "version_comparison",
        "recommendations",
        "limitations",
    ],
    Report.ReportType.EXPLORATORY: [
        "executive_summary",
        "dataset_overview",
        "data_quality",
        "descriptive_statistics",
        "categorical_analysis",
        "correlation_analysis",
        "outlier_analysis",
        "time_series_analysis",
        "recommendations",
        "limitations",
    ],
    Report.ReportType.VISUALIZATIONS: [
        "executive_summary",
        "dataset_overview",
        "visualizations",
        "limitations",
    ],
    Report.ReportType.AI_INSIGHTS: [
        "executive_summary",
        "dataset_overview",
        "ai_insights",
        "limitations",
    ],
    Report.ReportType.COMPREHENSIVE: [
        section for section, _ in REPORT_SECTIONS
    ],
}


def _dataset_queryset(user):
    datasets = list(Dataset.objects.filter(owner=user).prefetch_related(
        Prefetch(
            "cleaned_versions",
            queryset=CleanedDataset.objects.filter(owner=user).order_by(
                "-created_at",
                "-pk",
            ),
            to_attr="owned_cleaned_versions",
        )
    ))
    for dataset in datasets:
        for version in dataset.owned_cleaned_versions:
            version.report_version_key = f"cleaned:{version.pk}"
    return datasets


def _select_dataset(datasets, selected_id):
    if not datasets:
        return None
    if not selected_id:
        return datasets[0]
    try:
        selected_id = int(selected_id)
    except (TypeError, ValueError) as error:
        raise Http404("Choose a valid dataset.") from error
    dataset = next((item for item in datasets if item.pk == selected_id), None)
    if dataset is None:
        raise Http404("Choose a valid dataset.")
    return dataset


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


def _selected_ids(post_data, name, maximum=40):
    raw_ids = post_data.getlist(name)
    if len(raw_ids) > maximum:
        raise ValueError(f"Select no more than {maximum} saved resources.")
    try:
        ids = [int(value) for value in raw_ids]
    except (TypeError, ValueError) as error:
        raise ValueError("One or more selected resources are invalid.") from error
    if len(set(ids)) != len(ids):
        raise ValueError("A saved resource was selected more than once.")
    return ids


def _selected_resources(user, dataset, version_key, post_data):
    analysis_ids = _selected_ids(post_data, "analysis_ids")
    visualization_ids = _selected_ids(post_data, "visualization_ids", maximum=12)
    conversation_ids = _selected_ids(post_data, "conversation_ids", maximum=20)
    analyses = list(
        AnalysisResult.objects.filter(
            owner=user,
            dataset=dataset,
            status=AnalysisResult.Status.COMPLETED,
            pk__in=analysis_ids,
        )
        .select_related("dataset")
        .order_by("-created_at", "-pk")
    )
    visualizations = list(
        SavedVisualization.objects.filter(
            owner=user,
            dataset=dataset,
            dataset_version=version_key,
            pk__in=visualization_ids,
        ).order_by("-updated_at", "-pk")
    )
    conversations = list(
        AssistantConversation.objects.filter(
            owner=user,
            dataset=dataset,
            dataset_version=version_key,
            pk__in=conversation_ids,
        )
        .prefetch_related("messages")
        .order_by("-updated_at", "-pk")
    )
    if len(analyses) != len(analysis_ids):
        raise ValueError(
            "A selected analysis is unavailable or does not belong to this dataset."
        )
    if any(
        not isinstance(analysis.result, dict)
        or analysis.result.get("version_key") != version_key
        for analysis in analyses
    ):
        raise ValueError(
            "A selected analysis does not match the selected dataset version."
        )
    if len(visualizations) != len(visualization_ids):
        raise ValueError(
            "A selected visualization is unavailable for this dataset version."
        )
    if len(conversations) != len(conversation_ids):
        raise ValueError(
            "A selected AI conversation is unavailable for this dataset version."
        )
    return analyses, visualizations, conversations


def _report_options(report_type, post_data):
    allowed_sections = {value for value, _ in REPORT_SECTIONS}
    if report_type == Report.ReportType.CUSTOM:
        sections = post_data.getlist("sections")
        if not sections:
            raise ValueError("Select at least one section for a custom report.")
        if len(set(sections)) != len(sections) or not set(sections) <= allowed_sections:
            raise ValueError("Choose valid report sections.")
        if post_data.getlist("visualization_ids") and "visualizations" not in sections:
            raise ValueError(
                "Select the Saved visualizations section to include saved charts."
            )
        if post_data.getlist("conversation_ids") and "ai_insights" not in sections:
            raise ValueError("Select the AI insights section to include conversations.")
    else:
        sections = list(DEFAULT_SECTIONS[report_type])
        if post_data.getlist("visualization_ids") and "visualizations" not in sections:
            sections.append("visualizations")
        if post_data.getlist("conversation_ids") and "ai_insights" not in sections:
            sections.append("ai_insights")
    return sections


def _report_context_data(
    *,
    version_key,
    version_label,
    selected_file,
    selected_filename,
    selected_worksheet,
    sections,
    visualizations,
    analyses,
    conversations,
    cleaned_version,
):
    if not selected_file:
        raise ReportAnalyticsServiceError(
            "The selected dataset version file is unavailable."
        )
    chart_requests = []
    if "visualizations" in sections:
        chart_requests = [
            {
                "id": chart.pk,
                "name": chart.name,
                "configuration": chart.configuration,
            }
            for chart in visualizations
        ]
    result = request_report_analytics(
        file_field=selected_file,
        file_name=selected_filename,
        selected_worksheet=selected_worksheet,
        options={
            "sections": sections,
            "visualizations": chart_requests,
        },
    )
    result["version_comparison"] = (
        cleaned_version.summary if cleaned_version else None
    )
    result["version_label"] = version_label
    result["version_key"] = version_key
    result["saved_analyses"] = [
        {
            "title": analysis.title,
            "analysis_type": analysis.analysis_type,
            "created_at": analysis.created_at.isoformat(),
            "result": analysis.result if isinstance(analysis.result, dict) else {},
        }
        for analysis in analyses
    ]
    result["ai_insights"] = [
        {
            "title": conversation.title,
            "messages": [
                {
                    "role": message.role,
                    "content": message.content,
                    "observations": message.observations,
                    "created_at": message.created_at.isoformat(),
                }
                for message in conversation.messages.all()
                if message.role == "assistant"
            ][-5:],
        }
        for conversation in conversations[:20]
    ]
    return result


def _render_workspace(
    request,
    *,
    datasets,
    selected_dataset,
    selected_version_key,
    selected_version_label,
    selected_filename,
    available_analyses,
    available_visualizations,
    available_conversations,
    report_history,
    report_type,
    title,
    selected_sections,
    selected_analysis_ids=None,
    selected_visualization_ids=None,
    selected_conversation_ids=None,
    preview=None,
    report_format=Report.ReportFormat.PDF,
):
    return render(
        request,
        "reports/workspace.html",
        {
            "active_section": "reports",
            "api_connected": fastapi_is_connected(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "datasets": datasets,
            "selected_dataset": selected_dataset,
            "selected_version_key": selected_version_key,
            "selected_version_label": selected_version_label,
            "selected_filename": selected_filename,
            "available_analyses": available_analyses,
            "available_visualizations": available_visualizations,
            "available_conversations": available_conversations,
            "report_history": report_history,
            "report_types": Report.ReportType.choices,
            "report_sections": REPORT_SECTIONS,
            "report_type": report_type,
            "report_formats": Report.ReportFormat.choices,
            "report_format": report_format,
            "report_title": title,
            "selected_sections": selected_sections,
            "selected_analysis_ids": selected_analysis_ids or [],
            "selected_visualization_ids": selected_visualization_ids or [],
            "selected_conversation_ids": selected_conversation_ids or [],
            "report_defaults": DEFAULT_SECTIONS,
            "preview": preview,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def report_workspace(request):
    datasets = _dataset_queryset(request.user)
    selected_id = (
        request.POST.get("dataset_id")
        if request.method == "POST"
        else request.GET.get("dataset")
    )
    selected_dataset = _select_dataset(datasets, selected_id)
    version_key = (
        request.POST.get("version")
        if request.method == "POST"
        else request.GET.get("version")
    )
    version_key = version_key or preferred_dataset_version(request.user)
    selected_version_label = ""
    selected_filename = ""
    selected_file = None
    selected_worksheet = ""
    cleaned_version = None
    if selected_dataset:
        (
            version_key,
            selected_version_label,
            selected_file,
            selected_filename,
            selected_worksheet,
            cleaned_version,
        ) = _resolve_dataset_version(selected_dataset, version_key)

    report_type = (
        request.POST.get("report_type", Report.ReportType.COMPREHENSIVE)
        if request.method == "POST"
        else Report.ReportType.COMPREHENSIVE
    )
    if report_type not in Report.ReportType.values:
        if request.method == "POST":
            messages.error(request, "Choose a valid report type.")
            return redirect("reports:workspace")
        report_type = Report.ReportType.COMPREHENSIVE
    title = (
        request.POST.get("title", "")
        if request.method == "POST"
        else ""
    )
    report_format = (
        request.POST.get("report_format", Report.ReportFormat.PDF)
        if request.method == "POST"
        else preferred_report_format(request.user)
    )
    excel_formats = preferred_excel_formats(request.user)
    selected_sections = (
        request.POST.getlist("sections")
        if report_type == Report.ReportType.CUSTOM
        else DEFAULT_SECTIONS[report_type]
    )

    available_analyses = []
    available_visualizations = []
    available_conversations = []
    if selected_dataset and version_key:
        available_analyses = [
            item
            for item in AnalysisResult.objects.filter(
                owner=request.user,
                dataset=selected_dataset,
                status=AnalysisResult.Status.COMPLETED,
                result__version_key=version_key,
            ).order_by("-created_at", "-pk")[:60]
            if (
                isinstance(item.result, dict)
                and item.result.get("version_key") == version_key
            )
        ]
        available_visualizations = list(
            SavedVisualization.objects.filter(
                owner=request.user,
                dataset=selected_dataset,
                dataset_version=version_key,
            ).order_by("-updated_at", "-pk")[:60]
        )
        available_conversations = list(
            AssistantConversation.objects.filter(
                owner=request.user,
                dataset=selected_dataset,
                dataset_version=version_key,
            ).order_by("-updated_at", "-pk")[:60]
        )
    report_history = list(
        Report.objects.filter(owner=request.user)
        .select_related("dataset")
        .order_by("-created_at", "-pk")[:20]
    )

    if request.method == "POST":
        action = request.POST.get("action", "")
        logger.info("Report form submitted: action=%s", action or "missing")
        if action not in {"preview", "generate"}:
            messages.error(request, "Choose a valid report action.")
            return redirect("reports:workspace")
        if selected_dataset is None:
            messages.error(request, "Upload a dataset before creating a report.")
            return redirect("reports:workspace")
        if report_format not in Report.ReportFormat.values:
            messages.error(request, "Choose PDF or Excel as the report format.")
            return redirect("reports:workspace")
        if not title.strip() or len(title.strip()) > 255:
            messages.error(request, "Enter a report name of up to 255 characters.")
        else:
            try:
                sections = _report_options(report_type, request.POST)
                analyses, visualizations, conversations = _selected_resources(
                    request.user,
                    selected_dataset,
                    version_key,
                    request.POST,
                )
                if (
                    any(analysis.analysis_type == "group_by" for analysis in analyses)
                    and "group_by_analysis" not in sections
                ):
                    sections.append("group_by_analysis")
                report_data = _report_context_data(
                    version_key=version_key,
                    version_label=selected_version_label,
                    selected_file=selected_file,
                    selected_filename=selected_filename,
                    selected_worksheet=selected_worksheet,
                    sections=sections,
                    visualizations=visualizations,
                    analyses=analyses,
                    conversations=conversations,
                    cleaned_version=cleaned_version,
                )
                preview = {
                    "title": title.strip(),
                    "report_type": report_type,
                    "report_format": report_format,
                    "sections": sections,
                    "section_labels": [
                        dict(REPORT_SECTIONS)[section] for section in sections
                    ],
                    "dataset": selected_dataset.name,
                    "version": selected_version_label,
                    "overview": report_data.get("overview", {}),
                    "quality": report_data.get("quality", {}),
                    "data": report_data,
                }
                if action == "generate":
                    report_bytes = _build_report_file(
                        report_format=report_format,
                        title=title.strip(),
                        dataset_name=selected_dataset.name,
                        version_label=selected_version_label,
                        report_type=dict(Report.ReportType.choices)[report_type],
                        sections=sections,
                        data=report_data,
                        **excel_formats,
                    )
                    report = Report(
                        owner=request.user,
                        dataset=selected_dataset,
                        dataset_version=version_key,
                        title=title.strip(),
                        report_type=report_type,
                        report_format=report_format,
                        sections=sections,
                        configuration={
                            "analysis_ids": [item.pk for item in analyses],
                            "visualization_ids": [
                                item.pk for item in visualizations
                            ],
                            "conversation_ids": [
                                item.pk for item in conversations
                            ],
                            **excel_formats,
                        },
                    )
                    report.full_clean()
                    report.file.save(
                        _report_filename(report, selected_dataset.pk),
                        ContentFile(report_bytes),
                        save=False,
                    )
                    report.save()
                    format_label = dict(Report.ReportFormat.choices)[report_format]
                    messages.success(
                        request,
                        f"Your {format_label} report is ready to download.",
                    )
                    return redirect(
                        f"{reverse('reports:workspace')}?dataset="
                        f"{selected_dataset.pk}&version={version_key}"
                    )
            except (ValueError, ReportAnalyticsServiceError) as error:
                logger.warning(
                    "Report %s failed: %s",
                    action,
                    error,
                )
                messages.error(request, str(error))
                preview = None

        return _render_workspace(
            request,
            datasets=datasets,
            selected_dataset=selected_dataset,
            selected_version_key=version_key,
            selected_version_label=selected_version_label,
            selected_filename=selected_filename,
            available_analyses=available_analyses,
            available_visualizations=available_visualizations,
            available_conversations=available_conversations,
            report_history=report_history,
            report_type=report_type,
            title=title,
            selected_sections=selected_sections,
            selected_analysis_ids=request.POST.getlist("analysis_ids"),
            selected_visualization_ids=request.POST.getlist("visualization_ids"),
            selected_conversation_ids=request.POST.getlist("conversation_ids"),
            preview=preview if action == "preview" else None,
            report_format=report_format,
        )

    return _render_workspace(
        request,
        datasets=datasets,
        selected_dataset=selected_dataset,
        selected_version_key=version_key,
        selected_version_label=selected_version_label,
        selected_filename=selected_filename,
        available_analyses=available_analyses,
        available_visualizations=available_visualizations,
        available_conversations=available_conversations,
        report_history=report_history,
        report_type=report_type,
        title=title,
        selected_sections=selected_sections,
        report_format=report_format,
    )


@login_required
@require_GET
def download_report(request, report_id):
    report = get_object_or_404(Report, pk=report_id, owner=request.user)
    if not report.file:
        raise Http404("The report file is unavailable.")
    file_type = REPORT_FILE_TYPES.get(report.report_format)
    if file_type is None:
        raise Http404("The report format is unavailable.")
    extension, content_type = file_type
    filename = f"{slugify(report.title) or 'datapilot-report'}.{extension}"
    try:
        report_file = report.file.open("rb")
    except OSError as error:
        raise Http404("The report file is unavailable.") from error
    return FileResponse(
        report_file,
        as_attachment=True,
        filename=filename,
        content_type=content_type,
    )


@login_required
@require_http_methods(["POST"])
def rename_report(request, report_id):
    report = get_object_or_404(Report, pk=report_id, owner=request.user)
    title = request.POST.get("title", "").strip()
    if not title or len(title) > 255:
        messages.error(request, "Enter a report name of up to 255 characters.")
    else:
        report.title = title
        report.save(update_fields=["title"])
        messages.success(request, "Report renamed.")
    return _redirect_to_reports()


@login_required
@require_http_methods(["POST"])
def delete_report(request, report_id):
    report = get_object_or_404(Report, pk=report_id, owner=request.user)
    if report.file:
        report.file.delete(save=False)
    report.delete()
    messages.success(request, "Report deleted.")
    return _redirect_to_reports()


@login_required
@require_http_methods(["POST"])
def regenerate_report(request, report_id):
    report = get_object_or_404(
        Report.objects.select_related("dataset"),
        pk=report_id,
        owner=request.user,
    )
    if report.dataset_id is None:
        messages.error(request, "The original dataset is no longer available.")
        return _redirect_to_reports()
    datasets = _dataset_queryset(request.user)
    selected_dataset = next(
        (item for item in datasets if item.pk == report.dataset_id),
        None,
    )
    if selected_dataset is None:
        messages.error(request, "The original dataset is no longer available.")
        return _redirect_to_reports()
    if report.report_format not in REPORT_FILE_TYPES:
        messages.error(request, "The saved report format is unavailable.")
        return _redirect_to_reports()
    try:
        (
            version_key,
            version_label,
            selected_file,
            selected_filename,
            selected_worksheet,
            cleaned_version,
        ) = _resolve_dataset_version(selected_dataset, report.dataset_version)
        allowed_sections = {value for value, _ in REPORT_SECTIONS}
        sections = report.sections if isinstance(report.sections, list) else []
        if not sections or not set(sections) <= allowed_sections:
            raise ValueError("This report has an invalid saved section selection.")
        configuration = (
            report.configuration
            if isinstance(report.configuration, dict)
            else {}
        )
        selected_ids = QueryDict("", mutable=True)
        for field in (
            "analysis_ids",
            "visualization_ids",
            "conversation_ids",
        ):
            selected_ids.setlist(
                field,
                [
                    str(item)
                    for item in configuration.get(field, [])
                ],
            )
        analyses, visualizations, conversations = _selected_resources(
            request.user,
            selected_dataset,
            version_key,
            selected_ids,
        )
        if (
            any(analysis.analysis_type == "group_by" for analysis in analyses)
            and "group_by_analysis" not in sections
        ):
            sections = [*sections, "group_by_analysis"]
        report_data = _report_context_data(
            version_key=version_key,
            version_label=version_label,
            selected_file=selected_file,
            selected_filename=selected_filename,
            selected_worksheet=selected_worksheet,
            sections=sections,
            visualizations=visualizations,
            analyses=analyses,
            conversations=conversations,
            cleaned_version=cleaned_version,
        )
        excel_formats = {
            "date_format": configuration.get("date_format", "iso"),
            "number_format": configuration.get("number_format", "grouped"),
        }
        report_bytes = _build_report_file(
            report_format=report.report_format,
            title=report.title,
            dataset_name=selected_dataset.name,
            version_label=version_label,
            report_type=dict(Report.ReportType.choices)[report.report_type],
            sections=sections,
            data=report_data,
            **excel_formats,
        )
    except Http404 as error:
        messages.error(request, str(error))
        return _redirect_to_reports()
    except (ValueError, ReportAnalyticsServiceError) as error:
        logger.warning("Report regeneration failed: %s", error)
        messages.error(request, str(error))
        return _redirect_to_reports()

    old_file_name = report.file.name if report.file else ""
    report.dataset_version = version_key
    report.sections = sections
    report.file.save(
        _report_filename(report, selected_dataset.pk),
        ContentFile(report_bytes),
        save=False,
    )
    report.save(update_fields=["dataset_version", "sections", "file"])
    if old_file_name and old_file_name != report.file.name:
        report.file.storage.delete(old_file_name)
    messages.success(request, "Report regenerated.")
    return redirect(
        f"{reverse('reports:workspace')}?dataset="
        f"{selected_dataset.pk}&version={version_key}"
    )
