import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pandas as pd
from config.settings import FASTAPI_INTERNAL_TOKEN
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from analytics.models import AssistantConversation
from datasets.models import CleanedDataset, Dataset
from .assistant_views import _conversation_title_from_question
from services.analytics_api.assistant import (
    execute_analytical_tool,
    run_assistant_chat,
)
from services.analytics_api.assistant_schemas import (
    AssistantChatRequest,
    AssistantStatusResponse,
)
from services.analytics_api.main import app as analytics_api

from .assistant_service import get_assistant_status


User = get_user_model()


class AssistantToolTests(SimpleTestCase):
    def setUp(self):
        self.dataframe = pd.DataFrame(
            {
                "product": ["Laptop", "Laptop", "Mobile"],
                "price": [100, 15, 75],
                "id": [1, 2, 3],
            }
        )

    def test_group_by_returns_calculated_values(self):
        result = execute_analytical_tool(
            self.dataframe,
            "group_by",
            {
                "group_column": "product",
                "value_column": "price",
                "aggregation": "sum",
            },
        )

        self.assertEqual(
            result["rows"],
            [
                {"group": "Laptop", "value": 115},
                {"group": "Mobile", "value": 75},
            ],
        )

    def test_numeric_identifier_is_excluded_unless_explicitly_requested(self):
        default_result = execute_analytical_tool(
            self.dataframe,
            "numerical_statistics",
            {},
        )
        included_result = execute_analytical_tool(
            self.dataframe,
            "numerical_statistics",
            {"columns": ["id"], "include_identifiers": True},
        )

        self.assertEqual(
            [item["column"] for item in default_result["statistics"]],
            ["price"],
        )
        self.assertEqual(
            [item["column"] for item in included_result["statistics"]],
            ["id"],
        )

    def test_invalid_columns_and_unregistered_tools_are_rejected(self):
        with self.assertRaises(ValueError):
            execute_analytical_tool(
                self.dataframe,
                "column_information",
                {"column": "not-a-column"},
            )
        with self.assertRaises(ValueError):
            execute_analytical_tool(self.dataframe, "arbitrary_code", {})

    @patch("services.analytics_api.assistant.Groq")
    @patch("services.analytics_api.assistant.app_settings.GROQ_API_KEY", "")
    def test_missing_api_key_returns_setup_status_without_external_call(
        self,
        groq_client,
    ):
        response = run_assistant_chat(
            self.dataframe,
            AssistantChatRequest(question="Summarize this dataset."),
        )

        self.assertEqual(response.status, "unavailable")
        self.assertIn("GROQ_API_KEY", response.error_message)
        groq_client.assert_not_called()

    @patch("services.analytics_api.assistant.Groq")
    @patch(
        "services.analytics_api.assistant.app_settings.GROQ_API_KEY",
        "test-key-not-sent",
    )
    def test_chat_executes_validated_tools_before_returning_dataset_claims(
        self,
        groq_client,
    ):
        tool_call = SimpleNamespace(
            id="tool-call-1",
            function=SimpleNamespace(
                name="group_by",
                arguments=json.dumps(
                    {
                        "group_column": "product",
                        "value_column": "price",
                        "aggregation": "sum",
                    }
                ),
            ),
        )
        tool_response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=None,
                        tool_calls=[tool_call],
                    )
                )
            ]
        )
        final_response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="Laptop totals 115.",
                        tool_calls=None,
                    )
                )
            ]
        )
        groq_client.return_value.chat.completions.create.side_effect = [
            tool_response,
            final_response,
        ]

        response = run_assistant_chat(
            self.dataframe,
            AssistantChatRequest(
                question="What is the total price for each product?"
            ),
        )

        self.assertEqual(response.status, "ok")
        self.assertEqual(response.answer, "Laptop totals 115.")
        self.assertEqual(response.answer_type, "dataset_grounded")
        self.assertEqual(
            response.observations[0]["data"]["rows"][0],
            {"group": "Laptop", "value": 115},
        )
        self.assertEqual(
            groq_client.return_value.chat.completions.create.call_count,
            2,
        )


