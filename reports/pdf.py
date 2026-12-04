from datetime import datetime, timezone
from io import BytesIO
import json
from math import floor, isfinite, log10
import re
from xml.sax.saxutils import escape

import mistune
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    KeepTogether,
    LongTable,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .recommendations import deduplicated_recommendations


_NAVY = colors.HexColor("#17264b")
_PURPLE = colors.HexColor("#6754ce")
_LAVENDER = colors.HexColor("#f0edff")
_MUTED = colors.HexColor("#67718a")
_GRID = colors.HexColor("#e2e6ef")
_CHART_COLORS = (
    colors.HexColor("#6754ce"),
    colors.HexColor("#907fe0"),
    colors.HexColor("#298a9e"),
    colors.HexColor("#e39851"),
    colors.HexColor("#7d9d70"),
)
_MAX_TABLE_ROWS = 80
_MARKDOWN = mistune.create_markdown(renderer="ast", plugins=["table"])


def _text(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, float):
        if not isfinite(value):
            return "—"
        if value.is_integer():
            return f"{value:,.0f}"
        decimals = (
            2
            if abs(value) >= 1
            else max(2, min(8, 2 - floor(log10(abs(value)))))
        )
        return f"{value:,.{decimals}f}".rstrip("0").rstrip(".")
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}"
    return str(value)


def _percentage(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not isfinite(number):
        return "—"
    return f"{number:,.2f}%"


def _paragraph(value, style):
    value = escape(_text(value)).replace("\r\n", "\n").replace("\n", "<br/>")
    return Paragraph(value, style)


def _table(rows, styles, widths=None):
    converted = [
        [
            item
            if isinstance(item, Flowable)
            else _paragraph(
                item,
                styles["TableHeader"] if row_index == 0 else styles["TableCell"],
            )
            for item in row
        ]
        for row_index, row in enumerate(rows)
    ]
    table_class = LongTable if len(converted) > 16 else Table
    table = table_class(
        converted,
        colWidths=widths,
        repeatRows=1,
        hAlign="LEFT",
        splitByRow=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), _NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("BACKGROUND", (0, 1), (-1, -1), colors.white),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _LAVENDER]),
                ("GRID", (0, 0), (-1, -1), 0.35, _GRID),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return KeepTogether([table]) if len(converted) <= 8 else table


def _section(story, title, styles):
    story.append(Paragraph(escape(title), styles["SectionHeading"]))


def _keep_section_headings(story):
    kept = []
    index = 0
    while index < len(story):
        item = story[index]
        if (
            isinstance(item, Paragraph)
            and item.style.name == "SectionHeading"
            and index + 1 < len(story)
            and not isinstance(story[index + 1], LongTable)
        ):
            following = story[index + 1]
            grouped = [item]
            grouped.extend(
                following._content
                if isinstance(following, KeepTogether)
                else [following]
            )
            consumed = 2
            if (
                isinstance(following, Paragraph)
                and following.style.name == "Subheading"
                and index + 2 < len(story)
                and not isinstance(story[index + 2], LongTable)
            ):
                next_content = story[index + 2]
                grouped.extend(
                    next_content._content
                    if isinstance(next_content, KeepTogether)
                    else [next_content]
                )
                consumed = 3
            kept.append(KeepTogether(grouped))
            index += consumed
        else:
            kept.append(item)
            index += 1
    return kept


def _identifier_columns(data):
    overview = data.get("overview") or {}
    identifiers = set(overview.get("identifier_columns") or [])
    identifiers.update(
        column.get("name")
        for column in overview.get("columns", [])
        if column.get("is_identifier")
    )
    return identifiers


def _summary_cards(overview, styles):
    metrics = [
        ("ROWS", _text(overview.get("row_count"))),
        ("COLUMNS", _text(overview.get("column_count"))),
        ("MISSING VALUES", _text(overview.get("missing_values"))),
        ("DUPLICATES", _text(overview.get("duplicate_rows"))),
        ("COMPLETENESS", _percentage(overview.get("completeness"))),
    ]
    cards = [
        [
            Paragraph(label, styles["MetricLabel"]),
            Paragraph(value, styles["MetricValue"]),
        ]
        for label, value in metrics
    ]
    table = Table(
        [cards],
        colWidths=[6.75 * inch / len(cards)] * len(cards),
        hAlign="LEFT",
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _LAVENDER),
                ("BOX", (0, 0), (-1, -1), 0.5, _GRID),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.white),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 9),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
            ]
        )
    )
    return table


def _metric_table(metrics, styles):
    rows = [["Metric", "Verified value"]]
    rows.extend([[_text(label), _text(value)] for label, value in metrics])
    return _table(rows, styles, [3.1 * inch, 3.65 * inch])


def _overview(story, data, styles):
    overview = data.get("overview") or {}
    column_rows = [["Column", "Detected type", "Missing", "Missing %", "Identifier"]]
    for column in overview.get("columns", [])[:_MAX_TABLE_ROWS]:
        column_rows.append(
            [
                column.get("name", ""),
                column.get("kind", ""),
                column.get("missing_values", 0),
                _percentage(column.get("missing_percentage")),
                "Yes" if column.get("is_identifier") else "No",
            ]
        )
    if len(overview.get("columns", [])) > _MAX_TABLE_ROWS:
        story.append(
            _paragraph(
                f"Showing {_MAX_TABLE_ROWS} of {len(overview['columns'])} columns.",
                styles["Note"],
            )
        )
    if len(column_rows) > 1:
        story.append(
            _table(
                column_rows,
                styles,
                [1.75 * inch, 1.25 * inch, 0.8 * inch, 1 * inch, 0.9 * inch],
            )
        )


