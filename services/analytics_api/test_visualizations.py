import asyncio
import json

import httpx
from django.test import SimpleTestCase

from config.settings import FASTAPI_INTERNAL_TOKEN
from .main import app


VISUALIZATION_CSV = (
    b"customer_id,category,amount,margin,date\n"
    b"1001,A,10,1,2024-01-01\n"
    b"1002,A,20,2,2024-01-15\n"
    b"1003,B,5,2,2024-02-01\n"
    b"1004,B,15,5,2024-02-15\n"
    b"1005,C,50,10,2024-03-01\n"
)


class VisualizationApiTests(SimpleTestCase):
    def post(
        self,
        endpoint,
        options=None,
        token=FASTAPI_INTERNAL_TOKEN,
        content=VISUALIZATION_CSV,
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
                    f"/internal/v1/visualizations/{endpoint}",
                    headers=headers,
                    files={
                        "file": (
                            "visualization.csv",
                            content,
                            "application/octet-stream",
                        )
                    },
                    data=data,
                )

        return asyncio.run(send())

    def test_internal_visualization_endpoints_require_service_authentication(self):
        response = self.post("recommendations", token=None)
        self.assertEqual(response.status_code, 401)

    def test_recommendations_exclude_identifier_columns_and_cover_available_types(self):
        response = self.post("recommendations")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["row_count"], 5)
        self.assertTrue(
            all(
                recommendation.get("x_column") != "customer_id"
                and recommendation.get("y_column") != "customer_id"
                and "customer_id" not in recommendation.get("columns", [])
                for recommendation in payload["recommendations"]
            )
        )
        self.assertIn(
            "scatter",
            [recommendation["chart_type"] for recommendation in payload["recommendations"]],
        )
        self.assertIn(
            "line",
            [recommendation["chart_type"] for recommendation in payload["recommendations"]],
        )

    def test_chart_generation_supports_all_chart_types(self):
        chart_options = [
            {
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "sum",
            },
            {
                "chart_type": "horizontal_bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "sum",
            },
            {
                "chart_type": "line",
                "x_column": "date",
                "y_column": "amount",
            },
            {
                "chart_type": "pie",
                "x_column": "category",
            },
            {
                "chart_type": "donut",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "sum",
            },
            {
                "chart_type": "scatter",
                "x_column": "amount",
                "y_column": "margin",
            },
            {"chart_type": "histogram", "x_column": "amount"},
            {"chart_type": "box", "y_column": "amount"},
            {
                "chart_type": "area",
                "x_column": "date",
                "y_column": "amount",
                "aggregation": "sum",
            },
            {
                "chart_type": "heatmap",
                "columns": ["amount", "margin"],
            },
        ]
        for options in chart_options:
            with self.subTest(chart_type=options["chart_type"]):
                response = self.post("generate", options)
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                self.assertEqual(result["chart_type"], options["chart_type"])
                self.assertTrue(result["figure"]["data"])
                self.assertEqual(result["rows_before"], 5)

    def test_sum_mean_count_aggregation_and_category_filter_are_accurate(self):
        sum_result = self.post(
            "aggregate",
            {
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "sum",
                "sort_order": "desc",
            },
        )
        self.assertEqual(sum_result.status_code, 200, sum_result.text)
        sum_rows = sum_result.json()["rows"]
        self.assertEqual(sum_rows[0], {"category": "C", "amount": 50.0})

        mean_result = self.post(
            "aggregate",
            {
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "mean",
            },
        )
        self.assertEqual(mean_result.status_code, 200, mean_result.text)
        mean_rows = {
            row["category"]: row["amount"] for row in mean_result.json()["rows"]
        }
        self.assertEqual(mean_rows["A"], 15.0)

        count_result = self.post(
            "aggregate",
            {
                "chart_type": "bar",
                "x_column": "category",
                "aggregation": "count",
            },
        )
        self.assertEqual(count_result.status_code, 200, count_result.text)
        count_rows = {
            row["category"]: row["Count"] for row in count_result.json()["rows"]
        }
        self.assertEqual(count_rows, {"A": 2, "B": 2, "C": 1})

        filtered = self.post(
            "filter",
            {
                "filter_column": "category",
                "filter_values": ["B"],
            },
        )
        self.assertEqual(filtered.status_code, 200, filtered.text)
        self.assertEqual(filtered.json()["rows_after"], 2)
        self.assertTrue(filtered.json()["filtered"])

    def test_default_chart_title_names_the_selected_aggregation_and_columns(self):
        response = self.post(
            "generate",
            {
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "sum",
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["title"], "Sum of amount by category")

    def test_pie_default_title_reflects_implicit_sum_aggregation(self):
        response = self.post(
            "generate",
            {
                "chart_type": "pie",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "none",
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["title"], "Sum of amount by category")

        numeric_filter = self.post(
            "filter",
            {
                "filter_column": "amount",
                "numeric_min": 10,
                "numeric_max": 20,
            },
        )
        self.assertEqual(numeric_filter.status_code, 200, numeric_filter.text)
        self.assertEqual(numeric_filter.json()["rows_after"], 3)

    def test_min_max_and_ascending_sort_aggregations_are_accurate(self):
        response = self.post(
            "aggregate",
            {
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "min",
                "sort_order": "asc",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        rows = response.json()["rows"]
        self.assertEqual(rows[0], {"category": "B", "amount": 5.0})

        response = self.post(
            "aggregate",
            {
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "aggregation": "max",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        values = {row["category"]: row["amount"] for row in response.json()["rows"]}
        self.assertEqual(values, {"A": 20.0, "B": 15.0, "C": 50.0})

    def test_date_filter_no_date_recommendation_and_invalid_axes_are_handled(self):
        date_filter = self.post(
            "filter",
            {
                "filter_column": "date",
                "date_start": "2024-02-01",
                "date_end": "2024-02-28",
            },
        )
        self.assertEqual(date_filter.status_code, 200, date_filter.text)
        self.assertEqual(date_filter.json()["rows_after"], 2)

        invalid = self.post(
            "generate",
            {
                "chart_type": "scatter",
                "x_column": "category",
                "y_column": "amount",
            },
        )
        self.assertEqual(invalid.status_code, 422)

        categorical_only = b"team,region\nA,North\nA,South\nB,North\n"
        response = self.post(
            "recommendations",
            content=categorical_only,
        )
        self.assertEqual(response.status_code, 200)
        chart_types = [
            item["chart_type"] for item in response.json()["recommendations"]
        ]
        self.assertIn("bar", chart_types)
        self.assertTrue({"pie", "donut"} & set(chart_types))
        self.assertNotIn("line", chart_types)

    def test_top_n_and_empty_filter_produce_truthful_chart_metadata(self):
        response = self.post(
            "generate",
            {
                "chart_type": "pie",
                "x_column": "category",
                "top_n": 1,
            },
            content=(
                b"category,amount\nA,10\nB,5\nC,3\nD,2\n"
            ),
        )
        self.assertEqual(response.status_code, 200, response.text)
        chart = response.json()
        self.assertTrue(chart["top_n_applied"])
        self.assertEqual(chart["rows_displayed"], 2)
        self.assertIn("grouped as Other", " ".join(chart["notices"]))

        empty = self.post(
            "generate",
            {
                "chart_type": "bar",
                "x_column": "category",
                "y_column": "amount",
                "filter_column": "category",
                "filter_values": ["missing"],
            },
        )
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(empty.json()["rows_after_filter"], 0)
        self.assertIn(
            "No rows match",
            empty.json()["figure"]["layout"]["annotations"][0]["text"],
        )

    def test_missing_and_non_finite_values_are_json_safe(self):
        content = (
            b"category,amount,date\n"
            b"A,1,2024-01-01\nB,,2024-01-02\nC,inf,invalid\n"
        )
        preview = self.post("prepare", content=content)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertIsNone(preview.json()["rows"][1]["amount"])
        self.assertIsNone(preview.json()["rows"][2]["amount"])

        chart = self.post(
            "generate",
            {"chart_type": "histogram", "x_column": "amount"},
            content=content,
        )
        self.assertEqual(chart.status_code, 200, chart.text)
        self.assertTrue(chart.json()["figure"]["data"])

    def test_large_scatter_dataset_is_sampled_for_responsiveness(self):
        rows = "\n".join(f"{index},{index * 2}" for index in range(5100))
        content = f"x,y\n{rows}\n".encode()
        response = self.post(
            "generate",
            {
                "chart_type": "scatter",
                "x_column": "x",
                "y_column": "y",
            },
            content=content,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["sampled"])
        self.assertEqual(response.json()["rows_displayed"], 5000)
