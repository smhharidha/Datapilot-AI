document.addEventListener("DOMContentLoaded", () => {
  const sourceForm = document.querySelector("[data-assistant-source]");
  const datasetSelect = sourceForm?.querySelector("[data-assistant-dataset]");
  const versionSelect = sourceForm?.querySelector("[data-assistant-version]");
  if (datasetSelect && versionSelect) {
    datasetSelect.addEventListener("change", () => {
      versionSelect.value = "";
      sourceForm.requestSubmit();
    });
    versionSelect.addEventListener("change", () => sourceForm.requestSubmit());
  }

  const form = document.querySelector("[data-assistant-chat]");

  function appendText(parent, tagName, className, value) {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    element.textContent = value == null ? "—" : String(value);
    parent.append(element);
    return element;
  }

  function displayValue(value) {
    if (value == null || value === "") return "—";
    if (typeof value === "number" && Number.isInteger(value)) {
      return value.toLocaleString();
    }
    return String(value);
  }

  function appendMetrics(parent, metrics) {
    const grid = document.createElement("div");
    grid.className = "assistant-metric-grid";
    metrics.forEach(([label, value]) => {
      const card = document.createElement("div");
      card.className = "assistant-metric-card";
      appendText(card, "span", "", label);
      appendText(card, "strong", "", displayValue(value));
      grid.append(card);
    });
    parent.append(grid);
  }

  function appendTable(parent, columns, rows, className = "") {
    if (!Array.isArray(rows) || rows.length === 0) return false;
    const scroller = document.createElement("div");
    scroller.className = `assistant-table-scroll${className ? ` ${className}` : ""}`;
    const table = document.createElement("table");
    table.className = "assistant-observation-table";
    const head = document.createElement("thead");
    const headingRow = document.createElement("tr");
    columns.forEach((column) => appendText(headingRow, "th", "", column.label));
    head.append(headingRow);
    table.append(head);
    const body = document.createElement("tbody");
    rows.forEach((row) => {
      const tableRow = document.createElement("tr");
      columns.forEach((column) => {
        appendText(tableRow, "td", "", displayValue(column.value(row)));
      });
      body.append(tableRow);
    });
    table.append(body);
    scroller.append(table);
    parent.append(scroller);
    return true;
  }

  function appendObservationHeading(parent, text) {
    appendText(parent, "h3", "assistant-observation-heading", text);
  }

  function appendQualityMetrics(parent, quality) {
    if (!quality || typeof quality !== "object") return;
    appendMetrics(parent, [
      ["Rows", quality.row_count],
      ["Columns", quality.column_count],
      ["Missing values", quality.missing_values],
      ["Duplicate rows", quality.duplicate_rows],
      ["Completeness", quality.completeness == null ? null : `${quality.completeness}%`],
    ]);
  }

  function makeVisualizationUrl(recommendation, generate) {
    if (!form?.dataset.visualizationUrl || !form.dataset.datasetId) return "";
    const url = new URL(form.dataset.visualizationUrl, window.location.origin);
    url.searchParams.set("dataset", form.dataset.datasetId);
    url.searchParams.set("version", form.dataset.datasetVersion || "original");
    if (!generate || !recommendation) return url.toString();
    url.searchParams.set("generate", "1");
    [
      "chart_type",
      "x_column",
      "y_column",
      "color_column",
      "aggregation",
      "title",
    ].forEach((key) => {
      if (recommendation[key] != null && recommendation[key] !== "") {
        url.searchParams.set(key, recommendation[key]);
      }
    });
    (recommendation.columns || []).forEach((column) => {
      url.searchParams.append("columns", column);
    });
    return url.toString();
  }

  function appendChartRecommendations(parent, data) {
    const recommendations = Array.isArray(data.recommendations)
      ? data.recommendations
      : [];
    if (!recommendations.length) {
      appendText(parent, "p", "assistant-observation-note", "No chart recommendations were available for this dataset.");
      return;
    }
    const grid = document.createElement("div");
    grid.className = "assistant-chart-recommendations";
    recommendations.forEach((recommendation) => {
      const card = document.createElement("article");
      card.className = "assistant-chart-recommendation";
      appendText(card, "span", "assistant-chart-type", recommendation.chart_type || "Chart");
      appendText(card, "h4", "", recommendation.title || "Suggested visualization");
      appendText(card, "p", "", recommendation.rationale || "This chart is based on the selected dataset columns.");
      const actions = document.createElement("div");
      actions.className = "assistant-chart-actions";
      const generate = document.createElement("a");
      generate.className = "assistant-chart-generate";
      generate.href = makeVisualizationUrl(recommendation, true);
      generate.target = "_blank";
      generate.rel = "noopener";
      generate.textContent = "Generate Suggested Chart";
      const open = document.createElement("a");
      open.className = "assistant-chart-open";
      open.href = makeVisualizationUrl(null, false);
      open.target = "_blank";
      open.rel = "noopener";
      open.textContent = "Open in Visualizations";
      actions.append(generate, open);
      card.append(actions);
      grid.append(card);
    });
    parent.append(grid);
  }

  function renderObservation(parent, observation) {
    if (!observation || typeof observation !== "object") return;
    const data = observation.data && typeof observation.data === "object"
      ? observation.data
      : {};
    const tool = observation.tool || "";
    const section = document.createElement("section");
    section.className = "assistant-observation-card";

    if (tool === "dataset_overview") {
      appendObservationHeading(section, "Dataset overview");
      appendMetrics(section, [
        ["Rows", data.row_count],
        ["Columns", data.column_count],
        ["Numerical", data.numerical_column_count],
        ["Categorical", data.categorical_column_count],
        ["Date", data.date_column_count],
        ["Missing values", data.missing_values],
        ["Duplicate rows", data.duplicate_rows],
        ["Completeness", data.completeness == null ? null : `${data.completeness}%`],
      ]);
      appendTable(
        section,
        [
          { label: "Column", value: (row) => row.name },
          { label: "Type", value: (row) => row.kind },
          { label: "Missing", value: (row) => row.missing_values },
          { label: "Missing %", value: (row) => row.missing_percentage },
        ],
        data.columns,
      );
      if (data.truncated_columns) {
        appendText(section, "p", "assistant-observation-note", "Column details are limited to the first 80 columns.");
      }
    } else if (tool === "data_quality") {
      appendObservationHeading(section, "Data quality summary");
      appendQualityMetrics(section, data);
      const columns = (data.columns || []).filter((column) =>
        column.missing_values || column.whitespace_values || column.outliers,
      );
      if (columns.length) {
        appendTable(
          section,
          [
            { label: "Column", value: (row) => row.name },
            { label: "Missing", value: (row) => row.missing_values },
            { label: "Whitespace", value: (row) => row.whitespace_values },
            { label: "Outliers", value: (row) => row.outliers },
            { label: "Suggested type", value: (row) => row.suggested_type },
          ],
          columns,
        );
      } else {
        appendText(section, "p", "assistant-observation-note", "No column-level missing, whitespace, or outlier issues were reported.");
      }
    } else if (tool === "column_information") {
      appendObservationHeading(section, `Column: ${data.column || "Selected column"}`);
      appendMetrics(section, [
        ["Data type", data.data_type],
        ["Detected kind", data.kind],
        ["Missing values", data.missing_values],
        ["Missing %", data.missing_percentage],
        ["Unique values", data.unique_values],
        ["Likely identifier", data.is_identifier ? "Yes" : "No"],
      ]);
      appendText(section, "p", "assistant-observation-note", data.description);
    } else if (tool === "numerical_statistics") {
      appendObservationHeading(section, "Descriptive statistics");
      const statistics = data.statistics || [];
      appendTable(
        section,
        [
          { label: "Column", value: (row) => row.column },
          { label: "Count", value: (row) => row.count },
          { label: "Mean", value: (row) => row.mean },
          { label: "Median", value: (row) => row.median },
          { label: "Minimum", value: (row) => row.minimum },
          { label: "Maximum", value: (row) => row.maximum },
          { label: "Sum", value: (row) => row.sum },
          { label: "Std. dev.", value: (row) => row.standard_deviation },
          { label: "Q1", value: (row) => row.q1 },
          { label: "Q3", value: (row) => row.q3 },
        ],
        statistics,
      );
      if (!statistics.length) {
        appendText(section, "p", "assistant-observation-note", "No eligible numerical columns were available.");
      }
    } else if (tool === "categorical_distribution") {
      appendObservationHeading(section, `Distribution of ${data.column || "category"}`);
      appendMetrics(section, [
        ["Unique values", data.unique_values],
        ["Missing values", data.missing_values],
        ["Most frequent", data.most_frequent?.value],
      ]);
      appendTable(
        section,
        [
          { label: "Category", value: (row) => row.value },
          { label: "Count", value: (row) => row.count },
          { label: "Share", value: (row) => row.percentage == null ? null : `${row.percentage}%` },
        ],
        data.distribution,
      );
      if (data.other_count) {
        appendText(section, "p", "assistant-observation-note", `Other categories: ${displayValue(data.other_count)} (${displayValue(data.other_percentage)}%).`);
      }
    } else if (tool === "group_by") {
      appendObservationHeading(section, `${data.aggregation || "Aggregated"} ${data.value_column || "values"} by ${data.group_column || "group"}`);
      appendTable(
        section,
        [
          { label: data.group_column || "Group", value: (row) => row.group },
          { label: data.value_column || "Value", value: (row) => row.value },
        ],
        data.rows,
      );
      if (data.truncated) {
        appendText(section, "p", "assistant-observation-note", "The displayed group list is truncated.");
      }
    } else if (tool === "outlier_detection") {
      appendObservationHeading(section, `Outlier analysis · ${data.column || "Numerical column"}`);
      appendMetrics(section, [
        ["Outliers", data.outlier_count],
        ["Outlier share", data.outlier_percentage == null ? null : `${data.outlier_percentage}%`],
        ["Analyzed values", data.analyzed_values],
        ["Method", data.method],
      ]);
      appendTable(
        section,
        [
          { label: "Lower threshold", value: (row) => row.lower_threshold },
          { label: "Upper threshold", value: (row) => row.upper_threshold },
          { label: "Q1", value: (row) => row.box_plot?.q1 },
          { label: "Median", value: (row) => row.box_plot?.median },
          { label: "Q3", value: (row) => row.box_plot?.q3 },
        ],
        [data],
      );
    } else if (tool === "correlations") {
      appendObservationHeading(section, `Correlations · ${data.method || "correlation analysis"}`);
      const pairs = [
        ...(data.strong_positive || []).map((pair) => ({ ...pair, direction: "Positive" })),
        ...(data.strong_negative || []).map((pair) => ({ ...pair, direction: "Negative" })),
      ];
      if (pairs.length) {
        appendTable(
          section,
          [
            { label: "Direction", value: (row) => row.direction },
            { label: "First column", value: (row) => row.first_column },
            { label: "Second column", value: (row) => row.second_column },
            { label: "Coefficient", value: (row) => row.coefficient },
          ],
          pairs,
        );
      } else if (data.columns?.length && data.matrix?.length) {
        const columns = [{ label: "Column", value: (row) => row.name }];
        data.columns.forEach((name, index) => {
          columns.push({ label: name, value: (row) => row.values[index] });
        });
        appendTable(
          section,
          columns,
          data.columns.map((name, index) => ({
            name,
            values: data.matrix[index] || [],
          })),
        );
      } else {
        appendText(section, "p", "assistant-observation-note", "No eligible correlation pairs were reported.");
      }
      if (data.warning) appendText(section, "p", "assistant-observation-note", data.warning);
    } else if (tool === "time_series") {
      appendObservationHeading(section, `${data.value_column || "Value"} by ${data.period || "time period"}`);
      appendMetrics(section, [
        ["Trend", data.trend_direction],
        ["Excluded rows", data.excluded_rows],
        ["Aggregation", data.aggregation],
      ]);
      appendTable(
        section,
        [
          { label: "Period", value: (row) => row.period },
          { label: data.value_column || "Value", value: (row) => row.value },
        ],
        data.points,
      );
    } else if (tool === "cleaning_recommendations") {
      appendObservationHeading(section, "Data cleaning recommendations");
      appendQualityMetrics(section, data.quality);
      const recommendations = data.recommendations || [];
      if (recommendations.length) {
        const list = document.createElement("ul");
        list.className = "assistant-recommendation-list";
        recommendations.forEach((item) => {
          appendText(list, "li", "", item.message || item.category || "Review this data-quality recommendation.");
        });
        section.append(list);
      } else {
        appendText(section, "p", "assistant-observation-note", "No cleaning recommendations were returned.");
      }
    } else if (tool === "chart_recommendations") {
      appendObservationHeading(section, "Recommended visualizations");
      appendChartRecommendations(section, data);
    } else {
      appendObservationHeading(section, observation.tool || "Verified result");
      appendText(section, "p", "assistant-observation-note", "Structured results are available in the technical details.");
    }
    parent.append(section);
  }

  function makeObservationDetails(observations) {
    if (!Array.isArray(observations) || observations.length === 0) return null;
    const details = document.createElement("details");
    details.className = "assistant-evidence";
    details.dataset.assistantObservations = "";
    const summary = document.createElement("summary");
    summary.textContent = "Verified observations from the dataset";
    const results = document.createElement("div");
    results.className = "assistant-observation-results";
    observations.forEach((observation) => renderObservation(results, observation));
    const technical = document.createElement("details");
    technical.className = "assistant-technical-details";
    const technicalSummary = document.createElement("summary");
    technicalSummary.textContent = "View technical details";
    const pre = document.createElement("pre");
    pre.textContent = JSON.stringify(observations, null, 2);
    technical.append(technicalSummary, pre);
    details.append(summary, results, technical);
    return details;
  }

  function renderMarkdown(element, text) {
    const source = String(text || "");
    if (
      typeof window.marked?.parse !== "function" ||
      typeof window.DOMPurify?.sanitize !== "function"
    ) {
      element.dataset.markdownFallback = "";
      element.textContent = source;
      return;
    }
    delete element.dataset.markdownFallback;
    const parsed = window.marked.parse(source, { gfm: true });
    element.innerHTML = window.DOMPurify.sanitize(parsed, {
      ALLOWED_TAGS: [
        "a", "blockquote", "br", "code", "del", "em", "h1", "h2", "h3",
        "h4", "h5", "h6", "hr", "li", "ol", "p", "pre", "strong", "table",
        "tbody", "td", "th", "thead", "tr", "ul",
      ],
      ALLOWED_ATTR: ["href", "title", "class"],
      ALLOW_DATA_ATTR: false,
    });
  }

  document.querySelectorAll("[data-message-content]").forEach((content) => {
    const message = content.closest(".assistant-message");
    const source = content.textContent || "";
    if (message?.classList.contains("assistant-message-assistant")) {
      renderMarkdown(content, source);
    }
  });

  document.querySelectorAll("[data-assistant-observations]").forEach((details) => {
    const dataElement = document.getElementById(details.dataset.observationsId);
    const results = details.querySelector(".assistant-observation-results");
    const technical = details.querySelector(".assistant-technical-details pre");
    if (!dataElement || !results) return;
    try {
      const observations = JSON.parse(dataElement.textContent);
      observations.forEach((observation) => renderObservation(results, observation));
      if (technical) technical.textContent = JSON.stringify(observations, null, 2);
    } catch (error) {
      appendText(results, "p", "assistant-observation-note", "Verified observations could not be displayed.");
      if (technical) technical.textContent = "Verified observations could not be displayed.";
    }
  });

  if (!form) return;

  const input = form.querySelector("textarea[name='message']");
  const messageList = document.querySelector("[data-assistant-messages]");
  const thinking = document.querySelector("[data-assistant-thinking]");
  const errorNotice = document.querySelector("[data-assistant-error]");
  const submitButton = form.querySelector("button[type='submit']");
  let busy = false;

  function scrollToLatest() {
    if (!messageList) return;
    messageList.scrollTo({
      top: messageList.scrollHeight,
      behavior: "smooth",
    });
  }

  function makeMessage(message) {
    const article = document.createElement("article");
    article.className = `assistant-message assistant-message-${message.role}`;
    article.dataset.messageId = String(message.id || "");

    const author = document.createElement("div");
    author.className = "assistant-message-author";
    const authorName = document.createElement("span");
    authorName.className = "assistant-message-author-name";
    if (message.role === "assistant") {
      const icon = document.createElement("span");
      icon.className = "assistant-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.textContent = "✦";
      authorName.append(icon);
    }
    authorName.append(document.createTextNode(message.role === "user" ? "You" : "DataPilot AI"));
    author.append(authorName);
    if (message.created_at) {
      const time = document.createElement("time");
      time.dateTime = message.created_at;
      time.textContent = new Date(message.created_at).toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
      });
      author.append(time);
    }
    article.append(author);

    if (message.role === "assistant") {
      const label = document.createElement("p");
      label.className = "assistant-answer-label";
      label.textContent = message.answer_type === "general"
        ? "AI-generated explanation · not calculated from this dataset"
        : "AI-generated explanation and suggestions";
      article.append(label);
    }

    const content = document.createElement("div");
    content.className = "assistant-message-content";
    content.dataset.messageContent = "";
    if (message.role === "assistant") {
      renderMarkdown(content, message.content);
    } else {
      content.textContent = message.content;
    }
    article.append(content);

    if (message.role === "assistant") {
      const evidence = makeObservationDetails(message.observations);
      if (evidence) article.append(evidence);
      const tools = document.createElement("div");
      tools.className = "assistant-message-tools";
      const copyButton = document.createElement("button");
      copyButton.type = "button";
      copyButton.className = "assistant-tool-button";
      copyButton.dataset.copyResponse = "";
      copyButton.textContent = "Copy response";
      tools.append(copyButton);
      const regenerateButton = document.createElement("button");
      regenerateButton.type = "button";
      regenerateButton.className = "assistant-tool-button";
      regenerateButton.dataset.regenerate = "";
      regenerateButton.textContent = "Regenerate response";
      tools.append(regenerateButton);
      article.append(tools);
    }
    return article;
  }

  function updateConversationTitle(title) {
    if (!title) return;
    const heading = document.querySelector("[data-assistant-conversation-title]");
    const listTitle = document.querySelector("[data-assistant-conversation-list-title]");
    const renameInput = document.querySelector(".assistant-rename-form input[name='title']");
    if (heading) heading.textContent = title;
    if (listTitle) listTitle.textContent = title;
    if (renameInput) renameInput.value = title;
  }

  function showError(message) {
    errorNotice.textContent = message;
    errorNotice.hidden = false;
  }

  function clearError() {
    errorNotice.textContent = "";
    errorNotice.hidden = true;
  }

  function removePreviousAssistantAfterLastQuestion() {
    if (!messageList) return;
    const messages = Array.from(messageList.children);
    let lastQuestionIndex = -1;
    messages.forEach((item, index) => {
      if (item.classList.contains("assistant-message-user")) {
        lastQuestionIndex = index;
      }
    });
    if (lastQuestionIndex < 0) return;
    messages.slice(lastQuestionIndex + 1).forEach((item) => {
      if (item.classList.contains("assistant-message-assistant")) item.remove();
    });
  }

  async function sendMessage(action, text = "") {
    if (busy) return;
    const question = action === "send" ? (text || input.value).trim() : "";
    if (action === "send" && !question) {
      input.focus();
      return;
    }
    busy = true;
    clearError();
    thinking.hidden = false;
    submitButton.disabled = true;
    form.setAttribute("aria-busy", "true");

    if (action === "send") {
      messageList.querySelector(".assistant-chat-empty")?.remove();
      messageList.querySelectorAll("[data-regenerate]").forEach((button) => {
        button.remove();
      });
      messageList.append(makeMessage({ role: "user", content: question }));
      input.value = "";
      scrollToLatest();
    }

    try {
      const response = await fetch(form.dataset.messageUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": form.querySelector("[name='csrfmiddlewaretoken']").value,
        },
        body: JSON.stringify(
          action === "send" ? { action, message: question } : { action },
        ),
        credentials: "same-origin",
      });
      let payload;
      try {
        payload = await response.json();
      } catch (error) {
        throw new Error("The assistant returned an unreadable response. Try again.");
      }
      if (!response.ok || !payload.ok) {
        throw new Error(payload.error || "The assistant could not answer right now.");
      }
      if (action === "regenerate") removePreviousAssistantAfterLastQuestion();
      messageList.append(makeMessage(payload.assistant_message));
      updateConversationTitle(payload.conversation_title);
      scrollToLatest();
    } catch (error) {
      showError(error instanceof Error ? error.message : "The assistant request failed.");
    } finally {
      thinking.hidden = true;
      submitButton.disabled = false;
      form.removeAttribute("aria-busy");
      busy = false;
      if (action === "send") input.focus();
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage("send");
  });

  document.querySelectorAll("[data-assistant-suggestion]").forEach((button) => {
    button.addEventListener("click", () => {
      input.value = button.dataset.assistantSuggestion || "";
      sendMessage("send");
    });
  });

  messageList?.addEventListener("click", async (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const copyButton = target.closest("[data-copy-response]");
    if (copyButton) {
      const content = copyButton.closest(".assistant-message")
        ?.querySelector(".assistant-message-content")?.innerText || "";
      try {
        await navigator.clipboard.writeText(content.trim());
        copyButton.textContent = "Copied";
        window.setTimeout(() => {
          copyButton.textContent = "Copy response";
        }, 1400);
      } catch (error) {
        showError("Copying is unavailable in this browser context.");
      }
      return;
    }
    if (target.closest("[data-regenerate]")) {
      sendMessage("regenerate");
    }
  });
});