def _quality(story, data, styles):
    quality = data.get("quality") or {}
    overview = data.get("overview") or {}
    story.append(
        _metric_table(
            [
                ("Whitespace-only cells", quality.get("whitespace_values", 0)),
                ("Empty rows", quality.get("empty_rows")),
                ("Type conversion candidates", quality.get("type_conversion_candidates")),
            ],
            styles,
        )
    )
    story.append(
        _paragraph(
            "Completeness measures non-missing cells only. It does not establish "
            "accuracy, validity, consistency, or machine-learning suitability. "
            f"Uniqueness is represented by exact duplicate rows "
            f"({overview.get('duplicate_rows', 0)}); potential outliers are "
            "statistical candidates for review, not proof of invalid data.",
            styles["Note"],
        )
    )
    rows = [["Column", "Missing", "Whitespace", "Potential outliers", "Suggested type"]]
    for column in quality.get("columns", [])[:_MAX_TABLE_ROWS]:
        rows.append(
            [
                column.get("name", ""),
                column.get("missing_values", 0),
                column.get("whitespace_values", 0),
                column.get("outliers", 0),
                column.get("suggested_type") or "—",
            ]
        )
    if len(rows) > 1:
        story.extend([Spacer(1, 10), _table(rows, styles)])


def _version_comparison(story, data, styles):
    comparison = data.get("version_comparison")
    if not isinstance(comparison, dict):
        story.append(
            _paragraph(
                "No saved original-versus-cleaned comparison is available for this "
                "dataset version.",
                styles["BodyText"],
            )
        )
        return
    before = comparison.get("before")
    after = comparison.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict):
        story.append(
            _paragraph(
                "The saved cleaning history does not contain a complete before/after "
                "comparison.",
                styles["BodyText"],
            )
        )
        return
    rows = [["Measure", "Before cleaning", "After cleaning"]]
    for key, label in (
        ("row_count", "Rows"),
        ("column_count", "Columns"),
        ("missing_values", "Missing values"),
        ("duplicate_rows", "Duplicate rows"),
        ("completeness", "Completeness"),
    ):
        if key in before or key in after:
            if key == "completeness":
                rows.append(
                    [
                        label,
                        _percentage(before.get(key)),
                        _percentage(after.get(key)),
                    ]
                )
            else:
                rows.append([label, before.get(key, "—"), after.get(key, "—")])
    story.append(_table(rows, styles))


def _statistics(story, data, styles):
    analysis = data.get("eda") or {}
    identifiers = _identifier_columns(data)
    all_statistics = analysis.get("numerical_statistics", [])
    statistics = [
        item
        for item in all_statistics
        if item.get("column") not in identifiers and not item.get("is_identifier")
    ]
    excluded = [
        item.get("column")
        for item in all_statistics
        if item.get("column") in identifiers or item.get("is_identifier")
    ]
    if excluded:
        story.append(
            _paragraph(
                "Likely identifier columns excluded from business statistics: "
                + ", ".join(excluded)
                + ".",
                styles["Note"],
            )
        )
    if not statistics:
        story.append(
            _paragraph(
                "No non-identifier numerical columns were available for descriptive "
                "statistics.",
                styles["BodyText"],
            )
        )
        return
    headers = [
        "Column",
        "Count",
        "Sum",
        "Mean",
        "Median",
        "Min",
        "Max",
        "Std. dev.",
    ]
    rows = [headers]
    for item in statistics[:_MAX_TABLE_ROWS]:
        rows.append(
            [
                item.get("column", ""),
                item.get("count", 0),
                item.get("sum"),
                item.get("mean"),
                item.get("median"),
                item.get("minimum"),
                item.get("maximum"),
                item.get("standard_deviation"),
            ]
        )
    if len(statistics) > _MAX_TABLE_ROWS:
        story.append(_paragraph("Additional columns were omitted from this table.", styles["Note"]))
    story.append(
        _table(
            rows,
            styles,
            [
                1 * inch,
                0.65 * inch,
                1.05 * inch,
                0.9 * inch,
                0.8 * inch,
                0.65 * inch,
                0.65 * inch,
                1.05 * inch,
            ],
        )
    )


def _categorical(story, data, styles):
    identifiers = _identifier_columns(data)
    all_summaries = (data.get("eda") or {}).get("categorical_summary", [])
    summaries = [
        summary
        for summary in all_summaries
        if summary.get("column") not in identifiers
    ]
    excluded = [
        summary.get("column")
        for summary in all_summaries
        if summary.get("column") in identifiers
    ]
    if excluded:
        story.append(
            _paragraph(
                "Likely identifier columns excluded from category insights: "
                + ", ".join(excluded)
                + ".",
                styles["Note"],
            )
        )
    if not summaries:
        story.append(
            _paragraph(
                "No non-identifier categorical columns were available for frequency "
                "analysis.",
                styles["BodyText"],
            )
        )
        return
    for summary in summaries[:30]:
        story.append(
            Paragraph(
                escape(f'{summary.get("column", "Category")} distribution'),
                styles["Subheading"],
            )
        )
        rows = [["Value", "Count", "Percentage"]]
        for item in summary.get("distribution", [])[:25]:
            rows.append(
                [
                    item.get("value", "—"),
                    item.get("count", 0),
                    _percentage(item.get("percentage")),
                ]
            )
        if summary.get("other_count"):
            rows.append(
                [
                    "Other values (combined)",
                    summary.get("other_count"),
                    _percentage(summary.get("other_percentage")),
                ]
            )
        story.append(_table(rows, styles, [3.7 * inch, 1.4 * inch, 1.65 * inch]))
        story.append(Spacer(1, 8))


