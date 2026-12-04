import json
import logging
import re
from pathlib import PureWindowsPath

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from pydantic import ValidationError as PydanticValidationError

from accounts.preferences import preferred_dataset_version
from analytics.models import AssistantConversation, AssistantMessage
from datasets.models import CleanedDataset, Dataset
from services.analytics_api.assistant_schemas import AssistantChatResponse

from .assistant_service import (
    AssistantServiceError,
    get_assistant_status,
    request_assistant_service,
)
from .views import fastapi_is_connected


logger = logging.getLogger(__name__)
_MAX_MESSAGE_LENGTH = 4000
_MAX_CONTEXT_MESSAGES = 12


def _owned_datasets(user):
    from django.db.models import Prefetch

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


def _conversation_redirect(conversation):
    return (
        f"{reverse('dashboard:assistant')}?conversation={conversation.pk}"
    )


def _conversation_title_from_question(question):
    words = re.findall(r"[A-Za-z][A-Za-z0-9_-]*", question)
    normalized = [word.lower() for word in words]
    if any(word in normalized for word in ("summarize", "summary", "overview")):
        return "Dataset Summary"
    if any(
        word in normalized
        for word in ("quality", "missing", "duplicates", "duplicate", "clean")
    ):
        return "Data Quality Assessment"
    if any(
        word in normalized
        for word in ("chart", "visualization", "visualisation", "plot")
    ):
        return "Chart Recommendation"

    ignored_words = {
        "a", "an", "and", "are", "by", "can", "did", "do", "does", "for",
        "from", "has", "have", "identify", "in", "is", "it", "me", "my",
        "of", "on", "or", "please", "show", "the", "this", "to", "using",
        "what", "which", "with", "would", "values", "value", "data",
    }
    subject_words = [
        word for word, lowered in zip(words, normalized)
        if lowered not in ignored_words
    ]
    if any(word in normalized for word in ("unusual", "outlier", "outliers", "anomaly", "anomalies")):
        subject = next(
            (
                word.title()
                for word, lowered in zip(words, normalized)
                if lowered not in ignored_words
                and lowered not in {
                    "unusual", "outlier", "outliers", "anomaly", "anomalies",
                }
            ),
            "Data",
        )
        return f"{subject} Outlier Analysis"
    if any(word in normalized for word in ("average", "mean")):
        subject = next(
            (
                word.title()
                for word, lowered in zip(words, normalized)
                if lowered not in ignored_words and lowered not in {"average", "mean"}
            ),
            "Value",
        )
        return f"{subject} Average"
    if any(word in normalized for word in ("highest", "lowest", "maximum", "minimum", "total", "sum")):
        if "product" in normalized and "price" in normalized:
            return "Product Price Analysis"
        subject = " ".join(subject_words[:3]).title() or "Dataset"
        return f"{subject} Comparison"
    return " ".join(subject_words[:5]).title()[:120] or "Dataset Questions"


def _get_conversation(user, conversation_id):
    try:
        conversation_id = int(conversation_id)
    except (TypeError, ValueError) as error:
        raise Http404("Choose a valid conversation.") from error
    return get_object_or_404(
        AssistantConversation.objects.select_related(
            "dataset",
            "cleaned_dataset",
        ),
        pk=conversation_id,
        owner=user,
    )


def _new_conversation(request):
    datasets = list(_owned_datasets(request.user))
    if not datasets:
        messages.error(request, "Upload a dataset before starting a chat.")
        return redirect("dashboard:assistant")

    dataset_id = request.POST.get("dataset_id")
    try:
        dataset_id = int(dataset_id) if dataset_id else datasets[0].pk
    except (TypeError, ValueError) as error:
        raise Http404("Choose a valid dataset.") from error
    dataset = next((item for item in datasets if item.pk == dataset_id), None)
    if dataset is None:
        raise Http404("Choose a valid dataset.")

    version_key = request.POST.get("version", "")
    version_key, _, _, _, _, cleaned_version = _resolve_dataset_version(
        dataset,
        version_key or preferred_dataset_version(request.user),
    )
    conversation = AssistantConversation(
        owner=request.user,
        dataset=dataset,
        cleaned_dataset=cleaned_version,
        dataset_version=version_key,
    )
    conversation.full_clean()
    conversation.save()
    return redirect(_conversation_redirect(conversation))


