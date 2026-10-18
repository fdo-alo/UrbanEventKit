from __future__ import annotations

import geopandas as gpd
from shapely.geometry import box


def filter_by_bounds(
    gdf: gpd.GeoDataFrame,
    bounds: dict[str, float],
    bounds_crs: str | None = None,
) -> gpd.GeoDataFrame:
    """
    Keep only geometries inside the configured bounding box.

    Bounds are transformed from bounds_crs when it differs from the data CRS.
    """
    bbox = gpd.GeoSeries([box(
        bounds["minx"],
        bounds["miny"],
        bounds["maxx"],
        bounds["maxy"],
    )], crs=bounds_crs or gdf.crs)

    if gdf.crs is None:
        raise ValueError("GeoDataFrame must have a CRS before filtering by bounds.")
    if bbox.crs != gdf.crs:
        bbox = bbox.to_crs(gdf.crs)

    return gdf.loc[gdf.geometry.intersects(bbox.iloc[0])].copy()


def ensure_crs(
    gdf: gpd.GeoDataFrame,
    source_crs: str,
) -> gpd.GeoDataFrame:
    """
    Ensure a GeoDataFrame has a CRS. If missing, assign the provided source CRS.
    """
    gdf = gdf.copy()

    if gdf.crs is None:
        gdf = gdf.set_crs(source_crs)

    return gdf


def reproject_to_analysis_crs(
    gdf: gpd.GeoDataFrame,
    analysis_crs: str,
) -> gpd.GeoDataFrame:
    """
    Reproject a GeoDataFrame to the configured analysis CRS.
    """
    return gdf.to_crs(analysis_crs)


def remove_invalid_geometries(
    gdf: gpd.GeoDataFrame,
) -> gpd.GeoDataFrame:
    """
    Remove rows with null or empty geometries.
    """
    gdf = gdf.copy()

    valid_mask = (
        gdf.geometry.notna()
        & ~gdf.geometry.is_empty
        & gdf.geometry.is_valid
    )

    return gdf.loc[valid_mask].copy()


def prepare_geodataframe(
    gdf: gpd.GeoDataFrame,
    source_crs: str,
    analysis_crs: str,
    bounds: dict[str, float] | None = None,
    bounds_crs: str | None = None,
) -> gpd.GeoDataFrame:
    """
    Prepare a GeoDataFrame for spatial analysis.
    """
    gdf = ensure_crs(gdf, source_crs)
    gdf = remove_invalid_geometries(gdf)

    if bounds is not None:
        gdf = filter_by_bounds(gdf, bounds, bounds_crs=bounds_crs)

    gdf = reproject_to_analysis_crs(gdf, analysis_crs)

    return gdf
