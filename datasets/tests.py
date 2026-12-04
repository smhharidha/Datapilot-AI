import io
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from analytics.models import AnalysisResult
from .models import CleanedDataset, Dataset

User = get_user_model()


class DatasetManagementTests(TestCase):
    def setUp(self):
        self.temporary_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.temporary_media.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

        self.user = User.objects.create_user(
            username="dataset_owner",
            email="owner@example.com",
            password="Secure-Data!942",
        )
        self.client.force_login(self.user)

    def make_csv(self, content, name="sample.csv"):
        return SimpleUploadedFile(name, content, content_type="text/csv")

    def make_workbook(self, sheets):
        workbook = Workbook()
        first_name, first_rows = sheets[0]
        worksheet = workbook.active
        worksheet.title = first_name
        for row in first_rows:
            worksheet.append(row)
        for sheet_name, rows in sheets[1:]:
            worksheet = workbook.create_sheet(sheet_name)
            for row in rows:
                worksheet.append(row)

        output = io.BytesIO()
        workbook.save(output)
        return SimpleUploadedFile(
            "workbook.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

    def upload(self, file, **data):
        payload = {
            "name": data.pop("name", "Test dataset"),
            "description": data.pop("description", ""),
            **data,
            "file": file,
        }
        return self.client.post(reverse("datasets:upload"), payload)

    def test_dataset_routes_require_authentication(self):
        self.client.logout()

        for path in (
            reverse("datasets:list"),
            reverse("datasets:upload"),
            reverse("datasets:inspect"),
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("accounts:login"), response.url)

    def test_csv_upload_detects_encoding_and_delimiter_and_saves_preview(self):
        response = self.upload(
            self.make_csv("city;visitors\nZürich;18\n".encode("cp1252")),
            name="City visitors",
        )

        self.assertEqual(response.status_code, 302)
        dataset = Dataset.objects.get(owner=self.user)
        self.assertEqual(dataset.name, "City visitors")
        self.assertEqual(dataset.original_file_name, "sample.csv")
        self.assertEqual(dataset.file_format, Dataset.FileFormat.CSV)
        self.assertEqual(dataset.row_count, 1)
        self.assertEqual(dataset.column_count, 2)
        self.assertEqual(dataset.preview_columns, ["city", "visitors"])
        self.assertEqual(dataset.preview_data, [["Zürich", "18"]])
        self.assertTrue(Path(dataset.file.path).is_file())

    def test_inspection_lists_worksheets_and_upload_uses_selected_sheet(self):
        workbook = self.make_workbook(
            [
                ("Summary", [["metric", "value"], ["total", 3]]),
                ("Details", [["city", "orders"], ["Oslo", 7]]),
            ]
        )
        inspect_response = self.client.post(
            reverse("datasets:inspect"),
            {"file": workbook},
        )

        self.assertEqual(inspect_response.status_code, 200)
        self.assertEqual(
            inspect_response.json()["worksheets"],
            ["Summary", "Details"],
        )
        self.assertTrue(inspect_response.json()["requires_worksheet"])

        response = self.upload(
            self.make_workbook(
                [
                    ("Summary", [["metric", "value"], ["total", 3]]),
                    ("Details", [["city", "orders"], ["Oslo", 7]]),
                ]
            ),
            name="Order details",
            selected_worksheet="Details",
        )

        self.assertEqual(response.status_code, 302)
        dataset = Dataset.objects.get(owner=self.user)
        self.assertEqual(dataset.selected_worksheet, "Details")
        self.assertEqual(dataset.preview_columns, ["city", "orders"])
        self.assertEqual(dataset.preview_data, [["Oslo", 7]])

    def test_excel_formulas_are_not_evaluated(self):
        workbook = self.make_workbook(
            [("Values", [["label", "value"], ["formula", "=1+1"]])]
        )

        response = self.upload(
            workbook,
            name="Formula workbook",
            selected_worksheet="",
        )

        self.assertEqual(response.status_code, 302)
        dataset = Dataset.objects.get(owner=self.user)
        self.assertEqual(dataset.preview_data, [["formula", None]])

    def test_unsupported_extension_is_rejected(self):
        response = self.upload(
            self.make_csv(b"city,count\nOslo,2\n", "sample.xls"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upload a CSV (.csv) or Excel (.xlsx)")
        self.assertFalse(Dataset.objects.exists())

    def test_corrupted_excel_content_is_rejected(self):
        response = self.upload(
            self.make_csv(b"not an excel workbook", "broken.xlsx"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "corrupted or invalid")
        self.assertFalse(Dataset.objects.exists())

    def test_empty_csv_is_rejected(self):
        response = self.upload(self.make_csv(b"city,count\n"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "contains no data rows")
        self.assertFalse(Dataset.objects.exists())

    @override_settings(DATASET_MAX_UPLOAD_SIZE=8)
    def test_configured_file_size_limit_is_enforced(self):
        response = self.upload(self.make_csv(b"city,count\nOslo,2\n"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "exceeds the 8")
        self.assertFalse(Dataset.objects.exists())

    def test_dataset_list_and_details_are_scoped_to_owner(self):
        dataset = Dataset.objects.create(
            owner=self.user,
            name="Private dataset",
            original_file_name="private.csv",
            file_format=Dataset.FileFormat.CSV,
            row_count=1,
        )
        other_user = User.objects.create_user(
            username="other_owner",
            email="other@example.com",
            password="Secure-Data!942",
        )
        other_dataset = Dataset.objects.create(
            owner=other_user,
            name="Other user's dataset",
            original_file_name="other.csv",
            file_format=Dataset.FileFormat.CSV,
        )

        list_response = self.client.get(reverse("datasets:list"))
        detail_response = self.client.get(
            reverse("datasets:detail", kwargs={"pk": dataset.pk})
        )
        unauthorized_response = self.client.get(
            reverse("datasets:detail", kwargs={"pk": other_dataset.pk})
        )

        self.assertContains(list_response, "Private dataset")
        self.assertNotContains(list_response, "Other user")
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "private.csv")
        self.assertEqual(unauthorized_response.status_code, 404)

    def test_dataset_statuses_cleaned_counts_and_history_are_dynamic(self):
        dataset = Dataset.objects.create(
            owner=self.user,
            name="Monthly sales",
            original_file_name="monthly-sales.csv",
            file_format=Dataset.FileFormat.CSV,
            row_count=4,
            status=Dataset.Status.UPLOADED,
        )
        response = self.client.get(reverse("datasets:list"))
        self.assertContains(response, "dataset-status-uploaded")
        self.assertContains(response, "Uploaded")
        self.assertContains(response, "4 original rows")

        first_version = CleanedDataset.objects.create(
            owner=self.user,
            original_dataset=dataset,
            file=self.make_csv(b"city\nOslo\nParis\n", "first-cleaned.csv"),
            summary={"after": {"row_count": 2}},
        )
        dataset.status = Dataset.Status.CLEANED
        dataset.save(update_fields=["status", "updated_at"])
        latest_version = CleanedDataset.objects.create(
            owner=self.user,
            original_dataset=dataset,
            file=self.make_csv(
                b"city\nOslo\nParis\nRome\n",
                "latest-cleaned.csv",
            ),
            summary={"after": {"row_count": 3}},
        )

        response = self.client.get(reverse("datasets:list"))
        self.assertContains(response, "dataset-status-cleaned")
        self.assertContains(response, "Cleaned")
        self.assertContains(response, "4 original rows")
        self.assertContains(response, "3 cleaned rows")

        detail = self.client.get(
            reverse("datasets:detail", kwargs={"pk": dataset.pk})
        )
        self.assertContains(detail, "dataset-status-cleaned")
        self.assertContains(detail, "3 rows in latest cleaned copy")
        self.assertContains(
            detail,
            reverse(
                "dashboard:cleaned_download",
                kwargs={"pk": latest_version.pk},
            ),
        )
        self.assertContains(
            detail,
            f"cleaned={latest_version.pk}",
        )
        self.assertContains(
            detail,
            reverse(
                "dashboard:cleaned_download",
                kwargs={"pk": first_version.pk},
            ),
        )

        AnalysisResult.objects.create(
            owner=self.user,
            dataset=dataset,
            title="Sales summary",
            analysis_type="summary",
            status=AnalysisResult.Status.COMPLETED,
        )
        analyzed = self.client.get(reverse("datasets:list"))
        self.assertContains(analyzed, "dataset-status-analyzed")
        self.assertContains(analyzed, "Analyzed")

        AnalysisResult.objects.create(
            owner=self.user,
            dataset=dataset,
            title="Failed analysis",
            analysis_type="summary",
            status=AnalysisResult.Status.FAILED,
        )
        failed = self.client.get(reverse("datasets:list"))
        self.assertContains(failed, "dataset-status-failed")
        self.assertContains(failed, "Failed")

    def test_post_delete_removes_only_the_current_users_dataset(self):
        owned = Dataset.objects.create(
            owner=self.user,
            name="Owned dataset",
            file=self.make_csv(b"city,count\nOslo,2\n"),
        )
        other_user = User.objects.create_user(
            username="other_owner",
            email="other@example.com",
            password="Secure-Data!942",
        )
        protected = Dataset.objects.create(
            owner=other_user,
            name="Protected dataset",
        )

        response = self.client.post(
            reverse("datasets:delete", kwargs={"pk": protected.pk})
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Dataset.objects.filter(pk=protected.pk).exists())

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("datasets:delete", kwargs={"pk": owned.pk})
            )

        self.assertRedirects(response, reverse("datasets:list"))
        self.assertFalse(Dataset.objects.filter(pk=owned.pk).exists())
        self.assertTrue(Dataset.objects.filter(pk=protected.pk).exists())
        self.assertFalse(Path(owned.file.path).exists())

    def test_explicit_original_deletion_also_removes_saved_cleaned_files(self):
        original = Dataset.objects.create(
            owner=self.user,
            name="Original data",
            file=self.make_csv(b"item,value\nA,1\n", "original.csv"),
        )
        cleaned = CleanedDataset.objects.create(
            owner=self.user,
            original_dataset=original,
            file=self.make_csv(b"item,value\nA,1\n", "cleaned.csv"),
        )
        original_path = Path(original.file.path)
        cleaned_path = Path(cleaned.file.path)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("datasets:delete", kwargs={"pk": original.pk})
            )

        self.assertRedirects(response, reverse("datasets:list"))
        self.assertFalse(original_path.exists())
        self.assertFalse(cleaned_path.exists())
