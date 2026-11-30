from __future__ import annotations

import re
import shutil
from copy import deepcopy
from tempfile import TemporaryDirectory
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from flask import Flask, abort, jsonify, render_template, request, send_file
from werkzeug.utils import secure_filename

from urbanriskkit.dashboard.jobs import JobManager
from urbanriskkit.dashboard.mapping import (
    inspect_dataset_source,
    preview_adapter,
    schema_mapping_options,
)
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
        MAX_CONTENT_LENGTH=256 * 1024 * 1024,
        PROJECT_ROOT=project_root,
        CONFIG_ROOT=config_root,
        TEMPLATES_AUTO_RELOAD=True,
        SEND_FILE_MAX_AGE_DEFAULT=0,
    )
    job_manager = JobManager(max_workers=2, state_dir=project_root / "outputs" / "jobs")
    from urbanriskkit.dashboard.forecast import ForecastMonitors
    forecast_monitors = ForecastMonitors(job_manager)
    app.extensions["forecast_monitors"] = forecast_monitors

    def forecast_config(city):
        path = _find_city_config(city, config_root)
        if path is None:
            abort(404)
        return path, load_city_config(path)

    @app.get("/cities/<city>/forecast")
    def forecast_page(city):
        from urbanriskkit.dashboard.forecast import forecast_view
        path, config = forecast_config(city)
        return render_template("forecast.html", city=city, view=forecast_view(config),
                               city_status=inspect_city_config(path, project_root),
                               monitor=forecast_monitors.state(city))

    @app.get("/api/cities/<city>/forecast/map.svg")
    def forecast_map(city):
        from urbanriskkit.dashboard.forecast import forecast_svg
        _, config = forecast_config(city)
        try:
            return app.response_class(forecast_svg(config, request.args.get("run_id")), mimetype="image/svg+xml")
        except FileNotFoundError:
            abort(404)
        except ValueError as exc:
            return jsonify(error=str(exc)), 422

    @app.route("/api/cities/<city>/forecast/monitor", methods=["GET", "POST", "DELETE"])
    def forecast_monitor(city):
        path, config = forecast_config(city)
        if request.method == "POST":
            inspection = inspect_city_config(path, project_root)
            if not inspection["workflow_availability"]["forecast_refresh"]["available"]:
                return jsonify(error="Source refresh is unavailable for this city."), 422
            try:
                forecast_monitors.start(city, path, (request.get_json(silent=True) or {}).get("poll_seconds", 300))
            except ValueError as exc:
                return jsonify(error=str(exc)), 422
        elif request.method == "DELETE":
            forecast_monitors.stop(city)
        return jsonify(forecast_monitors.state(city))

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            cities=inspect_cities(config_root, project_root),
        )

    @app.get("/cities/new")
    def new_city():
        return render_template("new_city.html")

    @app.post("/api/cities/create")
    def create_city():
        city = request.form.get("city", "").strip()
        if not CITY_SLUG_PATTERN.fullmatch(city):
            return jsonify(error="Use lowercase letters, numbers, hyphens, or underscores for the city identifier."), 422
        destination = config_root / city / "datasets.yaml"
        raw_root = project_root / "data_raw" / city
        if _find_city_config(city, config_root) or destination.parent.exists() or raw_root.exists():
            return jsonify(error="This city or its source directory already exists. Choose another identifier."), 409
        created_raw = False
        created_config = False
        try:
            with TemporaryDirectory() as temporary_directory:
                staging = Path(temporary_directory)
                sources = {}
                for role, schema in (("boundary", "boundary"), ("events", "risk_events"), ("assets", "asset_points")):
                    uploaded = request.files.get(role)
                    if uploaded is None or not uploaded.filename:
                        if role == "assets":
                            continue
                        raise ValueError(f"Select a {role} file.")
                    suffix = Path(secure_filename(uploaded.filename)).suffix.lower()
                    formats = {".csv": "csv", ".geojson": "geojson", ".json": "geojson", ".gpkg": "gpkg"}
                    if suffix not in formats or (role == "boundary" and suffix == ".csv"):
                        raise ValueError(f"Unsupported {role} file format. JSON files must contain GeoJSON.")
                    path = staging / f"{role}{suffix}"
                    uploaded.save(path)
                    sources[role] = {"local_path": path.as_posix(), "format": formats[suffix], "schema": schema,
                                     "source_city": city, "source_dataset": role,
                                     "geometry": {"type": "existing_geometry", "crs": "EPSG:4326"}, "column_map": {}}

                import geopandas as gpd
                boundary = gpd.read_file(sources["boundary"]["local_path"])
                if boundary.empty or boundary.crs is None or boundary.geometry.isna().any() or boundary.geometry.is_empty.any():
                    raise ValueError("The boundary must contain non-empty polygons and a coordinate reference system.")
                if not boundary.geom_type.isin(["Polygon", "MultiPolygon"]).all() or not boundary.is_valid.all():
                    raise ValueError("The boundary must contain valid Polygon or MultiPolygon geometries.")
                analysis_crs = request.form.get("analysis_crs", "").strip() or boundary.estimate_utm_crs()
                if analysis_crs is None:
                    raise ValueError("Unable to infer the analysis CRS. Enter a projected CRS.")
                sources["boundary"]["geometry"]["crs"] = boundary.crs.to_string()
                sources["boundary"]["combine_geometry"] = "union_all"
                for role in ("events", "assets"):
                    if role in sources:
                        inspection = inspect_dataset_source(sources[role])
                        if not inspection["row_sample_size"]:
                            raise ValueError(f"The {role} file is empty.")
                        sources[role]["mapping_status"] = "pending"
                for role, source in sources.items():
                    source["local_path"] = f"data_raw/{city}/{Path(source['local_path']).name}"
                config = {"city": city, "display_name": request.form.get("display_name", "").strip() or city,
                          "default_crs": "EPSG:4326", "analysis_crs": str(analysis_crs),
                          "boundary": sources.pop("boundary"), "datasets": sources,
                          "pipeline": {"feature_profile": "events_and_assets" if "assets" in sources else "event_only",
                                       "dataset_roles": {"events": "events", "assets": "assets" if "assets" in sources else None},
                                       "cell_size": 500}}
                _validate_mapping_draft(config)
                validate_managed_paths(config, project_root)
                raw_root.mkdir(parents=True, exist_ok=False)
                created_raw = True
                for path in staging.iterdir():
                    shutil.copyfile(path, raw_root / path.name)
                destination.parent.mkdir(parents=True, exist_ok=False)
                created_config = True
                _write_city_config(destination, config)
            return jsonify(ok=True, redirect=f"/cities/{city}/datasets/events/map")
        except Exception as exc:
            if created_config:
                shutil.rmtree(destination.parent)
            if created_raw:
                shutil.rmtree(raw_root)
            return jsonify(error=str(exc)), 422

    @app.get("/api/cities/<city>/configuration")
    def download_city_configuration(city: str):
        config_path = _find_city_config(city, config_root)
        if config_path is None:
            abort(404)
        return send_file(config_path, as_attachment=True, download_name=f"{city}-datasets.yaml")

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
            datasets=_dataset_summaries(config),
        )

    @app.get("/cities/<city>/datasets/<dataset_name>/map")
    def dataset_mapper(city: str, dataset_name: str):
        config_path = _find_city_config(city, config_root)
        if config_path is None:
            abort(404)
        config = load_city_config(config_path)
        dataset_config = config.get("datasets", {}).get(dataset_name)
        if dataset_config is None:
            abort(404)
        try:
            inspection = inspect_dataset_source(dataset_config)
            inspection_error = None
        except Exception as exc:
            inspection = None
            inspection_error = str(exc)
        return render_template(
            "mapper.html",
            city=city,
            display_name=config.get("display_name", city),
            dataset_name=dataset_name,
            dataset_config=dataset_config,
            schema_options=_mapping_options(dataset_config),
            inspection=inspection,
            inspection_error=inspection_error,
        )

    @app.get("/cities/<city>/sources")
    def source_editor(city):
        from urbanriskkit.dashboard.sources import editor_state
        path = _find_city_config(city, config_root)
        if path is None:
            abort(404)
        config = load_city_config(path)
        return render_template("sources.html", city=city,
                               display_name=config.get("display_name", city), state=editor_state(config))

    @app.post("/api/cities/<city>/sources/<action>")
    def configure_sources(city, action):
        from urbanriskkit.dashboard.sources import review_sources
        if action not in {"preview", "save"}:
            abort(404)
        path = _find_city_config(city, config_root)
        if path is None:
            abort(404)
        try:
            candidate, preview = review_sources(load_city_config(path), request.get_json(silent=True))
            _validate_mapping_draft(candidate)
            if action == "save":
                with job_manager.edit_configuration(path):
                    # Preserve unrelated fields even if another editor just changed them.
                    latest = load_city_config(path)
                    for key in ("feature_sources", "feature_interactions", "source_ablation_strategies"):
                        latest["pipeline"][key] = candidate["pipeline"][key]
                    _validate_mapping_draft(latest)
                    _write_city_config(path, latest)
            return jsonify(ok=True, **preview, saved=action == "save")
        except Exception as exc:
            return jsonify(ok=False, error=str(exc)), 422

    @app.get("/api/cities/<city>/datasets/<dataset_name>/inspect")
    def inspect_dataset(city: str, dataset_name: str):
        try:
            _, dataset_config = _get_dataset_config(
                city, dataset_name, config_root
            )
            return jsonify(inspect_dataset_source(dataset_config))
        except FileNotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        except Exception as exc:
            return jsonify({"error": str(exc)}), 422

    @app.post("/api/cities/<city>/datasets/upload")
    def upload_city_dataset(city: str):
        uploaded = request.files.get("dataset")
        dataset_name = str(request.form.get("dataset_name", "")).strip()
        schema_name = str(request.form.get("schema", "")).strip()
        if uploaded is None or not uploaded.filename:
            return jsonify({"ok": False, "error": "Select a dataset file."}), 400
        if not CITY_SLUG_PATTERN.fullmatch(dataset_name):
            return jsonify(
                {
                    "ok": False,
                    "error": "Dataset name must use lowercase letters, numbers, hyphens, or underscores.",
                }
            ), 422
        if schema_name not in {"risk_events", "auxiliary_events", "asset_points", "area_covariates"}:
            return jsonify({"ok": False, "error": "Unsupported dataset contract."}), 422

        config_path = _find_city_config(city, config_root)
        if config_path is None:
            return jsonify({"ok": False, "error": "City not found."}), 404
        filename = secure_filename(uploaded.filename)
        suffix = Path(filename).suffix.lower()
        format_by_suffix = {
            ".csv": "csv",
            ".geojson": "geojson",
            ".json": "geojson",
            ".gpkg": "gpkg",
        }
        file_format = format_by_suffix.get(suffix)
        if file_format is None:
            return jsonify(
                {"ok": False, "error": "Use CSV, GeoJSON, JSON, or GeoPackage."}
            ), 422

        try:
            config = load_city_config(config_path)
            if dataset_name in config.get("datasets", {}):
                raise ValueError(f"Dataset '{dataset_name}' already exists.")
            destination = project_root / "data_raw" / city / f"{dataset_name}{suffix}"
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                raise ValueError(
                    f"A source file already exists for dataset '{dataset_name}'."
                )
            uploaded.save(destination)
            relative_path = destination.relative_to(project_root).as_posix()
            config["datasets"][dataset_name] = {
                "local_path": relative_path,
                "format": file_format,
                "schema": schema_name,
                "source_city": city,
                "source_dataset": dataset_name,
                "mapping_status": "pending",
                "geometry": {
                    "type": "existing_geometry",
                    "crs": str(config.get("default_crs", "EPSG:4326")),
                },
                "column_map": {},
            }
            if schema_name == "asset_points" and request.form.get("use_as_assets") == "true":
                config["pipeline"]["dataset_roles"]["assets"] = dataset_name
                config["pipeline"]["feature_profile"] = "events_and_assets"
            _write_city_config(config_path, config)
            return jsonify(
                {
                    "ok": True,
                    "redirect": f"/cities/{city}/datasets/{dataset_name}/map",
                }
            )
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 422

    @app.post("/api/cities/<city>/datasets/<dataset_name>/preview-mapping")
    def preview_dataset_mapping(city: str, dataset_name: str):
        try:
            _, dataset_config = _get_dataset_config(
                city, dataset_name, config_root
            )
            payload = request.get_json(silent=True) or {}
            return jsonify(preview_adapter(dataset_config, payload))
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 422

    @app.post("/api/cities/<city>/datasets/<dataset_name>/save-mapping")
    def save_dataset_mapping(city: str, dataset_name: str):
        try:
            config_path, dataset_config = _get_dataset_config(
                city, dataset_name, config_root
            )
            payload = request.get_json(silent=True) or {}
            preview = preview_adapter(dataset_config, payload)
            config = load_city_config(config_path)
            config["datasets"][dataset_name] = preview["adapter"]
            clean_config = _strip_runtime_metadata(config)
            pending = [name for name, adapter in clean_config["datasets"].items()
                       if adapter.get("mapping_status") == "pending"]
            _validate_mapping_draft(clean_config)
            _write_city_config(config_path, clean_config)
            return jsonify(
                {
                    "ok": True,
                    "message": f"Saved adapter for {dataset_name}.",
                    "redirect": f"/cities/{city}/datasets/{pending[0]}/map" if pending else f"/cities/{city}",
                    "yaml": preview["yaml"],
                }
            )
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 422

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
            if "forecast_validation_options" in payload:
                supplied = payload["forecast_validation_options"]
                if not isinstance(supplied, dict) or set(supplied) - {"forecast_validation_run_id", "forecast_observed_through"}:
                    raise ValueError("Invalid forecast validation options.")
                if supplied.get("forecast_observed_through"):
                    date.fromisoformat(supplied["forecast_observed_through"])
                else:
                    supplied.pop("forecast_observed_through", None)
                from urbanriskkit.forecast_validation import selected_forecast_path
                selected_forecast_path(config, supplied)
                step_options["forecast_validation"] = supplied
            if "baseline" in planned_steps and "baseline_options" in payload:
                step_options["baseline"] = _parse_baseline_options(
                    payload["baseline_options"]
                )
            if "monthly_options" in payload:
                monthly_options = _parse_monthly_options(payload["monthly_options"])
                for step in ("monthly", "monthly_evaluation", "ablation"):
                    step_options[step] = monthly_options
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

    @app.post("/api/jobs/<job_id>/cancel")
    def cancel_job(job_id):
        job = job_manager.cancel_job(job_id)
        return (jsonify(job), 202) if job else (jsonify({"error":"Job not found."}), 404)

    return app


