import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import redirect, render

from analytics.models import (
    AnalysisResult,
    AssistantConversation,
    SavedVisualization,
)
from datasets.models import Dataset
from reports.models import Report

def fastapi_is_connected():
    cache_key = f"datapilot-fastapi-health:{settings.FASTAPI_BASE_URL}"
    cached_status = cache.get(cache_key)
    if cached_status is not None:
        return cached_status

    try:
        response = requests.get(
            f"{settings.FASTAPI_BASE_URL}/health",
            timeout=1.5,
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        cache.set(cache_key, False, timeout=5)
        return False
    connected = isinstance(payload, dict) and payload.get("status") == "ok"
    cache.set(cache_key, connected, timeout=5)
    return connected


def home(request):
    if request.user.is_authenticated:
        return redirect("dashboard:overview")
    return render(
        request,
        "dashboard/home.html",
        {"api_connected": fastapi_is_connected()},
    )


@login_required
def overview(request):
    datasets = Dataset.objects.filter(owner=request.user)
    analyses = AnalysisResult.objects.filter(owner=request.user)
    reports = Report.objects.filter(owner=request.user)
    display_name = request.user.get_full_name() or request.user.get_username()

    return render(
        request,
        "dashboard/overview.html",
        {
            "active_section": "overview",
            "api_connected": fastapi_is_connected(),
            "display_name": display_name,
            "total_datasets": datasets.count(),
            "cleaned_datasets": datasets.filter(
                cleaned_versions__owner=request.user,
                cleaned_versions__file__gt="",
            ).distinct().count(),
            "completed_analyses": analyses.filter(
                status=AnalysisResult.Status.COMPLETED
            ).count(),
            "generated_reports": reports.count(),
            "saved_visualizations": SavedVisualization.objects.filter(
                owner=request.user
            ).count(),
            "ai_conversations": AssistantConversation.objects.filter(
                owner=request.user
            ).count(),
            "recent_datasets": datasets.order_by("-uploaded_at")[:5],
            "recent_reports": reports.order_by("-created_at")[:5],
            "recent_visualizations": SavedVisualization.objects.filter(
                owner=request.user
            )
            .select_related("dataset")
            .order_by("-updated_at", "-pk")[:5],
        },
    )


