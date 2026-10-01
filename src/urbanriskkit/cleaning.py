from __future__ import annotations

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from urbanriskkit.schemas import load_schema


def apply_row_filters(
    df: pd.DataFrame | gpd.GeoDataFrame,
    row_filters: list[dict] | None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Keep rows matching configured source-column values."""
    if not row_filters:
        return df

    result = df.copy()
    for row_filter in row_filters:
        column = row_filter["column"]
        if column not in result.columns:
            raise ValueError(f"Row filter references missing column: {column}")

        if "equals" in row_filter:
            result = result.loc[result[column] == row_filter["equals"]]
        elif "in" in row_filter:
            result = result.loc[result[column].isin(row_filter["in"])]
        else:
            raise ValueError(
                f"Row filter for '{column}' requires 'equals' or 'in'."
            )

    return result.copy()


def apply_row_cleanup(
    df: pd.DataFrame | gpd.GeoDataFrame,
    *,
    drop_missing: list[str] | None = None,
    drop_duplicates: list[str] | None = None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Remove unusable or duplicate rows using canonical column names."""
    result = df.copy()
    for columns, label in (
        (drop_missing, "drop_missing"),
        (drop_duplicates, "drop_duplicates"),
    ):
        if not columns:
            continue
        missing = [column for column in columns if column not in result.columns]
        if missing:
            raise ValueError(f"{label} references missing columns: {missing}")

    if drop_missing:
        result = result.dropna(subset=drop_missing)
    if drop_duplicates:
        result = result.drop_duplicates(subset=drop_duplicates)
    return result.copy()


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


def apply_value_map(
    df: pd.DataFrame | gpd.GeoDataFrame,
    value_map: dict[str, dict] | None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Map source category values after columns have canonical names."""
    if not value_map:
        return df

    df = df.copy()

    for column, mapping in value_map.items():
        if column not in df.columns:
            raise ValueError(f"Value map references missing column: {column}")
        df[column] = df[column].replace(mapping)

    return df


def add_constant_columns(
    df: pd.DataFrame | gpd.GeoDataFrame,
    constants: dict[str, object] | None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Add canonical metadata values declared by a dataset adapter."""
    if not constants:
        return df
    result = df.copy()
    for column, value in constants.items():
        result[column] = value
    return result


def apply_numeric_normalizations(
    df: pd.DataFrame | gpd.GeoDataFrame,
    normalizations: dict[str, dict] | None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Create reproducible normalized numeric columns from canonical values."""
    if not normalizations:
        return df
    result = df.copy()
    for source_column, settings in normalizations.items():
        if source_column not in result.columns:
            raise ValueError(
                f"Numeric normalization references missing column: {source_column}"
            )
        method = settings.get("method", "min_max")
        output_column = settings.get(
            "output_column", f"{source_column}_normalized"
        )
        values = pd.to_numeric(result[source_column], errors="coerce")
        if method == "min_max":
            minimum = values.min()
            maximum = values.max()
        elif method == "fixed_range":
            minimum = float(settings["minimum"])
            maximum = float(settings["maximum"])
        else:
            raise ValueError(f"Unsupported numeric normalization method: {method}")
        if pd.isna(minimum) or pd.isna(maximum) or maximum <= minimum:
            result[output_column] = 0.0
        else:
            result[output_column] = ((values - minimum) / (maximum - minimum)).clip(0, 1)
    return result


def build_geometry(
    df: pd.DataFrame | gpd.GeoDataFrame,
    geometry_config: dict,
) -> gpd.GeoDataFrame:
    """Create or select geometry using the configured strategy."""
    strategy = geometry_config.get("type", "existing_geometry")
    crs = geometry_config.get("crs")

    if strategy == "existing_geometry":
        if not isinstance(df, gpd.GeoDataFrame) or "geometry" not in df.columns:
            raise ValueError(
                "Geometry strategy 'existing_geometry' requires a geospatial dataset."
            )
        result = df.copy()
        if result.crs is None and crs is not None:
            result = result.set_crs(crs)
        return result

    if strategy == "coordinate_columns":
        longitude_column = geometry_config["longitude_column"]
        latitude_column = geometry_config["latitude_column"]
        missing = [
            column
            for column in (longitude_column, latitude_column)
            if column not in df.columns
        ]
        if missing:
            raise ValueError(f"Geometry coordinate columns are missing: {missing}")

        longitude = pd.to_numeric(df[longitude_column], errors="coerce")
        latitude = pd.to_numeric(df[latitude_column], errors="coerce")
        geometries = [
            Point(x, y) if pd.notna(x) and pd.notna(y) else None
            for x, y in zip(longitude, latitude)
        ]
        return gpd.GeoDataFrame(df.copy(), geometry=geometries, crs=crs)

    raise ValueError(f"Unsupported geometry strategy: {strategy}")


def coerce_schema_types(
    df: pd.DataFrame | gpd.GeoDataFrame,
    schema_name: str,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Coerce configured canonical columns according to their data schema."""
    df = df.copy()
    columns = load_schema(schema_name).get("columns", {})

    for column, rules in columns.items():
        if column not in df.columns or not rules.get("coerce", False):
            continue

        dtype = rules.get("dtype")
        if dtype == "string":
            df[column] = df[column].astype("string")
        elif dtype == "datetime":
            df[column] = pd.to_datetime(df[column], errors="coerce")
        elif dtype in {"integer", "number"}:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    return df


def normalize_dataset(
    gdf: pd.DataFrame | gpd.GeoDataFrame,
    dataset_config: dict,
) -> gpd.GeoDataFrame:
    """
    Normalize a loaded dataset to the UrbanRiskKit internal schema.
    """
    gdf = gdf.copy()

    gdf = apply_row_filters(gdf, dataset_config.get("row_filters"))

    gdf = apply_column_map(
        gdf,
        dataset_config.get("column_map"),
    )

    gdf = apply_row_cleanup(
        gdf,
        drop_missing=dataset_config.get("drop_missing"),
        drop_duplicates=dataset_config.get("drop_duplicates"),
    )

    gdf = apply_value_map(gdf, dataset_config.get("value_map"))

    gdf = add_constant_columns(gdf, dataset_config.get("constant_columns"))

    gdf = add_source_metadata(
        gdf,
        source_city=dataset_config["source_city"],
        source_dataset=dataset_config["source_dataset"],
    )

    date_columns = dataset_config.get("date_columns", [])
    gdf = normalize_dates(gdf, date_columns)

    gdf = build_geometry(gdf, dataset_config["geometry"])
    gdf = coerce_schema_types(gdf, dataset_config["schema"])
    gdf = apply_numeric_normalizations(
        gdf,
        dataset_config.get("numeric_normalizations"),
    )

    return gdf
