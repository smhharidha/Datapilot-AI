from pathlib import PurePath
import uuid

from django.conf import settings
from django.db import models


def profile_photo_upload_to(instance, filename):
    extension = PurePath(filename).suffix.lower()
    return (
        f"profiles/{instance.user_id}/"
        f"{uuid.uuid4().hex}{extension}"
    )


class UserPreference(models.Model):
    class DatasetVersion(models.TextChoices):
        ORIGINAL = "original", "Original"
        LATEST_CLEANED = "latest_cleaned", "Latest cleaned"

    class ReportFormat(models.TextChoices):
        PDF = "pdf", "PDF"
        EXCEL = "xlsx", "Excel"

    class ChartType(models.TextChoices):
        BAR = "bar", "Vertical bar"
        HORIZONTAL_BAR = "horizontal_bar", "Horizontal bar"
        LINE = "line", "Line"
        PIE = "pie", "Pie"
        DONUT = "donut", "Donut"
        SCATTER = "scatter", "Scatter"
        HISTOGRAM = "histogram", "Histogram"
        BOX = "box", "Box"
        AREA = "area", "Area"
        HEATMAP = "heatmap", "Correlation heatmap"

    class DateFormat(models.TextChoices):
        ISO = "iso", "YYYY-MM-DD"
        US = "us", "MM/DD/YYYY"
        EU = "eu", "DD/MM/YYYY"

    class NumberFormat(models.TextChoices):
        GROUPED = "grouped", "Thousands separators"
        PLAIN = "plain", "No thousands separators"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="preferences",
    )
    profile_photo = models.ImageField(
        upload_to=profile_photo_upload_to,
        blank=True,
    )
    default_dataset_version = models.CharField(
        max_length=20,
        choices=DatasetVersion.choices,
        default=DatasetVersion.LATEST_CLEANED,
    )
    default_report_format = models.CharField(
        max_length=10,
        choices=ReportFormat.choices,
        default=ReportFormat.PDF,
    )
    preferred_chart_type = models.CharField(
        max_length=30,
        choices=ChartType.choices,
        default=ChartType.BAR,
    )
    date_format = models.CharField(
        max_length=10,
        choices=DateFormat.choices,
        default=DateFormat.ISO,
    )
    number_format = models.CharField(
        max_length=10,
        choices=NumberFormat.choices,
        default=NumberFormat.GROUPED,
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Preferences for {self.user}"
