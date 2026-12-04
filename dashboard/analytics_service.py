import json
import logging
from pathlib import PureWindowsPath

import requests
from django.conf import settings


logger = logging.getLogger(__name__)
_SERVICE_GROUPS = {"assistant", "eda", "reports", "visualizations"}


class InternalAnalyticsServiceError(Exception):
    pass


def request_internal_analytics_service(
    *,
    service_group,
    file_field,
    file_name,
    selected_worksheet,
    endpoint,
    options=None,
):
    if service_group not in _SERVICE_GROUPS:
        raise ValueError("Choose a supported internal analytics service.")
    if not file_field:
        raise InternalAnalyticsServiceError(
            "The selected dataset version file is unavailable."
        )

    safe_filename = PureWindowsPath(file_name).name or "dataset.csv"
    form_data = {"selected_worksheet": selected_worksheet or ""}
    if options is not None:
        form_data["options"] = json.dumps(options, ensure_ascii=False)
    logger.info(
        "Internal analytics request started: service=%s endpoint=%s",
        service_group,
        endpoint,
    )
    try:
        with file_field.open("rb") as source:
            response = requests.post(
                f"{settings.FASTAPI_BASE_URL}/internal/v1/"
                f"{service_group}/{endpoint}",
                headers={
                    "X-DataPilot-Internal-Token": settings.FASTAPI_INTERNAL_TOKEN
                },
                files={
                    "file": (
                        safe_filename,
                        source,
                        "application/octet-stream",
                    )
                },
                data=form_data,
                timeout=(5, 90),
            )
        logger.info(
            "Internal analytics response received: service=%s endpoint=%s status=%s",
            service_group,
            endpoint,
            response.status_code,
        )
    except (OSError, requests.RequestException) as error:
        logger.exception(
            "Could not reach the internal %s analytics service.",
            service_group,
        )
        raise InternalAnalyticsServiceError(
            "The analytics service could not process this request. "
            "Confirm that FastAPI is running and try again."
        ) from error

    if response.status_code >= 500:
        logger.error(
            "Analytics service returned HTTP %s for %s endpoint %s.",
            response.status_code,
            service_group,
            endpoint,
        )
        raise InternalAnalyticsServiceError(
            "The analytics service encountered an error. Please try again."
        )

    try:
        payload = response.json()
    except ValueError as error:
        raise InternalAnalyticsServiceError(
            "The analytics service returned an invalid response."
        ) from error

    if response.status_code >= 400:
        detail = payload.get("detail") if isinstance(payload, dict) else None
        if not isinstance(detail, str):
            detail = "The internal analytics request was invalid."
        raise InternalAnalyticsServiceError(detail)
    if not isinstance(payload, dict):
        raise InternalAnalyticsServiceError(
            "The analytics service returned an invalid response."
        )
    return payload
