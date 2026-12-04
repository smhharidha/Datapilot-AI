from datetime import date, datetime
from io import BytesIO
import json
import math
import re
from html import unescape

import mistune
import numpy as np
import pandas as pd
from openpyxl.chart import BarChart, DoughnutChart, LineChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .recommendations import deduplicated_recommendations


_NAVY = "17264B"
_PURPLE = "6754CE"
_LAVENDER = "F0EDFF"
_WHITE = "FFFFFF"
_GRID = "E2E6EF"
_MARKDOWN = mistune.create_markdown(renderer="ast", plugins=["table"])
_MAX_ROWS = 200
_CREDENTIAL_PATTERN = re.compile(
    r"\b(?:gsk_|sk-)[A-Za-z0-9_-]{12,}\b",
    re.IGNORECASE,
)
_FORMULA_PATTERN = re.compile(r"^[\s]*[=+\-@]")


def _safe_cell(value):
    if value is None:
        return None
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (datetime, date, int, float, bool)):
        return value
    if isinstance(value, str):
        value = _CREDENTIAL_PATTERN.sub("[redacted credential]", value)
        return f"'{value}" if _FORMULA_PATTERN.match(value) else value
    if pd.api.types.is_scalar(value) and pd.isna(value):
        return None
    if isinstance(value, dict):
        value = "; ".join(f"{key}: {item}" for key, item in value.items())
    elif isinstance(value, (list, tuple, set)):
        value = "; ".join(str(item) for item in value)
    else:
        value = str(value)
    value = _CREDENTIAL_PATTERN.sub("[redacted credential]", value)
    return f"'{value}" if _FORMULA_PATTERN.match(value) else value


def _frame(records, columns):
    frame = pd.DataFrame(records, columns=columns)
    if frame.empty:
        frame = pd.DataFrame(
            [{"Status": "No results available for this section."}]
        )
    frame.columns = [_safe_cell(column) for column in frame.columns]
    for column in frame.columns:
        frame[column] = frame[column].map(_safe_cell)
    return frame


def _header_style(cell):
    cell.fill = PatternFill("solid", fgColor=_NAVY)
    cell.font = Font(name="Calibri", size=11, bold=True, color=_WHITE)
    cell.alignment = Alignment(vertical="center", wrap_text=True)
    cell.border = Border(bottom=Side(style="thin", color=_GRID))


def _format_sheet(
    ws,
    header_rows=None,
    table_ranges=None,
    date_format="iso",
    number_format="grouped",
):
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "A6"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.orientation = "landscape"
    ws.print_title_rows = "1:5"
    ws.sheet_properties.tabColor = _PURPLE

    header_rows = header_rows or ([5] if ws.max_row >= 5 else [])
    for header_row in header_rows:
        for cell in ws[header_row]:
            _header_style(cell)
        ws.row_dimensions[header_row].height = 25

    for min_row, max_row, min_col, max_col, header_row in table_ranges or []:
        for row in ws.iter_rows(
            min_row=min_row,
            max_row=max_row,
            min_col=min_col,
            max_col=max_col,
        ):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if cell.row > header_row:
                    cell.fill = PatternFill(
                        "solid",
                        fgColor=_LAVENDER
                        if (cell.row - header_row) % 2 == 0
                        else _WHITE,
                    )
                    cell.border = Border(
                        bottom=Side(style="hair", color=_GRID)
                    )
                    header = str(
                        ws.cell(header_row, cell.column).value or ""
                    ).casefold()
                    row_label = str(
                        ws.cell(cell.row, 1).value or ""
                    ).casefold()
                    if (
                        "%" in header
                        or "completeness" in header
                        or "%" in row_label
                        or "completeness" in row_label
                    ):
                        if isinstance(cell.value, (int, float)):
                            cell.number_format = '0.00"%"'
                    elif isinstance(cell.value, int):
                        cell.number_format = (
                            "#,##0" if number_format == "grouped" else "0"
                        )
                    elif isinstance(cell.value, float):
                        cell.number_format = (
                            "#,##0.00" if number_format == "grouped" else "0.00"
                        )
                    elif isinstance(cell.value, (datetime, date)):
                        cell.number_format = {
                            "us": "mm/dd/yyyy",
                            "eu": "dd/mm/yyyy",
                        }.get(date_format, "yyyy-mm-dd")
                    if isinstance(cell.value, str) and len(cell.value) > 180:
                        ws.row_dimensions[cell.row].height = min(
                            180,
                            max(30, math.ceil(len(cell.value) / 85) * 15),
                        )

    for column_cells in ws.columns:
        column_letter = get_column_letter(column_cells[0].column)
        maximum = max(
            (
                max((len(line) for line in str(cell.value).splitlines()), default=0)
                for cell in column_cells
                if cell.value is not None
            ),
            default=10,
        )
        ws.column_dimensions[column_letter].width = max(
            12,
            min(maximum + 2, 65),
        )


