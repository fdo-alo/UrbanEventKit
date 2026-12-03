from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


def discover_project_root() -> Path:
    """Use the configured workspace, current directory, or source checkout."""
    import os
    if os.environ.get("URBANEVENTKIT_PROJECT_ROOT"):
        return Path(os.environ["URBANEVENTKIT_PROJECT_ROOT"]).resolve()
    current = Path.cwd()
    if (current / "config" / "cities").is_dir():
        return current
    source_root = Path(__file__).resolve().parents[1]
    checkout = source_root.parent
    if (
        source_root.name == "src"
        and (checkout / "pyproject.toml").is_file()
        and (checkout / "config").is_dir()
    ):
        return checkout
    return current


PROJECT_ROOT = discover_project_root()
DEFAULT_CONFIG_ROOT = PROJECT_ROOT / "config" / "cities"

PIPELINE_ROLE_KEYS = {
    "events": ("event_dataset", "events_dataset"),
    "assets": ("asset_dataset", "assets_dataset"),
    "auxiliary_events": ("auxiliary_event_dataset", "auxiliary_events_dataset"),
}


def load_city_config(config_path: str | Path) -> dict[str, Any]:
    """Load a city YAML and resolve its workspace from the file location."""
    config_path = Path(config_path).resolve()

    with config_path.open("r", encoding="utf-8") as file:
        config = yaml.safe_load(file)

    if not isinstance(config, dict):
        raise ValueError(f"City config must contain a YAML mapping: {config_path}")

    project_root = _infer_project_root(config_path)
    config["_config_path"] = str(config_path)
    config["_project_root"] = str(project_root)
    datasets = config.get("datasets", {})
    dataset_values = datasets.values() if isinstance(datasets, dict) else []
    weather = config.get("weather", {})
    weather_dataset = (
        weather.get("daily_summaries") if isinstance(weather, dict) else None
    )
    for dataset_config in [
        config.get("boundary"),
        *dataset_values,
        weather_dataset,
    ]:
        if isinstance(dataset_config, dict):
            dataset_config["_project_root"] = str(project_root)
    return config


def _infer_project_root(config_path: Path) -> Path:
    """Infer the root used by project-relative paths in a city YAML."""
    for parent in config_path.parents:
        if parent.name == "config":
            return parent.parent
    return config_path.parent


def get_city_config_path(
    city_slug: str,
    config_root: str | Path = DEFAULT_CONFIG_ROOT,
) -> Path:
    """
    Resolve the standard YAML path for a city slug.
    """
    return Path(config_root) / city_slug / "datasets.yaml"


def get_pipeline_config(config: dict[str, Any]) -> dict[str, Any]:
    """
    Return the pipeline section of a city config.
    """
    return config.get("pipeline", {})


def get_dataset_name(
    config: dict[str, Any],
    role: str,
    *,
    required: bool = True,
) -> str | None:
    """
    Resolve a canonical pipeline role to a configured dataset/layer name.

    Roles let the pipeline ask for "events" or "assets" while each city YAML
    decides which concrete dataset provides that role.
    """
    dataset_names = get_dataset_names(config, role, required=required)
    if not dataset_names:
        return None
    if len(dataset_names) != 1:
        raise ValueError(
            f"Dataset role '{role}' contains multiple datasets. "
            "Use get_dataset_names() for composed roles."
        )
    return dataset_names[0]


