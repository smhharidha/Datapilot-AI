import json
import logging
from pathlib import PureWindowsPath

import requests
from django.conf import settings


logger = logging.getLogger(__name__)


class CleaningServiceError(Exception):
    pass


def request_cleaning_service(dataset, endpoint, operations=None):
    if not dataset.file:
        raise CleaningServiceError("The original dataset file is unavailable.")

    filename = PureWindowsPath(dataset.original_file_name).name or "dataset.csv"
    form_data = {"selected_worksheet": dataset.selected_worksheet}
    if operations is not None:
        form_data["operations"] = json.dumps(
            {"operations": operations},
            ensure_ascii=False,
        )

    try:
        with dataset.file.open("rb") as source:
            response = requests.post(
                f"{settings.FASTAPI_BASE_URL}/internal/v1/{endpoint}",
                headers={
                    "X-DataPilot-Internal-Token": settings.FASTAPI_INTERNAL_TOKEN
                },
                files={"file": (filename, source, "application/octet-stream")},
                data=form_data,
                timeout=(5, 90),
            )
    except (OSError, requests.RequestException) as error:
        logger.exception("Could not reach the internal analytics service.")
        raise CleaningServiceError(
            "The analytics service could not process this request. "
            "Confirm that FastAPI is running and try again."
        ) from error

    if response.status_code >= 500:
        logger.error(
            "Analytics service returned HTTP %s for %s.",
            response.status_code,
            endpoint,
        )
        raise CleaningServiceError(
            "The analytics service encountered an error. Please try again."
        )

    if response.status_code >= 400:
        try:
            payload = response.json()
        except ValueError as error:
            raise CleaningServiceError(
                "The analytics service returned an invalid response."
            ) from error
        detail = payload.get("detail")
        if not isinstance(detail, str):
            detail = "The cleaning request was invalid."
        raise CleaningServiceError(detail)

    if endpoint != "apply":
        try:
            response.json()
        except ValueError as error:
            raise CleaningServiceError(
                "The analytics service returned an invalid response."
            ) from error

    return response