def _create_sheet(
    writer,
    name,
    title,
    dataset_name,
    version_label,
    records,
    columns,
    date_format="iso",
    number_format="grouped",
):
    frame = _frame(records, columns)
    frame.to_excel(writer, sheet_name=name, index=False, startrow=4)
    ws = writer.book[name]
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=frame.shape[1])
    ws["A1"] = _safe_cell("DataPilot AI")
    ws["A1"].font = Font(name="Calibri", size=12, bold=True, color=_PURPLE)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=frame.shape[1])
    ws["A2"] = _safe_cell(title)
    ws["A2"].font = Font(name="Calibri", size=20, bold=True, color=_NAVY)
    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=frame.shape[1])
    ws["A3"] = _safe_cell(
        f"{dataset_name} · {version_label} · "
        f"Generated {datetime.now().astimezone():%Y-%m-%d %H:%M %Z}"
    )
    ws["A3"].font = Font(name="Calibri", size=10, color="67718A")
    ws["A3"].alignment = Alignment(wrap_text=True)
    ws.row_dimensions[2].height = 30
    ws.row_dimensions[3].height = 20
    last_row = 5 + len(frame)
    last_column = frame.shape[1]
    if last_column and last_row >= 5:
        ws.auto_filter.ref = (
            f"A5:{get_column_letter(last_column)}{last_row}"
        )
    _format_sheet(
        ws,
        table_ranges=[(6, max(6, last_row), 1, last_column, 5)],
        date_format=date_format,
        number_format=number_format,
    )
    return ws


def _number(value):
    if isinstance(value, bool):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if number.is_integer():
        return int(number)
    return number


def _identifier_columns(data):
    overview = data.get("overview") or {}
    identifiers = set(overview.get("identifier_columns") or [])
    identifiers.update(
        column.get("name")
        for column in overview.get("columns", [])
        if column.get("is_identifier")
    )
    return identifiers


def _summary_records(dataset_name, version_label, report_type, data):
    overview = data.get("overview") or {}
    return [
        {"Metric": "Report type", "Value": report_type},
        {"Metric": "Dataset", "Value": dataset_name},
        {"Metric": "Dataset version", "Value": version_label},
        {"Metric": "Rows", "Value": overview.get("row_count")},
        {"Metric": "Columns", "Value": overview.get("column_count")},
        {"Metric": "Missing values", "Value": overview.get("missing_values")},
        {"Metric": "Duplicate rows", "Value": overview.get("duplicate_rows")},
        {"Metric": "Completeness (%)", "Value": overview.get("completeness")},
    ]


def _overview_records(data):
    overview = data.get("overview") or {}
    return [
        {
            "Column": item.get("name"),
            "Detected type": item.get("kind"),
            "Missing values": item.get("missing_values", 0),
            "Missing (%)": item.get("missing_percentage"),
            "Identifier": bool(item.get("is_identifier")),
        }
        for item in overview.get("columns", [])[:_MAX_ROWS]
    ]


