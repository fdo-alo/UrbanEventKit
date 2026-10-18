import geopandas as gpd
import numpy as np
import pandas as pd

from urbanriskkit.grid import count_points_in_grid
from urbanriskkit.date_boundaries import cutoff_reference_time


def add_auxiliary_event_features_for_cutoff(
    grid: gpd.GeoDataFrame,
    auxiliary_events: gpd.GeoDataFrame,
    cutoff_date: str | pd.Timestamp,
    event_date_column: str = "event_date",
    prefix: str = "trash",
) -> gpd.GeoDataFrame:
    """
    Add auxiliary event features to a grid for one temporal cutoff.

    Auxiliary events are used only as predictors. Events after cutoff_date
    are excluded to avoid temporal leakage.
    """
    grid = grid.copy()
    cutoff_date = cutoff_reference_time(cutoff_date)

    if auxiliary_events.empty:
        grid[f"{prefix}_event_count"] = 0
        grid[f"{prefix}_event_count_90d"] = 0
        grid[f"{prefix}_event_count_1y"] = 0
        grid[f"{prefix}_event_count_3y"] = 0
        grid[f"{prefix}_event_density"] = 0.0
        grid[f"{prefix}_per_asset"] = 0.0
        grid[f"days_since_last_{prefix}_event"] = np.nan
        return grid

    auxiliary_events = auxiliary_events.copy()

    auxiliary_events[event_date_column] = pd.to_datetime(
        auxiliary_events[event_date_column],
        errors="coerce",
    )

    valid_events = auxiliary_events.loc[
        auxiliary_events[event_date_column].notna()
        & (auxiliary_events[event_date_column] <= cutoff_date)
    ].copy()

    events_90d = valid_events.loc[
        valid_events[event_date_column] > cutoff_date - pd.Timedelta(days=90)
    ].copy()

    events_1y = valid_events.loc[
        valid_events[event_date_column] > cutoff_date - pd.Timedelta(days=365)
    ].copy()

    events_3y = valid_events.loc[
        valid_events[event_date_column] > cutoff_date - pd.Timedelta(days=365 * 3)
    ].copy()

    grid = count_points_in_grid(
        grid=grid,
        points=valid_events,
        count_column=f"{prefix}_event_count",
    )

    grid = count_points_in_grid(
        grid=grid,
        points=events_90d,
        count_column=f"{prefix}_event_count_90d",
    )

    grid = count_points_in_grid(
        grid=grid,
        points=events_1y,
        count_column=f"{prefix}_event_count_1y",
    )

    grid = count_points_in_grid(
        grid=grid,
        points=events_3y,
        count_column=f"{prefix}_event_count_3y",
    )

    area_column = "area_sq_km"

    if area_column in grid.columns:
        grid[f"{prefix}_event_density"] = np.where(
            grid[area_column] > 0,
            grid[f"{prefix}_event_count"] / grid[area_column],
            0.0,
        )
    else:
        grid[f"{prefix}_event_density"] = 0.0

    if "asset_count" in grid.columns:
        grid[f"{prefix}_per_asset"] = np.where(
            grid["asset_count"] > 0,
            grid[f"{prefix}_event_count"] / grid["asset_count"],
            0.0,
        )
    else:
        grid[f"{prefix}_per_asset"] = 0.0

    if valid_events.empty:
        grid[f"days_since_last_{prefix}_event"] = np.nan
        return grid

    joined = gpd.sjoin(
        valid_events[[event_date_column, "geometry"]],
        grid[["grid_id", "geometry"]],
        how="left",
        predicate="within",
    )

    last_event_by_grid = (
        joined.dropna(subset=["grid_id"])
        .groupby("grid_id")[event_date_column]
        .max()
        .rename(f"last_{prefix}_event_date")
        .reset_index()
    )

    grid = grid.merge(
        last_event_by_grid,
        on="grid_id",
        how="left",
    )

    grid[f"days_since_last_{prefix}_event"] = (
        cutoff_date - grid[f"last_{prefix}_event_date"]
    ).dt.days

    grid = grid.drop(columns=[f"last_{prefix}_event_date"])

    return grid