def _correlation(story, data, styles):
    correlation = (data.get("eda") or {}).get("correlation") or {}
    columns = correlation.get("columns", [])
    matrix = correlation.get("matrix", [])
    if not columns or not matrix:
        story.append(
            _paragraph("No usable numerical columns were available for correlation analysis.", styles["BodyText"])
        )
        return
    if len(columns) > 12:
        story.append(
            _paragraph(
                f"Showing the first 12 of {len(columns)} numerical columns to keep the matrix within page width.",
                styles["Note"],
            )
        )
    visible_columns = columns[:12]
    rows = [["Column"] + visible_columns]
    for index, name in enumerate(visible_columns):
        values = matrix[index] if index < len(matrix) else []
        rows.append(
            [name]
            + [
                _text(values[column_index]) if column_index < len(values) else "—"
                for column_index in range(len(visible_columns))
            ]
        )
    width = 6.75 * inch / (len(visible_columns) + 1)
    story.append(_table(rows, styles, [width] * (len(visible_columns) + 1)))
    warning = correlation.get("warning", "")
    excluded = correlation.get("excluded_identifier_columns") or []
    if excluded:
        warning = (
            (warning + " ") if warning else ""
        ) + "Likely identifiers excluded: " + ", ".join(excluded) + "."
    if warning:
        story.append(Spacer(1, 5))
        story.append(_paragraph(warning, styles["Note"]))


def _outliers(story, data, styles):
    identifiers = _identifier_columns(data)
    all_results = data.get("outliers", [])
    results = [
        item for item in all_results if item.get("column") not in identifiers
    ]
    excluded = [
        item.get("column")
        for item in all_results
        if item.get("column") in identifiers
    ]
    if excluded:
        story.append(
            _paragraph(
                "Likely identifier columns excluded from business outlier insights: "
                + ", ".join(excluded)
                + ".",
                styles["Note"],
            )
        )
    if not results:
        story.append(
            _paragraph(
                "No non-identifier numerical columns were available for outlier "
                "analysis.",
                styles["BodyText"],
            )
        )
        return
    rows = [
        [
            "Column",
            "Method",
            "Analyzed values",
            "Outlier count",
            "Outlier %",
            "Lower / upper threshold",
        ]
    ]
    for item in results:
        rows.append(
            [
                item.get("column", ""),
                item.get("method", ""),
                item.get("analyzed_values", 0),
                item.get("outlier_count", 0),
                _percentage(item.get("outlier_percentage")),
                f'{_text(item.get("lower_threshold"))} / {_text(item.get("upper_threshold"))}',
            ]
        )
    story.append(_table(rows, styles))
    if data.get("outliers_truncated"):
        story.append(_paragraph("Outlier analysis was limited to the first 30 numerical columns.", styles["Note"]))


def _time_series(story, data, styles):
    results = data.get("time_series", [])
    for result in results:
        story.append(
            Paragraph(
                escape(
                    f'{result.get("value_column")} by {result.get("date_column")} '
                    f'({result.get("period")} · {result.get("aggregation")})'
                ),
                styles["Subheading"],
            )
        )
        rows = [["Period", "Value"]]
        rows.extend(
            [[item.get("period", ""), item.get("value")] for item in result.get("points", [])[:100]]
        )
        story.append(_table(rows, styles, [3.4 * inch, 3.35 * inch]))
        trend = result.get("trend_direction")
        if trend:
            story.append(_paragraph(f"Calculated trend direction: {trend}.", styles["Note"]))
    if data.get("time_series_truncated"):
        story.append(_paragraph("Additional date/value pairs were not analyzed.", styles["Note"]))


