from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from urbanriskkit.pipeline_config import PROJECT_ROOT, get_dataset_names, load_city_config, effective_artifact_paths
from urbanriskkit.validation import validate_city_config, validate_source_config


DEFAULT_CONFIG_ROOT = PROJECT_ROOT / "config" / "cities"
ALL_WORKFLOW_KEYS = (
    "download",
    "intermediate",
    "grid",
    "baseline",
    "supervised",
    "monthly",
    "monthly_evaluation",
    "ablation",
    "forecast",
    "forecast_validation",
    "forecast_refresh",
)


@dataclass(frozen=True)
class ArtifactStatus:
    key: str
    label: str
    state: str
    detail: str
    paths: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def resolve_project_path(path: str | Path, project_root: Path = PROJECT_ROOT) -> Path:
    path = Path(path)
    return path if path.is_absolute() else project_root / path


def list_city_configs(config_root: Path = DEFAULT_CONFIG_ROOT) -> list[Path]:
    if not config_root.exists():
        return []
    return sorted(
        path
        for path in config_root.glob("*/datasets.yaml")
        if not path.parent.name.startswith("_")
    )


def inspect_cities(
    config_root: Path = DEFAULT_CONFIG_ROOT,
    project_root: Path | None = None,
) -> list[dict[str, Any]]:
    cities = []
    for config_path in list_city_configs(config_root):
        try:
            config = load_city_config(config_path)
            validation_error = None
            validate_city_config(config)
        except Exception as exc:
            config = _load_partial_config(config_path)
            validation_error = str(exc)

        slug = str(config.get("city") or config_path.parent.name)
        city_status = inspect_city_config(config_path, project_root=project_root)
        cities.append(
            {
                "slug": slug,
                "display_name": config.get("display_name", slug.replace("_", " ").title()),
                "pipeline_name": config.get("pipeline", {}).get(
                    "display_name",
                    "Spatial event risk",
                ),
                "valid": validation_error is None,
                "validation_error": validation_error,
                "ready_count": sum(
                    item["state"] == "ready" for item in city_status["stages"]
                ),
                "stage_count": len(city_status["stages"]),
                "status_label": _city_status_label(city_status, validation_error),
            }
        )
    return cities


def inspect_city_config(
    config_path: str | Path,
    project_root: Path | None = None,
) -> dict[str, Any]:
    config_path = Path(config_path)
    try:
        config = load_city_config(config_path)
        try:
            validate_source_config(config)
            source_validation_error = None
        except Exception as exc:
            source_validation_error = str(exc)
        validate_city_config(config)
        validation_error = None
    except Exception as exc:
        config = _load_partial_config(config_path)
        validation_error = str(exc)
        if "source_validation_error" not in locals():
            try:
                validate_source_config(config)
                source_validation_error = None
            except Exception as source_exc:
                source_validation_error = str(source_exc)

    project_root = Path(project_root or config.get("_project_root", PROJECT_ROOT))
    city = str(config.get("city") or config_path.parent.name)
    workflow_availability = _workflow_availability(
        config,
        validation_error=validation_error,
        source_validation_error=source_validation_error,
    )
    stages = _apply_workflow_details(
        _build_stage_statuses(config, project_root),
        workflow_availability,
    )
    from urbanriskkit.manifests import apply_manifest_status
    stages = apply_manifest_status(config, stages)
    outputs = discover_artifacts(config, project_root)
    from urbanriskkit.manifests import output_paths
    owners = {str(path.resolve()): stage.state for stage in stages
              for path in output_paths(config, stage.key)}
    ablation_state = next(stage.state for stage in stages if stage.key == "ablation")
    for artifact in outputs:
        state = owners.get(str(Path(artifact["path"]).resolve()))
        if "_monthly_ablation_" in Path(artifact["path"]).name:
            state = ablation_state
        artifact["state"] = "stale" if artifact["exists"] and state == "stale" else "available" if artifact["exists"] else "missing"
    runnable_steps = [
        key for key in ALL_WORKFLOW_KEYS if workflow_availability[key]["available"]
    ]

    return {
        "city": city,
        "display_name": config.get("display_name", city.replace("_", " ").title()),
        "pipeline_name": config.get("pipeline", {}).get(
            "display_name",
            "Spatial event risk",
        ),
        "feature_profile": config.get("pipeline", {}).get(
            "feature_profile",
            "events_and_assets",
        ),
        "config_path": str(config_path.resolve()),
        "valid": validation_error is None,
        "validation_error": validation_error,
        "source_valid": source_validation_error is None,
        "source_validation_error": source_validation_error,
        "runnable_steps": runnable_steps,
        "workflow_availability": workflow_availability,
        "stages": [stage.to_dict() for stage in stages],
        "outputs": outputs,
        "preparation_reports": _preparation_reports(config),
        "monthly_proposal": _monthly_proposal(config),
    }