def _find_city_config(city: str, config_root: Path) -> Path | None:
    if not CITY_SLUG_PATTERN.fullmatch(city):
        return None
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


def _get_dataset_config(
    city: str,
    dataset_name: str,
    config_root: Path,
) -> tuple[Path, dict[str, Any]]:
    config_path = _find_city_config(city, config_root)
    if config_path is None:
        raise ValueError("City not found.")
    config = load_city_config(config_path)
    dataset_config = config.get("datasets", {}).get(dataset_name)
    if dataset_config is None:
        raise ValueError("Dataset not found.")
    return config_path, dataset_config


def _dataset_summaries(config: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "name": name,
            "schema": str(dataset.get("schema", "unknown")),
            "format": str(dataset.get("format", "unknown")),
            "local_path": str(dataset.get("local_path", "")),
            "mapping_status": str(dataset.get("mapping_status", "ready")),
        }
        for name, dataset in config.get("datasets", {}).items()
    ]


def _mapping_options(dataset_config: dict[str, Any]) -> list[dict[str, Any]]:
    options = schema_mapping_options(dataset_config["schema"])
    known = {option["name"] for option in options}
    for target in dataset_config.get("column_map", {}).values():
        if target not in known:
            options.append(
                {
                    "name": target,
                    "dtype": "source",
                    "required": False,
                    "nullable": True,
                }
            )
            known.add(target)
    return options


