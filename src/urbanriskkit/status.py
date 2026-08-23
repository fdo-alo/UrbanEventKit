from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from urbanriskkit.pipeline_config import load_city_config
from urbanriskkit.validation import validate_city_config, validate_source_config


PROJECT_ROOT = Path(__file__).resolve().parents[2]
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
    project_root: Path = PROJECT_ROOT,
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
                    "Drainage risk",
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
    project_root: Path = PROJECT_ROOT,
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

    city = str(config.get("city") or config_path.parent.name)
    stages = _build_stage_statuses(config, project_root)
    outputs = discover_artifacts(config, project_root)
    configured_workflows = config.get("pipeline", {}).get(
        "enabled_workflows",
        ALL_WORKFLOW_KEYS,
    )
    runnable_steps = list(configured_workflows) if validation_error is None else [
        key
        for key in ("download", "intermediate")
        if source_validation_error is None
    ]

    return {
        "city": city,
        "display_name": config.get("display_name", city.replace("_", " ").title()),
        "pipeline_name": config.get("pipeline", {}).get(
            "display_name",
            "Drainage risk",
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
        "stages": [stage.to_dict() for stage in stages],
        "outputs": outputs,
    }


def discover_artifacts(
    config: dict[str, Any],
    project_root: Path = PROJECT_ROOT,
) -> list[dict[str, Any]]:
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

    for key, value in config.get("pipeline", {}).items():
        if isinstance(value, str) and _looks_like_artifact_path(value):
            candidates[resolve_project_path(value, project_root)] = _humanize(key)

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
    pipeline = config.get("pipeline", {})
    source_paths = _source_paths(config, project_root)
    stages = [
        _paths_status("download", "Raw datasets", source_paths),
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
            _paths_status(
                "baseline",
                "Temporal baseline",
                _configured_pipeline_paths(
                    pipeline,
                    ("temporal_baseline_gpkg", "temporal_baseline_csv"),
                    project_root,
                ),
            ),
            _paths_status(
                "supervised",
                "Supervised table",
                _configured_pipeline_paths(
                    pipeline,
                    ("supervised_gpkg", "supervised_csv"),
                    project_root,
                ),
            ),
            _paths_status(
                "monthly",
                "Monthly feature table",
                _configured_pipeline_paths(
                    pipeline,
                    ("monthly_supervised_gpkg", "monthly_supervised_csv"),
                    project_root,
                ),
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
            ),
            _paths_status(
                "ablation",
                "Ablation results",
                _ablation_paths(pipeline, project_root),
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


def _paths_status(key: str, label: str, paths: Iterable[Path]) -> ArtifactStatus:
    paths = tuple(paths)
    existing = sum(path.exists() for path in paths)
    total = len(paths)
    state = "ready" if total and existing == total else "partial" if existing else "missing"
    return ArtifactStatus(
        key=key,
        label=label,
        state=state,
        detail=f"{existing} of {total} files" if total else "Not configured",
        paths=tuple(str(path) for path in paths),
    )


def _geopackage_status(
    key: str,
    label: str,
    path: Path | None,
    expected_layers: tuple[str, ...],
) -> ArtifactStatus:
    if path is None:
        return ArtifactStatus(key, label, "missing", "Not configured", ())

    if not path.exists():
        return ArtifactStatus(key, label, "missing", "File not generated", (str(path),))

    layers = _list_gpkg_layers(path)
    if layers is None:
        return ArtifactStatus(key, label, "ready", "File available", (str(path),))

    found = sum(layer in layers for layer in expected_layers)
    total = len(expected_layers)
    state = "ready" if found == total else "partial"
    detail = f"{found} of {total} layers" if total else "File available"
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