def _chart_drawing(chart):
    figure = chart.get("figure") or {}
    traces = figure.get("data") or []
    title = chart.get("title") or chart.get("name") or "Saved visualization"
    width, height = 468, 230
    drawing = Drawing(width, height)
    drawing.add(
        String(
            4,
            height - 14,
            title[:62],
            fontName="Helvetica-Bold",
            fontSize=10,
            fillColor=_NAVY,
        )
    )

    pie_trace = next((item for item in traces if item.get("type") == "pie"), None)
    if pie_trace:
        values = []
        raw_labels = []
        for label, value in zip(pie_trace.get("labels", []), pie_trace.get("values", [])):
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if isfinite(number) and number >= 0:
                raw_labels.append(str(label))
                values.append(number)
        if values and sum(values) > 0:
            pie = Pie()
            pie.x, pie.y, pie.width, pie.height = 138, 18, 175, 175
            total = sum(values)
            pie.data = values
            pie.labels = [
                f"{label[:14]} ({value * 100 / total:.1f}%)"
                for label, value in zip(raw_labels, values)
            ]
            pie.slices.strokeColor = colors.white
            pie.slices.fontName = "Helvetica"
            pie.slices.fontSize = 8
            pie.slices.fontColor = _NAVY
            for index in range(len(pie.data)):
                pie.slices[index].fillColor = _CHART_COLORS[index % len(_CHART_COLORS)]
            drawing.add(pie)
            return drawing

    first_trace = traces[0] if traces else {}
    unsupported_graphics = (
        first_trace.get("type") in {"box", "histogram", "heatmap"}
        or (
            first_trace.get("type") == "bar"
            and first_trace.get("orientation") == "h"
        )
        or (
            first_trace.get("type") == "scatter"
            and "lines" not in (first_trace.get("mode") or "")
        )
    )
    if unsupported_graphics:
        drawing.add(
            String(
                8,
                height / 2,
                "Chart data is listed in the table below.",
                fontSize=9,
                fillColor=_MUTED,
            )
        )
        return drawing

    numeric_traces = []
    for trace in traces:
        x_values = trace.get("x") or []
        y_values = trace.get("y") or []
        if not x_values and trace.get("labels"):
            x_values = trace["labels"]
            y_values = trace.get("values") or []
        points = []
        for label, value in zip(x_values, y_values):
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if isfinite(number):
                points.append((str(label), number))
        if points:
            numeric_traces.append((trace, points[:12]))
    if not numeric_traces:
        drawing.add(
            String(8, height / 2, "Chart data could not be rendered as a compact PDF graphic.", fontSize=9, fillColor=_MUTED)
        )
        return drawing

    x0, y0, plot_width, plot_height = 54, 45, 392, 145
    all_values = [value for _, points in numeric_traces for _, value in points]
    minimum = min(0, min(all_values))
    maximum = max(0, max(all_values))
    if minimum == maximum:
        maximum = minimum + 1
    zero_y = y0 + (0 - minimum) / (maximum - minimum) * plot_height
    drawing.add(Line(x0, y0, x0, y0 + plot_height, strokeColor=_GRID))
    drawing.add(Line(x0, zero_y, x0 + plot_width, zero_y, strokeColor=_GRID))

    for series_index, (trace, _) in enumerate(numeric_traces[:4]):
        legend_name = trace.get("name")
        if not legend_name:
            continue
        legend_x = 8 + series_index * 112
        drawing.add(
            Rect(
                legend_x,
                height - 34,
                7,
                7,
                fillColor=_CHART_COLORS[series_index % len(_CHART_COLORS)],
                strokeColor=None,
            )
        )
        drawing.add(
            String(
                legend_x + 11,
                height - 34,
                str(legend_name)[:17],
                fontSize=7,
                fillColor=_MUTED,
            )
        )

    first_trace = numeric_traces[0][0]
    trace_type = first_trace.get("type", "bar")
    if trace_type == "bar" or first_trace.get("type") == "histogram":
        labels = [label for label, _ in numeric_traces[0][1]]
        values = [value for _, value in numeric_traces[0][1]]
        group_count = max(1, len(numeric_traces))
        slot = plot_width / max(1, len(labels))
        bar_width = max(2, min(22, slot * 0.7 / group_count))
        for series_index, (_, points) in enumerate(numeric_traces):
            for point_index, (_, value) in enumerate(points):
                x = x0 + point_index * slot + slot * 0.12 + series_index * bar_width
                y = y0 + (value - minimum) / (maximum - minimum) * plot_height
                drawing.add(
                    Rect(
                        x,
                        min(zero_y, y),
                        bar_width,
                        max(1, abs(y - zero_y)),
                        fillColor=_CHART_COLORS[series_index % len(_CHART_COLORS)],
                        strokeColor=None,
                    )
                )
                drawing.add(
                    String(
                        x + bar_width / 2,
                        y + 3 if value >= 0 else y - 10,
                        _text(value),
                        textAnchor="middle",
                        fontSize=7,
                        fillColor=_NAVY,
                    )
                )
        for index, label in enumerate(labels):
            display_label = (
                f"{label[:11]}..."
                if len(label) > 14
                else label
            )
            drawing.add(
                String(
                    x0 + index * slot + slot / 2,
                    y0 - 13,
                    display_label,
                    textAnchor="middle",
                    fontSize=8,
                    fillColor=_MUTED,
                )
            )
    else:
        for series_index, (_, points) in enumerate(numeric_traces):
            coordinates = [
                (
                    x0 + index * plot_width / max(1, len(points) - 1),
                    y0 + (value - minimum) / (maximum - minimum) * plot_height,
                )
                for index, (_, value) in enumerate(points)
            ]
            for start, end in zip(coordinates, coordinates[1:]):
                drawing.add(
                    Line(
                        start[0],
                        start[1],
                        end[0],
                        end[1],
                        strokeColor=_CHART_COLORS[series_index % len(_CHART_COLORS)],
                        strokeWidth=1.5,
                    )
                )
            for x, y in coordinates:
                drawing.add(
                    Circle(
                        x,
                        y,
                        2.4,
                        fillColor=_CHART_COLORS[series_index % len(_CHART_COLORS)],
                        strokeColor=colors.white,
                    )
                )
    return drawing


