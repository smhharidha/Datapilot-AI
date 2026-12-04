document.addEventListener("DOMContentLoaded", () => {
  const analysisForm = document.querySelector("[data-eda-analysis-form]");
  const analysisType = document.querySelector("[data-eda-analysis-type]");
  if (analysisForm && analysisType) {
    const optionGroups = analysisForm.querySelectorAll("[data-eda-options]");
    const updateOptionGroups = () => {
      optionGroups.forEach((group) => {
        const isActive = group.dataset.edaOptions === analysisType.value;
        group.hidden = !isActive;
        group.disabled = !isActive;
      });
    };
    analysisType.addEventListener("change", updateOptionGroups);
    updateOptionGroups();
  }

  const selectionForm = document.querySelector("[data-eda-selection-form]");
  const datasetSelect = document.querySelector("[data-eda-dataset]");
  if (selectionForm && datasetSelect) {
    datasetSelect.addEventListener("change", () => {
      const versionSelect = selectionForm.querySelector('select[name="version"]');
      if (versionSelect) {
        versionSelect.value = "";
      }
      selectionForm.submit();
    });
  }

  const resultElement = document.getElementById("eda-result-data");
  if (!resultElement) {
    return;
  }

  let savedResult;
  try {
    savedResult = JSON.parse(resultElement.textContent);
  } catch {
    return;
  }

  const analysis = savedResult.analysis;
  if (!analysis) {
    return;
  }

  document.querySelectorAll("[data-eda-chart]").forEach((container) => {
    const chartType = container.dataset.edaChart;
    const traces = chartTraces(chartType, savedResult, analysis);
    if (!traces) {
      container.textContent = "There is not enough valid data to draw this chart.";
      container.setAttribute("role", "status");
      return;
    }
    if (!window.Plotly) {
      container.textContent = "The chart library is unavailable. Use the results table.";
      container.setAttribute("role", "status");
      return;
    }
    container.setAttribute("role", "img");
    container.setAttribute("aria-label", chartLabel(chartType, analysis));
    window.Plotly.newPlot(
      container,
      traces,
      {
        autosize: true,
        paper_bgcolor: "rgba(255,255,255,0)",
        plot_bgcolor: "rgba(255,255,255,0)",
        font: { color: "#56617a", family: "DM Sans, sans-serif", size: 11 },
        margin: { l: 48, r: 18, t: 20, b: 62 },
        xaxis: { automargin: true, gridcolor: "#edf0f6" },
        yaxis: { automargin: true, gridcolor: "#edf0f6" },
        showlegend: false,
      },
      { responsive: true, displaylogo: false, modeBarButtonsToRemove: ["lasso2d", "select2d"] },
    );
  });
});

function chartTraces(chartType, savedResult, analysis) {
  if (chartType === "heatmap") {
    const correlation = analysis.correlation;
    if (
      !correlation ||
      !correlation.columns.length ||
      !correlation.matrix.some((row) => row.some((value) => value !== null))
    ) {
      return null;
    }
    return [{
      type: "heatmap",
      x: correlation.columns,
      y: correlation.columns,
      z: correlation.matrix,
      zmin: -1,
      zmax: 1,
      colorscale: "RdBu",
      reversescale: true,
      hovertemplate: "%{y} × %{x}<br>Correlation: %{z:.3f}<extra></extra>",
      colorbar: { title: "r", titleside: "right" },
    }];
  }

  if (chartType === "categorical") {
    const distribution = [...(analysis.distribution || [])];
    if (analysis.other_count > 0) {
      distribution.push({
        value: "Other categories",
        count: analysis.other_count,
        percentage: analysis.other_percentage,
      });
    }
    if (!distribution.length) {
      return null;
    }
    return [{
      type: "bar",
      x: distribution.map((item) => String(item.value)),
      y: distribution.map((item) => item.count),
      marker: { color: "#7167dd", borderRadius: 4 },
      customdata: distribution.map((item) => item.percentage),
      hovertemplate: "%{x}<br>Count: %{y}<br>Share: %{customdata:.2f}%<extra></extra>",
    }];
  }

  if (chartType === "group_by") {
    const rows = (analysis.rows || []).filter((row) => row.value !== null);
    if (!rows.length) {
      return null;
    }
    return [{
      type: "bar",
      x: rows.map((row) => String(row.group ?? "(Missing)")),
      y: rows.map((row) => row.value),
      marker: { color: "#7167dd" },
      hovertemplate: "%{x}<br>Value: %{y}<extra></extra>",
    }];
  }

  if (chartType === "outlier") {
    const box = analysis.box_plot;
    if (box.minimum === null || box.q1 === null || box.median === null || box.q3 === null || box.maximum === null) {
      return null;
    }
    const traces = [{
      type: "box",
      name: analysis.column,
      x: [analysis.column],
      q1: [box.q1],
      median: [box.median],
      q3: [box.q3],
      lowerfence: [box.minimum],
      upperfence: [box.maximum],
      boxpoints: false,
      marker: { color: "#7167dd" },
      line: { color: "#7167dd" },
    }];
    const outliers = analysis.outliers || [];
    if (outliers.length) {
      traces.push({
        type: "scatter",
        mode: "markers",
        name: "Potential outliers",
        x: outliers.map(() => analysis.column),
        y: outliers.map((item) => item.value),
        marker: { color: "#cf5262", size: 8, opacity: 0.75 },
        hovertemplate: "Row %{customdata}<br>Value: %{y}<extra></extra>",
        customdata: outliers.map((item) => item.row_number),
      });
    }
    return traces;
  }

  if (chartType === "time_series") {
    const points = (analysis.points || []).filter((point) => point.value !== null);
    if (!points.length) {
      return null;
    }
    return [{
      type: "scatter",
      mode: "lines+markers",
      x: points.map((point) => point.period),
      y: points.map((point) => point.value),
      line: { color: "#7167dd", width: 3 },
      marker: { color: "#8d7ce9", size: 7 },
      hovertemplate: "%{x}<br>Value: %{y}<extra></extra>",
    }];
  }

  return null;
}

function chartLabel(chartType, analysis) {
  if (chartType === "heatmap") {
    return `${analysis.correlation.method} correlation heatmap`;
  }
  if (chartType === "categorical") {
    return `${analysis.column} value distribution`;
  }
  if (chartType === "group_by") {
    return `${analysis.aggregation} of ${analysis.value_column} by ${analysis.group_column}`;
  }
  if (chartType === "outlier") {
    return `Box plot for ${analysis.column}`;
  }
  return `${analysis.value_column} trend by ${analysis.period}`;
}
