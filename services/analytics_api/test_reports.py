import asyncio
import json

import httpx
from django.test import SimpleTestCase

from config.settings import FASTAPI_INTERNAL_TOKEN
from .main import app


REPORT_CSV = (
    b"customer_id,category,amount,date\n"
    b"1001,A,10,2024-01-01\n"
    b"1002,A,20,2024-01-15\n"
    b"1003,B,5,2024-02-01\n"
    b"1004,B,15,2024-02-15\n"
    b"1005,C,50,2024-03-01\n"
)


class ReportDataApiTests(SimpleTestCase):
    def post(self, options=None, token=FASTAPI_INTERNAL_TOKEN):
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
                    "/internal/v1/reports/data",
                    headers=headers,
                    files={
                        "file": (
                            "report.csv",
                            REPORT_CSV,
                            "application/octet-stream",
                        )
                    },
                    data={
                        "selected_worksheet": "",
                        "options": json.dumps(options or {}),
                    },
                )

        return asyncio.run(send())

    def test_report_endpoint_requires_internal_authentication(self):
        response = self.post(token=None)
        self.assertEqual(response.status_code, 401)

    def test_report_data_contains_verified_analytics_and_saved_chart_figure(self):
        response = self.post(
            {
                "sections": [
                    "dataset_overview",
                    "data_quality",
                    "descriptive_statistics",
                    "categorical_analysis",
                    "correlation_analysis",
                    "outlier_analysis",
                    "time_series_analysis",
                    "recommendations",
                    "visualizations",
                ],
                "visualizations": [
                    {
                        "id": 7,
                        "name": "Amount by category",
                        "configuration": {
                            "chart_type": "bar",
                            "x_column": "category",
                            "y_column": "amount",
                            "aggregation": "sum",
                        },
                    }
                ],
            }
        )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["overview"]["row_count"], 5)
        self.assertEqual(result["overview"]["column_count"], 4)
        amount = next(
            item
            for item in result["eda"]["numerical_statistics"]
            if item["column"] == "amount"
        )
        self.assertEqual(amount["sum"], 100.0)
        self.assertEqual(amount["mean"], 20.0)
        self.assertEqual(
            result["visualizations"][0]["id"],
            7,
        )
        self.assertEqual(
            result["visualizations"][0]["configuration"]["x_column"],
            "category",
        )
        self.assertEqual(
            result["visualizations"][0]["configuration"]["aggregation"],
            "sum",
        )
        self.assertTrue(result["visualizations"][0]["figure"]["data"])
        amount_series = next(
            item
            for item in result["time_series"]
            if item["value_column"] == "amount"
        )
        self.assertEqual(amount_series["points"][0]["value"], 30.0)

    def test_report_endpoint_rejects_unknown_sections(self):
        response = self.post({"sections": ["private_payload"]})
        self.assertEqual(response.status_code, 422)