def get_dataset_names(
    config: dict[str, Any],
    role: str,
    *,
    required: bool = True,
) -> list[str]:
    """Resolve a role to one or more compatible dataset layer names."""
    pipeline_config = get_pipeline_config(config)
    dataset_roles = {
        **config.get("dataset_roles", {}),
        **pipeline_config.get("dataset_roles", {}),
    }
    role_is_explicit = role in dataset_roles
    role_value = dataset_roles.get(role)

    if role_value is None and not role_is_explicit:
        for key in PIPELINE_ROLE_KEYS.get(role, ()):
            if key in pipeline_config:
                role_value = pipeline_config[key]
                break

    if role_value is None:
        if required:
            detail = "explicitly disabled" if role_is_explicit else "missing"
            raise ValueError(f"Dataset role '{role}' is {detail}.")
        return []

    if isinstance(role_value, str):
        dataset_names = [role_value]
    elif isinstance(role_value, list):
        dataset_names = role_value
    elif isinstance(role_value, dict):
        operation = role_value.get("operation", "concat")
        if operation != "concat":
            raise ValueError(
                f"Dataset role '{role}' uses unsupported operation '{operation}'."
            )
        dataset_names = role_value.get("datasets", [])
    else:
        raise ValueError(
            f"Dataset role '{role}' must be a dataset name, list, mapping, or null."
        )

    if not dataset_names or not all(isinstance(name, str) and name for name in dataset_names):
        raise ValueError(f"Dataset role '{role}' must contain dataset names.")
    if len(dataset_names) != len(set(dataset_names)):
        raise ValueError(f"Dataset role '{role}' contains duplicate dataset names.")

    datasets = config.get("datasets", {})
    missing = [name for name in dataset_names if name not in datasets]
    if missing:
        raise ValueError(
            f"Dataset role '{role}' points to missing datasets: {missing}."
        )
    return dataset_names


ARTIFACT_DEFAULTS = {
    "forecast_validation_csv": "outputs/reports/{city}/forecast_validation.csv",
    "forecast_validation_report": "outputs/reports/{city}/forecast_validation.json",
    "forecast_refresh_report": "outputs/reports/{city}/forecast_refresh.json",
    "forecast_gpkg": "data_processed/{city}/forecast.gpkg",
    "forecast_csv": "outputs/reports/{city}/forecast.csv",
    "forecast_report": "outputs/reports/{city}/forecast.json",
    "intermediate_gpkg": "data_intermediate/{city}/intermediate.gpkg",
    "processed_gpkg": "data_processed/{city}/event_grid.gpkg",
    "temporal_baseline_gpkg": "data_processed/{city}/temporal_baseline.gpkg",
    "temporal_baseline_csv": "outputs/reports/{city}/temporal_baseline_evaluation.csv",
    "supervised_gpkg": "data_processed/{city}/supervised_grid_table.gpkg",
    "supervised_csv": "outputs/reports/{city}/supervised_grid_table.csv",
    "monthly_supervised_gpkg": "data_processed/{city}/monthly_supervised_grid_table.gpkg",
    "monthly_supervised_csv": "outputs/reports/{city}/monthly_supervised_grid_table.csv",
    "ablation_output_dir": "outputs/reports/{city}",
    "ablation_gpkg_dir": "data_processed/{city}",
}
for _kind in ("classification", "regression"):
    ARTIFACT_DEFAULTS[f"monthly_temporal_holdout_{_kind}_gpkg"] = (
        "data_processed/{city}/monthly_temporal_holdout_" + _kind + ".gpkg"
    )
    ARTIFACT_DEFAULTS[f"monthly_temporal_holdout_{_kind}_metrics_csv"] = (
        "outputs/reports/{city}/monthly_temporal_holdout_" + _kind + "_metrics.csv"
    )


def effective_artifact_paths(config):
    return {key: str(get_pipeline_path(config, key)) for key in ARTIFACT_DEFAULTS}


def get_pipeline_path(
    config: dict[str, Any],
    key: str,
    default: str | Path | None = None,
) -> Path:
    """
    Resolve a path from pipeline config with a fallback.
    """
    fallback = ARTIFACT_DEFAULTS.get(key)
    if fallback is not None:
        fallback = fallback.format(city=config.get("city", "city"))
    value = get_pipeline_config(config).get(key, fallback if fallback is not None else default)
    if value is None:
        raise ValueError(f"No artifact path configured for {key}.")
    path = Path(value)
    if path.is_absolute():
        return path
    return Path(config.get("_project_root", PROJECT_ROOT)) / path


def get_pipeline_layer(
    config: dict[str, Any],
    key: str,
    default: str,
) -> str:
    """
    Resolve a GeoPackage layer name from pipeline config with a fallback.
    """
    return str(get_pipeline_config(config).get(key, default))


def metrics_by_cutoff_path(summary_path: str | Path) -> Path:
    path = Path(summary_path)
    return path.with_name(path.stem + "_by_cutoff.csv")
