from django.conf import settings
from django.db import models


class Dataset(models.Model):
    class FileFormat(models.TextChoices):
        CSV = "csv", "CSV"
        XLSX = "xlsx", "Excel workbook"

    class Status(models.TextChoices):
        UPLOADED = "uploaded", "Uploaded"
        CLEANED = "cleaned", "Cleaned"
        ANALYZED = "analyzed", "Analyzed"
        FAILED = "failed", "Failed"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="datasets",
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    original_file_name = models.CharField(max_length=255, blank=True)
    file = models.FileField(upload_to="datasets/%Y/%m/%d", blank=True)
    file_format = models.CharField(
        max_length=10,
        choices=FileFormat.choices,
        default=FileFormat.CSV,
    )
    file_size = models.PositiveBigIntegerField(default=0)
    selected_worksheet = models.CharField(max_length=255, blank=True)
    row_count = models.PositiveBigIntegerField(default=0)
    column_count = models.PositiveIntegerField(default=0)
    preview_columns = models.JSONField(default=list, blank=True)
    preview_data = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.UPLOADED,
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return self.name

    @property
    def display_status(self):
        from analytics.models import AnalysisResult

        analysis_results = getattr(self, "status_analysis_results", None)
        if analysis_results is None:
            analysis_results = list(
                self.analysis_results.filter(
                    owner_id=self.owner_id,
                    status__in=(
                        AnalysisResult.Status.COMPLETED,
                        AnalysisResult.Status.FAILED,
                    ),
                )
                .order_by("-created_at", "-pk")[:1]
            )
        if analysis_results:
            latest_status = analysis_results[0].status
            if latest_status == AnalysisResult.Status.COMPLETED:
                return self.Status.ANALYZED
            if latest_status == AnalysisResult.Status.FAILED:
                return self.Status.FAILED
        return self.status

    @property
    def display_status_label(self):
        return dict(self.Status.choices).get(
            self.display_status,
            self.display_status.title(),
        )

    @property
    def display_status_class(self):
        return f"dataset-status-badge dataset-status-{self.display_status}"

    @property
    def latest_cleaned_version(self):
        versions = getattr(self, "owned_cleaned_versions", None)
        if versions is not None:
            return versions[0] if versions else None
        return self.cleaned_versions.filter(owner_id=self.owner_id).first()

    @property
    def latest_cleaned_row_count(self):
        version = self.latest_cleaned_version
        if version is None or not isinstance(version.summary, dict):
            return None
        after = version.summary.get("after")
        if not isinstance(after, dict):
            return None
        row_count = after.get("row_count")
        return (
            row_count
            if isinstance(row_count, int) and not isinstance(row_count, bool)
            else None
        )


class CleanedDataset(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="cleaned_datasets",
    )
    original_dataset = models.ForeignKey(
        Dataset,
        on_delete=models.CASCADE,
        related_name="cleaned_versions",
    )
    file = models.FileField(upload_to="cleaned_datasets/%Y/%m/%d")
    file_format = models.CharField(max_length=10, default="csv")
    file_size = models.PositiveBigIntegerField(default=0)
    operations = models.JSONField(default=list)
    summary = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Cleaned {self.original_dataset.name}"
