from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


DEFAULT_CONFIG_ROOT = Path("config/cities")

DEFAULT_DATASET_ROLES = {
    "events": "sewer_311_events",
    "assets": "stormwater_assets",
    "auxiliary_events": "trash_311_events",
}

PIPELINE_ROLE_KEYS = {
    "events": ("event_dataset", "events_dataset"),
    "assets": ("asset_dataset", "assets_dataset"),
    "auxiliary_events": ("auxiliary_event_dataset", "auxiliary_events_dataset"),
}


def load_city_config(config_path: str | Path) -> dict[str, Any]:
    """
    Load a city datasets configuration file.
    """
    config_path = Path(config_path)

    with config_path.open("r", encoding="utf-8") as file:
        return yaml.safe_load(file)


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
    pipeline_config = get_pipeline_config(config)

    dataset_roles = {
        **config.get("dataset_roles", {}),
        **pipeline_config.get("dataset_roles", {}),
    }

    role_is_explicit = role in dataset_roles
    dataset_name = dataset_roles.get(role)

    if role_is_explicit and dataset_name is None:
        if required:
            raise ValueError(f"Dataset role '{role}' is explicitly disabled.")
        return None

    if dataset_name is None:
        for key in PIPELINE_ROLE_KEYS.get(role, ()):
            if key in pipeline_config:
                dataset_name = pipeline_config[key]
                break

    if dataset_name is None and not role_is_explicit:
        dataset_name = DEFAULT_DATASET_ROLES.get(role)

    if dataset_name is None:
        if required:
            raise ValueError(f"Missing dataset role: {role}")
        return None

    datasets = config.get("datasets", {})

    if dataset_name not in datasets:
        if required:
            raise ValueError(
                f"Dataset role '{role}' points to missing dataset '{dataset_name}'."
            )
        return None

    return dataset_name


def get_pipeline_path(
    config: dict[str, Any],
    key: str,
    default: str | Path,
) -> Path:
    """
    Resolve a path from pipeline config with a fallback.
    """
    return Path(get_pipeline_config(config).get(key, default))


def get_pipeline_layer(
    config: dict[str, Any],
    key: str,
    default: str,
) -> str:
    """
    Resolve a GeoPackage layer name from pipeline config with a fallback.
    """
    return str(get_pipeline_config(config).get(key, default))
