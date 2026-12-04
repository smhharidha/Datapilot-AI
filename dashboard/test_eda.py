import asyncio
import tempfile
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from analytics.models import AnalysisResult
from datasets.models import CleanedDataset, Dataset
from services.analytics_api.main import app as analytics_api


User = get_user_model()
ORIGINAL_CSV = (
    b"category,amount,date\nA,1,2024-01-01\nA,2,2024-01-02\nB,3,2024-02-01\n"
)
CLEANED_CSV = (
    b"category,amount,date\nA,10,2024-01-01\nA,20,2024-01-02\nB,30,2024-02-01\n"
)


class ExploratoryAnalysisWorkspaceTests(TestCase):
    def setUp(self):
        self.temporary_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.temporary_media.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        self.user = User.objects.create_user(
            username="eda_owner",
            email="eda-owner@example.com",
            password="Secure-EDA!481",
        )
        self.client.force_login(self.user)
        self.dataset = Dataset.objects.create(
            owner=self.user,
            name="Monthly orders",
            original_file_name="monthly-orders.csv",
            file=SimpleUploadedFile(
                "monthly-orders.csv",
                ORIGINAL_CSV,
                content_type="text/csv",
            ),
            file_format=Dataset.FileFormat.CSV,
            row_count=3,
            column_count=3,
            preview_columns=["category", "amount", "date"],
        )
        self.cleaned = CleanedDataset.objects.create(
            owner=self.user,
            original_dataset=self.dataset,
            file=SimpleUploadedFile(
                "monthly-orders-cleaned.csv",
                CLEANED_CSV,
                content_type="text/csv",
            ),
            summary={"after": {"row_count": 3}},
        )

    def _asgi_post(self, url, *, headers, files, data, timeout):
        _ = timeout
        path = url.split("http://127.0.0.1:8001", 1)[1]
        filename, file_handle, content_type = files["file"]
        content = file_handle.read()
        file_handle.seek(0)

        async def send():
            transport = httpx.ASGITransport(app=analytics_api)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                return await client.post(
                    path,
                    headers=headers,
                    files={"file": (filename, content, content_type)},
                    data=data,
                )

        return asyncio.run(send())

    def _service_patches(self):
        return (
            patch(
                "dashboard.analytics_service.requests.post",
                side_effect=self._asgi_post,
            ),
            patch("dashboard.eda_views.fastapi_is_connected", return_value=True),
        )

    def test_workspace_is_owner_scoped_and_defaults_to_latest_cleaned_version(self):
        other_user = User.objects.create_user(
            username="other_eda_owner",
            email="other-eda@example.com",
            password="Secure-EDA!481",
        )
        Dataset.objects.create(owner=other_user, name="Private dataset")

        post_patch, status_patch = self._service_patches()
        with post_patch, status_patch:
            response = self.client.get(reverse("dashboard:exploration"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["selected_version_key"],
            f"cleaned:{self.cleaned.pk}",
        )
        self.assertContains(response, "Monthly orders")
        self.assertContains(response, "Cleaned version")
        self.assertContains(response, "Dataset overview")
        self.assertNotContains(response, "Private dataset")
        self.assertNotContains(response, "Exploratory Analysis</span><span class=\"nav-soon\">SOON")

        response = self.client.get(
            reverse("dashboard:exploration"),
            {"dataset": Dataset.objects.filter(owner=other_user).first().pk},
        )
        self.assertEqual(response.status_code, 404)

    def test_full_analysis_persists_versioned_results_and_history(self):
        with self.dataset.file.open("rb") as source:
            original_before = source.read()
        with self.cleaned.file.open("rb") as source:
            cleaned_before = source.read()

        post_patch, status_patch = self._service_patches()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("dashboard:exploration"),
                {
                    "dataset_id": self.dataset.pk,
                    "version": f"cleaned:{self.cleaned.pk}",
                    "analysis_type": "full",
                },
            )
            self.assertEqual(response.status_code, 302)
            result_record = AnalysisResult.objects.get(owner=self.user)
            self.assertEqual(result_record.status, AnalysisResult.Status.COMPLETED)
            self.assertEqual(
                result_record.result["version_key"],
                f"cleaned:{self.cleaned.pk}",
            )
            self.assertEqual(
                result_record.result["analysis"]["numerical_statistics"][0]["sum"],
                60.0,
            )

            page = self.client.get(response.url)
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, "Full exploratory analysis")
            self.assertContains(page, "Statistical observations")
            self.assertContains(page, "Correlation heatmap")
            self.assertContains(page, "Analysis history")
            self.assertContains(page, "monthly-orders-cleaned.csv")

        with self.dataset.file.open("rb") as source:
            self.assertEqual(source.read(), original_before)
        with self.cleaned.file.open("rb") as source:
            self.assertEqual(source.read(), cleaned_before)
