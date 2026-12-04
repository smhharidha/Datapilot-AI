const uploadForm = document.querySelector("[data-dataset-upload]");

if (uploadForm) {
  const fileInput = uploadForm.querySelector('input[type="file"]');
  const dropzone = uploadForm.querySelector("[data-dropzone]");
  const selectedFile = uploadForm.querySelector("[data-selected-file]");
  const fileName = uploadForm.querySelector("[data-file-name]");
  const fileSize = uploadForm.querySelector("[data-file-size]");
  const worksheetField = uploadForm.querySelector("[data-worksheet-field]");
  const worksheetSelect = uploadForm.querySelector("[data-worksheet-select]");
  const validationStatus = uploadForm.querySelector("[data-validation-status]");
  const uploadAlert = uploadForm.querySelector("[data-upload-alert]");
  const submitButton = uploadForm.querySelector("[data-upload-submit]");
  const progress = uploadForm.querySelector("[data-upload-progress]");
  const progressLabel = uploadForm.querySelector("[data-progress-label]");
  const progressPercent = uploadForm.querySelector("[data-progress-percent]");
  const progressBar = uploadForm.querySelector("[data-progress-bar]");
  const maxBytes = Number(uploadForm.dataset.maxSize);
  let inspectedFile = null;
  let activeRequest = null;
  let inspectionGeneration = 0;

  function showError(message) {
    uploadAlert.textContent = message;
    uploadAlert.hidden = false;
    uploadAlert.classList.add("is-error");
    validationStatus.textContent = "";
  }

  function clearError() {
    uploadAlert.textContent = "";
    uploadAlert.hidden = true;
    uploadAlert.classList.remove("is-error");
  }

  function setProgress(percent, label) {
    progress.hidden = false;
    progressLabel.textContent = label;
    progressPercent.textContent = `${percent}%`;
    progressBar.style.width = `${percent}%`;
  }

  function resetWorksheet() {
    worksheetSelect.replaceChildren(new Option("Select a worksheet", ""));
    worksheetSelect.required = false;
    worksheetField.hidden = true;
  }

  function requestFile(url, file, formData, onProgress) {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      activeRequest = request;
      const clearActiveRequest = () => {
        if (activeRequest === request) activeRequest = null;
      };
      request.open("POST", url);
      request.setRequestHeader("X-Requested-With", "XMLHttpRequest");
      request.upload.addEventListener("progress", (event) => {
        if (event.lengthComputable) {
          onProgress(Math.round((event.loaded / event.total) * 100));
        }
      });
      request.addEventListener("load", () => {
        clearActiveRequest();
        let payload;
        try {
          payload = JSON.parse(request.responseText);
        } catch {
          reject(new Error("The server returned an unexpected response."));
          return;
        }
        if (request.status >= 200 && request.status < 300) {
          resolve(payload);
        } else {
          const error = new Error(payload.error || "The upload could not be completed.");
          error.worksheets = payload.worksheets || [];
          reject(error);
        }
      });
      request.addEventListener("error", () => {
        clearActiveRequest();
        reject(new Error("Could not reach the server. Check your connection and try again."));
      });
      request.addEventListener("abort", () => {
        clearActiveRequest();
        reject(new Error("The request was cancelled."));
      });
      request.send(formData);
    });
  }

  function setWorksheetOptions(worksheets) {
    resetWorksheet();
    if (worksheets.length < 2) return;
    for (const name of worksheets) {
      worksheetSelect.add(new Option(name, name));
    }
    worksheetSelect.required = true;
    worksheetField.hidden = false;
  }

  async function inspectFile(file) {
    const generation = ++inspectionGeneration;
    if (activeRequest) activeRequest.abort();
    inspectedFile = null;
    clearError();
    resetWorksheet();
    progress.hidden = true;
    fileName.textContent = file.name;
    fileSize.textContent = `${(file.size / (1024 * 1024)).toFixed(2)} MB`;
    selectedFile.hidden = false;

    if (file.size > maxBytes) {
      showError(`This file exceeds the ${uploadForm.dataset.maxSizeLabel} upload limit.`);
      submitButton.disabled = true;
      return;
    }
    if (!/\.(csv|xlsx)$/i.test(file.name)) {
      showError("Choose a CSV (.csv) or Excel (.xlsx) file.");
      submitButton.disabled = true;
      return;
    }

    submitButton.disabled = true;
    validationStatus.textContent = "Validating file contents…";
    setProgress(0, "Checking file");
    const body = new FormData();
    body.append("csrfmiddlewaretoken", uploadForm.querySelector('[name="csrfmiddlewaretoken"]').value);
    body.append("file", file);

    try {
      const result = await requestFile(
        uploadForm.dataset.inspectUrl,
        file,
        body,
        (percent) => setProgress(percent, "Checking file"),
      );
      if (generation !== inspectionGeneration) return;
      setWorksheetOptions(result.worksheets || []);
      inspectedFile = file;
      validationStatus.textContent = result.message;
      progress.hidden = true;
      submitButton.disabled = false;
    } catch (error) {
      if (generation !== inspectionGeneration) return;
      setWorksheetOptions(error.worksheets || []);
      showError(error.message);
      progress.hidden = true;
      submitButton.disabled = true;
    }
  }

  fileInput.addEventListener("change", () => {
    const file = fileInput.files[0];
    if (file) inspectFile(file);
  });

  uploadForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearError();
    const file = fileInput.files[0];
    if (!file || inspectedFile !== file) {
      showError("Select and validate a dataset file before uploading.");
      return;
    }
    if (!uploadForm.reportValidity()) return;

    submitButton.disabled = true;
    validationStatus.textContent = "Uploading your dataset…";
    setProgress(0, "Uploading");
    try {
      const result = await requestFile(
        uploadForm.action,
        file,
        new FormData(uploadForm),
        (percent) => setProgress(percent, "Uploading"),
      );
      setProgress(100, "Upload complete");
      window.location.assign(result.redirect_url);
    } catch (error) {
      showError(error.message);
      submitButton.disabled = false;
      progress.hidden = true;
    }
  });

  uploadForm.querySelector("[data-clear-file]").addEventListener("click", () => {
    inspectionGeneration += 1;
    if (activeRequest) activeRequest.abort();
    fileInput.value = "";
    selectedFile.hidden = true;
    inspectedFile = null;
    resetWorksheet();
    progress.hidden = true;
    validationStatus.textContent = "";
    clearError();
    submitButton.disabled = false;
  });

  for (const eventName of ["dragenter", "dragover"]) {
    dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      dropzone.classList.add("is-dragging");
    });
  }
  for (const eventName of ["dragleave", "drop"]) {
    dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      dropzone.classList.remove("is-dragging");
    });
  }
  dropzone.addEventListener("drop", (event) => {
    const file = event.dataTransfer.files[0];
    if (!file) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    fileInput.files = transfer.files;
    fileInput.dispatchEvent(new Event("change", {bubbles: true}));
  });

  document.querySelector("[data-cancel-upload]").addEventListener("click", () => {
    if (activeRequest) activeRequest.abort();
  });
}
