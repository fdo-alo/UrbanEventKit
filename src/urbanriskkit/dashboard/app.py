from __future__ import annotations

import re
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
        return render_template(
            "city.html",
            city_status=inspect_city_config(config_path, project_root),
            workflow_steps=workflow_catalog(),
            presets=WORKFLOW_PRESETS,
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
            enabled_workflows = set(
                config.get("pipeline", {}).get(
                    "enabled_workflows",
                    WORKFLOW_PRESETS["all"],
                )
            )
            unavailable = sorted(set(planned_steps) - enabled_workflows)
            if unavailable:
                raise ValueError(
                    "Workflow stages are not enabled for this city: "
                    f"{unavailable}"
                )
            job = job_manager.create_job(
                city=city,
                config_path=config_path,
                selected_steps=[str(step) for step in selected_steps],
                overwrite=bool(payload.get("overwrite", False)),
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