@login_required
@require_http_methods(["GET", "POST"])
def assistant_workspace(request):
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "new":
            return _new_conversation(request)

        conversation = _get_conversation(
            request.user,
            request.POST.get("conversation_id"),
        )
        if action == "rename":
            title = re.sub(r"\s+", " ", request.POST.get("title", "")).strip()
            if not title:
                messages.error(request, "Enter a conversation name.")
            elif len(title) > 120:
                messages.error(request, "Conversation names must be 120 characters or fewer.")
            else:
                conversation.title = title
                conversation.save(update_fields=["title", "updated_at"])
                messages.success(request, "Conversation renamed.")
        elif action == "clear":
            conversation.messages.all().delete()
            conversation.updated_at = timezone.now()
            conversation.save(update_fields=["updated_at"])
            messages.success(request, "Conversation cleared.")
        elif action == "delete":
            conversation.delete()
            messages.success(request, "Conversation deleted.")
            return redirect("dashboard:assistant")
        else:
            messages.error(request, "Choose a valid conversation action.")
        return redirect(_conversation_redirect(conversation))

    datasets = list(_owned_datasets(request.user))
    conversations = list(
        AssistantConversation.objects.filter(owner=request.user)
        .select_related("dataset", "cleaned_dataset")
        .order_by("-updated_at", "-pk")[:40]
    )
    conversation = None
    if request.GET.get("conversation"):
        conversation = _get_conversation(
            request.user,
            request.GET.get("conversation"),
        )

    selected_dataset = (
        next(
            (item for item in datasets if item.pk == conversation.dataset_id),
            None,
        )
        if conversation
        else None
    )
    if conversation and selected_dataset is None:
        raise Http404("The selected dataset is unavailable.")
    if selected_dataset is None:
        dataset_id = request.GET.get("dataset")
        if dataset_id:
            try:
                dataset_id = int(dataset_id)
            except (TypeError, ValueError) as error:
                raise Http404("Choose a valid dataset.") from error
            selected_dataset = next(
                (dataset for dataset in datasets if dataset.pk == dataset_id),
                None,
            )
            if selected_dataset is None:
                raise Http404("Choose a valid dataset.")
        elif datasets:
            selected_dataset = datasets[0]

    version_key = (
        conversation.dataset_version
        if conversation
        else request.GET.get("version", "")
    )
    selected_version_key = None
    selected_version_label = None
    selected_filename = ""
    cleaned_version = None
    if selected_dataset is not None:
        (
            selected_version_key,
            selected_version_label,
            _,
            selected_filename,
            _,
            cleaned_version,
        ) = _resolve_dataset_version(
            selected_dataset,
            version_key or preferred_dataset_version(request.user),
        )
    if conversation:
        cleaned_version = conversation.cleaned_dataset

    cleaned_versions = (
        selected_dataset.owned_cleaned_versions if selected_dataset else []
    )
    for version in cleaned_versions:
        version.assistant_selection_key = f"cleaned:{version.pk}"

    chat_messages = []
    latest_assistant_message_id = None
    if conversation:
        recent = list(
            conversation.messages.order_by("-created_at", "-pk")[:60]
        )
        chat_messages = list(reversed(recent))
        latest_assistant = next(
            (
                item
                for item in reversed(chat_messages)
                if item.role == AssistantMessage.Role.ASSISTANT
            ),
            None,
        )
        if latest_assistant:
            latest_assistant_message_id = latest_assistant.pk
        for item in chat_messages:
            item.observations_script_id = f"assistant-observations-{item.pk}"

    return render(
        request,
        "dashboard/assistant.html",
        {
            "active_section": "assistant",
            "api_connected": fastapi_is_connected(),
            "assistant_status": get_assistant_status(),
            "display_name": request.user.get_full_name()
            or request.user.get_username(),
            "datasets": datasets,
            "cleaned_versions": cleaned_versions,
            "selected_dataset": selected_dataset,
            "selected_version_key": selected_version_key,
            "selected_version_label": selected_version_label,
            "selected_filename": selected_filename,
            "conversation": conversation,
            "conversations": conversations,
            "chat_messages": chat_messages,
            "latest_assistant_message_id": latest_assistant_message_id,
        },
    )


def _message_history(messages_before_question):
    return [
        {"role": item.role, "content": item.content[:_MAX_MESSAGE_LENGTH]}
        for item in messages_before_question[-_MAX_CONTEXT_MESSAGES:]
        if item.role in {AssistantMessage.Role.USER, AssistantMessage.Role.ASSISTANT}
    ]


def _message_payload(message):
    return {
        "id": message.pk,
        "role": message.role,
        "content": message.content,
        "answer_type": message.answer_type,
        "observations": message.observations,
        "created_at": message.created_at.isoformat(),
    }