def _workflow_availability(
    config: dict[str, Any],
    *,
    validation_error: str | None,
    source_validation_error: str | None,
) -> dict[str, dict[str, Any]]:
    pipeline = {**effective_artifact_paths(config), **config.get("pipeline", {})}
    enabled_workflows = set(pipeline.get("enabled_workflows", ALL_WORKFLOW_KEYS))
    missing_by_step = _missing_workflow_requirements(config)
    execution_notes = _workflow_execution_notes(config)
    availability = {}

    for key in ALL_WORKFLOW_KEYS:
        missing = list(missing_by_step.get(key, ()))
        explicitly_enabled = key in enabled_workflows

        if key in {"download", "intermediate"}:
            config_blocker = source_validation_error
        else:
            config_blocker = validation_error

        if config_blocker:
            missing.insert(0, "Fix the city configuration validation errors.")
        if not explicitly_enabled:
            missing.append(f"Add '{key}' to pipeline.enabled_workflows.")

        missing = list(dict.fromkeys(missing))
        available = not missing
        if available:
            reason = "Available for this city."
            summary = "Configured"
        elif not explicitly_enabled and len(missing) == 1:
            reason = "Unavailable because this workflow is not enabled for this city."
            summary = "Disabled by city config"
        elif not explicitly_enabled:
            reason = (
                "Unavailable because this workflow is not enabled and required "
                "inputs or settings are missing."
            )
            summary = f"Disabled; {len(missing)} actions required"
        else:
            reason = "Unavailable because required inputs or settings are missing."
            summary = f"Needs {len(missing)} configuration actions"

        availability[key] = {
            "available": available,
            "enabled_by_config": explicitly_enabled,
            "reason": reason,
            "requirements": missing,
            "summary": summary,
            "execution_note": execution_notes.get(key),
        }

    return availability


def _missing_workflow_requirements(config: dict[str, Any]) -> dict[str, list[str]]:
    pipeline = {**effective_artifact_paths(config), **config.get("pipeline", {})}
    has_weather = bool(config.get("weather", {}).get("daily_summaries"))
    has_auxiliary_events = bool(
        get_dataset_names(config, "auxiliary_events", required=False)
    )

    def missing_keys(keys: tuple[str, ...], message: str) -> list[str]:
        return [] if all(pipeline.get(key) for key in keys) else [message]

    supervised = missing_keys(
        ("supervised_gpkg", "supervised_csv"),
        "Configure pipeline.supervised_gpkg and supervised_csv.",
    )
    if not pipeline.get("supervised_cutoffs") and not pipeline.get(
        "temporal_baseline_backtest"
    ):
        supervised.append(
            "Configure supervised_cutoffs or temporal_baseline_backtest cutoffs."
        )

    # Dates can be proposed after intermediate preparation; execution validates coverage.
    monthly = []
    monthly_evaluation = []

    ablation = list(monthly)
    if not has_weather and not has_auxiliary_events and not get_dataset_names(config, "assets", required=False):
        ablation.append(
            "Configure at least one optional asset, weather or auxiliary-event source "
            "to compare against the base event features."
        )
    ablation += missing_keys(
        ("ablation_output_dir", "ablation_gpkg_dir"),
        "Configure pipeline.ablation_output_dir and ablation_gpkg_dir.",
    )

    return {
        "supervised": supervised,
        "monthly": monthly,
        "monthly_evaluation": monthly_evaluation,
        "ablation": ablation,
    }


def _workflow_execution_notes(config: dict[str, Any]) -> dict[str, str]:
    pipeline = {**effective_artifact_paths(config), **config.get("pipeline", {})}
    asset_datasets = get_dataset_names(config, "assets", required=False)
    auxiliary_datasets = get_dataset_names(
        config, "auxiliary_events", required=False
    )
    has_weather = bool(config.get("weather", {}).get("daily_summaries"))
    has_auxiliary_events = bool(auxiliary_datasets)
    if asset_datasets:
        feature_note = (
            "Runs with event and point-asset features from the configured asset datasets."
        )
    else:
        feature_note = (
            "Runs in event-only mode because no point asset dataset is configured."
        )
    optional_notes = []
    if not has_weather:
        optional_notes.append(
            "Weather features will be omitted because weather.daily_summaries "
            "is not configured."
        )
    if not has_auxiliary_events:
        optional_notes.append(
            "Auxiliary-event features will be omitted because no auxiliary_events "
            "dataset is configured."
        )
    monthly_note = " ".join([feature_note, *optional_notes])
    return {
        "forecast": feature_note + " Forecasts start after the latest observed day. Assets are treated as static; future weather is not required.",
        "supervised": feature_note,
        "monthly": monthly_note,
        "monthly_evaluation": monthly_note,
        "ablation": monthly_note,
    }


