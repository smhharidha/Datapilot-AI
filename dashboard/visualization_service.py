from .analytics_service import (
    InternalAnalyticsServiceError,
    request_internal_analytics_service,
)

class VisualizationServiceError(Exception):
    pass


def request_visualization_service(
    *,
    file_field,
    file_name,
    selected_worksheet,
    endpoint,
    options=None,
):
    try:
        return request_internal_analytics_service(
            service_group="visualizations",
            file_field=file_field,
            file_name=file_name,
            selected_worksheet=selected_worksheet,
            endpoint=endpoint,
            options=options,
        )
    except InternalAnalyticsServiceError as error:
        raise VisualizationServiceError(str(error)) from error
