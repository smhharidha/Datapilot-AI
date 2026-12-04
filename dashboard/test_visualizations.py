import asyncio
import tempfile
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from analytics.models import SavedVisualization
from datasets.models import CleanedDataset, Dataset
from services.analytics_api.main import app as analytics_api


User = get_user_model()
ORIGINAL_CSV = (
    b"category,amount,margin,date\n"
    b"A,1,1,2024-01-01\nA,2,2,2024-01-02\nB,3,1,2024-02-01\n"
)
CLEANED_CSV = (
    b"category,amount,margin,date\n"
    b"A,10,5,2024-01-01\nA,20,10,2024-01-02\nB,30,15,2024-02-01\n"
)


class VisualizationWorkspaceTests(TestCase):
    def setUp(self):
        self.temporary_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.temporary_media.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        self.user = User.objects.create_user(
            username="chart_owner",
            email="chart-owner@example.com",
            password="Secure-Chart!481",
        )
        self.client.force_login(self.user)
        self.dataset = Dataset.objects.create(
            owner=self.user,
            name="Quarterly sales",
            original_file_name="quarterly-sales.csv",
            file=SimpleUploadedFile(
                "quarterly-sales.csv",
                ORIGINAL_CSV,
                content_type="text/csv",
            ),
            file_format=Dataset.FileFormat.CSV,
            row_count=3,
            column_count=4,
            preview_columns=["category", "amount", "margin", "date"],
        )
        self.cleaned = CleanedDataset.objects.create(
            owner=self.user,
            original_dataset=self.dataset,
            file=SimpleUploadedFile(
                "quarterly-sales-cleaned.csv",
                CLEANED_CSV,
                content_type="text/csv",
            ),
            summary={"after": {"row_count": 3}},
        )

    def _asgi_post(self, url, *, headers, files, data, timeout):
        _ = timeout
        path = httpx.URL(url).path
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
            patch(
                "dashboard.visualization_views.fastapi_is_connected",
                return_value=True,
            ),
        )

    def test_workspace_is_owner_scoped_and_defaults_to_latest_cleaned_version(self):
        other_user = User.objects.create_user(
            username="other_chart_owner",
            email="other-chart@example.com",
            password="Secure-Chart!481",
        )
        Dataset.objects.create(owner=other_user, name="Private data")
        post_patch, status_patch = self._service_patches()
        with post_patch, status_patch:
            response = self.client.get(reverse("dashboard:visualizations"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["selected_version_key"],
            f"cleaned:{self.cleaned.pk}",
        )
        self.assertContains(response, "Recommended charts")
        self.assertContains(response, "Interactive visualizations")
        self.assertNotContains(response, "Private data")
        self.assertNotContains(response, "Visualizations</span><span class=\"nav-soon\">SOON")
        self.assertContains(response, "Saved visualizations")

    def test_chart_save_reopen_and_png_download_controls_use_exact_version(self):
        post_patch, status_patch = self._service_patches()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("dashboard:visualizations"),
                {
                    "action": "save_new",
                    "dataset_id": self.dataset.pk,
                    "version": f"cleaned:{self.cleaned.pk}",
                    "chart_type": "bar",
                    "x_column": "category",
                    "y_column": "amount",
                    "aggregation": "sum",
                    "title": "Cleaned totals",
                    "title_is_custom": "true",
                    "chart_name": "Saved cleaned totals",
                    "chart_name_is_custom": "true",
                    "top_n": "30",
                    "sort_order": "desc",
                },
            )
            self.assertEqual(response.status_code, 302)
            chart = SavedVisualization.objects.get(owner=self.user)
            self.assertEqual(chart.dataset, self.dataset)
            self.assertEqual(chart.cleaned_dataset, self.cleaned)
            self.assertEqual(chart.dataset_version, f"cleaned:{self.cleaned.pk}")
            self.assertEqual(chart.configuration["aggregation"], "sum")
            self.assertEqual(chart.name, "Saved cleaned totals")

            reopened = self.client.get(response.url)
            self.assertEqual(reopened.status_code, 200)
            self.assertContains(reopened, "Saved cleaned totals")
            self.assertContains(reopened, "Download PNG")
            chart_result = reopened.context["chart_result"]
            trace = chart_result["figure"]["data"][0]
            self.assertEqual(trace["x"], ["A", "B"])
            self.assertEqual(trace["y"], [30.0, 30.0])
            self.assertEqual(chart_result["rows_displayed"], 2)

    def test_saved_chart_can_be_renamed_and_deleted_by_owner(self):
        chart = SavedVisualization.objects.create(
            owner=self.user,
            dataset=self.dataset,
            cleaned_dataset=self.cleaned,
            dataset_version=f"cleaned:{self.cleaned.pk}",
            name="Old name",
            chart_type=SavedVisualization.ChartType.BAR,
            configuration={
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "sum",
                "title": "Old chart",
            },
        )
        response = self.client.post(
            reverse("dashboard:visualizations"),
            {
                "action": "rename",
                "saved_id": chart.pk,
                "chart_name": "Renamed chart",
            },
        )
        self.assertEqual(response.status_code, 302)
        chart.refresh_from_db()
        self.assertEqual(chart.name, "Renamed chart")

        response = self.client.post(
            reverse("dashboard:visualizations"),
            {"action": "delete", "saved_id": chart.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SavedVisualization.objects.filter(pk=chart.pk).exists())

    def test_other_users_saved_charts_and_datasets_are_not_accessible(self):
        other_user = User.objects.create_user(
            username="private_chart_owner",
            email="private-chart@example.com",
            password="Secure-Chart!481",
        )
        other_dataset = Dataset.objects.create(owner=other_user, name="Private")
        private_chart = SavedVisualization.objects.create(
            owner=other_user,
            dataset=other_dataset,
            name="Private chart",
            chart_type=SavedVisualization.ChartType.HISTOGRAM,
            configuration={"chart_type": "histogram", "x_column": "amount"},
        )
        response = self.client.get(
            reverse("dashboard:visualizations"),
            {"saved": private_chart.pk},
        )
        self.assertEqual(response.status_code, 404)

        response = self.client.get(
            reverse("dashboard:visualizations"),
            {"dataset": other_dataset.pk},
        )
        self.assertEqual(response.status_code, 404)

    def test_original_version_and_invalid_chart_configuration(self):
        post_patch, status_patch = self._service_patches()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("dashboard:visualizations"),
                {
                    "action": "generate",
                    "dataset_id": self.dataset.pk,
                    "version": "original",
                    "chart_type": "scatter",
                    "x_column": "category",
                    "y_column": "amount",
                    "top_n": "30",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Scatter plots require numerical columns")
        self.assertEqual(SavedVisualization.objects.count(), 0)

    def test_generate_action_calls_fastapi_and_renders_the_returned_figure(self):
        post_patch, status_patch = self._service_patches()
        with post_patch as analytics_post, status_patch:
            response = self.client.post(
                reverse("dashboard:visualizations"),
                {
                    "action": "generate",
                    "dataset_id": self.dataset.pk,
                    "version": f"cleaned:{self.cleaned.pk}",
                    "chart_type": "bar",
                    "x_column": "category",
                    "y_column": "amount",
                    "aggregation": "sum",
                    "title": "Cleaned totals",
                    "top_n": "30",
                    "sort_order": "none",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["chart_error"])
        self.assertEqual(
            response.context["chart_result"]["figure"]["data"][0]["x"],
            ["A", "B"],
        )
        self.assertEqual(
            response.context["chart_result"]["figure"]["data"][0]["y"],
            [30.0, 30.0],
        )
        self.assertContains(response, 'id="visualization-figure-data"')
        self.assertTrue(
            any(
                "/internal/v1/visualizations/generate" in call.args[0]
                for call in analytics_post.call_args_list
            )
        )

    def test_suggested_chart_link_generates_with_selected_dataset_version(self):
        post_patch, status_patch = self._service_patches()
        with post_patch as analytics_post, status_patch:
            response = self.client.get(
                reverse("dashboard:visualizations"),
                {
                    "dataset": self.dataset.pk,
                    "version": f"cleaned:{self.cleaned.pk}",
                    "generate": "1",
                    "chart_type": "bar",
                    "x_column": "category",
                    "y_column": "amount",
                    "aggregation": "sum",
                    "title": "Amount by category",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["chart_error"])
        self.assertEqual(
            response.context["chart_configuration"]["chart_type"],
            "bar",
        )
        self.assertEqual(
            response.context["chart_result"]["figure"]["data"][0]["y"],
            [30.0, 30.0],
        )
        self.assertTrue(
            any(
                "/internal/v1/visualizations/generate" in call.args[0]
                for call in analytics_post.call_args_list
            )
        )

    def test_missing_submit_action_is_reported_and_configuration_is_preserved(self):
        post_patch, status_patch = self._service_patches()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("dashboard:visualizations"),
                {
                    "dataset_id": self.dataset.pk,
                    "version": f"cleaned:{self.cleaned.pk}",
                    "chart_type": "bar",
                    "x_column": "category",
                    "y_column": "amount",
                    "aggregation": "sum",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The chart action was not received")
        self.assertEqual(
            response.context["chart_configuration"]["x_column"],
            "category",
        )
        self.assertEqual(
            response.context["selected_version_key"],
            f"cleaned:{self.cleaned.pk}",
        )