class AssistantApiIntegrationTests(SimpleTestCase):
    def test_internal_status_endpoint_reports_configuration_without_key_data(self):
        async def make_request():
            transport = httpx.ASGITransport(app=analytics_api)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                return await client.get(
                    "/internal/v1/assistant/status",
                    headers={
                        "X-DataPilot-Internal-Token": FASTAPI_INTERNAL_TOKEN
                    },
                )

        with patch(
            "services.analytics_api.main.app_settings.GROQ_API_KEY",
            "test-key-not-sent",
        ):
            response = asyncio.run(make_request())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"configured": True, "model": "openai/gpt-oss-20b"},
        )

    def test_internal_status_endpoint_requires_internal_authentication(self):
        async def make_request():
            transport = httpx.ASGITransport(app=analytics_api)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                return await client.get("/internal/v1/assistant/status")

        response = asyncio.run(make_request())

        self.assertEqual(response.status_code, 401)

    @patch("dashboard.assistant_service.requests.get")
    def test_django_requests_assistant_status_using_internal_auth(self, mock_get):
        mock_response = mock_get.return_value
        mock_response.json.return_value = {
            "configured": True,
            "model": "openai/gpt-oss-20b",
        }

        status = get_assistant_status()

        self.assertEqual(
            status,
            AssistantStatusResponse(
                configured=True,
                model="openai/gpt-oss-20b",
            ),
        )
        self.assertEqual(
            mock_get.call_args.args[0],
            "http://127.0.0.1:8001/internal/v1/assistant/status",
        )
        self.assertEqual(
            mock_get.call_args.kwargs["headers"][
                "X-DataPilot-Internal-Token"
            ],
            FASTAPI_INTERNAL_TOKEN,
        )

    def test_internal_chat_endpoint_handles_unconfigured_groq(self):
        async def make_request():
            transport = httpx.ASGITransport(app=analytics_api)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                return await client.post(
                    "/internal/v1/assistant/chat",
                    headers={
                        "X-DataPilot-Internal-Token": FASTAPI_INTERNAL_TOKEN
                    },
                    files={
                        "file": (
                            "sample.csv",
                            b"product,price\nLaptop,115000\nMobile,75000\n",
                            "text/csv",
                        )
                    },
                    data={
                        "options": json.dumps(
                            {
                                "question": "Summarize the data.",
                                "dataset_version": "original",
                            }
                        )
                    },
                )

        with patch(
            "services.analytics_api.assistant.app_settings.GROQ_API_KEY",
            "",
        ):
            response = asyncio.run(make_request())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "unavailable")
        self.assertIn("GROQ_API_KEY", response.json()["error_message"])

    def test_internal_chat_endpoint_rejects_missing_authentication(self):
        async def make_request():
            transport = httpx.ASGITransport(app=analytics_api)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                return await client.post(
                    "/internal/v1/assistant/chat",
                    files={
                        "file": (
                            "sample.csv",
                            b"product,price\nLaptop,115000\n",
                            "text/csv",
                        )
                    },
                    data={"options": '{"question":"Summarize"}'},
                )

        response = asyncio.run(make_request())

        self.assertEqual(response.status_code, 401)


class AssistantWorkspaceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="assistant-user",
            email="assistant@example.com",
            password="Secure-Test-Password-1",
        )
        self.client.force_login(self.user)
        self.dataset = Dataset.objects.create(
            owner=self.user,
            name="My dataset",
            original_file_name="sample.csv",
            file="datasets/sample.csv",
        )
        self.cleaned = CleanedDataset.objects.create(
            owner=self.user,
            original_dataset=self.dataset,
            file="cleaned_datasets/sample-cleaned.csv",
        )

    @patch("dashboard.assistant_views.fastapi_is_connected", return_value=True)
    @patch(
        "dashboard.assistant_views.get_assistant_status",
        return_value=AssistantStatusResponse(
            configured=False,
            model="openai/gpt-oss-20b",
        ),
    )
    def test_workspace_defaults_to_latest_cleaned_and_hides_other_users_data(
        self,
        _assistant_status,
        _connection,
    ):
        other_user = User.objects.create_user(
            username="other-assistant-user",
            password="Secure-Test-Password-2",
        )
        Dataset.objects.create(owner=other_user, name="Private dataset")

        response = self.client.get(reverse("dashboard:assistant"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["selected_version_key"],
            f"cleaned:{self.cleaned.pk}",
        )
        self.assertContains(response, "Latest available version")
        self.assertContains(response, "My dataset")
        self.assertNotContains(response, "Private dataset")
        self.assertContains(response, "Setup required")

    @patch("dashboard.assistant_views.fastapi_is_connected", return_value=True)
    @patch(
        "dashboard.assistant_views.get_assistant_status",
        return_value=AssistantStatusResponse(
            configured=True,
            model="openai/gpt-oss-20b",
        ),
    )
    def test_workspace_shows_groq_status_reported_by_fastapi(
        self,
        _assistant_status,
        _connection,
    ):
        response = self.client.get(reverse("dashboard:assistant"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Groq key configured")
        self.assertContains(response, "openai/gpt-oss-20b")

    def test_conversation_titles_are_derived_without_an_ai_call(self):
        self.assertEqual(
            _conversation_title_from_question("Summarize my dataset."),
            "Dataset Summary",
        )
        self.assertEqual(
            _conversation_title_from_question(
                "Which product has the highest total price?"
            ),
            "Product Price Analysis",
        )
        self.assertEqual(
            _conversation_title_from_question(
                "Identify unusual Quantity values."
            ),
            "Quantity Outlier Analysis",
        )

    def test_new_conversation_persists_the_exact_cleaned_version(self):
        response = self.client.post(
            reverse("dashboard:assistant"),
            {
                "action": "new",
                "dataset_id": self.dataset.pk,
                "version": f"cleaned:{self.cleaned.pk}",
            },
        )

        conversation = AssistantConversation.objects.get(owner=self.user)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(conversation.dataset, self.dataset)
        self.assertEqual(conversation.cleaned_dataset, self.cleaned)
        self.assertEqual(
            conversation.dataset_version,
            f"cleaned:{self.cleaned.pk}",
        )

    @patch("dashboard.assistant_views.request_assistant_service")
    def test_first_question_sets_default_conversation_title(
        self,
        assistant_service,
    ):
        assistant_service.return_value = {
            "status": "ok",
            "answer": "The dataset has a product price comparison.",
            "answer_type": "dataset_grounded",
            "observations": [],
            "model": "configured-model",
        }
        conversation = AssistantConversation.objects.create(
            owner=self.user,
            dataset=self.dataset,
            dataset_version="original",
        )

        response = self.client.post(
            reverse(
                "dashboard:assistant_message",
                kwargs={"conversation_id": conversation.pk},
            ),
            data=json.dumps(
                {
                    "action": "send",
                    "message": "Which product has the highest total price?",
                }
            ),
            content_type="application/json",
        )

        conversation.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(conversation.title, "Product Price Analysis")
        self.assertEqual(
            response.json()["conversation_title"],
            "Product Price Analysis",
        )

    @patch("dashboard.assistant_views.request_assistant_service")
    def test_first_question_does_not_replace_a_manually_renamed_conversation(
        self,
        assistant_service,
    ):
        assistant_service.return_value = {
            "status": "ok",
            "answer": "The dataset summary is available.",
            "answer_type": "dataset_grounded",
            "observations": [],
            "model": "configured-model",
        }
        conversation = AssistantConversation.objects.create(
            owner=self.user,
            dataset=self.dataset,
            dataset_version="original",
            title="Quarterly Review",
        )

        response = self.client.post(
            reverse(
                "dashboard:assistant_message",
                kwargs={"conversation_id": conversation.pk},
            ),
            data=json.dumps(
                {"action": "send", "message": "Summarize my dataset."}
            ),
            content_type="application/json",
        )

        conversation.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(conversation.title, "Quarterly Review")

    def test_saved_observations_are_collapsed_and_have_readable_container(self):
        conversation = AssistantConversation.objects.create(
            owner=self.user,
            dataset=self.dataset,
            dataset_version="original",
        )
        conversation.messages.create(
            role="assistant",
            content="**Verified summary**",
            answer_type="dataset_grounded",
            observations=[
                {
                    "tool": "dataset_overview",
                    "data": {"row_count": 2, "column_count": 1},
                }
            ],
        )

        response = self.client.get(
            reverse("dashboard:assistant"),
            {"conversation": conversation.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "assistant-observation-results")
        self.assertContains(response, "View technical details")
        self.assertNotContains(response, '<details class="assistant-evidence" open')

    @patch("dashboard.assistant_views.request_assistant_service")
    def test_chat_uses_conversation_version_and_persists_verified_response(
        self,
        assistant_service,
    ):
        assistant_service.return_value = {
            "status": "ok",
            "answer": "The dataset has two rows.",
            "answer_type": "dataset_grounded",
            "observations": [
                {
                    "tool": "dataset_overview",
                    "data": {"row_count": 2},
                }
            ],
            "model": "configured-model",
        }
        conversation = AssistantConversation.objects.create(
            owner=self.user,
            dataset=self.dataset,
            cleaned_dataset=self.cleaned,
            dataset_version=f"cleaned:{self.cleaned.pk}",
        )

        response = self.client.post(
            reverse(
                "dashboard:assistant_message",
                kwargs={"conversation_id": conversation.pk},
            ),
            data=json.dumps(
                {"action": "send", "message": "How many rows are in this data?"}
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            assistant_service.call_args.kwargs["file_name"],
            "sample-cleaned.csv",
        )
        self.assertEqual(
            assistant_service.call_args.kwargs["options"]["dataset_version"],
            f"cleaned:{self.cleaned.pk}",
        )
        self.assertEqual(
            list(conversation.messages.values_list("role", flat=True)),
            ["user", "assistant"],
        )
        self.assertEqual(
            response.json()["assistant_message"]["observations"][0]["data"][
                "row_count"
            ],
            2,
        )

    @patch("dashboard.assistant_views.request_assistant_service")
    def test_regenerate_replaces_only_the_latest_answer(self, assistant_service):
        assistant_service.return_value = {
            "status": "ok",
            "answer": "A refreshed answer.",
            "answer_type": "dataset_grounded",
            "observations": [],
            "model": "configured-model",
        }
        conversation = AssistantConversation.objects.create(
            owner=self.user,
            dataset=self.dataset,
            dataset_version="original",
        )
        question = conversation.messages.create(
            role="user",
            content="Summarize this dataset.",
        )
        old_answer = conversation.messages.create(
            role="assistant",
            content="Old answer.",
        )

        response = self.client.post(
            reverse(
                "dashboard:assistant_message",
                kwargs={"conversation_id": conversation.pk},
            ),
            data=json.dumps({"action": "regenerate"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            conversation.messages.filter(pk=old_answer.pk).exists()
        )
        self.assertTrue(conversation.messages.filter(pk=question.pk).exists())
        self.assertEqual(conversation.messages.count(), 2)
        self.assertEqual(
            conversation.messages.order_by("-pk").first().content,
            "A refreshed answer.",
        )

    def test_clear_rename_and_delete_actions_are_scoped_to_owner(self):
        conversation = AssistantConversation.objects.create(
            owner=self.user,
            dataset=self.dataset,
            dataset_version="original",
        )
        conversation.messages.create(
            role="user",
            content="Question to clear.",
        )
        workspace_url = reverse("dashboard:assistant")

        renamed = self.client.post(
            workspace_url,
            {
                "action": "rename",
                "conversation_id": conversation.pk,
                "title": "  Sales   overview  ",
            },
        )
        conversation.refresh_from_db()
        self.assertEqual(renamed.status_code, 302)
        self.assertEqual(conversation.title, "Sales overview")

        cleared = self.client.post(
            workspace_url,
            {"action": "clear", "conversation_id": conversation.pk},
        )
        self.assertEqual(cleared.status_code, 302)
        self.assertEqual(conversation.messages.count(), 0)

        deleted = self.client.post(
            workspace_url,
            {"action": "delete", "conversation_id": conversation.pk},
        )
        self.assertEqual(deleted.status_code, 302)
        self.assertFalse(
            AssistantConversation.objects.filter(pk=conversation.pk).exists()
        )

    def test_messages_cannot_be_posted_to_another_users_conversation(self):
        other_user = User.objects.create_user(
            username="private-assistant-user",
            password="Secure-Test-Password-3",
        )
        other_dataset = Dataset.objects.create(
            owner=other_user,
            name="Private dataset",
        )
        conversation = AssistantConversation.objects.create(
            owner=other_user,
            dataset=other_dataset,
        )

        response = self.client.post(
            reverse(
                "dashboard:assistant_message",
                kwargs={"conversation_id": conversation.pk},
            ),
            data=json.dumps({"action": "send", "message": "Show its data"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 404)
