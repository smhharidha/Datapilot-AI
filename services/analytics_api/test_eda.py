import asyncio
import json

import httpx
from django.test import SimpleTestCase

from config.settings import FASTAPI_INTERNAL_TOKEN
from .main import app


EDA_CSV = (
    b"id,category,amount,date,constant\n"
    b"1,A,10,2024-01-01,5\n"
    b"2,A,20,2024-01-02,5\n"
    b"3,B,30,2024-02-01,5\n"
    b"4,B,40,2024-02-02,5\n"
    b"5,B,1000,2024-03-01,5\n"
)


class ExploratoryAnalysisApiTests(SimpleTestCase):
    def post(
        self,
        endpoint,
        options=None,
        token=FASTAPI_INTERNAL_TOKEN,
        content=EDA_CSV,
        filename="eda.csv",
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
                data = {"selected_worksheet": ""}
                if options is not None:
                    data["options"] = json.dumps(options)
                return await client.post(
                    f"/internal/v1/eda/{endpoint}",
                    headers=headers,
                    files={
                        "file": (
                            filename,
                            content,
                            "application/octet-stream",
                        )
                    },
                    data=data,
                )

        return asyncio.run(send())

    def test_eda_endpoints_reject_missing_internal_authentication(self):
        response = self.post("overview", token=None)
        self.assertEqual(response.status_code, 401)

    def test_overview_and_full_analysis_return_actual_statistics(self):
        overview_response = self.post("overview")
        self.assertEqual(overview_response.status_code, 200)
        overview = overview_response.json()
        self.assertEqual(overview["row_count"], 5)
        self.assertEqual(overview["column_count"], 5)
        self.assertEqual(overview["numerical_columns"], ["id", "amount", "constant"])
        self.assertEqual(overview["categorical_columns"], ["category"])
        self.assertEqual(overview["date_columns"], ["date"])
        self.assertEqual(overview["identifier_columns"], ["id"])
        self.assertEqual(overview["completeness"], 100.0)

        response = self.post("full", {"analysis_type": "full"})
        self.assertEqual(response.status_code, 200)
        result = response.json()
        amount = next(
            item
            for item in result["numerical_statistics"]
            if item["column"] == "amount"
        )
        constant = next(
            item
            for item in result["numerical_statistics"]
            if item["column"] == "constant"
        )
        self.assertEqual(amount["count"], 5)
        self.assertEqual(amount["sum"], 1100.0)
        self.assertEqual(amount["mean"], 220.0)
        self.assertEqual(amount["q1"], 20.0)
        self.assertEqual(amount["q3"], 40.0)
        self.assertIsNone(constant["skewness"])
        self.assertIsNone(constant["kurtosis"])
        self.assertNotIn("id", result["correlation"]["columns"])
        self.assertIsNone(result["correlation"]["matrix"][1][1])
        self.assertTrue(result["correlation"]["warning"].startswith("Correlation"))

    def test_descriptive_statistics_mark_insufficient_and_missing_values(self):
        response = self.post(
            "descriptive",
            {"analysis_type": "descriptive"},
            content=b"value,constant\n1,\n",
        )
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["statistics"][0]["count"], 1)
        self.assertIsNone(result["statistics"][0]["standard_deviation"])
        self.assertIsNone(result["statistics"][0]["variance"])
        self.assertIsNone(result["statistics"][0]["skewness"])
        self.assertIsNone(result["statistics"][0]["kurtosis"])

    def test_categorical_frequency_and_correlation_validate_identifiers(self):
        response = self.post(
            "categorical",
            {
                "analysis_type": "categorical",
                "column": "category",
                "max_categories": 5,
            },
        )
        self.assertEqual(response.status_code, 200)
        category = response.json()
        self.assertEqual(category["unique_values"], 2)
        self.assertEqual(category["most_frequent"]["value"], "B")
        self.assertEqual(category["most_frequent"]["percentage"], 60.0)
        self.assertEqual(category["missing_percentage"], 0.0)

        response = self.post(
            "correlation",
            {
                "analysis_type": "correlation",
                "method": "spearman",
                "columns": ["id", "amount"],
            },
        )
        self.assertEqual(response.status_code, 422)

        response = self.post(
            "correlation",
            {
                "analysis_type": "correlation",
                "method": "spearman",
                "columns": ["id", "amount"],
                "include_identifiers": True,
            },
        )
        self.assertEqual(response.status_code, 200)
        correlation = response.json()
        self.assertAlmostEqual(correlation["matrix"][0][1], 1.0)
        self.assertEqual(len(correlation["strong_positive"]), 1)

    def test_group_by_outlier_and_time_series_return_calculated_results(self):
        response = self.post(
            "group-by",
            {
                "analysis_type": "group_by",
                "group_column": "category",
                "value_column": "amount",
                "aggregation": "sum",
                "sort_order": "desc",
            },
        )
        self.assertEqual(response.status_code, 200)
        group_result = response.json()
        self.assertEqual(group_result["rows"][0], {"group": "B", "value": 1070.0})

        response = self.post(
            "outliers",
            {
                "analysis_type": "outlier",
                "column": "amount",
                "method": "iqr",
            },
        )
        self.assertEqual(response.status_code, 200)
        outliers = response.json()
        self.assertEqual(outliers["outlier_count"], 1)
        self.assertEqual(outliers["outliers"][0]["row_number"], 5)
        self.assertEqual(outliers["upper_threshold"], 70.0)

        response = self.post(
            "time-series",
            {
                "analysis_type": "time_series",
                "date_column": "date",
                "value_column": "amount",
                "period": "month",
                "aggregation": "sum",
            },
        )
        self.assertEqual(response.status_code, 200)
        series = response.json()
        self.assertEqual(len(series["points"]), 3)
        self.assertEqual(series["points"][0]["value"], 30.0)
        self.assertEqual(series["trend_direction"], "increasing")

    def test_requested_columns_and_non_date_columns_are_rejected(self):
        response = self.post(
            "descriptive",
            {
                "analysis_type": "descriptive",
                "columns": ["not_a_column"],
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_z_score_outlier_detection_uses_actual_values(self):
        values = list(range(20)) + [1000]
        content = ("amount\n" + "\n".join(map(str, values)) + "\n").encode()
        response = self.post(
            "outliers",
            {
                "analysis_type": "outlier",
                "column": "amount",
                "method": "zscore",
            },
            content=content,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["outlier_count"], 1)
        self.assertEqual(response.json()["outliers"][0]["value"], 1000.0)

        response = self.post(
            "time-series",
            {
                "analysis_type": "time_series",
                "date_column": "category",
                "value_column": "amount",
                "period": "month",
                "aggregation": "sum",
            },
        )
        self.assertEqual(response.status_code, 422)
