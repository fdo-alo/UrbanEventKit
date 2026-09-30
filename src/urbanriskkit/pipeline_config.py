from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_ROOT = PROJECT_ROOT / "config" / "cities"

PIPELINE_ROLE_KEYS = {
    "events": ("event_dataset", "events_dataset"),
    "assets": ("asset_dataset", "assets_dataset"),
    "auxiliary_events": ("auxiliary_event_dataset", "auxiliary_events_dataset"),
}


def load_city_config(config_path: str | Path) -> dict[str, Any]:
    """
    Load a city datasets configuration file.
    """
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


def get_pipeline_path(
    config: dict[str, Any],
    key: str,
    default: str | Path,
) -> Path:
    """
    Resolve a path from pipeline config with a fallback.
    """
    value = get_pipeline_config(config).get(key, default)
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