def _chart_data_table(chart, styles):
    figure = chart.get("figure") or {}
    traces = figure.get("data") or []
    for trace in traces:
        x_values = trace.get("x") or trace.get("labels") or []
        y_values = trace.get("y") or trace.get("values") or []
        z_values = trace.get("z") or []
        if z_values:
            column_labels = [str(value) for value in x_values[:8]]
            rows = [["Row / column"] + column_labels]
            row_labels = trace.get("y") or []
            for index, values in enumerate(z_values[:8]):
                rows.append(
                    [row_labels[index] if index < len(row_labels) else index + 1]
                    + [_text(value) for value in values[:8]]
                )
            table_width = 6.75 * inch / max(1, len(column_labels) + 1)
            note = (
                "Heatmap values are limited to the first 8 rows and columns."
                if len(z_values) > 8 or any(len(row) > 8 for row in z_values)
                else ""
            )
            return _table(rows, styles, [table_width] * (len(column_labels) + 1)), note
        if y_values:
            rows = [["Series", "Category / X", "Value"]]
            points = list(zip(x_values, y_values))
            for index, (x_value, y_value) in enumerate(points[:20]):
                rows.append(
                    [
                        trace.get("name") or f"Series {len(rows)}",
                        x_value if x_value != "" else index + 1,
                        y_value,
                    ]
                )
            note = (
                "Showing the first 20 plotted values."
                if len(points) > 20
                else ""
            )
            return _table(rows, styles, [1.5 * inch, 3.5 * inch, 1.75 * inch]), note
        if x_values:
            rows = [["Plotted input value"]]
            rows.extend([[value] for value in x_values[:20]])
            note = (
                "Showing the first 20 plotted input values."
                if len(x_values) > 20
                else ""
            )
            return _table(rows, styles, [6.75 * inch]), note
    return None, ""


def _chart_details(chart):
    configuration = chart.get("configuration")
    if not isinstance(configuration, dict):
        return "", ""
    chart_type = configuration.get("chart_type", chart.get("chart_type", ""))
    x_column = configuration.get("x_column")
    y_column = configuration.get("y_column")
    aggregation = configuration.get("aggregation", "none")
    if chart_type in {"pie", "donut"}:
        effective_aggregation = (
            "count"
            if not y_column or aggregation == "count"
            else "sum"
            if aggregation == "none"
            else aggregation
        )
    elif chart_type in {"bar", "horizontal_bar"}:
        effective_aggregation = (
            "count"
            if not y_column or aggregation == "count"
            else aggregation
        )
    else:
        effective_aggregation = aggregation
    aggregation_label = (
        "individual observations"
        if effective_aggregation == "none"
        else effective_aggregation.title()
    )
    if chart_type == "heatmap":
        columns = configuration.get("columns") or []
        details = f"Numerical columns: {', '.join(columns)}"
    else:
        details = (
            f"Category/X column: {x_column or 'Not configured'} · "
            f"Value/Y column: {y_column or 'Record count'} · "
            f"Aggregation: {aggregation_label}"
        )
    title = chart.get("title") or chart.get("name") or ""
    warning = ""
    if x_column and title and str(x_column).casefold() not in title.casefold():
        warning = (
            f'Potentially misleading saved title: "{title}" does not name the '
            f'"{x_column}" category column used by this chart.'
        )
    return details, warning


def _visualizations(story, data, styles):
    visualizations = data.get("visualizations", [])
    if not visualizations:
        story.append(
            _paragraph("No saved visualizations were selected for this report.", styles["BodyText"])
        )
        return
    for chart in visualizations:
        chart_table, chart_note = _chart_data_table(chart, styles)
        details, warning = _chart_details(chart)
        chart_content = [
            _chart_drawing(chart),
            Spacer(1, 6),
            _paragraph(
                f'{chart.get("name", "Saved chart")} · '
                f'{chart.get("chart_type", "visualization")}',
                styles["Note"],
            ),
        ]
        if details:
            chart_content.append(_paragraph(details, styles["Note"]))
        if warning:
            chart_content.append(_paragraph(warning, styles["Warning"]))
        chart_content.append(Spacer(1, 12))
        story.append(
            KeepTogether(chart_content)
        )
        if chart_table is not None:
            story.extend([chart_table, Spacer(1, 5)])
        if chart_note:
            story.append(_paragraph(chart_note, styles["Note"]))


def _saved_analyses(story, data, styles):
    analyses = data.get("saved_analyses", [])
    if not analyses:
        return
    _section(story, "Selected saved analyses", styles)
    rows = [["Analysis", "Type", "Run date"]]
    for item in analyses:
        rows.append(
            [
                item.get("title", ""),
                item.get("analysis_type", ""),
                item.get("created_at", "")[:10],
            ]
        )
    story.append(_table(rows, styles, [3.2 * inch, 1.8 * inch, 1.75 * inch]))
    story.append(
        _paragraph(
            "These completed saved analyses match the selected dataset version. "
            "Current verified metrics are shown in the report sections above.",
            styles["Note"],
        )
    )


def _group_by_results(data):
    results = []
    for saved in data.get("saved_analyses", []):
        if saved.get("analysis_type") != "group_by":
            continue
        result = saved.get("result")
        analysis = result.get("analysis") if isinstance(result, dict) else None
        if isinstance(analysis, dict) and isinstance(analysis.get("rows"), list):
            results.append((saved, analysis))
    return results


