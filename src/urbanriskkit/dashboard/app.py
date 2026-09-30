from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from flask import Flask, abort, jsonify, render_template, request

from urbanriskkit.dashboard.jobs import JobManager
from urbanriskkit.pipeline_config import load_city_config
from urbanriskkit.status import (
    DEFAULT_CONFIG_ROOT,
    PROJECT_ROOT,
    inspect_cities,
    inspect_city_config,
    list_city_configs,
    validate_managed_paths,
)
from urbanriskkit.validation import validate_city_config, validate_source_config
from urbanriskkit.workflows import (
    WORKFLOW_PRESETS,
    resolve_workflow_steps,
    workflow_catalog,
)


CITY_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_\-]*$")


def create_app(
    *,
    project_root: str | Path = PROJECT_ROOT,
    config_root: str | Path | None = None,
) -> Flask:
    project_root = Path(project_root).resolve()
    config_root = Path(config_root).resolve() if config_root else project_root / "config" / "cities"

    app = Flask(__name__)
    app.config.update(
        MAX_CONTENT_LENGTH=1024 * 1024,
        PROJECT_ROOT=project_root,
        CONFIG_ROOT=config_root,
        TEMPLATES_AUTO_RELOAD=True,
        SEND_FILE_MAX_AGE_DEFAULT=0,
    )
    job_manager = JobManager(max_workers=1)

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            cities=inspect_cities(config_root, project_root),
        )

    @app.get("/cities/<city>")
    def city_detail(city: str):
        config_path = _find_city_config(city, config_root)
        if config_path is None:
            abort(404)
        config = load_city_config(config_path)
        return render_template(
            "city.html",
            city_status=inspect_city_config(config_path, project_root),
            workflow_steps=workflow_catalog(),
            presets=WORKFLOW_PRESETS,
            baseline_options=_baseline_form_options(config),
        )

    @app.get("/api/cities/<city>/status")
    def city_status(city: str):
        config_path = _find_city_config(city, config_root)
        if config_path is None:
            return jsonify({"error": "City not found."}), 404
        return jsonify(inspect_city_config(config_path, project_root))

    @app.post("/api/cities/upload")
    def upload_city_config():
        uploaded = request.files.get("config")
        if uploaded is None or not uploaded.filename:
            return jsonify({"ok": False, "errors": ["Select a YAML file."]}), 400

        try:
            raw_text = uploaded.read().decode("utf-8-sig")
            config = yaml.safe_load(raw_text)
            if not isinstance(config, dict):
                raise ValueError("The YAML root must be a mapping.")
            validate_city_config(config)
            validate_managed_paths(config, project_root)
            city = str(config.get("city", ""))
            if not CITY_SLUG_PATTERN.fullmatch(city):
                raise ValueError(
                    "city must use lowercase letters, numbers, hyphens, or underscores."
                )
        except Exception as exc:
            return jsonify({"ok": False, "errors": [str(exc)]}), 422

        destination = config_root / city / "datasets.yaml"
        overwrite = request.form.get("overwrite") == "true"
        if destination.exists() and not overwrite:
            return jsonify(
                {
                    "ok": False,
                    "errors": [
                        f"City '{city}' already exists. Enable overwrite to replace it."
                    ],
                }
            ), 409

        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(raw_text, encoding="utf-8")
        return jsonify(
            {
                "ok": True,
                "city": city,
                "redirect": f"/cities/{city}",
                "config_path": str(destination),
            }
        )

    @app.post("/api/jobs")
    def create_job():
        payload = request.get_json(silent=True) or {}
        city = str(payload.get("city", ""))
        selected_steps = payload.get("steps", [])
        if not isinstance(selected_steps, list) or not selected_steps:
            return jsonify({"error": "Select at least one workflow stage."}), 400

        config_path = _find_city_config(city, config_root)
        if config_path is None:
            return jsonify({"error": "City not found."}), 404

        try:
            config = load_city_config(config_path)
            planned_steps = resolve_workflow_steps(
                [str(step) for step in selected_steps]
            )
            if set(planned_steps) <= {"download", "intermediate"}:
                validate_source_config(config)
            else:
                validate_city_config(config)
            city_inspection = inspect_city_config(config_path, project_root)
            availability = city_inspection["workflow_availability"]
            unavailable = sorted(
                step for step in planned_steps if not availability[step]["available"]
            )
            if unavailable:
                actions = []
                for step in unavailable:
                    actions.extend(availability[step]["requirements"])
                actions = list(dict.fromkeys(actions))
                raise ValueError(
                    f"Workflow stages are unavailable for this city: {unavailable}. "
                    + ("To continue: " + " ".join(actions) if actions else "")
                )
            step_options = {}
            if "baseline" in planned_steps and "baseline_options" in payload:
                step_options["baseline"] = _parse_baseline_options(
                    payload["baseline_options"]
                )
            job = job_manager.create_job(
                city=city,
                config_path=config_path,
                selected_steps=[str(step) for step in selected_steps],
                overwrite=bool(payload.get("overwrite", False)),
                step_options=step_options,
            )
        except Exception as exc:
            return jsonify({"error": str(exc)}), 422
        return jsonify(job), 202

    @app.get("/api/jobs/<job_id>")
    def get_job(job_id: str):
        job = job_manager.get_job(job_id)
        if job is None:
            return jsonify({"error": "Job not found."}), 404
        return jsonify(job)

    return app


