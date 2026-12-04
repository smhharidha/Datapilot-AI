import logging

import requests
from django.conf import settings
from django.core.cache import cache
from pydantic import ValidationError

from services.analytics_api.assistant_schemas import (
    AssistantConnectionTestResponse,
    AssistantStatusResponse,
)

from .analytics_service import (
    InternalAnalyticsServiceError,
    request_internal_analytics_service,
)

_CACHE_MISS = "__datapilot_cache_miss__"
_STATUS_UNAVAILABLE = "__datapilot_status_unavailable__"


logger = logging.getLogger(__name__)


class AssistantServiceError(Exception):
    pass


def get_assistant_status() -> AssistantStatusResponse | None:
    cache_key = f"datapilot-assistant-status:{settings.FASTAPI_BASE_URL}"
    cached_status = cache.get(cache_key, _CACHE_MISS)
    if cached_status != _CACHE_MISS:
        return None if cached_status == _STATUS_UNAVAILABLE else cached_status
    try:
        response = requests.get(
            f"{settings.FASTAPI_BASE_URL}/internal/v1/assistant/status",
            headers={
                "X-DataPilot-Internal-Token": settings.FASTAPI_INTERNAL_TOKEN
            },
            timeout=(1.5, 3.0),
        )
        response.raise_for_status()
        status = AssistantStatusResponse.model_validate(response.json())
        cache.set(cache_key, status, timeout=10)
        return status
    except (
        requests.RequestException,
        ValueError,
        ValidationError,
    ) as error:
        logger.warning(
            "Could not retrieve AI assistant status from FastAPI (%s).",
            type(error).__name__,
        )
        cache.set(cache_key, _STATUS_UNAVAILABLE, timeout=5)
        return None


def test_assistant_connection() -> dict[str, str]:
    try:
        response = requests.post(
            f"{settings.FASTAPI_BASE_URL}/internal/v1/assistant/test-connection",
            headers={
                "X-DataPilot-Internal-Token": settings.FASTAPI_INTERNAL_TOKEN
            },
            timeout=(1.5, 10.0),
        )
        response.raise_for_status()
        result = AssistantConnectionTestResponse.model_validate(response.json())
        return result.model_dump()
    except (
        requests.RequestException,
        ValueError,
        ValidationError,
    ) as error:
        logger.warning(
            "AI connection test could not reach FastAPI (%s).",
            type(error).__name__,
        )
        raise AssistantServiceError(
            "The AI connection test could not reach the service. Check that FastAPI is running."
        ) from error


def request_assistant_service(
    *,
    file_field,
    file_name,
    selected_worksheet,
    options,
):
    try:
        return request_internal_analytics_service(
            service_group="assistant",
            file_field=file_field,
            file_name=file_name,
            selected_worksheet=selected_worksheet,
            endpoint="chat",
            options=options,
        )
    except InternalAnalyticsServiceError as error:
        raise AssistantServiceError(str(error)) from error
