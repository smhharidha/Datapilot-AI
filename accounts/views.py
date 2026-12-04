import mimetypes

from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import (
    require_GET,
    require_POST,
    require_http_methods,
)

from analytics.models import (
    AnalysisResult,
    AssistantConversation,
    SavedVisualization,
)
from datasets.models import CleanedDataset, Dataset
from reports.models import Report

from .forms import (
    LoginForm,
    ProfilePhotoForm,
    ProfileUpdateForm,
    RegistrationForm,
    UserPreferenceForm,
)
from .models import UserPreference
from .preferences import get_user_preferences


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("dashboard:overview")

    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        auth_login(request, user)
        return redirect("dashboard:overview")

    return render(request, "accounts/register.html", {"form": form})


@require_http_methods(["GET", "POST"])
def login(request):
    if request.user.is_authenticated:
        return redirect("dashboard:overview")

    form = LoginForm(request.POST or None, request=request)
    if request.method == "POST" and form.is_valid():
        auth_login(request, form.get_user())
        next_url = request.POST.get("next") or request.GET.get("next", "")
        if url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("dashboard:overview")

    return render(
        request,
        "accounts/login.html",
        {"form": form, "next": request.POST.get("next", request.GET.get("next", ""))},
    )


@login_required
@require_POST
def logout(request):
    auth_logout(request)
    return redirect("dashboard:home")


def _profile_action_redirect(request):
    next_url = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("dashboard:overview")


@login_required
@require_POST
def update_profile_photo(request):
    action = request.POST.get("action")

    if action == "remove_photo":
        preferences = get_user_preferences(request.user)
        if not preferences.profile_photo:
            messages.info(request, "You do not have a profile photo to remove.")
        else:
            old_photo = preferences.profile_photo
            old_name = old_photo.name
            preferences.profile_photo = ""
            preferences.save(update_fields=["profile_photo", "updated_at"])
            old_photo.storage.delete(old_name)
            messages.success(
                request,
                "Profile photo removed. Your initial is now displayed.",
            )
        return _profile_action_redirect(request)

    if action != "upload_photo":
        messages.error(request, "Choose a valid profile photo action.")
        return _profile_action_redirect(request)

    form = ProfilePhotoForm(request.POST, request.FILES)
    if not form.is_valid():
        for error in form.errors.get("photo", []):
            messages.error(request, error)
        return _profile_action_redirect(request)

    preferences = get_user_preferences(request.user)
    old_photo = preferences.profile_photo
    old_name = old_photo.name if old_photo else None
    preferences.profile_photo = form.cleaned_data["photo"]
    preferences.save(update_fields=["profile_photo", "updated_at"])
    if old_name:
        old_photo.storage.delete(old_name)
    messages.success(request, "Profile photo updated.")
    return _profile_action_redirect(request)


@login_required
@require_GET
def profile_photo_file(request):
    preferences = (
        UserPreference.objects.filter(user_id=request.user.pk)
        .only("profile_photo")
        .first()
    )
    if (
        preferences is None
        or not preferences.profile_photo
        or not preferences.profile_photo.storage.exists(
            preferences.profile_photo.name
        )
    ):
        raise Http404("Profile photo not found.")

    photo = preferences.profile_photo
    content_type = mimetypes.guess_type(photo.name)[0]
    response = FileResponse(
        photo.open("rb"),
        content_type=content_type or "application/octet-stream",
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@require_http_methods(["GET", "POST"])
def settings_workspace(request):
    preferences = get_user_preferences(request.user)
    profile_form = ProfileUpdateForm(instance=request.user)
    password_form = PasswordChangeForm(user=request.user)
    preferences_form = UserPreferenceForm(instance=preferences)
    ai_test_result = None

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "profile":
            profile_form = ProfileUpdateForm(
                request.POST,
                instance=request.user,
            )
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, "Profile information updated.")
                return redirect("accounts:settings")
            messages.error(request, "Please correct the profile fields below.")
        elif action == "password":
            password_form = PasswordChangeForm(
                user=request.user,
                data=request.POST,
            )
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                messages.success(request, "Your password has been changed.")
                return redirect("accounts:settings")
            messages.error(request, "Please correct the password fields below.")
        elif action == "preferences":
            preferences_form = UserPreferenceForm(
                request.POST,
                instance=preferences,
            )
            if preferences_form.is_valid():
                preferences_form.save()
                messages.success(request, "Application preferences saved.")
                return redirect("accounts:settings")
            messages.error(request, "Please correct the preference fields below.")
        elif action == "test_ai":
            from dashboard.assistant_service import (
                AssistantServiceError,
                test_assistant_connection,
            )

            try:
                ai_test_result = test_assistant_connection()
            except AssistantServiceError as error:
                ai_test_result = {
                    "status": "unavailable",
                    "message": str(error),
                }
            if ai_test_result["status"] == "connected":
                messages.success(request, ai_test_result["message"])
            else:
                messages.error(request, ai_test_result["message"])
        else:
            messages.error(request, "Choose a valid settings action.")

    dataset_queryset = Dataset.objects.filter(owner=request.user)
    dataset_count = dataset_queryset.count()
    cleaned_queryset = CleanedDataset.objects.filter(owner=request.user)
    cleaned_count = cleaned_queryset.count()
    analysis_count = AnalysisResult.objects.filter(
        owner=request.user,
        status=AnalysisResult.Status.COMPLETED,
    ).count()
    visualization_count = SavedVisualization.objects.filter(
        owner=request.user,
    ).count()
    conversation_count = AssistantConversation.objects.filter(
        owner=request.user,
    ).count()
    report_count = Report.objects.filter(owner=request.user).count()
    upload_bytes = sum(dataset_queryset.values_list("file_size", flat=True))
    cleaned_bytes = sum(cleaned_queryset.values_list("file_size", flat=True))

    from dashboard.assistant_service import get_assistant_status
    from dashboard.views import fastapi_is_connected

    return render(
        request,
        "accounts/settings.html",
        {
            "active_section": "settings",
            "api_connected": fastapi_is_connected(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "profile_form": profile_form,
            "password_form": password_form,
            "preferences_form": preferences_form,
            "assistant_status": get_assistant_status(),
            "ai_test_result": ai_test_result,
            "storage_bytes": upload_bytes + cleaned_bytes,
            "storage_scope": "Uploaded originals and cleaned dataset versions",
            "resource_counts": {
                "datasets": dataset_count,
                "cleaned_versions": cleaned_count,
                "analyses": analysis_count,
                "visualizations": visualization_count,
                "conversations": conversation_count,
                "reports": report_count,
            },
        },
    )
