document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-report-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.reportConfirm)) {
        event.preventDefault();
      }
    });
  });

  const sourceForm = document.querySelector("[data-report-source-form]");
  const datasetSelect = sourceForm?.querySelector("[data-report-dataset]");
  const versionSelect = sourceForm?.querySelector("[data-report-version]");

  datasetSelect?.addEventListener("change", () => {
    if (versionSelect) versionSelect.value = "";
    sourceForm.requestSubmit();
  });

  const form = document.querySelector("[data-report-form]");
  if (!form) return;

  const reportType = form.querySelector("[data-report-type]");
  const sectionInputs = Array.from(
    form.querySelectorAll("[data-report-section]"),
  );
  const defaultsElement = document.getElementById("report-default-sections");
  const defaults = defaultsElement ? JSON.parse(defaultsElement.textContent) : {};

  function updateSections() {
    const isCustom = reportType.value === "custom";
    if (!isCustom && Array.isArray(defaults[reportType.value])) {
      const selected = new Set(defaults[reportType.value]);
      sectionInputs.forEach((input) => {
        input.checked = selected.has(input.value);
      });
    }
    sectionInputs.forEach((input) => {
      input.disabled = !isCustom;
    });
  }

  reportType.addEventListener("change", updateSections);
  updateSections();

  form.addEventListener("submit", (event) => {
    const submitter = event.submitter;
    const action = submitter?.value || "generate";
    const actionControl = form.querySelector("[data-report-action]");
    if (actionControl) actionControl.value = action;
    submitter?.removeAttribute("name");
    const loading = form.querySelector("[data-report-loading]");
    if (loading) loading.hidden = false;
    form.querySelectorAll("[data-report-submit]").forEach((button) => {
      button.disabled = true;
      button.setAttribute("aria-disabled", "true");
    });
  });
});
