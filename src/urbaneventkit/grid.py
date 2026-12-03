from __future__ import annotations

import math

import geopandas as gpd
import numpy as np
from shapely.geometry import Point, box


def create_grid_from_bounds(
    bounds: dict[str, float],
    source_crs: str,
    analysis_crs: str,
    cell_size: float,
) -> gpd.GeoDataFrame:
    """
    Create a square grid from configured bounds.

    The input bounds are expected in source_crs. The grid is generated in
    analysis_crs, so cell_size uses the units of analysis_crs.
    """
    corner_points = gpd.GeoSeries(
        [
            Point(bounds["minx"], bounds["miny"]),
            Point(bounds["maxx"], bounds["miny"]),
            Point(bounds["maxx"], bounds["maxy"]),
            Point(bounds["minx"], bounds["maxy"]),
        ],
        crs=source_crs,
    ).to_crs(analysis_crs)

    minx, miny, maxx, maxy = corner_points.total_bounds

    rows = math.ceil((maxy - miny) / cell_size)
    cols = math.ceil((maxx - minx) / cell_size)

    cells = []

    for row in range(rows):
        for col in range(cols):
            x1 = minx + col * cell_size
            y1 = miny + row * cell_size
            x2 = x1 + cell_size
            y2 = y1 + cell_size

            cells.append(
                {
                    "grid_id": f"cell_{row}_{col}",
                    "row": row,
                    "col": col,
                    "geometry": box(x1, y1, x2, y2),
                }
            )

    grid = gpd.GeoDataFrame(cells, crs=analysis_crs)

    return grid


def count_points_in_grid(
    grid: gpd.GeoDataFrame,
    points: gpd.GeoDataFrame,
    count_column: str,
) -> gpd.GeoDataFrame:
    """
    Count point geometries inside each grid cell.
    """
    grid = grid.copy()

    if grid.empty:
        raise ValueError("Grid must not be empty before counting points.")

    if grid.crs is None:
        raise ValueError("Grid must have a CRS before counting points.")

    grid_crs = grid.crs.to_wkt()

    if points.empty:
        grid[count_column] = 0
        return grid

    if points.crs is None:
        raise ValueError("Points must have a CRS before counting points.")

    if points.crs != grid.crs:
        points = points.to_crs(grid_crs)

    joined = gpd.sjoin(
        points[["geometry"]],
        grid[["grid_id", "geometry"]],
        how="left",
        predicate="within",
    )

    counts = (
        joined.groupby("grid_id")
        .size()
        .rename(count_column)
        .reset_index()
    )

    grid = grid.merge(counts, on="grid_id", how="left")
    grid[count_column] = grid[count_column].fillna(0).astype(int)

    return grid


def build_event_grid(
    events: gpd.GeoDataFrame,
    assets: gpd.GeoDataFrame | None,
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cell_size: float = 500,
) -> gpd.GeoDataFrame:
    """
    Build a event grid using event counts and optional asset counts.
    """
    grid = create_grid_from_boundary(
        boundary=boundary,
        analysis_crs=analysis_crs,
        cell_size=cell_size,
        keep_intersecting=True,
    )

    grid = count_points_in_grid(
        grid,
        events,
        count_column="event_count",
    )

    if assets is not None:
        grid = count_points_in_grid(
            grid,
            assets,
            count_column="asset_count",
        )

        grid["event_per_asset"] = np.where(
            grid["asset_count"] > 0,
            grid["event_count"] / grid["asset_count"],
            0.0,
        )

        grid["event_per_asset"] = grid["event_per_asset"].astype(float)

    return grid

def create_grid_from_projected_bounds(
    minx: float,
    miny: float,
    maxx: float,
    maxy: float,
    crs: str,
    cell_size: float,
) -> gpd.GeoDataFrame:
    """
    Create a square grid from projected bounds.

    Cell size uses the CRS units.
    """
    rows = math.ceil((maxy - miny) / cell_size)
    cols = math.ceil((maxx - minx) / cell_size)

    cells = []

    for row in range(rows):
        for col in range(cols):
            x1 = minx + col * cell_size
            y1 = miny + row * cell_size
            x2 = x1 + cell_size
            y2 = y1 + cell_size

            cells.append(
                {
                    "grid_id": f"cell_{row}_{col}",
                    "row": row,
                    "col": col,
                    "geometry": box(x1, y1, x2, y2),
                }
            )

    return gpd.GeoDataFrame(cells, crs=crs)


def create_grid_from_boundary(
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cell_size: float,
    keep_intersecting: bool = True,
) -> gpd.GeoDataFrame:
    """
    Create a square grid from a city boundary.

    The grid is generated from the projected boundary extent. By default,
    only cells intersecting the boundary are kept.
    """
    if boundary.empty:
        raise ValueError("Boundary must not be empty.")

    boundary = boundary.to_crs(analysis_crs)

    minx, miny, maxx, maxy = boundary.total_bounds

    grid = create_grid_from_projected_bounds(
        minx=minx,
        miny=miny,
        maxx=maxx,
        maxy=maxy,
        crs=analysis_crs,
        cell_size=cell_size,
    )

    if keep_intersecting:
        boundary_union = boundary.geometry.union_all()
        grid = grid.loc[grid.geometry.intersects(boundary_union)].copy()
        covered_area = grid.geometry.intersection(boundary_union).area
        grid["city_coverage_fraction"] = (
            covered_area / grid.geometry.area
        ).clip(lower=0.0, upper=1.0)
        grid["effective_area_raw"] = covered_area

    return grid