def _group_by_analysis(story, data, styles):
    results = _group_by_results(data)
    if not results:
        return
    identifiers = _identifier_columns(data)
    _section(story, "Group-by analysis", styles)
    for saved, analysis in results:
        group_column = analysis.get("group_column", "Group")
        value_column = analysis.get("value_column", "Value")
        aggregation = analysis.get("aggregation", "Aggregation")
        story.append(
            Paragraph(
                escape(f"{aggregation.title()} of {value_column} by {group_column}"),
                styles["Subheading"],
            )
        )
        rows = [
            [group_column, f"{aggregation.title()} of {value_column}"],
            *[
                [item.get("group", "—"), item.get("value")]
                for item in analysis.get("rows", [])[:_MAX_TABLE_ROWS]
                if isinstance(item, dict)
            ],
        ]
        story.append(_table(rows, styles, [3.1 * inch, 3.65 * inch]))
        if group_column in identifiers:
            story.append(
                _paragraph(
                    f"{group_column} is a likely identifier; this saved grouping is "
                    "included as explicitly selected.",
                    styles["Note"],
                )
            )
        if analysis.get("truncated"):
            story.append(
                _paragraph("The saved group-by result contains additional omitted groups.", styles["Note"])
            )
        if saved.get("title"):
            story.append(
                _paragraph(f"Saved analysis: {saved['title']}", styles["Note"])
            )


def _inline_markdown(tokens):
    rendered = []
    for token in tokens or []:
        token_type = token.get("type")
        children = token.get("children")
        raw = token.get("raw", "")
        if token_type == "text":
            rendered.append(escape(raw))
        elif token_type == "strong":
            rendered.append(f"<b>{_inline_markdown(children)}</b>")
        elif token_type == "emphasis":
            rendered.append(f"<i>{_inline_markdown(children)}</i>")
        elif token_type == "codespan":
            rendered.append(f'<font name="Courier">{escape(raw)}</font>')
        elif token_type in {"softbreak", "linebreak"}:
            rendered.append("<br/>")
        elif token_type == "image":
            rendered.append(escape(token.get("attrs", {}).get("alt", "")))
        elif token_type in {"inline_html", "block_html"}:
            rendered.append(escape(raw))
        elif children:
            rendered.append(_inline_markdown(children))
        elif raw:
            rendered.append(escape(raw))
    return "".join(rendered)


def _is_json_payload(content):
    if not content.lstrip().startswith(("{", "[")):
        return False
    try:
        return isinstance(json.loads(content), (dict, list))
    except (TypeError, ValueError):
        return False


def _markdown_to_flowables(content, styles):
    flowables = []
    for token in _MARKDOWN(content):
        token_type = token.get("type")
        children = token.get("children", [])
        if token_type == "blank_line":
            continue
        if token_type in {"paragraph", "block_text"}:
            flowables.append(
                Paragraph(_inline_markdown(children), styles["AIResponse"])
            )
        elif token_type == "heading":
            level = min(token.get("attrs", {}).get("level", 2), 3)
            flowables.append(
                Paragraph(
                    _inline_markdown(children),
                    styles[f"AIHeading{level}"],
                )
            )
        elif token_type == "list":
            ordered = token.get("attrs", {}).get("ordered", False)
            for index, item in enumerate(children, start=1):
                item_parts = [
                    _inline_markdown(part.get("children", []))
                    for part in item.get("children", [])
                    if part.get("type") in {"paragraph", "block_text"}
                ]
                marker = f"{index}." if ordered else "&#8226;"
                flowables.append(
                    Paragraph(
                        f"{marker} {' '.join(item_parts)}",
                        styles["AIList"],
                    )
                )
        elif token_type == "table" and children:
            head = next(
                (part for part in children if part.get("type") == "table_head"),
                None,
            )
            body = next(
                (part for part in children if part.get("type") == "table_body"),
                None,
            )
            table_rows = []
            if head:
                table_rows.append(
                    [
                        Paragraph(
                            _inline_markdown(cell.get("children", [])),
                            styles["TableHeader"],
                        )
                        for cell in head.get("children", [])
                    ]
                )
            if body:
                table_rows.extend(
                    [
                        [
                            Paragraph(
                                _inline_markdown(cell.get("children", [])),
                                styles["TableCell"],
                            )
                            for cell in row.get("children", [])
                        ]
                        for row in body.get("children", [])
                    ]
                )
            if table_rows and table_rows[0]:
                width = 6.75 * inch / len(table_rows[0])
                flowables.append(
                    _table(
                        table_rows,
                        styles,
                        [width] * len(table_rows[0]),
                    )
                )
        elif token_type == "block_code":
            code = token.get("raw", "").rstrip("\n")
            if _is_json_payload(code):
                flowables.append(
                    _paragraph(
                        "A technical JSON code block was omitted from the report.",
                        styles["Note"],
                    )
                )
                continue
            flowables.append(
                Preformatted(
                    code,
                    styles["CodeBlock"],
                    maxLineLength=105,
                    splitChars=" /,.;:-",
                )
            )
        elif token_type == "thematic_break":
            flowables.append(
                HRFlowable(
                    width="100%",
                    thickness=0.7,
                    color=_GRID,
                    spaceBefore=5,
                    spaceAfter=7,
                )
            )
        elif token_type == "block_html":
            flowables.append(
                Paragraph(escape(token.get("raw", "")), styles["AIResponse"])
            )
        elif children:
            flowables.extend(_markdown_to_flowables_for_tokens(children, styles))
    return flowables