def _conversation_file(conversation):
    if conversation.cleaned_dataset_id:
        cleaned = conversation.cleaned_dataset
        if not cleaned.file:
            raise AssistantServiceError(
                "The selected cleaned dataset file is unavailable."
            )
        return (
            cleaned.file,
            PureWindowsPath(cleaned.file.name).name,
            "",
        )
    dataset = conversation.dataset
    if not dataset.file:
        raise AssistantServiceError(
            "The original dataset file is unavailable."
        )
    return (
        dataset.file,
        PureWindowsPath(dataset.original_file_name or dataset.file.name).name,
        dataset.selected_worksheet,
    )


@login_required
@require_POST
def assistant_message(request, conversation_id):
    if len(request.body) > 16000:
        return JsonResponse(
            {"ok": False, "error": "The chat request is too large."},
            status=413,
        )
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {"ok": False, "error": "The chat request was invalid."},
            status=400,
        )
    if not isinstance(payload, dict):
        return JsonResponse(
            {"ok": False, "error": "The chat request was invalid."},
            status=400,
        )

    conversation = _get_conversation(request.user, conversation_id)
    action = payload.get("action", "send")
    previous_messages = list(
        conversation.messages.order_by("created_at", "pk")
    )
    if action == "regenerate":
        last_user_index = next(
            (
                index
                for index in range(len(previous_messages) - 1, -1, -1)
                if previous_messages[index].role == AssistantMessage.Role.USER
            ),
            None,
        )
        if last_user_index is None:
            return JsonResponse(
                {"ok": False, "error": "There is no question to regenerate."},
                status=400,
            )
        question = previous_messages[last_user_index].content
        history = _message_history(previous_messages[:last_user_index])
        replace_message_ids = [
            item.pk
            for item in previous_messages[last_user_index + 1 :]
            if item.role == AssistantMessage.Role.ASSISTANT
        ]
        user_message = None
    elif action == "send":
        question = payload.get("message")
        if not isinstance(question, str):
            return JsonResponse(
                {"ok": False, "error": "Enter a question for the assistant."},
                status=400,
            )
        question = question.strip()
        if not question or len(question) > _MAX_MESSAGE_LENGTH:
            return JsonResponse(
                {
                    "ok": False,
                    "error": (
                        "Enter a question between 1 and 4,000 characters."
                    ),
                },
                status=400,
            )
        history = _message_history(previous_messages)
        user_message = AssistantMessage.objects.create(
            conversation=conversation,
            role=AssistantMessage.Role.USER,
            content=question,
        )
        if (
            conversation.title == "New chat"
            and not any(
                item.role == AssistantMessage.Role.USER
                for item in previous_messages
            )
        ):
            conversation.title = _conversation_title_from_question(question)
            conversation.save(update_fields=["title", "updated_at"])
        else:
            conversation.save(update_fields=["updated_at"])
        replace_message_ids = []
    else:
        return JsonResponse(
            {"ok": False, "error": "Choose a valid chat action."},
            status=400,
        )

    try:
        file_field, file_name, worksheet = _conversation_file(conversation)
        response_data = request_assistant_service(
            file_field=file_field,
            file_name=file_name,
            selected_worksheet=worksheet,
            options={
                "question": question,
                "history": history,
                "dataset_version": conversation.dataset_version,
            },
        )
        response = AssistantChatResponse.model_validate(response_data)
    except AssistantServiceError as error:
        logger.warning("Dataset assistant service request failed.")
        return JsonResponse(
            {"ok": False, "error": str(error)},
            status=503,
        )
    except PydanticValidationError:
        logger.warning("Dataset assistant returned an invalid response.")
        return JsonResponse(
            {
                "ok": False,
                "error": "The AI service returned an invalid response. Try again.",
            },
            status=502,
        )

    if response.status != "ok":
        return JsonResponse(
            {
                "ok": False,
                "error": response.error_message
                or "The AI assistant is temporarily unavailable.",
                "status": response.status,
            },
            status=503,
        )

    with transaction.atomic():
        if replace_message_ids:
            conversation.messages.filter(pk__in=replace_message_ids).delete()
        assistant_message = AssistantMessage.objects.create(
            conversation=conversation,
            role=AssistantMessage.Role.ASSISTANT,
            content=response.answer[:12000],
            answer_type=response.answer_type,
            observations=response.observations,
        )
        conversation.save(update_fields=["updated_at"])

    result = {
        "ok": True,
        "assistant_message": _message_payload(assistant_message),
        "conversation_title": conversation.title,
        "model": response.model,
    }
    if user_message:
        result["user_message"] = _message_payload(user_message)
    return JsonResponse(result)