def _apply_workflow_details(
    stages: list[ArtifactStatus],
    availability: dict[str, dict[str, Any]],
) -> list[ArtifactStatus]:
    detailed = []
    for stage in stages:
        workflow = availability.get(stage.key)
        if workflow and not workflow["available"] and stage.state != "ready":
            stage = ArtifactStatus(
                key=stage.key,
                label=stage.label,
                state=stage.state,
                detail=workflow["summary"],
                paths=stage.paths,
            )
        detailed.append(stage)
    return detailed


def discover_artifacts(
    config: dict[str, Any],
    project_root: Path | None = None,
) -> list[dict[str, Any]]:
    project_root = Path(project_root or config.get("_project_root", PROJECT_ROOT))
    candidates: dict[Path, str] = {}

    boundary = config.get("boundary", {})
    if boundary.get("local_path"):
        candidates[resolve_project_path(boundary["local_path"], project_root)] = "Boundary"

    for dataset_name, dataset in config.get("datasets", {}).items():
        if dataset.get("local_path"):
            candidates[resolve_project_path(dataset["local_path"], project_root)] = dataset_name

    weather = config.get("weather", {}).get("daily_summaries", {})
    if weather.get("local_path"):
        candidates[resolve_project_path(weather["local_path"], project_root)] = "Weather"

    for key, value in {**effective_artifact_paths(config), **config.get("pipeline", {})}.items():
        if isinstance(value, str) and _looks_like_artifact_path(value):
            candidates[resolve_project_path(value, project_root)] = _humanize(key)

    # Include derived reports even when explicit summaries live outside city scan roots.
    from urbanriskkit.manifests import output_paths
    for step in ("monthly_evaluation", "ablation"):
        for path in output_paths(config, step):
            candidates.setdefault(path, _humanize(path.stem))

    city = str(config.get("city", "city"))
    scan_roots = (
        project_root / "data_raw" / city,
        project_root / "data_intermediate" / city,
        project_root / "data_processed" / city,
        project_root / "outputs" / "reports" / city,
    )
    for root in scan_roots:
        if root.exists():
            for path in root.rglob("*"):
                if path.is_file():
                    candidates.setdefault(path.resolve(), _humanize(path.stem))

    artifacts = []
    for path, label in sorted(candidates.items(), key=lambda item: str(item[0])):
        exists = path.exists()
        artifacts.append(
            {
                "label": label,
                "path": str(path),
                "relative_path": _relative_display(path, project_root),
                "exists": exists,
                "size": _format_size(path.stat().st_size) if exists else None,
                "modified": (
                    path.stat().st_mtime_ns if exists else None
                ),
                "suffix": path.suffix.lower().lstrip("."),
            }
        )
    return artifacts


def validate_managed_paths(
    config: dict[str, Any],
    project_root: Path = PROJECT_ROOT,
) -> None:
    """Reject uploaded configs that write outside the project workspace."""
    raw_paths: list[tuple[str, str]] = []
    boundary = config.get("boundary", {})
    if boundary.get("local_path"):
        raw_paths.append(("boundary.local_path", boundary["local_path"]))

    for name, dataset in config.get("datasets", {}).items():
        if dataset.get("local_path"):
            raw_paths.append((f"datasets.{name}.local_path", dataset["local_path"]))

    weather = config.get("weather", {}).get("daily_summaries", {})
    if weather.get("local_path"):
        raw_paths.append(("weather.daily_summaries.local_path", weather["local_path"]))

    for key, value in config.get("pipeline", {}).items():
        if isinstance(value, str) and _looks_like_artifact_path(value):
            raw_paths.append((f"pipeline.{key}", value))

    root = project_root.resolve()
    for field, raw_path in raw_paths:
        resolved = resolve_project_path(raw_path, project_root).resolve()
        if not resolved.is_relative_to(root):
            raise ValueError(f"{field} must stay inside the project workspace.")


