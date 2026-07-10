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