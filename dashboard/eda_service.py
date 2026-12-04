from .analytics_service import (
    InternalAnalyticsServiceError,
    request_internal_analytics_service,
)


class EDAServiceError(Exception):
    pass


def request_eda_service(
    *,
    file_field,
    file_name,
    selected_worksheet,
    endpoint,
    options=None,
):
    try:
        return request_internal_analytics_service(
            service_group="eda",
            file_field=file_field,
            file_name=file_name,
            selected_worksheet=selected_worksheet,
            endpoint=endpoint,
            options=options,
        )
    except InternalAnalyticsServiceError as error:
        raise EDAServiceError(str(error)) from error