def _build_stage_statuses(
    config: dict[str, Any],
    project_root: Path,
) -> list[ArtifactStatus]:
    pipeline = {**effective_artifact_paths(config), **config.get("pipeline", {})}
    source_paths = _source_paths(config, project_root)
    stages = [
        _paths_status(
            "download",
            "Raw datasets",
            source_paths,
            item_label="configured source files",
            present_locally=True,
        ),
    ]

    intermediate_path = _pipeline_path(
        pipeline,
        "intermediate_gpkg",
        project_root,
    )
    expected_layers = tuple(config.get("datasets", {}).keys())
    stages.append(
        _geopackage_status(
            "intermediate",
            "Intermediate data",
            intermediate_path,
            expected_layers,
        )
    )

    stages.append(
        _geopackage_status(
            "grid",
            "Risk grid",
            _pipeline_path(
                pipeline,
                "processed_gpkg",
                project_root,
            ),
            (pipeline.get("risk_grid_layer", "risk_grid"),),
        )
    )

    stages.extend(
        [
            *[_paths_status(key, label,
                _configured_pipeline_paths(pipeline, keys, project_root), item_label="forecast outputs")
              for key, label, keys in (
                ("forecast_validation", "Forecast validation", ("forecast_validation_csv", "forecast_validation_report")),
                ("forecast_refresh", "Forecast refresh", ("forecast_refresh_report",)),
              )],
            _paths_status(
                "forecast", "Future forecast",
                _configured_pipeline_paths(pipeline,
                    ("forecast_gpkg", "forecast_csv", "forecast_report"), project_root),
                item_label="forecast outputs",
            ),
            _paths_status(
                "baseline",
                "Temporal baseline",
                _configured_pipeline_paths(
                    pipeline,
                    ("temporal_baseline_gpkg", "temporal_baseline_csv"),
                    project_root,
                ),
                item_label="configured outputs",
            ),
            _paths_status(
                "supervised",
                "Supervised table",
                _configured_pipeline_paths(
                    pipeline,
                    ("supervised_gpkg", "supervised_csv"),
                    project_root,
                ),
                item_label="configured outputs",
            ),
            _paths_status(
                "monthly",
                "Monthly feature table",
                _configured_pipeline_paths(
                    pipeline,
                    ("monthly_supervised_gpkg", "monthly_supervised_csv"),
                    project_root,
                ),
                item_label="configured outputs",
            ),
            _paths_status(
                "monthly_evaluation",
                "Monthly evaluation",
                _configured_pipeline_paths(
                    pipeline,
                    (
                        "monthly_temporal_holdout_classification_gpkg",
                        "monthly_temporal_holdout_regression_gpkg",
                        "monthly_temporal_holdout_classification_metrics_csv",
                        "monthly_temporal_holdout_regression_metrics_csv",
                    ),
                    project_root,
                ),
                item_label="configured outputs",
            ),
            _paths_status(
                "ablation",
                "Ablation results",
                _ablation_paths(pipeline, project_root),
                item_label="configured outputs",
            ),
        ]
    )
    return stages


def _source_paths(config: dict[str, Any], project_root: Path) -> tuple[Path, ...]:
    paths = []
    boundary = config.get("boundary", {})
    if boundary.get("local_path"):
        paths.append(resolve_project_path(boundary["local_path"], project_root))
    for dataset in config.get("datasets", {}).values():
        if dataset.get("local_path"):
            paths.append(resolve_project_path(dataset["local_path"], project_root))
    weather = config.get("weather", {}).get("daily_summaries", {})
    if weather.get("local_path"):
        paths.append(resolve_project_path(weather["local_path"], project_root))
    return tuple(paths)


def _paths_status(
    key: str,
    label: str,
    paths: Iterable[Path],
    *,
    item_label: str = "files",
    present_locally: bool = False,
) -> ArtifactStatus:
    paths = tuple(paths)
    existing = sum(path.exists() for path in paths)
    total = len(paths)
    state = "ready" if total and existing == total else "partial" if existing else "missing"
    if not total:
        detail = "No output paths are configured."
    elif existing == total:
        if total == 1:
            singular_label = item_label[:-1] if item_label.endswith("s") else item_label
            location = " is present locally." if present_locally else " is available."
            detail = f"The {singular_label}{location}"
        elif total == 2 and item_label == "configured outputs":
            detail = "Both configured outputs are available."
        else:
            location = " are present locally." if present_locally else " are available."
            detail = f"All {total} {item_label}{location}"
    else:
        location = " present locally" if present_locally else " available"
        detail = f"{existing} of {total} {item_label}{location}."

    return ArtifactStatus(
        key=key,
        label=label,
        state=state,
        detail=detail,
        paths=tuple(str(path) for path in paths),
    )


