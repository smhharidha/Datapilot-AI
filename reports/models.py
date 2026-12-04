from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from datasets.models import Dataset


class Report(models.Model):
    class ReportType(models.TextChoices):
        OVERVIEW = "dataset_overview", "Dataset overview"
        DATA_QUALITY = "data_quality", "Data quality"
        EXPLORATORY = "eda", "Exploratory data analysis"
        VISUALIZATIONS = "visualizations", "Visualization"
        AI_INSIGHTS = "ai_insights", "AI insights"
        COMPREHENSIVE = "comprehensive", "Comprehensive analysis"
        CUSTOM = "custom", "Custom report"

    class ReportFormat(models.TextChoices):
        PDF = "pdf", "PDF"
        EXCEL = "xlsx", "Excel workbook"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reports",
    )
    dataset = models.ForeignKey(
        Dataset,
        on_delete=models.SET_NULL,
        related_name="reports",
        null=True,
        blank=True,
    )
    dataset_version = models.CharField(max_length=80, default="original")
    title = models.CharField(max_length=255)
    report_type = models.CharField(
        max_length=30,
        choices=ReportType.choices,
        default=ReportType.COMPREHENSIVE,
    )
    report_format = models.CharField(
        max_length=10,
        choices=ReportFormat.choices,
        default=ReportFormat.PDF,
    )
    sections = models.JSONField(default=list, blank=True)
    configuration = models.JSONField(default=dict, blank=True)
    file = models.FileField(upload_to="reports/%Y/%m/%d", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self):
        super().clean()
        if self.dataset_id and self.owner_id:
            if self.dataset.owner_id != self.owner_id:
                raise ValidationError(
                    {"owner": "The dataset must belong to the report owner."}
                )

    def __str__(self):
        return self.title
