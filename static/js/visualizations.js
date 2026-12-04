document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector("[data-viz-config-form]");
  const sourceForm = document.querySelector("[data-viz-source-form]");
  if (!form) return;

  const chartType = form.querySelector("[data-viz-chart-type]");
  const filterColumn = form.querySelector("[data-viz-filter-column]");
  const filterValues = form.querySelector("[data-viz-filter-values]");
  const titleField = form.elements.namedItem("title");
  const chartNameField = form.elements.namedItem("chart_name");
  const titleIsCustom = form.elements.namedItem("title_is_custom");
  const chartNameIsCustom = form.elements.namedItem("chart_name_is_custom");
  const profileScript = document.getElementById("visualization-column-data");
  const recommendationScript = document.getElementById("visualization-recommendation-data");
  const configurationScript = document.getElementById("visualization-configuration-data");
  const profiles = profileScript ? JSON.parse(profileScript.textContent) : [];
  const recommendations = recommendationScript
    ? JSON.parse(recommendationScript.textContent)
    : [];
  const initialConfiguration = configurationScript
    ? JSON.parse(configurationScript.textContent)
    : {};

  function setField(name, visible) {
    const field = form.querySelector(`[data-viz-field="${name}"]`);
    if (!field) return;
    field.hidden = !visible;
    field.querySelectorAll("input, select, textarea").forEach((control) => {
      control.disabled = !visible;
    });
  }

  function updateChartFields() {
    const selected = chartType.value;
    const heatmap = selected === "heatmap";
    const histogram = selected === "histogram";
    const box = selected === "box";
    const pie = selected === "pie" || selected === "donut";
    setField("x", !heatmap);
    setField("y", !heatmap && !histogram);
    setField("color", !heatmap && !pie);
    setField(
      "aggregation",
      ["bar", "horizontal_bar", "line", "area", "pie", "donut"].includes(selected),
    );
    setField("heatmap-columns", heatmap);
    setField("top-n", ["bar", "horizontal_bar", "pie", "donut"].includes(selected));
    setField("sort", ["bar", "horizontal_bar", "line", "area"].includes(selected));

    const xLabel = form.querySelector("[data-viz-x-label]");
    const yLabel = form.querySelector("[data-viz-y-label]");
    const xSelect = form.querySelector("[data-viz-x]");
    const ySelect = form.querySelector("[data-viz-y]");
    if (xLabel) {
      xLabel.textContent = histogram
        ? "Numerical column"
        : box
          ? "Grouping column (optional)"
          : pie
            ? "Category / label column"
            : "X-axis / category";
    }
    if (yLabel) {
      yLabel.textContent = box
        ? "Numerical value column"
        : "Y-axis / value";
    }
    if (xSelect) xSelect.required = !heatmap && !box;
    if (ySelect) {
      ySelect.required = ["line", "area", "scatter", "box"].includes(selected);
      if (histogram || heatmap) ySelect.value = "";
    }
    updateFilterFields();
  }

  function updateFilterFields() {
    const profile = profiles.find((item) => item.name === filterColumn.value);
    const kind = profile ? profile.kind : "";
    form.querySelectorAll("[data-viz-filter-kind]").forEach((field) => {
      const visible = Boolean(kind) && field.dataset.vizFilterKind === kind;
      field.hidden = !visible;
      field.querySelectorAll("input, select").forEach((control) => {
        control.disabled = !visible;
      });
    });
    if (kind === "categorical" && filterValues) {
      const selectedValues = new Set(
        Array.from(filterValues.selectedOptions).map((option) => option.value),
      );
      if (!selectedValues.size && Array.isArray(initialConfiguration.filter_values)) {
        initialConfiguration.filter_values.forEach((value) => selectedValues.add(value));
      }

      const categories = Array.isArray(profile.categories) ? profile.categories : [];
      filterValues.replaceChildren();
      [...new Set([...categories, ...selectedValues])].forEach((value) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value;
        option.selected = selectedValues.has(value);
        filterValues.append(option);
      });
      filterValues.required = true;
    } else if (filterValues) {
      filterValues.required = false;
    }
  }

  function generatedTitle() {
    const type = chartType.value;
    const x = form.elements.namedItem("x_column")?.value || "";
    const y = form.elements.namedItem("y_column")?.value || "";
    let aggregation = form.elements.namedItem("aggregation")?.value || "none";
    if (type === "heatmap") return "Correlation heatmap";
    if (type === "histogram" && x) return `Distribution of ${x}`;
    if (type === "box" && y) {
      return `Distribution of ${y}${x ? ` by ${x}` : ""}`;
    }
    if (!x) return "";
    if (!y) return `Record count by ${x}`;
    if (["pie", "donut"].includes(type) && aggregation === "none") {
      aggregation = "sum";
    }
    const labels = {
      sum: "Sum of",
      mean: "Average of",
      median: "Median of",
      count: "Count of",
      min: "Minimum of",
      max: "Maximum of",
      std: "Standard deviation of",
    };
    return labels[aggregation]
      ? `${labels[aggregation]} ${y} by ${x}`
      : `${y} by ${x}`;
  }

  function updateGeneratedTitle() {
    const title = generatedTitle();
    if (titleField && titleIsCustom?.value !== "true") {
      titleField.value = title;
    }
    if (chartNameField && chartNameIsCustom?.value !== "true") {
      chartNameField.value = titleField?.value || title;
    }
  }

  function setSelect(name, value) {
    const select = form.elements.namedItem(name);
    if (!select || value == null) return;
    if (select instanceof HTMLSelectElement && select.multiple) {
      const selected = new Set(Array.isArray(value) ? value : []);
      Array.from(select.options).forEach((option) => {
        option.selected = selected.has(option.value);
      });
      return;
    }
    if (select instanceof HTMLInputElement && select.type === "checkbox") {
      select.checked = Boolean(value);
      return;
    }
    select.value = value;
  }

  if (chartType) {
    chartType.addEventListener("change", updateChartFields);
    chartType.addEventListener("change", updateGeneratedTitle);
  }
  ["x_column", "y_column", "aggregation"].forEach((name) => {
    form.elements.namedItem(name)?.addEventListener("change", updateGeneratedTitle);
  });
  titleField?.addEventListener("input", () => {
    if (titleIsCustom) titleIsCustom.value = "true";
    if (chartNameIsCustom?.value !== "true" && chartNameField) {
      chartNameField.value = titleField.value;
    }
  });
  chartNameField?.addEventListener("input", () => {
    if (chartNameIsCustom) chartNameIsCustom.value = "true";
  });
  if (filterColumn) {
    filterColumn.addEventListener("change", () => {
      if (filterValues) filterValues.replaceChildren();
      initialConfiguration.filter_values = [];
      ["numeric_min", "numeric_max", "date_start", "date_end"].forEach((name) => {
        const control = form.elements.namedItem(name);
        if (control) control.value = "";
      });
      updateFilterFields();
    });
  }
  updateChartFields();
  updateGeneratedTitle();

  if (sourceForm) {
    const datasetSelect = sourceForm.querySelector("[data-viz-dataset]");
    const versionSelect = sourceForm.querySelector("[data-viz-version]");
    datasetSelect?.addEventListener("change", () => {
      versionSelect.value = "";
      sourceForm.submit();
    });
    versionSelect?.addEventListener("change", () => sourceForm.submit());
  }

  document.querySelectorAll("[data-viz-recommendation]").forEach((button) => {
    button.addEventListener("click", () => {
      const recommendation = recommendations[Number(button.dataset.vizRecommendation)];
      if (!recommendation) return;
      setSelect("chart_type", recommendation.chart_type);
      setSelect("x_column", recommendation.x_column);
      setSelect("y_column", recommendation.y_column);
      setSelect("color_column", recommendation.color_column || "");
      setSelect("aggregation", recommendation.aggregation || "none");
      setSelect("title", recommendation.title || "");
      setSelect("chart_name", recommendation.title || "");
      if (titleIsCustom) titleIsCustom.value = "false";
      if (chartNameIsCustom) chartNameIsCustom.value = "false";
      setSelect("columns", recommendation.columns || []);
      if (filterColumn) filterColumn.value = "";
      if (filterValues) filterValues.replaceChildren();
      ["numeric_min", "numeric_max", "date_start", "date_end"].forEach((name) => {
        const control = form.elements.namedItem(name);
        if (control) control.value = "";
      });
      initialConfiguration.filter_values = [];
      chartType.dispatchEvent(new Event("change"));
      form.querySelector("[data-viz-generate]")?.scrollIntoView({
        behavior: "smooth",
        block: "center",
      });
      const generateButton = form.querySelector("[data-viz-generate]");
      if (generateButton && typeof form.requestSubmit === "function") {
        form.requestSubmit(generateButton);
      }
    });
  });

  form.querySelector("[data-viz-reset]")?.addEventListener("click", () => {
    chartType.value = form.dataset.defaultChartType || "bar";
    [
      "x_column",
      "y_column",
      "color_column",
      "filter_column",
      "title",
      "numeric_min",
      "numeric_max",
      "date_start",
      "date_end",
    ].forEach((name) => {
      const control = form.elements.namedItem(name);
      if (control) control.value = "";
    });
    if (titleIsCustom) titleIsCustom.value = "false";
    if (chartNameIsCustom) chartNameIsCustom.value = "false";
    ["filter_values", "columns"].forEach((name) => {
      const control = form.elements.namedItem(name);
      if (control instanceof HTMLSelectElement && control.multiple) {
        Array.from(control.options).forEach((option) => {
          option.selected = false;
        });
      }
    });
    setSelect("aggregation", "none");
    setSelect("sort_order", "none");
    setSelect("top_n", 30);
    setSelect("include_identifiers", false);
    if (filterValues) filterValues.replaceChildren();
    initialConfiguration.filter_values = [];
    updateChartFields();
    updateGeneratedTitle();
    if (chartElement) {
      if (window.Plotly) window.Plotly.purge(chartElement);
      chartElement.textContent = "Configure a chart and generate a new preview.";
      plotReady = false;
    }
    if (downloadButton) downloadButton.disabled = true;
  });

  form.addEventListener("submit", (event) => {
    const submitter = event.submitter;
    if (!submitter || !["generate", "save_new", "save_update"].includes(submitter.value)) {
      return;
    }
    if (form.dataset.submitting === "true") {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = "true";
    console.info("[DataPilot visualizations] submit action:", submitter.value);
    const loading = form.querySelector("[data-viz-loading]");
    if (loading) loading.hidden = false;
    form.setAttribute("aria-busy", "true");
    submitter.setAttribute("aria-busy", "true");
  });

  const chartElement = document.querySelector("[data-viz-chart]");
  const figureScript = document.getElementById("visualization-figure-data");
  let plotReady = false;
  if (chartElement && figureScript) {
    if (window.Plotly) {
      try {
        const figure = JSON.parse(figureScript.textContent);
        window.Plotly.newPlot(
          chartElement,
          figure.data || [],
          figure.layout || {},
          {
            responsive: true,
            displaylogo: false,
            scrollZoom: true,
            toImageButtonOptions: {
              format: "png",
              filename: "datapilot-visualization",
              height: 900,
              width: 1400,
              scale: 2,
            },
          },
        ).then(() => {
          plotReady = true;
          console.info(
            "[DataPilot visualizations] chart rendered; traces:",
            (figure.data || []).length,
          );
        }).catch((error) => {
          plotReady = false;
          chartElement.textContent = "The chart could not be rendered. Adjust its configuration and try again.";
          console.error(
            "[DataPilot visualizations] chart rendering failed.",
            error.name,
          );
        });
      } catch (error) {
        chartElement.textContent = "The chart response could not be read. Generate the chart again.";
        console.error(
          "[DataPilot visualizations] chart response parsing failed.",
          error.name,
        );
      }
    } else {
      chartElement.textContent = "Plotly is unavailable. Check your connection and reload.";
      console.error("[DataPilot visualizations] Plotly failed to load.");
    }
  }

  const downloadButton = document.querySelector("[data-viz-download]");
  downloadButton?.addEventListener("click", () => {
    if (!plotReady || !window.Plotly || !chartElement) return;
    const chartTitle = document.querySelector(".visualization-preview-heading h2")?.textContent;
    const filename = (chartTitle || "datapilot-visualization")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "");
    window.Plotly.downloadImage(chartElement, {
      format: "png",
      filename: filename || "datapilot-visualization",
      height: 900,
      width: 1400,
      scale: 2,
    });
  });

  document.querySelector("[data-viz-expand]")?.addEventListener("click", () => {
    if (chartElement?.requestFullscreen) chartElement.requestFullscreen();
  });
});