def _quality_records(data):
    quality = data.get("quality") or {}
    overview = data.get("overview") or {}
    rows = [
        {"Metric": "Rows", "Value": overview.get("row_count")},
        {"Metric": "Columns", "Value": overview.get("column_count")},
        {"Metric": "Missing values", "Value": overview.get("missing_values")},
        {"Metric": "Duplicate rows", "Value": overview.get("duplicate_rows")},
        {"Metric": "Completeness (%)", "Value": overview.get("completeness")},
        {
            "Metric": "Whitespace-only cells",
            "Value": quality.get("whitespace_values", 0),
        },
        {"Metric": "Empty rows", "Value": quality.get("empty_rows")},
        {
            "Metric": "Type conversion candidates",
            "Value": quality.get("type_conversion_candidates"),
        },
        {
            "Metric": "Completeness interpretation",
            "Value": (
                "Non-missing cells only; completeness does not establish accuracy, "
                "validity, consistency, or machine-learning suitability."
            ),
        },
        {
            "Metric": "Uniqueness measure",
            "Value": (
                f"Exact duplicate rows: {overview.get('duplicate_rows', 0)}."
            ),
        },
        {
            "Metric": "Potential outliers",
            "Value": (
                "Statistical flags are candidates for review, not proof of invalid data."
            ),
        },
    ]
    for item in quality.get("columns", [])[:_MAX_ROWS]:
        rows.append(
            {
                "Metric": "Column quality",
                "Column": item.get("name"),
                "Missing values": item.get("missing_values", 0),
                "Whitespace-only cells": item.get("whitespace_values", 0),
                "Potential outliers": item.get("outliers", 0),
                "Suggested type": item.get("suggested_type"),
            }
        )
    return rows


def _comparison_records(data):
    comparison = data.get("version_comparison") or {}
    before = comparison.get("before") or {}
    after = comparison.get("after") or {}
    return [
        {
            "Metric": label,
            "Before cleaning": before.get(key),
            "After cleaning": after.get(key),
        }
        for key, label in (
            ("row_count", "Rows"),
            ("column_count", "Columns"),
            ("missing_values", "Missing values"),
            ("duplicate_rows", "Duplicate rows"),
            ("completeness", "Completeness (%)"),
        )
        if key in before or key in after
    ]


def _statistics_records(data):
    identifiers = _identifier_columns(data)
    statistics = (data.get("eda") or {}).get("numerical_statistics", [])
    return [
        {
            "Column": item.get("column"),
            "Count": item.get("count"),
            "Sum": item.get("sum"),
            "Mean": item.get("mean"),
            "Median": item.get("median"),
            "Minimum": item.get("minimum"),
            "Maximum": item.get("maximum"),
            "Std. dev.": item.get("standard_deviation"),
        }
        for item in statistics[:_MAX_ROWS]
        if item.get("column") not in identifiers and not item.get("is_identifier")
    ]


def _categorical_records(data):
    identifiers = _identifier_columns(data)
    rows = []
    for summary in (data.get("eda") or {}).get("categorical_summary", []):
        if summary.get("column") in identifiers:
            continue
        rows.extend(
            {
                "Column": summary.get("column"),
                "Value": item.get("value"),
                "Count": item.get("count"),
                "Percentage (%)": item.get("percentage"),
            }
            for item in summary.get("distribution", [])[:_MAX_ROWS]
        )
        if summary.get("other_count"):
            rows.append(
                {
                    "Column": summary.get("column"),
                    "Value": "Other values (combined)",
                    "Count": summary.get("other_count"),
                    "Percentage (%)": summary.get("other_percentage"),
                }
            )
    return rows[:_MAX_ROWS]


def _correlation_records(data):
    correlation = (data.get("eda") or {}).get("correlation") or {}
    columns = correlation.get("columns", [])[:30]
    matrix = correlation.get("matrix", [])
    return [
        {
            "Column": name,
            **{
                other: (
                    matrix[row_index][column_index]
                    if row_index < len(matrix)
                    and column_index < len(matrix[row_index])
                    else None
                )
                for column_index, other in enumerate(columns)
            },
        }
        for row_index, name in enumerate(columns)
    ]


def _outlier_records(data):
    identifiers = _identifier_columns(data)
    return [
        {
            "Column": item.get("column"),
            "Method": item.get("method"),
            "Analyzed values": item.get("analyzed_values"),
            "Outlier count": item.get("outlier_count"),
            "Outlier (%)": item.get("outlier_percentage"),
            "Lower threshold": item.get("lower_threshold"),
            "Upper threshold": item.get("upper_threshold"),
        }
        for item in data.get("outliers", [])[:_MAX_ROWS]
        if item.get("column") not in identifiers
    ]


def _group_by_records(data):
    rows = []
    for saved in data.get("saved_analyses", []):
        if saved.get("analysis_type") != "group_by":
            continue
        result = saved.get("result")
        analysis = result.get("analysis") if isinstance(result, dict) else None
        if not isinstance(analysis, dict):
            continue
        for item in analysis.get("rows", [])[:_MAX_ROWS]:
            if isinstance(item, dict):
                rows.append(
                    {
                        "Analysis": saved.get("title"),
                        "Group column": analysis.get("group_column"),
                        "Value column": analysis.get("value_column"),
                        "Aggregation": analysis.get("aggregation"),
                        "Group": item.get("group"),
                        "Value": item.get("value"),
                    }
                )
    return rows[:_MAX_ROWS]


