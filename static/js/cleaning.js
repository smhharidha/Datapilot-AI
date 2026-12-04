const datasetSelect = document.querySelector("[data-dataset-select]");

if (datasetSelect) {
  datasetSelect.addEventListener("change", () => datasetSelect.form.submit());
}

const operationForm = document.querySelector("[data-manual-cleaning-form]");

if (operationForm) {
  const operationSelect = operationForm.querySelector("[data-operation-select]");
  const columnSelect = operationForm.querySelector("[data-operation-field='column']");
  const columnLabel = operationForm.querySelector("[data-operation-column-label]");
  const optionalFields = operationForm.querySelectorAll(".cleaning-form-options");
  const fieldForAction = {
    fill_custom: "custom",
    text_case: "case",
    replace_value: "replace",
    rename_column: "rename",
    convert_dtype: "type",
    drop_duplicates: "keep",
  };
  const columnOptional = new Set([
    "drop_missing_rows",
    "drop_duplicates",
    "trim_whitespace",
    "drop_empty_rows",
    "drop_empty_columns",
  ]);
  const requiredField = {
    fill_custom: "custom_value",
    rename_column: "new_name",
    convert_dtype: "target_type",
  };

  function updateOperationFields() {
    const action = operationSelect.value;
    const visibleField = fieldForAction[action];
    optionalFields.forEach((field) => {
      field.hidden = field.dataset.operationField !== visibleField;
      field.querySelectorAll("input, select").forEach((input) => {
        input.required = input.name === requiredField[action];
      });
    });
    const isColumnOptional = columnOptional.has(action);
    columnSelect.required = !isColumnOptional;
    columnLabel.hidden = !isColumnOptional && action === "drop_duplicates";
    columnSelect.hidden = !isColumnOptional && action === "drop_duplicates";
  }

  operationSelect.addEventListener("change", updateOperationFields);
  updateOperationFields();
}