def _find_city_config(city: str, config_root: Path) -> Path | None:
    direct = config_root / city / "datasets.yaml"
    if direct.exists() and not direct.parent.name.startswith("_"):
        return direct

    for config_path in list_city_configs(config_root):
        try:
            if str(load_city_config(config_path).get("city")) == city:
                return config_path
        except Exception:
            continue
    return None


def _baseline_form_options(config: dict[str, Any]) -> dict[str, Any]:
    pipeline = config.get("pipeline", {})
    options = dict(pipeline.get("temporal_baseline_backtest") or {})
    legacy_cutoffs = pipeline.get("temporal_baseline_cutoffs", [])
    legacy_start = legacy_cutoffs[0] if legacy_cutoffs else ""
    legacy_end = legacy_cutoffs[-1] if legacy_cutoffs else ""
    horizons = options.get(
        "horizons_months",
        [pipeline.get("future_window_months", 12)],
    )
    if not isinstance(horizons, (list, tuple)):
        horizons = [horizons]
    return {
        "cutoff_start": str(options.get("cutoff_start", legacy_start)),
        "cutoff_end": (
            ""
            if options.get("cutoff_end") in {None, "auto"}
            and "cutoff_end" in options
            else str(options.get("cutoff_end", legacy_end))
        ),
        "cutoff_frequency": str(
            options.get("cutoff_frequency", "annual" if legacy_cutoffs else "monthly")
        ),
        "horizons_months": ", ".join(str(value) for value in horizons),
    }


def _parse_baseline_options(raw_options: Any) -> dict[str, Any]:
    if not isinstance(raw_options, dict):
        raise ValueError("baseline_options must be an object.")

    frequency = str(raw_options.get("cutoff_frequency", "monthly")).lower()
    if frequency not in {"monthly", "quarterly", "annual"}:
        raise ValueError("Baseline frequency must be monthly, quarterly, or annual.")

    cutoff_start = str(raw_options.get("cutoff_start", "")).strip()
    cutoff_end = str(raw_options.get("cutoff_end", "")).strip()
    if not cutoff_start:
        raise ValueError("Baseline cutoff start is required.")
    try:
        date.fromisoformat(cutoff_start)
        if cutoff_end and cutoff_end != "auto":
            date.fromisoformat(cutoff_end)
    except ValueError as exc:
        raise ValueError("Baseline cutoff dates must use YYYY-MM-DD.") from exc

    raw_horizons = raw_options.get("horizons_months", [])
    if not isinstance(raw_horizons, list):
        raise ValueError("Baseline horizons must be a list of months.")
    try:
        horizons = sorted({int(value) for value in raw_horizons})
    except (TypeError, ValueError) as exc:
        raise ValueError("Baseline horizons must be positive integers.") from exc
    if not horizons or any(value <= 0 or value > 60 for value in horizons):
        raise ValueError("Baseline horizons must be between 1 and 60 months.")

    return {
        "cutoff_start": cutoff_start,
        "cutoff_end": cutoff_end or "auto",
        "cutoff_frequency": frequency,
        "horizons_months": horizons,
        "primary_cutoff": "latest",
        "primary_horizon_months": min(horizons),
    }
