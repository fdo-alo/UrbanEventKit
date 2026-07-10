from __future__ import annotations

import geopandas as gpd
import pandas as pd


def apply_column_map(
    df: pd.DataFrame | gpd.GeoDataFrame,
    column_map: dict[str, str] | None,
    strict: bool = True,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """
    Rename source columns to UrbanRiskKit schema columns.
    """
    if not column_map:
        return df

    missing_source_columns = [
        source for source in column_map.keys()
        if source not in df.columns
    ]

    if strict and missing_source_columns:
        raise ValueError(
            "Column map contains source columns that are not present in the dataset: "
            f"{missing_source_columns}"
        )

    existing_map = {
        source: target
        for source, target in column_map.items()
        if source in df.columns
    }

    return df.rename(columns=existing_map)


def add_source_metadata(
    df: pd.DataFrame | gpd.GeoDataFrame,
    source_city: str,
    source_dataset: str,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """
    Add source metadata required by UrbanRiskKit schemas.
    """
    df = df.copy()
    df["source_city"] = source_city
    df["source_dataset"] = source_dataset
    return df


def normalize_dates(
    df: pd.DataFrame | gpd.GeoDataFrame,
    date_columns: list[str],
) -> pd.DataFrame | gpd.GeoDataFrame:
    """
    Convert configured date columns to pandas datetime.
    """
    df = df.copy()

    for column in date_columns:
        if column in df.columns:
            df[column] = pd.to_datetime(df[column], errors="coerce")

    return df


def normalize_dataset(
    gdf: gpd.GeoDataFrame,
    dataset_config: dict,
) -> gpd.GeoDataFrame:
    """
    Normalize a loaded dataset to the UrbanRiskKit internal schema.
    """
    gdf = gdf.copy()

    gdf = apply_column_map(
        gdf,
        dataset_config.get("column_map"),
    )

    gdf = add_source_metadata(
        gdf,
        source_city=dataset_config["source_city"],
        source_dataset=dataset_config["source_dataset"],
    )

    date_columns = dataset_config.get("date_columns", [])
    gdf = normalize_dates(gdf, date_columns)

    return gdf