from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from datasets.models import CleanedDataset, Dataset


class AnalysisResult(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="analysis_results",
    )
    dataset = models.ForeignKey(
        Dataset,
        on_delete=models.CASCADE,
        related_name="analysis_results",
    )
    title = models.CharField(max_length=255)
    analysis_type = models.CharField(max_length=100)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    result = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class SavedVisualization(models.Model):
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

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="saved_visualizations",
    )
    dataset = models.ForeignKey(
        Dataset,
        on_delete=models.CASCADE,
        related_name="saved_visualizations",
    )
    cleaned_dataset = models.ForeignKey(
        CleanedDataset,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="saved_visualizations",
    )
    dataset_version = models.CharField(max_length=80, default="original")
    name = models.CharField(max_length=160)
    name_is_custom = models.BooleanField(default=True)
    title_is_custom = models.BooleanField(default=True)
    chart_type = models.CharField(max_length=30, choices=ChartType.choices)
    configuration = models.JSONField(default=dict)
    filters = models.JSONField(default=dict, blank=True)
    aggregation_settings = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    def clean(self):
        super().clean()
        if self.dataset_id and self.owner_id:
            if self.dataset.owner_id != self.owner_id:
                raise ValidationError(
                    {"owner": "The dataset must belong to the visualization owner."}
                )
        if self.cleaned_dataset_id:
            if self.cleaned_dataset.original_dataset_id != self.dataset_id:
                raise ValidationError(
                    {
                        "cleaned_dataset": (
                            "The cleaned version must belong to the selected dataset."
                        )
                    }
                )
            if self.cleaned_dataset.owner_id != self.owner_id:
                raise ValidationError(
                    {
                        "cleaned_dataset": (
                            "The cleaned version must belong to the visualization owner."
                        )
                    }
                )
            expected_version = f"cleaned:{self.cleaned_dataset_id}"
            if self.dataset_version != expected_version:
                raise ValidationError(
                    {"dataset_version": "The selected dataset version is inconsistent."}
                )
        elif self.dataset_version != "original":
            raise ValidationError(
                {"dataset_version": "The saved chart references a missing version."}
            )

    def __str__(self):
        return self.name


class AssistantConversation(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="assistant_conversations",
    )
    dataset = models.ForeignKey(
        Dataset,
        on_delete=models.CASCADE,
        related_name="assistant_conversations",
    )
    cleaned_dataset = models.ForeignKey(
        CleanedDataset,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="assistant_conversations",
    )
    dataset_version = models.CharField(max_length=80, default="original")
    title = models.CharField(max_length=120, default="New chat")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    def clean(self):
        super().clean()
        if self.dataset_id and self.owner_id:
            if self.dataset.owner_id != self.owner_id:
                raise ValidationError(
                    {"owner": "The dataset must belong to the conversation owner."}
                )
        if self.cleaned_dataset_id:
            if self.cleaned_dataset.original_dataset_id != self.dataset_id:
                raise ValidationError(
                    {
                        "cleaned_dataset": (
                            "The cleaned version must belong to the selected dataset."
                        )
                    }
                )
            if self.cleaned_dataset.owner_id != self.owner_id:
                raise ValidationError(
                    {
                        "cleaned_dataset": (
                            "The cleaned version must belong to the conversation owner."
                        )
                    }
                )
            if self.dataset_version != f"cleaned:{self.cleaned_dataset_id}":
                raise ValidationError(
                    {"dataset_version": "The conversation version is inconsistent."}
                )
        elif self.dataset_version != "original":
            raise ValidationError(
                {"dataset_version": "The selected dataset version is unavailable."}
            )

    def __str__(self):
        return self.title


class AssistantMessage(models.Model):
    class Role(models.TextChoices):
        USER = "user", "User"
        ASSISTANT = "assistant", "Assistant"

    class AnswerType(models.TextChoices):
        DATASET_GROUNDED = "dataset_grounded", "Dataset-grounded"
        GENERAL = "general", "General explanation"

    conversation = models.ForeignKey(
        AssistantConversation,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    role = models.CharField(max_length=12, choices=Role.choices)
    content = models.TextField()
    answer_type = models.CharField(
        max_length=24,
        choices=AnswerType.choices,
        default=AnswerType.GENERAL,
    )
    observations = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.get_role_display()} message in {self.conversation}"
