"use strict";

const sourceEditor = document.querySelector("#source-editor");
if (sourceEditor) {
  const state = JSON.parse(document.querySelector("#source-editor-state").textContent);
  const sources = document.querySelector("#feature-sources");
  const interactions = document.querySelector("#feature-interactions");
  const message = document.querySelector("#sources-message");
  const result = document.querySelector("#source-experiment-preview");
  const field = (card, name) => card.querySelector(`[data-field="${name}"]`);

  function changed() {
    result.hidden = true;
    message.hidden = true;
    document.querySelector("#no-feature-sources").hidden = sources.children.length > 0;
  }

  function addSource(spec = {}) {
    const card = document.querySelector("#source-card-template").content.firstElementChild.cloneNode(true);
    for (const key of ["id", "type", "date_column", "available_at_column"]) {
      if (spec[key]) field(card, key).value = spec[key];
    }
    if (spec.windows_days) field(card, "windows_days").value = spec.windows_days.join(", ");
    const coverage = spec.temporal_coverage;
    if (coverage) {
      card.dataset.coverageConfigured = "";
      field(card, "coverage_action").value = coverage.action ?? "warn";
      field(card, "coverage_minimum").value = coverage.min_coverage ?? 1;
      if (Array.isArray(coverage.intervals)) {
        field(card, "coverage_intervals").value = coverage.intervals.length ?
          coverage.intervals.filter((interval) => interval && typeof interval === "object")
            .map(({start, end}) => `${start}, ${end}`).join("\n") : "none";
      }
    }
    let selected = new Set(spec.datasets || (spec.dataset ? [spec.dataset] : []));
    function datasets() {
      const kind = field(card, "type").value;
      const list = card.querySelector(".source-datasets");
      list.replaceChildren();
      for (const dataset of state.datasets) {
        const compatible = kind === "point_assets" ? dataset.schema === "asset_points" :
          ["risk_events", "auxiliary_events"].includes(dataset.schema);
        if (!compatible) continue;
        const label = document.createElement("label");
        label.className = "check-row compact-check";
        const input = document.createElement("input");
        input.type = "checkbox";
        input.value = dataset.id;
        input.checked = selected.has(dataset.id);
        input.disabled = dataset.pending;
        input.dataset.sourceDataset = "";
        input.addEventListener("change", () => {
          if (input.checked) selected.add(dataset.id); else selected.delete(dataset.id);
        });
        label.append(input, document.createTextNode(`${dataset.id}${dataset.pending ? " · map columns first" : ""}`));
        list.append(label);
      }
      if (!list.children.length) list.textContent = "No compatible datasets. Upload and map one from the city page first.";
      card.querySelectorAll("[data-event-setting]").forEach((label) => {
        label.hidden = kind === "point_assets";
        label.querySelector("input, select, textarea").disabled = kind === "point_assets";
      });
    }
    field(card, "type").addEventListener("change", () => { selected = new Set(); datasets(); });
    card.querySelector("[data-remove-source]").addEventListener("click", () => { card.remove(); changed(); });
    datasets();
    sources.append(card);
    changed();
  }

  function addInteraction(spec = {}) {
    const card = document.querySelector("#interaction-card-template").content.firstElementChild.cloneNode(true);
    for (const key of ["name", "operation"]) if (spec[key]) field(card, key).value = spec[key];
    field(card, "left").value = spec.inputs?.[0] || "";
    field(card, "right").value = spec.inputs?.[1] || "";
    card.querySelector("[data-remove-interaction]").addEventListener("click", () => { card.remove(); changed(); });
    interactions.append(card);
    changed();
  }

  function payload() {
    return {
      sources: [...sources.children].map((card) => {
        const item = {id: field(card, "id").value.trim(), type: field(card, "type").value,
          datasets: [...card.querySelectorAll("[data-source-dataset]:checked:not(:disabled)")].map((input) => input.value)};
        if (item.type === "point_events") {
          const windows = field(card, "windows_days").value.trim();
          item.windows_days = windows ? windows.split(",").map((value) => Number(value.trim())) : [];
          item.date_column = field(card, "date_column").value.trim();
          const action = field(card, "coverage_action").value;
          const minimum = Number(field(card, "coverage_minimum").value);
          const periods = field(card, "coverage_intervals").value.trim();
          if (action !== "warn" || minimum !== 1 || periods || card.hasAttribute("data-coverage-configured")) {
            item.temporal_coverage = {action, min_coverage: minimum};
            if (periods) {
              item.temporal_coverage.intervals = periods.toLowerCase() === "none" ? [] :
                periods.split(/\r?\n/).filter((line) => line.trim()).map((line) => {
                  const dates = line.split(",").map((value) => value.trim());
                  if (dates.length !== 2) throw new Error(`Source ${item.id}: enter two dates per coverage period.`);
                  return {start: dates[0], end: dates[1]};
                });
            }
          }
        }
        const available = field(card, "available_at_column").value.trim();
        if (available) item.available_at_column = available;
        return item;
      }),
      interactions: [...interactions.children].map((card) => ({name: field(card, "name").value.trim(),
        operation: field(card, "operation").value,
        inputs: [field(card, "left").value.trim(), field(card, "right").value.trim()]})),
      strategies: [...sourceEditor.querySelectorAll("[data-source-strategy]:checked")].map((input) => input.value),
    };
  }

  function featureNames(names) {
    const list = document.querySelector("#registered-feature-names");
    list.replaceChildren(...names.map((name) => {
      const option = document.createElement("option"); option.value = name; return option;
    }));
  }

  async function submit(action) {
    if (!sourceEditor.reportValidity()) return;
    const buttons = sourceEditor.querySelectorAll("button");
    buttons.forEach((button) => { button.disabled = true; });
    try {
      const response = await fetch(`/api/cities/${encodeURIComponent(sourceEditor.dataset.city)}/sources/${action}`, {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload()),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Unable to review sources.");
      featureNames(Object.keys(data.features));
      const container = document.querySelector("#source-preview-experiments");
      container.replaceChildren();
      for (const [name, columns] of Object.entries(data.experiments)) {
        const details = document.createElement("details");
        const summary = document.createElement("summary");
        summary.textContent = `${name} · ${columns.length} features`;
        const text = document.createElement("p"); text.textContent = columns.join(", ");
        details.append(summary, text); container.append(details);
      }
      document.querySelector("#source-preview-summary").textContent =
        `${data.source_count} point sources · ${data.experiment_count} distinct experiments. Preview checks source samples; full data are checked during execution.`;
      result.hidden = false;
      message.className = "message";
      message.textContent = data.saved ? "Configuration saved. Return to the city workflow to rebuild monthly features and run ablation." : "Preview valid. Save configuration to apply these settings.";
    } catch (error) {
      result.hidden = true;
      message.className = "message message-error";
      message.textContent = error.message;
    } finally {
      message.hidden = false;
      buttons.forEach((button) => { button.disabled = false; });
    }
  }

  state.sources.forEach(addSource);
  state.interactions.forEach(addInteraction);
  featureNames(state.feature_names || []);
  sourceEditor.addEventListener("input", changed);
  sourceEditor.addEventListener("change", changed);
  document.querySelector("#add-feature-source").addEventListener("click", () => addSource());
  document.querySelector("#add-feature-interaction").addEventListener("click", () => addInteraction());
  document.querySelector("#preview-sources").addEventListener("click", () => submit("preview"));
  sourceEditor.addEventListener("submit", (event) => { event.preventDefault(); submit("save"); });
}
