const uploadDialog = document.querySelector("#upload-dialog");
const uploadForm = document.querySelector("#upload-form");

const createCityForm = document.querySelector("#create-city-form");
createCityForm?.addEventListener("input", () => {
  const fields = createCityForm.elements;
  const assets = fields.assets.files.length > 0;
  document.querySelector("#city-create-summary").textContent =
    `${fields.display_name.value || "New city"} (${fields.city.value || "identifier pending"}). ` +
    `Boundary: ${fields.boundary.files[0]?.name || "required"}. ` +
    `Events: ${fields.events.files[0]?.name || "required"}. ` +
    `Assets: ${fields.assets.files[0]?.name || "none"}. ` +
    `Analysis mode: ${assets ? "events and assets" : "events only"}.`;
});
createCityForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = createCityForm.querySelector("button[type='submit']");
  const errors = document.querySelector("#city-create-error");
  errors.hidden = true;
  button.disabled = true;
  button.textContent = "Inspecting sources…";
  try {
    const response = await fetch("/api/cities/create", { method: "POST", body: new FormData(createCityForm) });
    if (!response.headers.get("content-type")?.includes("application/json")) {
      throw new Error(response.status === 413 ? "The combined upload exceeds the 256 MB limit." : "Unable to create city.");
    }
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Unable to create city.");
    window.location.assign(result.redirect);
  } catch (error) {
    errors.textContent = error.message;
    errors.hidden = false;
    button.disabled = false;
    button.textContent = "Create city and map events";
  }
});

document.querySelectorAll("[data-open-upload]").forEach((button) => {
  button.addEventListener("click", () => uploadDialog?.showModal());
});
document.querySelectorAll("[data-close-upload]").forEach((button) => {
  button.addEventListener("click", () => uploadDialog?.close());
});

uploadForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const errors = document.querySelector("#upload-errors");
  const submit = uploadForm.querySelector("button[type='submit']");
  const formData = new FormData(uploadForm);
  formData.set("overwrite", uploadForm.elements.overwrite.checked ? "true" : "false");
  submit.disabled = true;
  errors.hidden = true;
  try {
    const response = await fetch("/api/cities/upload", { method: "POST", body: formData });
    const payload = await response.json();
    if (!response.ok) throw new Error((payload.errors || [payload.error]).join("\n"));
    window.location.assign(payload.redirect);
  } catch (error) {
    errors.textContent = error.message;
    errors.hidden = false;
  } finally {
    submit.disabled = false;
  }
});

const workspace = document.querySelector(".workspace-grid[data-city]");
const workflowForm = document.querySelector("#workflow-form");

document.querySelectorAll("[data-preset]").forEach((button) => {
  button.addEventListener("click", () => {
    const selected = new Set(JSON.parse(button.dataset.preset));
    document.querySelectorAll("input[name='steps']").forEach((input) => {
      input.checked = !input.disabled && selected.has(input.value);
    });
  });
});

workflowForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const steps = [...workflowForm.querySelectorAll("input[name='steps']:checked")].map((input) => input.value);
  const errorBox = document.querySelector("#workflow-error");
  errorBox.hidden = true;
  if (!steps.length) {
    errorBox.textContent = "Select at least one workflow stage.";
    errorBox.hidden = false;
    return;
  }
  let baselineOptions;
  if (steps.includes("baseline")) {
    const horizonValues = document.querySelector("#baseline-horizons").value
      .split(",")
      .map((value) => value.trim());
    const horizons = horizonValues.map(Number);
    if (!horizons.length || horizons.some((value) => !Number.isInteger(value) || value <= 0)) {
      errorBox.textContent = "Baseline horizons must be positive whole months separated by commas.";
      errorBox.hidden = false;
      return;
    }
    baselineOptions = {
      cutoff_start: document.querySelector("#baseline-cutoff-start").value,
      cutoff_end: document.querySelector("#baseline-cutoff-end").value,
      cutoff_frequency: document.querySelector("#baseline-cutoff-frequency").value,
      horizons_months: horizons,
    };
  }
  try {
    const response = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        city: workspace.dataset.city,
        steps,
        overwrite: document.querySelector("#overwrite-input").checked,
        monthly_options: Object.fromEntries([...document.querySelectorAll("[data-monthly-option]")]
          .filter((input) => input.value).map((input) => [input.dataset.monthlyOption,
            input.type === "number" ? Number(input.value) : input.value])),
        ...(baselineOptions ? { baseline_options: baselineOptions } : {}),
      }),
    });
    const job = await response.json();
    if (!response.ok) throw new Error(job.error || "Unable to start workflow.");
    renderJob(job);
    pollJob(job.id);
  } catch (error) {
    errorBox.textContent = error.message;
    errorBox.hidden = false;
  }
});