def _time_series_records(data):
    rows = []
    for result in data.get("time_series", []):
        for point in result.get("points", [])[:_MAX_ROWS]:
            rows.append(
                {
                    "Date column": result.get("date_column"),
                    "Value column": result.get("value_column"),
                    "Period": _date_value(point.get("period")),
                    "Value": point.get("value"),
                    "Aggregation": result.get("aggregation"),
                    "Trend": result.get("trend_direction"),
                }
            )
    return rows[:_MAX_ROWS]


def _date_value(value):
    if not isinstance(value, str):
        return value
    if not re.match(r"^\d{4}-\d{2}(?:-\d{2})?(?:T.*)?$", value):
        return value
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            return date.fromisoformat(f"{value}-01" if len(value) == 7 else value)
        except ValueError:
            return value
    return parsed.replace(tzinfo=None) if "T" in value else parsed.date()


def _markdown_plain_text(content):
    content = _CREDENTIAL_PATTERN.sub("[redacted credential]", str(content))
    if content.lstrip().startswith(("{", "[")):
        try:
            if isinstance(json.loads(content), (dict, list)):
                return "A technical JSON response was omitted."
        except (TypeError, ValueError):
            pass

    def render(tokens):
        parts = []
        for token in tokens or []:
            token_type = token.get("type")
            raw = token.get("raw", "")
            children = token.get("children", [])
            if token_type in {"text", "codespan"}:
                parts.append(raw)
            elif token_type in {"softbreak", "linebreak"}:
                parts.append("\n")
            elif token_type == "block_code":
                code = raw.strip()
                try:
                    if isinstance(json.loads(code), (dict, list)):
                        parts.append("[technical JSON code block omitted]")
                        continue
                except (TypeError, ValueError):
                    pass
                parts.append(code)
            elif token_type in {"inline_html", "block_html"}:
                parts.append(re.sub(r"<[^>]*>", "", unescape(raw)))
            elif token_type == "table":
                for table_section in children:
                    for row in table_section.get("children", []):
                        values = [
                            render(cell.get("children", []))
                            for cell in row.get("children", [])
                        ]
                        if values:
                            parts.append("; ".join(values))
            elif token_type == "list":
                for item in children:
                    item_text = render(item.get("children", []))
                    if item_text.strip():
                        parts.append(f"- {item_text.strip()}")
            elif children:
                parts.append(render(children))
            elif raw:
                parts.append(raw)
        return "\n".join(part for part in parts if part)

    return re.sub(r"\n{3,}", "\n\n", render(_MARKDOWN(content))).strip()


def _observation_text(observations):
    if not isinstance(observations, list):
        return ""
    formatted = []

    def flatten(value, label="", limit=12):
        if len(formatted) >= limit:
            return
        if isinstance(value, dict):
            if (
                {
                    "group_column",
                    "value_column",
                    "aggregation",
                    "rows",
                }
                <= value.keys()
                and isinstance(value.get("rows"), list)
            ):
                aggregation_label = {
                    "mean": "Average",
                    "median": "Median",
                    "min": "Minimum",
                    "max": "Maximum",
                    "std": "Standard deviation",
                    "sum": "Sum",
                }.get(
                    str(value["aggregation"]).casefold(),
                    str(value["aggregation"]).replace("_", " ").capitalize(),
                )
                formatted.append(
                    f"{aggregation_label} of {value['value_column']} "
                    f"by {value['group_column']}"
                )
                for row in value["rows"][: limit - len(formatted)]:
                    flatten(row, "", limit)
                return
            if isinstance(value.get("statistics"), list):
                for statistic in value["statistics"]:
                    if not isinstance(statistic, dict):
                        continue
                    metrics = [
                        f"{metric} {statistic[metric]}"
                        for metric in ("sum", "mean", "median", "minimum", "maximum")
                        if statistic.get(metric) is not None
                    ]
                    if statistic.get("column") and metrics:
                        formatted.append(
                            f"{statistic['column']}: " + ", ".join(metrics)
                        )
                    if len(formatted) >= limit:
                        break
                return
            if "group" in value and "value" in value:
                formatted.append(f"{value['group']}: {value['value']}")
                return
            if "label" in value and "value" in value:
                formatted.append(f"{value['label']}: {value['value']}")
                return
            for key, item_value in value.items():
                if key in {"matrix", "truncated", "truncated_columns"}:
                    continue
                next_label = " ".join(
                    part for part in (label, str(key).replace("_", " ")) if part
                )
                flatten(item_value, next_label, limit)
                if len(formatted) >= limit:
                    break
        elif isinstance(value, list):
            for item_value in value:
                flatten(item_value, label, limit)
                if len(formatted) >= limit:
                    break
        elif value is not None and not isinstance(value, (bool,)):
            formatted.append(f"{label}: {value}" if label else str(value))

    for item in observations[:30]:
        if isinstance(item, dict):
            label = str(item.get("tool", "Verified analysis")).replace("_", " ")
            flatten(item.get("data", item), label.title())
        elif isinstance(item, str):
            formatted.append(item)
    return re.sub(r"\s+", " ", "; ".join(formatted)).strip()


