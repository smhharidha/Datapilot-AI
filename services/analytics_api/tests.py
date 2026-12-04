import asyncio
import io
import json

import httpx
import numpy as np
import pandas as pd
from django.test import SimpleTestCase
from openpyxl import Workbook

from config.settings import FASTAPI_INTERNAL_TOKEN
from .cleaning import apply_operations
from .main import app
from .schemas import CleaningOperation


QUALITY_CSV = (
    b"City,Score\n North ,10\nnorth,10\nNorth,10\n,20\n,\n"
)


class CleaningApiTests(SimpleTestCase):
    def post(
        self,
        path,
        content=QUALITY_CSV,
        filename="quality.csv",
        data=None,
        token=FASTAPI_INTERNAL_TOKEN,
    ):
        async def send():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                headers = (
                    {"X-DataPilot-Internal-Token": token}
                    if token is not None
                    else {}
                )
                return await client.post(
                    path,
                    headers=headers,
                    files={"file": (filename, content, "application/octet-stream")},
                    data={"selected_worksheet": "", **(data or {})},
                )

        return asyncio.run(send())

    def test_internal_endpoints_reject_missing_and_invalid_tokens(self):
        response = self.post("/internal/v1/quality", token=None)
        self.assertEqual(response.status_code, 401)

        response = self.post("/internal/v1/quality", token="not-the-service-token")
        self.assertEqual(response.status_code, 401)

    def test_quality_and_recommendations_report_real_issues_without_imputing(self):
        response = self.post("/internal/v1/quality")

        self.assertEqual(response.status_code, 200)
        quality = response.json()
        self.assertEqual(quality["row_count"], 5)
        self.assertEqual(quality["column_count"], 2)
        self.assertEqual(quality["missing_values"], 3)
        self.assertEqual(quality["empty_rows"], 1)
        self.assertEqual(quality["completeness"], 70.0)
        self.assertEqual(quality["columns"][0]["whitespace_values"], 1)
        self.assertEqual(quality["columns"][0]["inconsistent_categories"], [
            [" North ", "North", "north"]
        ])
        self.assertGreaterEqual(quality["columns"][1]["outliers"], 1)

        response = self.post("/internal/v1/recommendations")
        self.assertEqual(response.status_code, 200)
        recommendations = response.json()
        actions = [item["action"] for item in recommendations["operations"]]
        self.assertIn("drop_empty_rows", actions)
        self.assertIn("trim_whitespace", actions)
        self.assertIn("drop_duplicates", actions)
        self.assertNotIn("fill_mean", actions)
        self.assertNotIn("fill_mode", actions)
        self.assertNotIn("remove_outliers", actions)
        self.assertIn(
            "outliers",
            [item["category"] for item in recommendations["recommendations"]],
        )

    def test_preview_and_apply_return_the_same_confirmed_transformations(self):
        operations = [
            {"action": "trim_whitespace", "column_index": 0},
            {"action": "text_case", "column_index": 0, "case": "lower"},
            {"action": "drop_duplicates", "keep": "first"},
            {"action": "drop_empty_rows"},
        ]
        encoded_operations = json.dumps({"operations": operations})
        response = self.post(
            "/internal/v1/preview",
            data={"operations": encoded_operations},
        )

        self.assertEqual(response.status_code, 200)
        preview = response.json()
        self.assertEqual(preview["before"]["row_count"], 5)
        self.assertEqual(preview["after"]["row_count"], 2)
        self.assertEqual(preview["after"]["duplicate_rows"], 0)
        self.assertEqual(preview["affected_cells"], 7)
        self.assertEqual(preview["cleaned_preview"][0], ["north", 10])

        response = self.post(
            "/internal/v1/apply",
            data={"operations": encoded_operations},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/csv"))
        self.assertIn("north,10", response.content.decode("utf-8-sig"))
        self.assertNotIn(" North ", response.content.decode("utf-8-sig"))

    def test_invalid_operation_plan_and_unsupported_file_are_rejected(self):
        response = self.post(
            "/internal/v1/preview",
            data={"operations": json.dumps({"operations": [{"action": "execute"}]})},
        )
        self.assertEqual(response.status_code, 422)

        response = self.post(
            "/internal/v1/quality",
            content=b"a,b\n1,2\n",
            filename="legacy.xls",
        )
        self.assertEqual(response.status_code, 422)

    def test_xlsx_requires_and_uses_an_explicit_worksheet(self):
        workbook = Workbook()
        first = workbook.active
        first.title = "Summary"
        first.append(["Item", "Units"])
        first.append(["A", 2])
        second = workbook.create_sheet("Details")
        second.append(["Item", "Units"])
        second.append(["B", 9])
        content = io.BytesIO()
        workbook.save(content)

        response = self.post(
            "/internal/v1/quality",
            content=content.getvalue(),
            filename="multi.xlsx",
        )
        self.assertEqual(response.status_code, 422)

        response = self.post(
            "/internal/v1/quality",
            content=content.getvalue(),
            filename="multi.xlsx",
            data={"selected_worksheet": "Details"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["row_count"], 1)


class CleaningOperationsTests(SimpleTestCase):
    def run_operation(self, dataframe, **operation):
        return apply_operations(
            dataframe,
            [CleaningOperation(**operation)],
        )

    def test_missing_value_fill_modes_and_row_removal(self):
        numeric = pd.DataFrame({"amount": [1.0, np.nan, 3.0]})
        mean_filled, _, _ = self.run_operation(
            numeric,
            action="fill_mean",
            column_index=0,
        )
        median_filled, _, _ = self.run_operation(
            pd.DataFrame({"amount": [1.0, np.nan, 9.0]}),
            action="fill_median",
            column_index=0,
        )
        mode_filled, _, _ = self.run_operation(
            pd.DataFrame({"kind": ["a", "a", None]}),
            action="fill_mode",
            column_index=0,
        )
        custom_filled, _, _ = self.run_operation(
            pd.DataFrame({"kind": ["a", None]}),
            action="fill_custom",
            column_index=0,
            value="other",
        )
        forward_filled, _, _ = self.run_operation(
            pd.DataFrame({"kind": ["a", None, "b"]}),
            action="forward_fill",
            column_index=0,
        )
        backward_filled, _, _ = self.run_operation(
            pd.DataFrame({"kind": ["a", None, "b"]}),
            action="backward_fill",
            column_index=0,
        )
        rows_removed, _, _ = self.run_operation(
            pd.DataFrame({"a": [1, None], "b": [2, 3]}),
            action="drop_missing_rows",
        )

        self.assertEqual(mean_filled["amount"].tolist(), [1.0, 2.0, 3.0])
        self.assertEqual(median_filled["amount"].tolist(), [1.0, 5.0, 9.0])
        self.assertEqual(mode_filled["kind"].tolist(), ["a", "a", "a"])
        self.assertEqual(custom_filled["kind"].tolist(), ["a", "other"])
        self.assertEqual(forward_filled["kind"].tolist(), ["a", "a", "b"])
        self.assertEqual(backward_filled["kind"].tolist(), ["a", "b", "b"])
        self.assertEqual(len(rows_removed), 1)

    def test_duplicates_text_operations_and_column_changes(self):
        dataframe = pd.DataFrame(
            {"Name": [" Ada ", "ADA", "Ada"], "Label": ["old", "old", "old"]}
        )
        cleaned, _, _ = apply_operations(
            dataframe,
            [
                CleaningOperation(action="trim_whitespace", column_index=0),
                CleaningOperation(
                    action="text_case",
                    column_index=0,
                    case="upper",
                ),
                CleaningOperation(
                    action="replace_value",
                    column_index=1,
                    old_value="old",
                    new_value="current",
                ),
                CleaningOperation(action="drop_duplicates", keep="last"),
                CleaningOperation(
                    action="rename_column",
                    column_index=0,
                    new_name="Customer",
                ),
            ],
        )

        self.assertEqual(list(cleaned.columns), ["Customer", "Label"])
        self.assertEqual(cleaned.to_dict("records"), [
            {"Customer": "ADA", "Label": "current"}
        ])

        dropped, _, _ = self.run_operation(
            pd.DataFrame({"keep": [1, 2], "remove": [3, 4]}),
            action="drop_column",
            column_index=1,
        )
        self.assertEqual(list(dropped.columns), ["keep"])

    def test_type_conversion_date_standardization_and_outlier_controls(self):
        dataframe = pd.DataFrame(
            {
                "count": ["1", "2"],
                "date": ["2026-02-01", "2026-02-03"],
                "value": [1.0, 2.0],
            }
        )
        converted, _, _ = apply_operations(
            dataframe,
            [
                CleaningOperation(
                    action="convert_dtype",
                    column_index=0,
                    target_type="integer",
                ),
                CleaningOperation(
                    action="standardize_dates",
                    column_index=1,
                ),
            ],
        )
        self.assertEqual(str(converted["count"].dtype), "Int64")
        self.assertEqual(converted["date"].tolist(), ["2026-02-01", "2026-02-03"])

        outliers = pd.DataFrame({"value": [1.0, 2.0, 3.0, 100.0]})
        capped, _, _ = self.run_operation(
            outliers,
            action="cap_outliers",
            column_index=0,
        )
        removed, _, _ = self.run_operation(
            outliers,
            action="remove_outliers",
            column_index=0,
        )
        self.assertEqual(len(removed), 3)
        self.assertLess(capped["value"].max(), 100.0)

    def test_unsafe_conversions_and_removing_the_last_column_are_rejected(self):
        with self.assertRaises(ValueError):
            self.run_operation(
                pd.DataFrame({"value": ["not a number"]}),
                action="convert_dtype",
                column_index=0,
                target_type="integer",
            )
        with self.assertRaises(ValueError):
            self.run_operation(
                pd.DataFrame({"only": [1]}),
                action="drop_column",
                column_index=0,
            )
