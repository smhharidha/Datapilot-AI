from .models import UserPreference


def get_user_preferences(user):
    return UserPreference.objects.get_or_create(user=user)[0]


def preferred_dataset_version(user):
    version = (
        UserPreference.objects.filter(user=user)
        .values_list("default_dataset_version", flat=True)
        .first()
    )
    return "original" if version == UserPreference.DatasetVersion.ORIGINAL else None


def preferred_chart_type(user):
    return (
        UserPreference.objects.filter(user=user)
        .values_list("preferred_chart_type", flat=True)
        .first()
        or UserPreference.ChartType.BAR
    )


def preferred_report_format(user):
    return (
        UserPreference.objects.filter(user=user)
        .values_list("default_report_format", flat=True)
        .first()
        or UserPreference.ReportFormat.PDF
    )


def preferred_excel_formats(user):
    preferences = (
        UserPreference.objects.filter(user=user)
        .values("date_format", "number_format")
        .first()
        or {}
    )
    return {
        "date_format": preferences.get("date_format")
        or UserPreference.DateFormat.ISO,
        "number_format": preferences.get("number_format")
        or UserPreference.NumberFormat.GROUPED,
    }
