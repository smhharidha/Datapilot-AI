import asyncio
import tempfile

import httpx
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from unittest.mock import patch

from datasets.models import CleanedDataset, Dataset
from services.analytics_api.main import app as analytics_api


User = get_user_model()
SOURCE_CSV = b"City,Score\n North ,10\nNorth,10\nSouth,15\n,\n"


class CleaningWorkspaceTests(TestCase):
    def setUp(self):
        self.temporary_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.temporary_media.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        self.user = User.objects.create_user(
            username="cleaning_owner",
            email="cleaning@example.com",
            password="Secure-Clean!481",
        )
        self.client.force_login(self.user)
        self.dataset = Dataset.objects.create(
            owner=self.user,
            name="City metrics",
            original_file_name="city-metrics.csv",
            file=SimpleUploadedFile(
                "city-metrics.csv",
                SOURCE_CSV,
                content_type="text/csv",
            ),
            file_format=Dataset.FileFormat.CSV,
            row_count=4,
            column_count=2,
            preview_columns=["City", "Score"],
            preview_data=[
                [" North ", "10"],
                ["North", "10"],
                ["South", "15"],
                [None, None],
            ],
        )

    def _asgi_post(self, url, *, headers, files, data, timeout):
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
            patch("dashboard.cleaning.requests.post", side_effect=self._asgi_post),
            patch("dashboard.cleaning_views.fastapi_is_connected", return_value=True),
        )

    def test_workspace_is_owner_scoped_and_has_a_real_empty_state(self):
        other_user = User.objects.create_user(
            username="other_cleaning_owner",
            email="other-cleaning@example.com",
            password="Secure-Clean!481",
        )
        Dataset.objects.create(owner=other_user, name="Private other dataset")

        with patch(
            "dashboard.cleaning_views.fastapi_is_connected",
            return_value=False,
        ):
            page = self.client.get(reverse("dashboard:cleaning"))

        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "City metrics")
        self.assertNotContains(page, "Private other dataset")
        self.assertContains(page, "Data Cleaning")
        self.assertNotContains(
            page,
            'Data Cleaning</span><span class="nav-soon">SOON',
        )

        empty_user = User.objects.create_user(
            username="empty_cleaning_user",
            email="empty-cleaning@example.com",
            password="Secure-Clean!481",
        )
        self.client.force_login(empty_user)
        with patch(
            "dashboard.cleaning_views.fastapi_is_connected",
            return_value=False,
        ):
            empty_page = self.client.get(reverse("dashboard:cleaning"))
        self.assertContains(empty_page, "No datasets to clean yet")
        self.assertNotContains(empty_page, "City metrics")
        self.assertNotContains(empty_page, "Private other dataset")

        self.client.logout()
        page = self.client.get(reverse("dashboard:cleaning"))
        self.assertEqual(page.status_code, 302)
        self.assertIn(reverse("accounts:login"), page.url)

    def test_recommend_preview_apply_and_download_keep_original_unchanged(self):
        post_patch, status_patch = self._service_patches()
        with post_patch, status_patch:
            page = self.client.get(
                reverse("dashboard:cleaning"),
                {"dataset": self.dataset.pk},
            )
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, "Data quality summary")
            self.assertContains(page, "75.0%")

            response = self.client.post(
                reverse("dashboard:cleaning"),
                {
                    "dataset_id": self.dataset.pk,
                    "action": "recommend",
                },
            )
            self.assertEqual(response.status_code, 302)
            page = self.client.get(response.url)
            self.assertContains(page, "Review recommendations")
            self.assertContains(page, "Trim leading or trailing whitespace")

            response = self.client.post(
                reverse("dashboard:cleaning"),
                {
                    "dataset_id": self.dataset.pk,
                    "action": "add_operation",
                    "operation": "drop_duplicates",
                    "keep": "first",
                    "column_index": "",
                },
            )
            page = self.client.get(response.url)
            self.assertContains(page, "Remove duplicate rows")

            response = self.client.post(
                reverse("dashboard:cleaning"),
                {
                    "dataset_id": self.dataset.pk,
                    "action": "preview",
                },
            )
            page = self.client.get(response.url)
            self.assertContains(page, "Before and after comparison")
            self.assertContains(page, "5 affected cells")
            self.assertContains(page, "Apply cleaning")
            self.dataset.refresh_from_db()
            self.assertEqual(self.dataset.status, Dataset.Status.UPLOADED)
            self.assertFalse(
                CleanedDataset.objects.filter(
                    original_dataset=self.dataset
                ).exists()
            )

            with self.dataset.file.open("rb") as source:
                original_before_apply = source.read()
            response = self.client.post(
                reverse("dashboard:cleaning"),
                {
                    "dataset_id": self.dataset.pk,
                    "action": "apply",
                },
            )
            self.assertEqual(response.status_code, 302)
            page = self.client.get(response.url)
            self.assertContains(page, "CLEANED COPY SAVED")
            self.assertContains(page, "Download cleaned dataset")

        self.dataset.refresh_from_db()
        self.assertEqual(self.dataset.status, Dataset.Status.CLEANED)
        with self.dataset.file.open("rb") as source:
            self.assertEqual(source.read(), original_before_apply)

        cleaned = CleanedDataset.objects.get(original_dataset=self.dataset)
        self.assertEqual(cleaned.owner, self.user)
        self.assertEqual(cleaned.summary["after"]["row_count"], 2)
        overview = self.client.get(reverse("dashboard:overview"))
        self.assertEqual(overview.context["cleaned_datasets"], 1)
        with cleaned.file.open("rb") as source:
            self.assertIn(b"North,10", source.read())

        download = self.client.get(
            reverse("dashboard:cleaned_download", kwargs={"pk": cleaned.pk})
        )
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download["Content-Disposition"])
        downloaded_content = b"".join(download.streaming_content)
        download.close()
        self.assertIn(b"North,10", downloaded_content)

        other_user = User.objects.create_user(
            username="download_other",
            email="download-other@example.com",
            password="Secure-Clean!481",
        )
        self.client.force_login(other_user)
        unauthorized = self.client.get(
            reverse("dashboard:cleaned_download", kwargs={"pk": cleaned.pk})
        )
        self.assertEqual(unauthorized.status_code, 404)