def _markdown_to_flowables_for_tokens(tokens, styles):
    content = []
    for token in tokens:
        if token.get("type") in {"paragraph", "block_text"}:
            content.append(
                Paragraph(
                    _inline_markdown(token.get("children", [])),
                    styles["AIResponse"],
                )
            )
        elif token.get("type") == "block_html":
            content.append(
                Paragraph(escape(token.get("raw", "")), styles["AIResponse"])
            )
    return content


def _insights(story, data, styles):
    conversations = [
        conversation
        for conversation in data.get("ai_insights", [])
        if conversation.get("messages")
    ]
    if not conversations:
        story.append(
            _paragraph("No saved AI responses were selected for this report.", styles["BodyText"])
        )
        return
    for conversation in conversations:
        story.append(
            Paragraph(escape(conversation.get("title", "AI conversation")), styles["Subheading"])
        )
        messages = conversation.get("messages", [])
        for message in messages[-5:]:
            content = str(message.get("content", ""))
            content = re.sub(
                r"\b(?:gsk_|sk-)[A-Za-z0-9_-]{12,}\b",
                "[redacted credential]",
                content,
                flags=re.IGNORECASE,
            )
            excerpt = content[:2500]
            if _is_json_payload(excerpt):
                story.append(
                    _paragraph(
                        "A technical JSON response was omitted from the report.",
                        styles["Note"],
                    )
                )
            else:
                story.extend(_markdown_to_flowables(excerpt, styles))
            if message.get("observations"):
                story.append(
                    _paragraph(
                        "Verified dataset observations were associated with this response.",
                        styles["Note"],
                    )
                )
            if len(content) > 2500:
                story.append(
                    _paragraph("This saved response is shown as a 2,500-character excerpt.", styles["Note"])
                )
            story.append(Spacer(1, 6))


def _recommendations(story, data, styles):
    recommendations = deduplicated_recommendations(data)
    if not recommendations:
        story.append(
            _paragraph("No recommendations were returned for this dataset.", styles["BodyText"])
        )
        return
    rows = [["Category", "Recommendation"]]
    rows.extend([[category, message] for category, message in recommendations[:100]])
    story.append(_table(rows, styles, [1.7 * inch, 5.05 * inch]))