def _strip_runtime_metadata(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_runtime_metadata(item)
            for key, item in value.items()
            if not str(key).startswith("_")
        }
    if isinstance(value, list):
        return [_strip_runtime_metadata(item) for item in value]
    return value


def _write_city_config(config_path: Path, config: dict[str, Any]) -> None:
    clean_config = _strip_runtime_metadata(config)
    temporary_path = config_path.with_suffix(".yaml.tmp")
    temporary_path.write_text(
        yaml.safe_dump(clean_config, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    temporary_path.replace(config_path)


def _validate_mapping_draft(config: dict[str, Any]) -> None:
    """Validate structure while keeping unfinished adapters blocked for workflows."""
    candidate = deepcopy(config)
    for adapter in candidate.get("datasets", {}).values():
        adapter.pop("mapping_status", None)
    validate_city_config(candidate)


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


def _parse_monthly_options(raw):
    from urbanriskkit.temporal import MONTHLY_KEYS
    import pandas as pd
    if not isinstance(raw, dict) or set(raw) - set(MONTHLY_KEYS):
        raise ValueError("monthly_options must contain recognized monthly parameters.")
    parsed = {}
    for key, value in raw.items():
        if value in (None, ""):
            continue
        if key in {"monthly_future_window_months", "monthly_test_year"}:
            number = int(value)
            if number <= 0 or float(value) != number:
                raise ValueError(f"{key} must be a positive integer.")
            parsed[key] = number
        else:
            parsed[key] = str(pd.Timestamp(value).date())
    return parsed
