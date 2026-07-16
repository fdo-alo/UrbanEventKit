from __future__ import annotations

import geopandas as gpd
import pandas as pd


REQUIRED_COLUMNS = {
    "asset_points": [
        "asset_id",
        "asset_type",
        "geometry",
        "source_city",
        "source_dataset",
    ],
    "risk_events": [
        "event_id",
        "event_date",
        "event_type",
        "geometry",
        "source_city",
        "source_dataset",
    ],
    "auxiliary_events": [
        "event_id",
        "event_date",
        "event_type",
        "geometry",
        "source_city",
        "source_dataset",
    ],
}

EXPECTED_ROLE_SCHEMAS = {
    "events": "risk_events",
    "assets": "asset_points",
    "auxiliary_events": "auxiliary_events",
}


def validate_required_columns(
    df: pd.DataFrame | gpd.GeoDataFrame,
    schema_name: str,
) -> None:
    """
    Validate that a dataset contains the required columns for a given UrbanRiskKit schema.
    """
    if schema_name not in REQUIRED_COLUMNS:
        raise ValueError(f"Unknown schema: {schema_name}")

    required = REQUIRED_COLUMNS[schema_name]
    missing = [column for column in required if column not in df.columns]

    if missing:
        raise ValueError(
            f"Dataset does not match schema '{schema_name}'. "
            f"Missing columns: {missing}"
        )


def validate_geometry(gdf: gpd.GeoDataFrame) -> None:
    """
    Validate that a GeoDataFrame has a geometry column, CRS, and non-empty geometries.
    """
    if not isinstance(gdf, gpd.GeoDataFrame):
        raise TypeError("Expected a GeoDataFrame.")

    if gdf.geometry.name not in gdf.columns:
        raise ValueError("GeoDataFrame does not have a valid geometry column.")

    if gdf.crs is None:
        raise ValueError("GeoDataFrame is missing CRS information.")

    empty_count = gdf.geometry.is_empty.sum()
    null_count = gdf.geometry.isna().sum()

    if empty_count > 0 or null_count > 0:
        raise ValueError(
            f"Invalid geometries found. Empty: {empty_count}, Null: {null_count}"
        )


def validate_dataset(
    gdf: gpd.GeoDataFrame,
    schema_name: str,
) -> None:
    """
    Run basic dataset validation for a normalized geospatial dataset.
    """
    validate_required_columns(gdf, schema_name)
    validate_geometry(gdf)


def validate_dataset_roles(config: dict) -> None:
    """
    Validate that configured pipeline roles point to datasets with compatible schemas.
    """
    from urbanriskkit.pipeline_config import get_dataset_name

    for role, expected_schema in EXPECTED_ROLE_SCHEMAS.items():
        dataset_name = get_dataset_name(
            config,
            role,
            required=role != "auxiliary_events",
        )

        if dataset_name is None:
            continue

        dataset_config = config["datasets"][dataset_name]
        actual_schema = dataset_config.get("schema")

        if actual_schema != expected_schema:
            raise ValueError(
                f"Dataset role '{role}' points to '{dataset_name}', "
                f"which uses schema '{actual_schema}'. "
                f"Expected schema '{expected_schema}'."
            )


def validate_city_config(config: dict) -> None:
    """
    Validate city-level config required by the reusable pipeline.
    """
    required_top_level_keys = [
        "city",
        "default_crs",
        "analysis_crs",
        "boundary",
        "datasets",
        "pipeline",
    ]

    missing_keys = [
        key for key in required_top_level_keys
        if key not in config
    ]

    if missing_keys:
        raise ValueError(f"City config is missing required keys: {missing_keys}")

    validate_dataset_roles(config)