def _styles():
    styles = getSampleStyleSheet()
    styles["BodyText"].fontSize = 11
    styles["BodyText"].leading = 15
    styles["BodyText"].textColor = _NAVY
    styles["BodyText"].spaceAfter = 5
    styles.add(
        ParagraphStyle(
            name="Brand",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=15,
            leading=19,
            textColor=_PURPLE,
            spaceAfter=2,
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReportTitle",
            parent=styles["Title"],
            fontName="Helvetica-Bold",
            fontSize=25,
            leading=30,
            textColor=_NAVY,
            alignment=TA_LEFT,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SectionHeading",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=17,
            leading=21,
            textColor=_PURPLE,
            spaceBefore=14,
            spaceAfter=8,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Subheading",
            parent=styles["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=15,
            textColor=_NAVY,
            spaceBefore=9,
            spaceAfter=5,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableCell",
            parent=styles["BodyText"],
            fontName="Helvetica",
            fontSize=10,
            leading=12.5,
            textColor=_NAVY,
            wordWrap="CJK",
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableHeader",
            parent=styles["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=12.5,
            textColor=colors.white,
            wordWrap="CJK",
        )
    )
    styles.add(
        ParagraphStyle(
            name="Note",
            parent=styles["BodyText"],
            fontSize=8.5,
            leading=11,
            textColor=_MUTED,
            spaceBefore=4,
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="AIResponse",
            parent=styles["BodyText"],
            fontSize=10.5,
            leading=15,
            leftIndent=8,
            textColor=_NAVY,
            borderColor=_GRID,
            borderWidth=0.5,
            borderPadding=6,
            backColor=_LAVENDER,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Warning",
            parent=styles["BodyText"],
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#9C541A"),
            spaceBefore=3,
            spaceAfter=5,
        )
    )
    styles.add(
        ParagraphStyle(
            name="MetricLabel",
            parent=styles["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10,
            textColor=_PURPLE,
            alignment=TA_CENTER,
            spaceAfter=3,
        )
    )
    styles.add(
        ParagraphStyle(
            name="MetricValue",
            parent=styles["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=17,
            textColor=_NAVY,
            alignment=TA_CENTER,
        )
    )
    styles.add(
        ParagraphStyle(
            name="AIHeading1",
            parent=styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=20,
            textColor=_NAVY,
            spaceBefore=8,
            spaceAfter=5,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="AIHeading2",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=18,
            textColor=_PURPLE,
            spaceBefore=7,
            spaceAfter=5,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="AIHeading3",
            parent=styles["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=16,
            textColor=_NAVY,
            spaceBefore=6,
            spaceAfter=4,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="AIList",
            parent=styles["BodyText"],
            fontSize=10.5,
            leading=15,
            leftIndent=18,
            firstLineIndent=-14,
            spaceAfter=2,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CodeBlock",
            parent=styles["Code"],
            fontName="Courier",
            fontSize=8.5,
            leading=11,
            leftIndent=8,
            textColor=_NAVY,
            backColor=_LAVENDER,
            borderPadding=6,
            spaceBefore=4,
            spaceAfter=7,
        )
    )
    return styles


def build_report_pdf(
    *,
    title,
    dataset_name,
    version_label,
    report_type,
    sections,
    data,
):
    buffer = BytesIO()
    styles = _styles()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.7 * inch,
        bottomMargin=0.62 * inch,
        title=title,
        author="DataPilot AI",
    )
    story = [
        Paragraph("DataPilot AI", styles["Brand"]),
        Paragraph(escape(title), styles["ReportTitle"]),
        _paragraph(
            f"{report_type} · {dataset_name} · {version_label}",
            styles["BodyText"],
        ),
        _paragraph(
            f"Generated {datetime.now(timezone.utc).astimezone():%B %d, %Y at %H:%M %Z}",
            styles["Note"],
        ),
        Spacer(1, 10),
    ]
    overview = data.get("overview") or {}
    if overview:
        story.extend([_summary_cards(overview, styles), Spacer(1, 10)])
    if "executive_summary" in sections:
        _section(story, "Executive summary", styles)
        story.append(
            _paragraph(
                f'This report covers {overview.get("row_count", 0):,} rows and '
                f'{overview.get("column_count", 0):,} columns in the selected '
                f'dataset version. The measured completeness is '
                f'{_percentage(overview.get("completeness"))}, with '
                f'{overview.get("missing_values", 0):,} missing values and '
                f'{overview.get("duplicate_rows", 0):,} duplicate rows.',
                styles["BodyText"],
            )
        )
    if "dataset_overview" in sections:
        _section(story, "Dataset overview", styles)
        _overview(story, data, styles)
    if "data_quality" in sections:
        _section(story, "Data quality assessment", styles)
        _quality(story, data, styles)
    if "version_comparison" in sections:
        _section(story, "Original vs cleaned dataset comparison", styles)
        _version_comparison(story, data, styles)
    eda = data.get("eda") or {}
    identifiers = _identifier_columns(data)
    if "descriptive_statistics" in sections and any(
        item.get("column") not in identifiers and not item.get("is_identifier")
        for item in eda.get("numerical_statistics", [])
    ):
        _section(story, "Descriptive statistics", styles)
        _statistics(story, data, styles)
    if "categorical_analysis" in sections and any(
        item.get("column") not in identifiers
        for item in eda.get("categorical_summary", [])
    ):
        _section(story, "Categorical analysis", styles)
        _categorical(story, data, styles)
    correlation = eda.get("correlation") or {}
    if (
        "correlation_analysis" in sections
        and correlation.get("columns")
        and correlation.get("matrix")
    ):
        _section(story, "Correlation analysis", styles)
        _correlation(story, data, styles)
    if "outlier_analysis" in sections and any(
        item.get("column") not in identifiers
        for item in data.get("outliers", [])
    ):
        _section(story, "Outlier analysis", styles)
        _outliers(story, data, styles)
    if "time_series_analysis" in sections and data.get("time_series"):
        _section(story, "Time-series analysis", styles)
        _time_series(story, data, styles)
    if "group_by_analysis" in sections and _group_by_results(data):
        _group_by_analysis(story, data, styles)
    if "limitations" in sections:
        _section(story, "Limitations", styles)
        limitations = list(data.get("limitations") or [])
        overview = data.get("overview") or {}
        if not overview.get("date_columns"):
            limitations.append(
                "No date columns were detected; time-based trends may be unavailable."
            )
        business_numerical_columns = [
            column
            for column in overview.get("numerical_columns", [])
            if column not in _identifier_columns(data)
        ]
        if not overview.get("numerical_columns"):
            limitations.append(
                "No numerical columns were detected; statistical summaries and "
                "correlation analysis may be unavailable."
            )
        elif not business_numerical_columns:
            limitations.append(
                "All numerical columns were identified as likely identifiers and "
                "were excluded from business-oriented statistics and outlier insights."
            )
        if _identifier_columns(data):
            limitations.append(
                "Likely identifier columns: "
                + ", ".join(sorted(_identifier_columns(data)))
                + "."
            )
        limitations = list(dict.fromkeys(limitations))
        if not limitations:
            limitations.append(
                "No additional limitations were reported by the selected analyses."
            )
        story.extend(
            [
                _paragraph(f"- {item}", styles["BodyText"])
                for item in limitations[:40]
            ]
        )
    if "visualizations" in sections:
        _section(story, "Saved visualizations", styles)
        _visualizations(story, data, styles)
    _saved_analyses(story, data, styles)
    if "ai_insights" in sections:
        _section(story, "AI-generated insights", styles)
        story.append(
            _paragraph(
                "AI responses are interpretations, not verified calculations. "
                "Verified observations are shown separately when saved analytical "
                "metadata is available.",
                styles["Note"],
            )
        )
        _insights(story, data, styles)
    if "recommendations" in sections:
        _section(story, "Recommendations", styles)
        story.append(
            _paragraph(
                "Recommendations below are generated from the dataset's measured "
                "quality and analysis results.",
                styles["Note"],
            )
        )
        _recommendations(story, data, styles)

    def draw_page(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(_GRID)
        canvas.line(doc.leftMargin, 0.48 * inch, letter[0] - doc.rightMargin, 0.48 * inch)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(_MUTED)
        canvas.drawString(doc.leftMargin, 0.31 * inch, "DataPilot AI · Confidential")
        canvas.drawRightString(letter[0] - doc.rightMargin, 0.31 * inch, f"Page {doc.page}")
        canvas.restoreState()

    document.build(
        _keep_section_headings(story),
        onFirstPage=draw_page,
        onLaterPages=draw_page,
    )
    return buffer.getvalue()