async function pollJob(jobId) {
  const response = await fetch(`/api/jobs/${jobId}`);
  const job = await response.json();
  renderJob(job);
  const cancel = document.querySelector("#cancel-job");
  if (cancel) {
    cancel.hidden = !["queued", "running"].includes(job.status);
    cancel.onclick = () => fetch(`/api/jobs/${job.id}/cancel`, { method: "POST" });
  }
  if (job.status === "queued" || job.status === "running") {
    window.setTimeout(() => pollJob(jobId), 1200);
  } else {
    await refreshStatus();
  }
}

function renderJob(job) {
  const panel = document.querySelector("#job-panel");
  panel.hidden = false;
  document.querySelector("#job-state").textContent = titleCase(job.status);
  document.querySelector("#job-step").textContent = job.current_step_label || (job.error || "Workflow finished");
  document.querySelector("#job-percent").textContent = `${job.progress}%`;
  document.querySelector("#job-progress").style.width = `${job.progress}%`;
  const logs = document.querySelector("#job-logs");
  logs.textContent = (job.logs || []).join("\n");
  logs.scrollTop = logs.scrollHeight;
}

document.querySelector("[data-refresh-status]")?.addEventListener("click", refreshStatus);

async function refreshStatus() {
  if (!workspace) return;
  const response = await fetch(`/api/cities/${workspace.dataset.city}/status`);
  if (!response.ok) return;
  const status = await response.json();
  status.stages.forEach((stage) => {
    const row = document.querySelector(`[data-stage='${stage.key}']`);
    if (row) {
      const dot = row.querySelector(".status-dot");
      dot.className = `status-dot status-${stage.state}`;
      const detail = row.querySelector("[data-stage-detail]");
      if (detail) detail.textContent = stage.detail;
    }
    const workflowRow = document.querySelector(`[data-workflow-step='${stage.key}']`);
    const artifactBadge = workflowRow?.querySelector("[data-artifact-badge]");
    const artifactSummary = workflowRow?.querySelector("[data-artifact-summary]");
    if (artifactBadge) {
      const badgeState = {
        ready: ["available-label", "Available"],
        partial: ["partial-label", "Partial"],
        stale: ["partial-label", "Stale"],
        missing: ["missing-label", "Missing"],
      }[stage.state];
      if (badgeState) {
        artifactBadge.className = badgeState[0];
        artifactBadge.textContent = badgeState[1];
      }
    }
    if (artifactSummary) {
      artifactSummary.textContent = `Current artifact status: ${stage.detail}`;
    }
  });
  renderArtifacts(status.outputs);
}

function renderArtifacts(artifacts) {
  const table = document.querySelector("#artifact-table");
  table.innerHTML = artifacts.map((artifact) => `
    <tr>
      <td><strong>${escapeHtml(artifact.label)}</strong><code title="${escapeHtml(artifact.path)}">${escapeHtml(artifact.path)}</code></td>
      <td><span class="file-state ${artifact.exists ? "available" : "missing"}">${titleCase(artifact.state || (artifact.exists ? "Available" : "Missing"))}</span></td>
      <td>${escapeHtml(artifact.size || "—")}</td>
      <td class="artifact-actions">
        <button class="button button-small" type="button" data-copy-path="${escapeHtml(artifact.path)}">Copy path</button>
      </td>
    </tr>`).join("");
  bindCopyButtons();
}

function bindCopyButtons() {
  document.querySelectorAll("[data-copy-path]").forEach((button) => {
    button.onclick = async () => {
      const originalLabel = button.textContent;
      try {
        await copyText(button.dataset.copyPath);
        button.textContent = "Copied";
        window.setTimeout(() => { button.textContent = originalLabel; }, 1400);
      } catch (error) {
        window.alert("Unable to copy the path. Select it from the table instead.");
      }
    };
  });
}
bindCopyButtons();

const datasetUploadDialog = document.querySelector("#dataset-upload-dialog");
const datasetUploadForm = document.querySelector("#dataset-upload-form");
datasetUploadForm?.elements.schema.addEventListener("change", () => {
  const isAssets = datasetUploadForm.elements.schema.value === "asset_points";
  document.querySelector("#dataset-assets-role").hidden = !isAssets;
  if (!isAssets) datasetUploadForm.elements.use_as_assets.checked = false;
});

document.querySelector("[data-open-dataset-upload]")?.addEventListener("click", () => {
  datasetUploadDialog?.showModal();
});
document.querySelectorAll("[data-close-dataset-upload]").forEach((button) => {
  button.addEventListener("click", () => datasetUploadDialog?.close());
});
datasetUploadDialog?.addEventListener("click", (event) => {
  if (event.target === datasetUploadDialog) datasetUploadDialog.close();
});
datasetUploadForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorPanel = document.querySelector("#dataset-upload-error");
  const submitButton = datasetUploadForm.querySelector("button[type='submit']");
  errorPanel.hidden = true;
  submitButton.disabled = true;
  try {
    const city = encodeURIComponent(datasetUploadForm.dataset.city);
    const response = await fetch(`/api/cities/${city}/datasets/upload`, {
      method: "POST",
      body: new FormData(datasetUploadForm),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Unable to upload dataset.");
    window.location.assign(result.redirect);
  } catch (error) {
    errorPanel.textContent = error.message;
    errorPanel.hidden = false;
    submitButton.disabled = false;
  }
});