def _geopackage_status(
    key: str,
    label: str,
    path: Path | None,
    expected_layers: tuple[str, ...],
) -> ArtifactStatus:
    if path is None:
        return ArtifactStatus(
            key,
            label,
            "missing",
            "No output path is configured.",
            (),
        )

    if not path.exists():
        return ArtifactStatus(key, label, "missing", "File not generated", (str(path),))

    layers = _list_gpkg_layers(path)
    if layers is None:
        return ArtifactStatus(key, label, "ready", "File available", (str(path),))

    found = sum(layer in layers for layer in expected_layers)
    total = len(expected_layers)
    state = "ready" if found == total else "partial"
    if not total:
        detail = "The GeoPackage is available."
    elif found == total and total == 1:
        detail = "The configured layer is available."
    elif found == total:
        detail = f"All {total} configured dataset layers are available."
    else:
        detail = f"{found} of {total} configured dataset layers are available."
    return ArtifactStatus(key, label, state, detail, (str(path),))


def _list_gpkg_layers(path: Path) -> set[str] | None:
    try:
        import pyogrio

        return set(pyogrio.list_layers(path)[:, 0].tolist())
    except Exception:
        return None


def _pipeline_path(
    pipeline: dict[str, Any],
    key: str,
    project_root: Path,
) -> Path | None:
    value = pipeline.get(key)
    return resolve_project_path(value, project_root) if value else None


def _configured_pipeline_paths(
    pipeline: dict[str, Any],
    keys: tuple[str, ...],
    project_root: Path,
) -> tuple[Path, ...]:
    return tuple(
        resolve_project_path(pipeline[key], project_root)
        for key in keys
        if pipeline.get(key)
    )


def _ablation_paths(
    pipeline: dict[str, Any],
    project_root: Path,
) -> tuple[Path, ...]:
    output_dir = pipeline.get("ablation_output_dir")
    if not output_dir:
        return ()
    root = resolve_project_path(output_dir, project_root)
    return (
        root / "monthly_ablation_classification_metrics.csv",
        root / "monthly_ablation_regression_metrics.csv",
    )


def _load_partial_config(config_path: Path) -> dict[str, Any]:
    try:
        config = load_city_config(config_path)
        return config if isinstance(config, dict) else {}
    except Exception:
        return {}


def _city_status_label(status: dict[str, Any], validation_error: str | None) -> str:
    if validation_error:
        return "Config incomplete"
    ready = [stage for stage in status["stages"] if stage["state"] == "ready"]
    return ready[-1]["label"] if ready else "Not started"


def _looks_like_artifact_path(value: str) -> bool:
    return Path(value).suffix.lower() in {
        ".csv",
        ".feather",
        ".geojson",
        ".gpkg",
        ".json",
        ".parquet",
        ".shp",
        ".tif",
        ".tiff",
        ".xlsx",
    }


def _humanize(value: str) -> str:
    return value.replace("_", " ").strip().title()


def _relative_display(path: Path, project_root: Path) -> str:
    try:
        return str(path.resolve().relative_to(project_root.resolve()))
    except ValueError:
        return str(path)


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _preparation_reports(config):
    import json
    root = Path(config.get("_project_root", PROJECT_ROOT)) / "outputs" / "reports" / config.get("city", "city") / "preparation"
    reports = []
    for path in sorted(root.glob("*.json")):
        try:
            reports.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return reports


def _monthly_proposal(config):
    from urbanriskkit.temporal import MONTHLY_KEYS, resolve_monthly_parameters
    pipeline = config.get("pipeline", {})
    configured = {k:v for k,v in pipeline.items() if k in MONTHLY_KEYS}
    names = set(get_dataset_names(config, "events", required=False))
    dates = []
    for report in _preparation_reports(config):
        if report.get("dataset") in names and report.get("status") == "complete":
            period = report.get("effective_date_range", {})
            dates.extend([period.get("start"), period.get("end")])
    if not dates:
        return {"parameters":configured, "note":"Prepare intermediate data to propose dates from observed coverage."}
    try:
        parameters, _, _ = resolve_monthly_parameters(dates, pipeline)
        return {"parameters":parameters, "note":"Proposed from observed normalized coverage. Review completeness warnings and adjust before running."}
    except ValueError as exc:
        return {"parameters":configured, "note":str(exc)}