def _insight_records(data):
    rows = []
    for conversation in data.get("ai_insights", []):
        for index, message in enumerate(conversation.get("messages", [])[-5:], 1):
            rows.append(
                {
                    "Conversation": conversation.get("title", "AI conversation"),
                    "Response": index,
                    "Answer classification": "AI-generated interpretation",
                    "Answer": re.sub(
                        r"\s+",
                        " ",
                        _markdown_plain_text(message.get("content", "")),
                    ).strip(),
                    "Verified observations": _observation_text(
                        message.get("observations")
                    ),
                    "Created": _date_value(message.get("created_at")),
                }
            )
    return rows[:100]


def _recommendation_records(data):
    return [
        {"Category": category, "Recommendation": message}
        for category, message in deduplicated_recommendations(data)[:_MAX_ROWS]
    ]


def _limitation_records(data):
    overview = data.get("overview") or {}
    limitations = list(data.get("limitations") or [])
    if not overview.get("date_columns"):
        limitations.append(
            "No date columns were detected; time-based trends may be unavailable."
        )
    if _identifier_columns(data):
        limitations.append(
            "Likely identifier columns: "
            + ", ".join(sorted(_identifier_columns(data)))
            + "."
        )
    limitations = list(dict.fromkeys(limitations))
    if not limitations:
        limitations.append("No additional limitations were reported.")
    return [{"Limitation": item} for item in limitations[:_MAX_ROWS]]


def _visualization_series(chart):
    figure = chart.get("figure") or {}
    traces = figure.get("data") or []
    series = []
    for index, trace in enumerate(traces):
        categories = trace.get("x") or trace.get("labels") or []
        values = trace.get("y") or trace.get("values") or []
        if not categories or not values:
            continue
        clean_values = [_number(value) for value in values]
        if not any(value is not None for value in clean_values):
            continue
        series.append(
            {
                "name": trace.get("name") or f"Series {index + 1}",
                "categories": [str(item) for item in categories],
                "values": clean_values,
            }
        )
    return series


