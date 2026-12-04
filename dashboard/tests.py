import asyncio
from unittest.mock import patch

from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from accounts.models import UserPreference

from analytics.models import (
    AnalysisResult,
    AssistantConversation,
    SavedVisualization,
)
from datasets.models import CleanedDataset, Dataset
from reports.models import Report
from services.analytics_api.main import app as analytics_api

User = get_user_model()


class DashboardTests(TestCase):
    def setUp(self):
        cache.delete("datapilot-fastapi-health:http://127.0.0.1:8001")
        self.user = User.objects.create_user(
            username="avery",
            email="avery@example.com",
            first_name="Avery",
            last_name="Morgan",
            password="Rainy-Day!4821",
        )
        self.client.force_login(self.user)

    @patch("dashboard.views.requests.get")
    def test_dashboard_shows_connected_api_status(self, mock_get):
        async def request_api():
            transport = httpx.ASGITransport(app=analytics_api)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as api_client:
                return await api_client.get("/health"), await api_client.get("/docs")

        health, docs = asyncio.run(request_api())
        mock_get.return_value = health
        page = self.client.get(reverse("dashboard:overview"))

        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")
        self.assertEqual(docs.status_code, 200)
        self.assertIn("swagger-ui", docs.text.lower())
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Connected")
        mock_get.assert_called_once_with(
            "http://127.0.0.1:8001/health",
            timeout=1.5,
        )

    @patch("dashboard.views.requests.get")
    def test_api_health_check_is_reused_within_short_cache_window(self, mock_get):
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {"status": "ok"}

        from .views import fastapi_is_connected

        self.assertTrue(fastapi_is_connected())
        self.assertTrue(fastapi_is_connected())

        mock_get.assert_called_once()

    def test_dashboard_shows_real_empty_counts_and_empty_states(self):
        page = self.client.get(reverse("dashboard:overview"))

        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["total_datasets"], 0)
        self.assertEqual(page.context["cleaned_datasets"], 0)
        self.assertEqual(page.context["completed_analyses"], 0)
        self.assertEqual(page.context["generated_reports"], 0)
        self.assertEqual(page.context["saved_visualizations"], 0)
        self.assertEqual(page.context["ai_conversations"], 0)
        self.assertContains(page, "No datasets yet")
        self.assertContains(page, "No reports yet")
        self.assertContains(page, "Good to see you, Avery Morgan")

    def test_dashboard_counts_and_lists_only_the_current_users_records(self):
        dataset = Dataset.objects.create(
            owner=self.user,
            name="My sales data",
            status=Dataset.Status.CLEANED,
        )
        CleanedDataset.objects.create(
            owner=self.user,
            original_dataset=dataset,
            file="cleaned_datasets/test/sales-cleaned.csv",
            summary={"after": {"row_count": 1}},
        )
        AnalysisResult.objects.create(
            owner=self.user,
            dataset=dataset,
            title="Sales summary",
            analysis_type="summary",
            status=AnalysisResult.Status.COMPLETED,
        )
        Report.objects.create(owner=self.user, title="Sales report")
        SavedVisualization.objects.create(
            owner=self.user,
            dataset=dataset,
            name="Sales by city",
            chart_type=SavedVisualization.ChartType.BAR,
        )
        AssistantConversation.objects.create(
            owner=self.user,
            dataset=dataset,
            title="Sales questions",
        )

        other_user = User.objects.create_user(
            username="other",
            email="other@example.com",
            password="Rainy-Day!4821",
        )
        other_dataset = Dataset.objects.create(
            owner=other_user,
            name="Private dataset",
            status=Dataset.Status.CLEANED,
        )
        AnalysisResult.objects.create(
            owner=other_user,
            dataset=other_dataset,
            title="Private analysis",
            analysis_type="summary",
            status=AnalysisResult.Status.COMPLETED,
        )
        Report.objects.create(owner=other_user, title="Private report")
        SavedVisualization.objects.create(
            owner=other_user,
            dataset=other_dataset,
            name="Private chart",
            chart_type=SavedVisualization.ChartType.BAR,
        )
        AssistantConversation.objects.create(
            owner=other_user,
            dataset=other_dataset,
            title="Private chat",
        )

        page = self.client.get(reverse("dashboard:overview"))

        self.assertEqual(page.context["total_datasets"], 1)
        self.assertEqual(page.context["cleaned_datasets"], 1)
        self.assertEqual(page.context["completed_analyses"], 1)
        self.assertEqual(page.context["generated_reports"], 1)
        self.assertEqual(page.context["saved_visualizations"], 1)
        self.assertEqual(page.context["ai_conversations"], 1)
        self.assertContains(page, "My sales data")
        self.assertContains(page, "Sales report")
        self.assertNotContains(page, "Private dataset")
        self.assertNotContains(page, "Private report")

    def test_visualization_workspace_uses_saved_chart_and_dataset_preferences(self):
        dataset = Dataset.objects.create(owner=self.user, name="Chart data")
        UserPreference.objects.create(
            user=self.user,
            default_dataset_version=UserPreference.DatasetVersion.ORIGINAL,
            preferred_chart_type=UserPreference.ChartType.PIE,
        )
        response_data = {"columns": [], "recommendations": []}
        with (
            patch(
                "dashboard.visualization_views.request_visualization_service",
                return_value=response_data,
            ),
            patch(
                "dashboard.visualization_views.fastapi_is_connected",
                return_value=True,
            ),
        ):
            response = self.client.get(reverse("dashboard:visualizations"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_version_key"], "original")
        self.assertEqual(response.context["chart_configuration"]["chart_type"], "pie")
        self.assertContains(response, f'value="pie" selected')

    def test_new_assistant_conversation_uses_saved_dataset_version_preference(self):
        dataset = Dataset.objects.create(owner=self.user, name="Assistant data")
        UserPreference.objects.create(
            user=self.user,
            default_dataset_version=UserPreference.DatasetVersion.ORIGINAL,
        )

        response = self.client.post(
            reverse("dashboard:assistant"),
            {
                "action": "new",
                "dataset_id": dataset.pk,
                "version": "",
            },
        )

        self.assertEqual(response.status_code, 302)
        conversation = AssistantConversation.objects.get(owner=self.user)
        self.assertEqual(conversation.dataset_version, "original")

    @patch("reports.views.fastapi_is_connected", return_value=True)
    def test_reports_workspace_is_protected_and_activated(self, _mock_status):
        page = self.client.get(reverse("reports:workspace"))

        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "AUTOMATED REPORTING")
        self.assertContains(page, "No datasets available")
        self.assertNotContains(page, "Reports is coming soon")
        self.assertNotContains(page, "Reports</span><span class=\"nav-soon\">SOON")
