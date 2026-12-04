import asyncio
import tempfile
from io import BytesIO
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook
from reportlab.platypus import HRFlowable, KeepTogether, Preformatted

from analytics.models import (
    AnalysisResult,
    AssistantConversation,
    AssistantMessage,
    SavedVisualization,
)
from datasets.models import CleanedDataset, Dataset
from services.analytics_api.main import app as analytics_api

from accounts.models import UserPreference

from .excel import (
    _observation_text,
    _recommendation_records,
    build_report_excel,
)
from .models import Report
from .pdf import (
    _chart_details,
    _insights,
    _markdown_to_flowables,
    _statistics,
    _styles,
    _text,
)


User = get_user_model()
REPORT_CSV = (
    b"category,amount,date\n"
    b"A,10,2024-01-01\n"
    b"A,20,2024-01-15\n"
    b"B,5,2024-02-01\n"
    b"B,15,2024-02-15\n"
)


class ReportWorkspaceTests(TestCase):
    def setUp(self):
        self.temporary_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.temporary_media.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        self.user = User.objects.create_user(
            username="report_owner",
            email="report-owner@example.com",
            password="Secure-Report!481",
        )
        self.client.force_login(self.user)
        self.dataset = Dataset.objects.create(
            owner=self.user,
            name="Quarterly metrics",
            original_file_name="quarterly-metrics.csv",
            file=SimpleUploadedFile(
                "quarterly-metrics.csv",
                REPORT_CSV,
                content_type="text/csv",
            ),
            file_format=Dataset.FileFormat.CSV,
            row_count=4,
            column_count=3,
        )
        self.cleaned = CleanedDataset.objects.create(
            owner=self.user,
            original_dataset=self.dataset,
            file=SimpleUploadedFile(
                "quarterly-metrics-cleaned.csv",
                REPORT_CSV,
                content_type="text/csv",
            ),
            summary={
                "before": {
                    "row_count": 4,
                    "column_count": 3,
                    "missing_values": 1,
                    "duplicate_rows": 0,
                    "completeness": 91.67,
                },
                "after": {
                    "row_count": 4,
                    "column_count": 3,
                    "missing_values": 0,
                    "duplicate_rows": 0,
                    "completeness": 100.0,
                },
            },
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

    def _patch_service(self):
        return (
            patch(
                "dashboard.analytics_service.requests.post",
                side_effect=self._asgi_post,
            ),
            patch("reports.views.fastapi_is_connected", return_value=True),
        )

    def test_workspace_defaults_to_latest_cleaned_version_and_scopes_resources(self):
        private_user = User.objects.create_user(
            username="private_report_owner",
            email="private-report@example.com",
            password="Secure-Report!481",
        )
        Dataset.objects.create(owner=private_user, name="Private dataset")
        AnalysisResult.objects.create(
            owner=self.user,
            dataset=self.dataset,
            title="Cleaned overview",
            analysis_type="full",
            status=AnalysisResult.Status.COMPLETED,
            result={"version_key": f"cleaned:{self.cleaned.pk}"},
        )
        AnalysisResult.objects.create(
            owner=self.user,
            dataset=self.dataset,
            title="Original overview",
            analysis_type="full",
            status=AnalysisResult.Status.COMPLETED,
            result={"version_key": "original"},
        )
        get_status = patch("reports.views.fastapi_is_connected", return_value=True)
        with get_status:
            response = self.client.get(reverse("reports:workspace"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["selected_version_key"],
            f"cleaned:{self.cleaned.pk}",
        )
        self.assertContains(response, "Cleaned overview")
        self.assertNotContains(response, "Original overview")
        self.assertNotContains(response, "Private dataset")
        self.assertNotContains(response, "Reports</span><span class=\"nav-soon\">SOON")
        self.assertContains(response, "PDF Document (.pdf)")
        self.assertContains(response, "Excel Workbook (.xlsx)")

    def test_workspace_uses_saved_original_version_and_report_format_preferences(self):
        UserPreference.objects.create(
            user=self.user,
            default_dataset_version=UserPreference.DatasetVersion.ORIGINAL,
            default_report_format=UserPreference.ReportFormat.EXCEL,
        )
        with patch("reports.views.fastapi_is_connected", return_value=True):
            response = self.client.get(reverse("reports:workspace"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_version_key"], "original")
        self.assertEqual(response.context["report_format"], "xlsx")

    def test_preview_uses_exact_version_and_shows_verified_metrics(self):
        post_patch, status_patch = self._patch_service()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("reports:workspace"),
                {
                    "action": "preview",
                    "dataset_id": self.dataset.pk,
                    "version": f"cleaned:{self.cleaned.pk}",
                    "title": "Quarterly report preview",
                    "report_type": Report.ReportType.OVERVIEW,
                    "report_format": Report.ReportFormat.EXCEL,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["preview"]["overview"]["row_count"], 4)
        self.assertEqual(response.context["preview"]["overview"]["missing_values"], 0)
        self.assertEqual(
            response.context["preview"]["report_format"],
            Report.ReportFormat.EXCEL,
        )
        self.assertContains(response, "Report preview")
        self.assertContains(response, "Quarterly report preview")
        self.assertContains(response, 'name="report_format" value="xlsx"')
        self.assertContains(response, "Missing values</span><strong>0</strong>")
        self.assertEqual(Report.objects.count(), 0)

    def test_generate_pdf_and_download_are_owner_scoped(self):
        post_patch, status_patch = self._patch_service()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("reports:workspace"),
                {
                    "action": "generate",
                    "dataset_id": self.dataset.pk,
                    "version": f"cleaned:{self.cleaned.pk}",
                    "title": "Quarterly PDF",
                    "report_type": Report.ReportType.OVERVIEW,
                    "report_format": Report.ReportFormat.PDF,
                },
            )

        self.assertEqual(response.status_code, 302)
        report = Report.objects.get(owner=self.user)
        self.assertEqual(report.dataset_version, f"cleaned:{self.cleaned.pk}")
        self.assertTrue(report.file.name.endswith(".pdf"))
        download = self.client.get(
            reverse("reports:download", kwargs={"report_id": report.pk})
        )
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/pdf")
        self.assertTrue(b"".join(download.streaming_content).startswith(b"%PDF-"))

        other_user = User.objects.create_user(
            username="report_downloader",
            email="report-downloader@example.com",
            password="Secure-Report!481",
        )
        other_client = Client()
        other_client.force_login(other_user)
        self.assertEqual(
            other_client.get(
                reverse("reports:download", kwargs={"report_id": report.pk})
            ).status_code,
            404,
        )

    def test_generate_excel_and_download_are_owner_scoped(self):
        post_patch, status_patch = self._patch_service()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("reports:workspace"),
                {
                    "action": "generate",
                    "dataset_id": self.dataset.pk,
                    "version": f"cleaned:{self.cleaned.pk}",
                    "title": "Quarterly Workbook",
                    "report_type": Report.ReportType.CUSTOM,
                    "report_format": Report.ReportFormat.EXCEL,
                    "sections": [
                        "executive_summary",
                        "dataset_overview",
                        "descriptive_statistics",
                        "limitations",
                    ],
                },
            )

        self.assertEqual(response.status_code, 302)
        report = Report.objects.get(owner=self.user)
        self.assertEqual(report.report_format, Report.ReportFormat.EXCEL)
        self.assertTrue(report.file.name.endswith(".xlsx"))
        download = self.client.get(
            reverse("reports:download", kwargs={"report_id": report.pk})
        )
        self.assertEqual(download.status_code, 200)
        self.assertEqual(
            download["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn(".xlsx", download["Content-Disposition"])
        workbook_bytes = b"".join(download.streaming_content)
        self.assertTrue(workbook_bytes.startswith(b"PK"))
        workbook = load_workbook(BytesIO(workbook_bytes), data_only=False)
        self.assertIn("Executive Summary", workbook.sheetnames)
        summary = workbook["Executive Summary"]
        rows = {
            summary.cell(row, 1).value: summary.cell(row, 2).value
            for row in range(6, summary.max_row + 1)
        }
        self.assertEqual(rows["Rows"], 4)
        self.assertEqual(rows["Completeness (%)"], 100)

        other_user = User.objects.create_user(
            username="workbook_downloader",
            email="workbook-downloader@example.com",
            password="Secure-Report!481",
        )
        other_client = Client()
        other_client.force_login(other_user)
        self.assertEqual(
            other_client.get(
                reverse("reports:download", kwargs={"report_id": report.pk})
            ).status_code,
            404,
        )

    def test_report_history_actions_rename_regenerate_and_delete(self):
        workbook_bytes = build_report_excel(
            title="Before rename",
            dataset_name=self.dataset.name,
            version_label="Cleaned version",
            report_type="Custom report",
            sections=["executive_summary"],
            data={"overview": {"row_count": 4, "column_count": 3}},
        )
        report = Report.objects.create(
            owner=self.user,
            dataset=self.dataset,
            dataset_version=f"cleaned:{self.cleaned.pk}",
            title="Before rename",
            report_type=Report.ReportType.CUSTOM,
            report_format=Report.ReportFormat.EXCEL,
            sections=["executive_summary"],
            file=SimpleUploadedFile(
                "before-rename.xlsx",
                workbook_bytes,
                content_type=(
                    "application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"
                ),
            ),
        )
        workspace = self.client.get(reverse("reports:workspace"))
        self.assertContains(workspace, "Rename")
        self.assertContains(workspace, "Regenerate")
        self.assertContains(workspace, "Delete")
        previous_file = report.file.name
        response = self.client.post(
            reverse("reports:rename", kwargs={"report_id": report.pk}),
            {"title": "Renamed workbook"},
        )
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.title, "Renamed workbook")

        post_patch, status_patch = self._patch_service()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("reports:regenerate", kwargs={"report_id": report.pk})
            )
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.report_format, Report.ReportFormat.EXCEL)
        self.assertTrue(report.file.name.endswith(".xlsx"))
        self.assertFalse(report.file.storage.exists(previous_file))
        with report.file.open("rb") as generated_file:
            regenerated = load_workbook(BytesIO(generated_file.read()))
        self.assertIn("Executive Summary", regenerated.sheetnames)

        other_user = User.objects.create_user(
            username="report_action_user",
            email="report-action@example.com",
            password="Secure-Report!481",
        )
        other_client = Client()
        other_client.force_login(other_user)
        for action in ("rename", "regenerate", "delete"):
            self.assertEqual(
                other_client.post(
                    reverse(f"reports:{action}", kwargs={"report_id": report.pk}),
                    {"title": "Not allowed"},
                ).status_code,
                404,
            )

        current_file = report.file.name
        response = self.client.post(
            reverse("reports:delete", kwargs={"report_id": report.pk})
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Report.objects.filter(pk=report.pk).exists())
        self.assertFalse(report.file.storage.exists(current_file))

    def test_comprehensive_pdf_includes_selected_saved_resources(self):
        version_key = f"cleaned:{self.cleaned.pk}"
        analysis = AnalysisResult.objects.create(
            owner=self.user,
            dataset=self.dataset,
            title="Saved descriptive analysis",
            analysis_type="full",
            status=AnalysisResult.Status.COMPLETED,
            result={"version_key": version_key},
        )
        group_by = AnalysisResult.objects.create(
            owner=self.user,
            dataset=self.dataset,
            title="Saved category totals",
            analysis_type="group_by",
            status=AnalysisResult.Status.COMPLETED,
            result={
                "version_key": version_key,
                "analysis": {
                    "group_column": "category",
                    "value_column": "amount",
                    "aggregation": "sum",
                    "rows": [{"group": "A", "value": 30}],
                    "truncated": False,
                },
            },
        )
        visualization = SavedVisualization.objects.create(
            owner=self.user,
            dataset=self.dataset,
            cleaned_dataset=self.cleaned,
            dataset_version=version_key,
            name="Amount by category",
            chart_type=SavedVisualization.ChartType.BAR,
            configuration={
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "sum",
            },
        )
        conversation = AssistantConversation.objects.create(
            owner=self.user,
            dataset=self.dataset,
            cleaned_dataset=self.cleaned,
            dataset_version=version_key,
            title="Amount insights",
        )
        AssistantMessage.objects.create(
            conversation=conversation,
            role=AssistantMessage.Role.ASSISTANT,
            content="The measured amount total is 50.",
            observations=[{"label": "Sum", "value": 50}],
        )
        post_patch, status_patch = self._patch_service()
        with post_patch, status_patch:
            response = self.client.post(
                reverse("reports:workspace"),
                {
                    "action": "generate",
                    "dataset_id": self.dataset.pk,
                    "version": version_key,
                    "title": "Comprehensive quarterly report",
                    "report_type": Report.ReportType.COMPREHENSIVE,
                    "report_format": Report.ReportFormat.PDF,
                    "analysis_ids": [str(analysis.pk), str(group_by.pk)],
                    "visualization_ids": [str(visualization.pk)],
                    "conversation_ids": [str(conversation.pk)],
                },
            )

        self.assertEqual(response.status_code, 302)
        report = Report.objects.get(owner=self.user)
        self.assertEqual(
            report.configuration["visualization_ids"],
            [visualization.pk],
        )
        self.assertIn("group_by_analysis", report.sections)
        with report.file.open("rb") as generated_pdf:
            self.assertTrue(generated_pdf.read().startswith(b"%PDF-"))


class ReportPDFFormattingTests(SimpleTestCase):
    def test_numbers_use_readable_business_formatting(self):
        self.assertEqual(_text(26111.111111), "26,111.11")
        self.assertEqual(_text(2.5e4), "25,000")
        self.assertEqual(_text(7e4), "70,000")

    def test_descriptive_statistics_include_the_verified_total(self):
        story = []
        _statistics(
            story,
            {
                "eda": {
                    "numerical_statistics": [
                        {
                            "column": "Price",
                            "count": 9,
                            "sum": 235000,
                            "mean": 26111.111111,
                            "median": 25000,
                            "minimum": 15000,
                            "maximum": 45000,
                            "standard_deviation": 11666.67,
                        }
                    ]
                }
            },
            _styles(),
        )
        table = story[0]._content[0]
        cells = [
            cell.text
            for row in table._cellvalues
            for cell in row
            if hasattr(cell, "text")
        ]

        self.assertIn("Sum", cells)
        self.assertIn("235,000", cells)

    def test_table_header_paragraph_style_is_bold_and_white(self):
        header_style = _styles()["TableHeader"]
        self.assertEqual(header_style.textColor.hexval(), "0xffffff")
        self.assertEqual(header_style.fontName, "Helvetica-Bold")

    def test_markdown_is_converted_to_safe_reportlab_flowables(self):
        flowables = _markdown_to_flowables(
            "## Verified results\n\n**Bold** and *italic* with `code`.\n\n"
            "- First item\n- Second item\n\n"
            "| Product | Price |\n|---|---|\n| Laptop | 115000 |\n\n"
            "```python\nprint('safe')\n```\n\n"
            "```json\n{\"token\": \"must not appear\"}\n```\n\n"
            "---\n\n"
            "<script>alert(1)</script>",
            _styles(),
        )

        self.assertTrue(any(item.style.name == "AIHeading2" for item in flowables))
        paragraph_text = [
            item.text
            for item in flowables
            if hasattr(item, "text")
        ]
        self.assertTrue(any("<b>Bold</b>" in text for text in paragraph_text))
        self.assertTrue(any("<i>italic</i>" in text for text in paragraph_text))
        self.assertTrue(any("&#8226;" in text for text in paragraph_text))
        self.assertTrue(any(isinstance(item, Preformatted) for item in flowables))
        self.assertTrue(any(isinstance(item, KeepTogether) for item in flowables))
        self.assertTrue(any(isinstance(item, HRFlowable) for item in flowables))
        self.assertFalse(
            any(
                "must not appear" in "\n".join(item.lines)
                for item in flowables
                if isinstance(item, Preformatted)
            )
        )
        self.assertFalse(any("<script>" in text for text in paragraph_text))

    def test_empty_ai_conversations_are_not_rendered_as_insights(self):
        story = []
        _insights(
            story,
            {
                "ai_insights": [
                    {"title": "New chat", "messages": []},
                    {
                        "title": "Dataset summary",
                        "messages": [{"content": "The dataset has 9 rows."}],
                    },
                ]
            },
            _styles(),
        )

        paragraph_text = [
            item.text
            for item in story
            if hasattr(item, "text")
        ]
        self.assertIn("Dataset summary", paragraph_text)
        self.assertTrue(any("9 rows" in text for text in paragraph_text))
        self.assertFalse(any("New chat" in text for text in paragraph_text))

    def test_chart_details_report_configuration_and_title_mismatch(self):
        details, warning = _chart_details(
            {
                "title": "Product Price Analysis",
                "chart_type": "pie",
                "configuration": {
                    "chart_type": "pie",
                    "x_column": "City",
                    "y_column": "Price",
                    "aggregation": "none",
                },
            }
        )

        self.assertIn("Category/X column: City", details)
        self.assertIn("Value/Y column: Price", details)
        self.assertIn("Aggregation: Sum", details)
        self.assertIn("Potentially misleading", warning)


class ReportExcelFormattingTests(SimpleTestCase):
    def test_workbook_sections_values_formatting_charts_and_safe_text(self):
        data = {
            "overview": {
                "row_count": 9,
                "column_count": 6,
                "missing_values": 0,
                "duplicate_rows": 0,
                "completeness": 100.0,
                "numerical_columns": ["Quantity", "Price"],
                "date_columns": ["Date"],
                "identifier_columns": ["ID"],
                "columns": [
                    {
                        "name": '=HYPERLINK("https://example.invalid","bad")',
                        "kind": "categorical",
                        "missing_values": 0,
                        "missing_percentage": 0,
                        "is_identifier": False,
                    },
                    {
                        "name": "ID",
                        "kind": "numerical",
                        "missing_values": 0,
                        "missing_percentage": 0,
                        "is_identifier": True,
                    },
                ],
            },
            "quality": {
                "whitespace_values": 0,
                "empty_rows": 0,
                "type_conversion_candidates": 0,
                "columns": [],
            },
            "version_comparison": {
                "before": {
                    "row_count": 10,
                    "column_count": 6,
                    "missing_values": 4,
                    "duplicate_rows": 1,
                    "completeness": 93.33,
                },
                "after": {
                    "row_count": 9,
                    "column_count": 6,
                    "missing_values": 0,
                    "duplicate_rows": 0,
                    "completeness": 100.0,
                },
            },
            "eda": {
                "numerical_statistics": [
                    {
                        "column": "Price",
                        "count": 9,
                        "sum": 235000,
                        "mean": 26111.111111,
                        "median": 25000,
                        "minimum": 15000,
                        "maximum": 45000,
                        "standard_deviation": 11666.67,
                    },
                    {
                        "column": "Quantity",
                        "count": 9,
                        "sum": 1019.5,
                        "mean": 113.28,
                        "median": 2.5,
                        "minimum": 1,
                        "maximum": 1000,
                        "standard_deviation": 332.52,
                    },
                ],
                "categorical_summary": [
                    {
                        "column": "Product",
                        "distribution": [
                            {"value": "Laptop", "count": 3, "percentage": 33.33},
                        ],
                    }
                ],
                "correlation": {
                    "columns": ["Quantity", "Price"],
                    "matrix": [[1, 0.606], [0.606, 1]],
                },
                "recommendations": [
                    {"category": "Analysis", "message": "Review measured values."}
                ],
            },
            "outliers": [
                {
                    "column": "Quantity",
                    "method": "iqr",
                    "analyzed_values": 9,
                    "outlier_count": 1,
                    "outlier_percentage": 11.11,
                    "lower_threshold": 0.5,
                    "upper_threshold": 4.5,
                }
            ],
            "time_series": [
                {
                    "date_column": "Date",
                    "value_column": "Price",
                    "aggregation": "sum",
                    "trend_direction": "increasing",
                    "points": [{"period": "2024-01", "value": 235000}],
                }
            ],
            "saved_analyses": [
                {
                    "title": "Price by product",
                    "analysis_type": "group_by",
                    "result": {
                        "analysis": {
                            "group_column": "Product",
                            "value_column": "Price",
                            "aggregation": "sum",
                            "rows": [
                                {"group": "Laptop", "value": 115000},
                                {"group": "Mobile", "value": 75000},
                                {"group": "Tablet", "value": 45000},
                            ],
                        }
                    },
                }
            ],
            "visualizations": [
                {
                    "name": "Price by Product",
                    "chart_type": "bar",
                    "configuration": {
                        "chart_type": "bar",
                        "x_column": "Product",
                        "y_column": "Price",
                        "aggregation": "sum",
                    },
                    "figure": {
                        "data": [
                            {
                                "type": "bar",
                                "name": "Price",
                                "x": ["Laptop", "Mobile", "Tablet"],
                                "y": [115000, 75000, 45000],
                            }
                        ]
                    },
                }
            ],
            "ai_insights": [
                {
                    "title": "Product summary",
                    "messages": [
                        {
                            "content": (
                                "## Verified results\n\n**Laptop** total: 115000.\n\n"
                                "| Product | Price |\n|---|---|\n| Laptop | 115000 |\n\n"
                                "```json\n{\"token\": \"must not appear\"}\n```"
                            ),
                            "observations": [
                                {"label": "Laptop Price sum", "value": 115000}
                            ],
                        }
                    ],
                }
            ],
            "cleaning_recommendations": [
                {
                    "category": "Outliers",
                    "message": "Review the single Quantity outlier.",
                }
            ],
        }
        sections = [
            "executive_summary",
            "dataset_overview",
            "data_quality",
            "version_comparison",
            "descriptive_statistics",
            "categorical_analysis",
            "group_by_analysis",
            "correlation_analysis",
            "outlier_analysis",
            "time_series_analysis",
            "visualizations",
            "ai_insights",
            "recommendations",
            "limitations",
        ]
        workbook_bytes = build_report_excel(
            title="Verified Excel report",
            dataset_name="Chatgpt sample data",
            version_label="Latest cleaned version",
            report_type="Comprehensive Data Analysis Report",
            sections=sections,
            data=data,
        )
        workbook = load_workbook(BytesIO(workbook_bytes), data_only=False)

        self.assertEqual(
            workbook.sheetnames,
            [
                "Executive Summary",
                "Dataset Overview",
                "Data Quality",
                "Cleaning Comparison",
                "Descriptive Statistics",
                "Categorical Analysis",
                "Group-by Analysis",
                "Correlation",
                "Outlier Analysis",
                "Time Series",
                "Visualizations",
                "AI Insights",
                "Recommendations",
                "Limitations",
            ],
        )
        summary = workbook["Executive Summary"]
        metrics = {
            summary.cell(row, 1).value: summary.cell(row, 2).value
            for row in range(6, summary.max_row + 1)
        }
        self.assertEqual(metrics["Rows"], 9)
        self.assertEqual(metrics["Columns"], 6)
        self.assertEqual(metrics["Missing values"], 0)
        self.assertEqual(metrics["Duplicate rows"], 0)
        self.assertEqual(metrics["Completeness (%)"], 100)
        self.assertEqual(summary["B9"].data_type, "n")
        quality = workbook["Data Quality"]
        quality_metrics = {
            quality.cell(row, 1).value: quality.cell(row, 2).value
            for row in range(6, quality.max_row + 1)
            if quality.cell(row, 1).value
        }
        self.assertEqual(quality_metrics["Missing values"], 0)
        self.assertEqual(quality_metrics["Duplicate rows"], 0)
        self.assertEqual(quality_metrics["Completeness (%)"], 100)
        self.assertEqual(quality["B10"].number_format, '0.00"%"')

        statistics = workbook["Descriptive Statistics"]
        self.assertEqual(statistics["C6"].value, 235000)
        self.assertEqual(statistics["C6"].data_type, "n")
        self.assertAlmostEqual(statistics["D6"].value, 26111.111111)
        self.assertEqual(statistics["G7"].value, 1000)
        grouped = workbook["Group-by Analysis"]
        group_totals = {
            grouped.cell(row, 5).value: grouped.cell(row, 6).value
            for row in range(6, grouped.max_row + 1)
        }
        self.assertEqual(
            group_totals,
            {"Laptop": 115000, "Mobile": 75000, "Tablet": 45000},
        )
        self.assertEqual(
            workbook["Dataset Overview"]["A6"].value,
            "'" + '=HYPERLINK("https://example.invalid","bad")',
        )
        header = statistics["A5"]
        self.assertTrue(header.font.bold)
        self.assertTrue(header.font.color.rgb.endswith("FFFFFF"))
        self.assertTrue(header.fill.fgColor.rgb.endswith("17264B"))
        self.assertTrue(statistics["A6"].fill.fgColor.rgb.endswith("FFFFFF"))
        self.assertTrue(statistics["A7"].fill.fgColor.rgb.endswith("F0EDFF"))
        self.assertEqual(statistics.freeze_panes, "A6")
        self.assertEqual(statistics.auto_filter.ref, "A5:H7")
        self.assertEqual(len(workbook["Visualizations"]._charts), 1)
        self.assertEqual(workbook["Visualizations"].freeze_panes, "A7")
        ai_sheet = workbook["AI Insights"]
        ai_answer = ai_sheet["D6"].value
        verified_observations = ai_sheet["E6"].value
        self.assertEqual(ai_sheet["C6"].value, "AI-generated interpretation")
        self.assertNotIn("**", ai_answer)
        self.assertNotIn("|", ai_answer)
        self.assertNotIn("must not appear", ai_answer)
        self.assertIn("115000", verified_observations)
        self.assertNotIn("\n", ai_answer)
        self.assertNotIn("{", verified_observations)
        self.assertTrue(ai_sheet["D6"].alignment.wrap_text)
        self.assertFalse(
            any(
                cell.data_type == "f"
                for sheet in workbook.worksheets
                for row in sheet.iter_rows()
                for cell in row
            )
        )

    def test_group_by_sheet_explains_when_no_saved_results_were_selected(self):
        workbook = load_workbook(
            BytesIO(
                build_report_excel(
                    title="Group-by limitation",
                    dataset_name="Example",
                    version_label="Original upload",
                    report_type="Comprehensive",
                    sections=["group_by_analysis"],
                    data={"saved_analyses": []},
                )
            )
        )

        self.assertIn(
            "No saved group-by results were selected for this dataset version.",
            workbook["Group-by Analysis"]["A6"].value,
        )

    def test_user_number_and_date_preferences_format_excel_values(self):
        workbook = load_workbook(
            BytesIO(
                build_report_excel(
                    title="Formatted time series",
                    dataset_name="Example",
                    version_label="Original upload",
                    report_type="Exploratory",
                    sections=["time_series_analysis"],
                    data={
                        "time_series": [
                            {
                                "date_column": "Date",
                                "value_column": "Amount",
                                "aggregation": "sum",
                                "trend_direction": "stable",
                                "points": [
                                    {"period": "2024-01-31", "value": 12345.5}
                                ],
                            }
                        ]
                    },
                    date_format="eu",
                    number_format="plain",
                )
            )
        )

        sheet = workbook["Time Series"]
        self.assertEqual(sheet["C6"].value.date().isoformat(), "2024-01-31")
        self.assertEqual(sheet["C6"].number_format, "dd/mm/yyyy")
        self.assertEqual(sheet["D6"].number_format, "0.00")

    def test_recommendations_and_nested_verified_observations_are_readable(self):
        data = {
            "overview": {"columns": [{"name": "Quantity"}]},
            "cleaning_recommendations": [
                {
                    "category": "Data quality",
                    "message": "Review the single Quantity outlier.",
                }
            ],
            "eda": {
                "recommendations": [
                    {
                        "category": "Exploration",
                        "message": "Potential outliers in Quantity should be reviewed.",
                    }
                ]
            },
        }
        self.assertEqual(len(_recommendation_records(data)), 1)

        observation = _observation_text(
            [
                {
                    "tool": "group_by",
                    "data": {
                        "analysis": {
                            "group_column": "Product",
                            "value_column": "Price",
                            "aggregation": "sum",
                            "rows": [{"group": "Laptop", "value": 115000}],
                        }
                    },
                }
            ]
        )
        self.assertIn("Sum of Price by Product", observation)
        self.assertIn("Laptop: 115000", observation)
        self.assertNotIn("{", observation)