def _write_visualizations(
    writer,
    title,
    dataset_name,
    version_label,
    data,
    date_format="iso",
    number_format="grouped",
):
    name = "Visualizations"
    visualization_list = data.get("visualizations", [])
    if not visualization_list:
        return _create_sheet(
            writer,
            name,
            title,
            dataset_name,
            version_label,
            [],
            ["Status"],
            date_format=date_format,
            number_format=number_format,
        )

    for chart_index, chart in enumerate(visualization_list[:12]):
        series = _visualization_series(chart)
        if not series:
            continue
        categories = series[0]["categories"]
        rows = []
        for category_index, category in enumerate(categories):
            row = {"Category": category}
            for item in series:
                row[item["name"]] = (
                    item["values"][category_index]
                    if category_index < len(item["values"])
                    else None
                )
            rows.append(row)
        frame = _frame(rows, ["Category"] + [item["name"] for item in series])
        startrow = 4 if chart_index == 0 else startrow + max(previous_length, 18) + 3
        if chart_index == 0:
            frame.to_excel(
                writer,
                sheet_name=name,
                index=False,
                startrow=startrow + 1,
            )
            ws = writer.book[name]
            merge_column = max(frame.shape[1], 3)
            ws.merge_cells(
                start_row=1,
                start_column=1,
                end_row=1,
                end_column=merge_column,
            )
            ws["A1"] = _safe_cell("DataPilot AI")
            ws["A1"].font = Font(name="Calibri", size=12, bold=True, color=_PURPLE)
            ws.merge_cells(
                start_row=2,
                start_column=1,
                end_row=2,
                end_column=merge_column,
            )
            ws["A2"] = _safe_cell(title)
            ws["A2"].font = Font(name="Calibri", size=20, bold=True, color=_NAVY)
            ws.merge_cells(
                start_row=3,
                start_column=1,
                end_row=3,
                end_column=merge_column,
            )
            ws["A3"] = _safe_cell(
                f"{dataset_name} · {version_label} · "
                f"Generated {datetime.now().astimezone():%Y-%m-%d %H:%M %Z}"
            )
            ws["A3"].font = Font(name="Calibri", size=10, color="67718A")
            ws.freeze_panes = "A6"
            ws.sheet_properties.tabColor = _PURPLE
            ws.sheet_view.showGridLines = False
            ws.page_setup.orientation = "landscape"
            ws.page_setup.fitToWidth = 1
            ws.page_setup.fitToHeight = 0
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.print_title_rows = "1:5"
        else:
            frame.to_excel(
                writer,
                sheet_name=name,
                index=False,
                startrow=startrow + 1,
            )
            ws = writer.book[name]

        config = chart.get("configuration") or {}
        chart_title = chart.get("title") or chart.get("name") or f"Chart {chart_index + 1}"
        chart_type = config.get("chart_type") or chart.get("chart_type", "")
        details = (
            f"Category/X: {config.get('x_column') or 'Not configured'} · "
            f"Value/Y: {config.get('y_column') or 'Record count'} · "
            f"Aggregation: {config.get('aggregation') or 'none'}"
        )
        title_row = startrow + 1
        ws.cell(title_row, 1, _safe_cell(f"{chart_title} · {chart_type}"))
        ws.cell(title_row, 1).font = Font(
            name="Calibri", size=12, bold=True, color=_NAVY
        )
        ws.cell(title_row + 1, 1, _safe_cell(details))
        ws.cell(title_row + 1, 1).alignment = Alignment(wrap_text=True)
        header_row = startrow + 2
        last_data_row = header_row + len(frame)
        last_col = frame.shape[1]
        _format_sheet(
            ws,
            header_rows=[header_row],
            table_ranges=[
                (header_row + 1, max(header_row + 1, last_data_row), 1, last_col, header_row)
            ],
            date_format=date_format,
            number_format=number_format,
        )
        ws.freeze_panes = "A7"
        chart_object = None
        if chart_type in {"pie", "donut"}:
            chart_object = DoughnutChart() if chart_type == "donut" else PieChart()
            chart_object.dataLabels = DataLabelList()
            chart_object.dataLabels.showPercent = True
            chart_object.dataLabels.showLeaderLines = True
        elif chart_type in {"line", "scatter"}:
            chart_object = LineChart()
        elif chart_type in {"bar", "horizontal_bar", "column"}:
            chart_object = BarChart()
            if chart_type == "horizontal_bar":
                chart_object.type = "bar"
            else:
                chart_object.type = "col"
        if chart_object is not None:
            chart_object.title = str(chart_title)[:80]
            chart_object.style = 10
            chart_object.height = 8
            chart_object.width = 15
            if last_data_row > header_row:
                chart_object.add_data(
                    Reference(
                        ws,
                        min_col=2,
                        max_col=last_col,
                        min_row=header_row,
                        max_row=last_data_row,
                    ),
                    titles_from_data=True,
                )
                chart_object.set_categories(
                    Reference(
                        ws,
                        min_col=1,
                        min_row=header_row + 1,
                        max_row=last_data_row,
                    )
                )
                if chart_type in {"pie", "donut"}:
                    chart_object.dataLabels.showLegendKey = False
                elif last_col <= 2:
                    chart_object.legend = None
                ws.add_chart(chart_object, f"E{title_row}")
        previous_length = len(frame)

    if name not in writer.book.sheetnames:
        return _create_sheet(
            writer,
            name,
            title,
            dataset_name,
            version_label,
            [],
            ["Status"],
            date_format=date_format,
            number_format=number_format,
        )
    return writer.book[name]


