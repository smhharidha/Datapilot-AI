from dashboard.analytics_service import (
    InternalAnalyticsServiceError,
    request_internal_analytics_service,
)


class ReportAnalyticsServiceError(Exception):
    pass


def request_report_analytics(
    *,
    file_field,
    file_name,
    selected_worksheet,
    options,
):
    try:
        return request_internal_analytics_service(
            service_group="reports",
            file_field=file_field,
            file_name=file_name,
            selected_worksheet=selected_worksheet,
            endpoint="data",
            options=options,
        )
    except InternalAnalyticsServiceError as error:
        raise ReportAnalyticsServiceError(str(error)) from error