async function copyText(value) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) throw new Error("Copy failed");
}

function titleCase(value) {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : "";
}

function escapeHtml(value) {
  return String(value).replace(/[&<>'"]/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  })[character]);
}

const mappingWorkspace = document.querySelector("[data-mapping-workspace]");

if (mappingWorkspace) {
  const geometryType = document.querySelector("#geometry-type");
  const normalizationMethod = document.querySelector("#magnitude-normalization");
  const saveMappingButton = document.querySelector("[data-save-mapping]");

  const updateConditionalMappingFields = () => {
    const coordinateOptions = document.querySelector("#coordinate-options");
    if (coordinateOptions) coordinateOptions.hidden = geometryType.value !== "coordinate_columns";
    const fixedRange = document.querySelector("#fixed-range-options");
    if (fixedRange) fixedRange.hidden = normalizationMethod?.value !== "fixed_range";
  };
  updateConditionalMappingFields();
  geometryType?.addEventListener("change", updateConditionalMappingFields);
  normalizationMethod?.addEventListener("change", updateConditionalMappingFields);

  mappingWorkspace.querySelectorAll("select, input").forEach((input) => {
    input.addEventListener("change", () => { saveMappingButton.disabled = true; });
  });

  document.querySelector("[data-preview-mapping]")?.addEventListener("click", async () => {
    await submitMapping("preview-mapping", false);
  });
  saveMappingButton?.addEventListener("click", async () => {
    if (!window.confirm("Save this adapter into the city datasets.yaml file?")) return;
    await submitMapping("save-mapping", true);
  });
  document.querySelector("[data-copy-generated-yaml]")?.addEventListener("click", async () => {
    await copyText(document.querySelector("#generated-yaml").value);
  });
}

function collectMappingPayload() {
  const columnMap = {};
  document.querySelectorAll(".mapping-select").forEach((select) => {
    if (select.value) columnMap[select.dataset.sourceColumn] = select.value;
  });
  const geometryType = document.querySelector("#geometry-type").value;
  const geometry = {
    type: geometryType,
    crs: document.querySelector("#geometry-crs").value.trim(),
  };
  if (geometryType === "coordinate_columns") {
    geometry.longitude_column = document.querySelector("#longitude-column").value;
    geometry.latitude_column = document.querySelector("#latitude-column").value;
  }
  const normalization = document.querySelector("#magnitude-normalization");
  const magnitudeNormalization = { method: normalization?.value || "none" };
  if (magnitudeNormalization.method === "fixed_range") {
    magnitudeNormalization.minimum = document.querySelector("#magnitude-minimum").value;
    magnitudeNormalization.maximum = document.querySelector("#magnitude-maximum").value;
  }
  return {
    column_map: columnMap,
    geometry,
    magnitude_unit: document.querySelector("#magnitude-unit")?.value.trim() || "",
    magnitude_normalization: magnitudeNormalization,
  };
}

async function submitMapping(action, save) {
  const message = document.querySelector("#mapping-message");
  const previewButton = document.querySelector("[data-preview-mapping]");
  const saveButton = document.querySelector("[data-save-mapping]");
  message.hidden = true;
  previewButton.disabled = true;
  saveButton.disabled = true;
  const city = encodeURIComponent(mappingWorkspace.dataset.city);
  const dataset = encodeURIComponent(mappingWorkspace.dataset.dataset);
  try {
    const response = await fetch(`/api/cities/${city}/datasets/${dataset}/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectMappingPayload()),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Unable to validate mapping.");
    if (save) {
      message.className = "message message-success";
      message.textContent = result.message;
      message.hidden = false;
      window.setTimeout(() => window.location.assign(result.redirect), 700);
      return;
    }
    renderMappingPreview(result);
    saveButton.disabled = false;
    message.className = "message message-success";
    message.textContent = `${result.normalized_rows} of ${result.source_rows_checked} sampled rows satisfy the canonical contract.`;
    message.hidden = false;
  } catch (error) {
    message.className = "message message-error";
    message.textContent = error.message;
    message.hidden = false;
  } finally {
    previewButton.disabled = false;
  }
}

function renderMappingPreview(result) {
  const panel = document.querySelector("#mapping-result");
  const preview = document.querySelector("#normalized-preview");
  const columns = result.normalized_columns;
  const rows = result.sample;
  preview.innerHTML = `
    <table class="preview-table">
      <thead><tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((row) => `<tr>${columns.map((column) => `<td>${escapeHtml(row[column] ?? "—")}</td>`).join("")}</tr>`).join("")}</tbody>
    </table>`;
  document.querySelector("#generated-yaml").value = result.yaml;
  document.querySelector("#mapping-result-title").textContent = `Contract valid · ${result.normalized_rows} rows`;
  panel.hidden = false;
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}
