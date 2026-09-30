const uploadDialog = document.querySelector("#upload-dialog");
const uploadForm = document.querySelector("#upload-form");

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
      <td><span class="file-state ${artifact.exists ? "available" : "missing"}">${artifact.exists ? "Available" : "Missing"}</span></td>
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