def build_report_excel(
    *,
    title,
    dataset_name,
    version_label,
    report_type,
    sections,
    data,
    date_format="iso",
    number_format="grouped",
):
    date_format = date_format if date_format in {"iso", "us", "eu"} else "iso"
    number_format = (
        number_format if number_format in {"grouped", "plain"} else "grouped"
    )
    buffer = BytesIO()
    overview = data.get("overview") or {}
    section_data = {
        "executive_summary": (
            "Executive Summary",
            _summary_records(dataset_name, version_label, report_type, data),
            ["Metric", "Value"],
        ),
        "dataset_overview": (
            "Dataset Overview",
            _overview_records(data),
            ["Column", "Detected type", "Missing values", "Missing (%)", "Identifier"],
        ),
        "data_quality": (
            "Data Quality",
            _quality_records(data),
            [
                "Metric",
                "Value",
                "Column",
                "Missing values",
                "Whitespace-only cells",
                "Potential outliers",
                "Suggested type",
            ],
        ),
        "version_comparison": (
            "Cleaning Comparison",
            _comparison_records(data),
            ["Metric", "Before cleaning", "After cleaning"],
        ),
        "descriptive_statistics": (
            "Descriptive Statistics",
            _statistics_records(data),
            [
                "Column",
                "Count",
                "Sum",
                "Mean",
                "Median",
                "Minimum",
                "Maximum",
                "Std. dev.",
            ],
        ),
        "categorical_analysis": (
            "Categorical Analysis",
            _categorical_records(data),
            ["Column", "Value", "Count", "Percentage (%)"],
        ),
        "group_by_analysis": (
            "Group-by Analysis",
            _group_by_records(data),
            [
                "Analysis",
                "Group column",
                "Value column",
                "Aggregation",
                "Group",
                "Value",
            ],
        ),
        "correlation_analysis": (
            "Correlation",
            _correlation_records(data),
            ["Column"]
            + list(((data.get("eda") or {}).get("correlation") or {}).get("columns", []))[:30],
        ),
        "outlier_analysis": (
            "Outlier Analysis",
            _outlier_records(data),
            [
                "Column",
                "Method",
                "Analyzed values",
                "Outlier count",
                "Outlier (%)",
                "Lower threshold",
                "Upper threshold",
            ],
        ),
        "ai_insights": (
            "AI Insights",
            _insight_records(data),
            [
                "Conversation",
                "Response",
                "Answer classification",
                "Answer",
                "Verified observations",
                "Created",
            ],
        ),
        "recommendations": (
            "Recommendations",
            _recommendation_records(data),
            ["Category", "Recommendation"],
        ),
        "limitations": (
            "Limitations",
            _limitation_records(data),
            ["Limitation"],
        ),
    }

    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for section in sections:
            if section == "time_series_analysis" and data.get("time_series"):
                _create_sheet(
                    writer,
                    "Time Series",
                    title,
                    dataset_name,
                    version_label,
                    _time_series_records(data),
                    [
                        "Date column",
                        "Value column",
                        "Period",
                        "Value",
                        "Aggregation",
                        "Trend",
                    ],
                    date_format=date_format,
                    number_format=number_format,
                )
            elif section == "visualizations":
                _write_visualizations(
                    writer,
                    title,
                    dataset_name,
                    version_label,
                    data,
                    date_format=date_format,
                    number_format=number_format,
                )
            elif section in section_data:
                sheet_name, records, columns = section_data[section]
                if section == "group_by_analysis" and not records:
                    records = [
                        {
                            "Status": (
                                "No saved group-by results were selected for this "
                                "dataset version."
                            )
                        }
                    ]
                    columns = ["Status"]
                _create_sheet(
                    writer,
                    sheet_name,
                    title,
                    dataset_name,
                    version_label,
                    records,
                    columns,
                    date_format=date_format,
                    number_format=number_format,
                )

        if not writer.book.worksheets:
            _create_sheet(
                writer,
                "Executive Summary",
                title,
                dataset_name,
                version_label,
                _summary_records(dataset_name, version_label, report_type, data),
                ["Metric", "Value"],
                date_format=date_format,
                number_format=number_format,
            )

    buffer.seek(0)
    return buffer.getvalue()
