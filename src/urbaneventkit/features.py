# src/urbaneventkit/features.py

from __future__ import annotations

from datetime import timedelta

import geopandas as gpd
import numpy as np
import pandas as pd


def add_grid_area_features(
    grid: gpd.GeoDataFrame,
    area_unit: str = "sq_km",
) -> gpd.GeoDataFrame:
    """
    Add area-based features to a projected grid.

    The grid must use a projected CRS. Its axis conversion factor is used to
    convert native square units to square kilometers.
    """
    grid = grid.copy()

    if grid.crs is None:
        raise ValueError("Grid must have a CRS before calculating area.")

    grid["area_raw"] = grid.geometry.area
    density_area = grid.get("effective_area_raw", grid["area_raw"])

    if area_unit == "sq_km":
        if not grid.crs.is_projected:
            raise ValueError("Grid must use a projected CRS to calculate area.")
        meters_per_unit = grid.crs.axis_info[0].unit_conversion_factor
        grid["area_sq_km"] = density_area * (meters_per_unit ** 2) / 1_000_000
    elif area_unit == "raw":
        grid["area"] = grid["area_raw"]
    else:
        raise ValueError(f"Unsupported area unit: {area_unit}")

    return grid


def add_density_features(
    grid: gpd.GeoDataFrame,
    event_count_column: str = "event_count",
    asset_count_column: str = "asset_count",
    area_column: str = "area_sq_km",
) -> gpd.GeoDataFrame:
    """
    Add event and asset density features.
    """
    grid = grid.copy()

    required_columns = [event_count_column, area_column]

    missing_columns = [
        column for column in required_columns
        if column not in grid.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing columns required for density features: {missing_columns}"
        )

    grid["event_density"] = np.where(
        grid[area_column] > 0,
        grid[event_count_column] / grid[area_column],
        0.0,
    )

    grid["event_density"] = grid["event_density"].astype(float)

    if asset_count_column in grid.columns:
        grid["asset_density"] = np.where(
            grid[area_column] > 0,
            grid[asset_count_column] / grid[area_column],
            0.0,
        )
        grid["event_per_asset"] = np.where(
            grid[asset_count_column] > 0,
            grid[event_count_column] / grid[asset_count_column],
            0.0,
        )
        grid["asset_density"] = grid["asset_density"].astype(float)
        grid["event_per_asset"] = grid["event_per_asset"].astype(float)

    return grid


def count_recent_events_in_grid(
    grid: gpd.GeoDataFrame,
    events: gpd.GeoDataFrame,
    event_date_column: str,
    years: int,
    output_column: str,
    reference_date: pd.Timestamp | None = None,
) -> gpd.GeoDataFrame:
    """
    Count events within a recent time window for each grid cell.
    """
    grid = grid.copy()

    if event_date_column not in events.columns:
        raise ValueError(f"Missing event date column: {event_date_column}")

    if grid.crs is None:
        raise ValueError("Grid must have a CRS.")

    if events.crs is None:
        raise ValueError("Events must have a CRS.")

    events = events.copy()
    events[event_date_column] = pd.to_datetime(
        events[event_date_column],
        errors="coerce",
    )

    valid_events = events.loc[
        events[event_date_column].notna()
    ].copy()

    if reference_date is None:
        reference_date = valid_events[event_date_column].max()

    start_date = reference_date - pd.DateOffset(years=years)

    recent_events = valid_events.loc[
        valid_events[event_date_column] >= start_date
    ].copy()

    if recent_events.crs != grid.crs:
        recent_events = recent_events.to_crs(grid.crs)

    if recent_events.empty:
        grid[output_column] = 0
        return grid

    joined = gpd.sjoin(
        recent_events[["geometry"]],
        grid[["grid_id", "geometry"]],
        how="left",
        predicate="within",
    )

    counts = (
        joined.groupby("grid_id")
        .size()
        .rename(output_column)
        .reset_index()
    )

    grid = grid.merge(counts, on="grid_id", how="left")
    grid[output_column] = grid[output_column].fillna(0).astype(int)

    return grid


def add_recent_event_features(
    grid: gpd.GeoDataFrame,
    events: gpd.GeoDataFrame,
    event_date_column: str = "event_date",
    reference_date: pd.Timestamp | None = None,
) -> gpd.GeoDataFrame:
    """
    Add multiple recent event count features to the grid.
    """
    grid = count_recent_events_in_grid(
        grid=grid,
        events=events,
        event_date_column=event_date_column,
        years=1,
        output_column="event_count_1y",
        reference_date=reference_date,
    )

    grid = count_recent_events_in_grid(
        grid=grid,
        events=events,
        event_date_column=event_date_column,
        years=3,
        output_column="event_count_3y",
        reference_date=reference_date,
    )

    grid = count_recent_events_in_grid(
        grid=grid,
        events=events,
        event_date_column=event_date_column,
        years=5,
        output_column="event_count_5y",
        reference_date=reference_date,
    )

    return grid


def add_days_since_last_event(
    grid: gpd.GeoDataFrame,
    events: gpd.GeoDataFrame,
    event_date_column: str = "event_date",
    reference_date: pd.Timestamp | None = None,
) -> gpd.GeoDataFrame:
    """
    Add days since the most recent event in each grid cell.
    """
    grid = grid.copy()

    if event_date_column not in events.columns:
        raise ValueError(f"Missing event date column: {event_date_column}")

    events = events.copy()
    events[event_date_column] = pd.to_datetime(
        events[event_date_column],
        errors="coerce",
    )

    valid_events = events.loc[
        events[event_date_column].notna()
    ].copy()

    if valid_events.empty:
        grid["days_since_last_event"] = np.nan
        return grid

    if reference_date is None:
        reference_date = valid_events[event_date_column].max()

    if valid_events.crs != grid.crs:
        valid_events = valid_events.to_crs(grid.crs)

    joined = gpd.sjoin(
        valid_events[[event_date_column, "geometry"]],
        grid[["grid_id", "geometry"]],
        how="left",
        predicate="within",
    )

    latest_dates = (
        joined.groupby("grid_id")[event_date_column]
        .max()
        .rename("last_event_date")
        .reset_index()
    )

    grid = grid.merge(latest_dates, on="grid_id", how="left")

    grid["days_since_last_event"] = (
        reference_date - grid["last_event_date"]
    ).dt.days

    return grid


def min_max_scale(series: pd.Series) -> pd.Series:
    """
    Scale a numeric series to the 0-1 range.
    """
    series = pd.to_numeric(series, errors="coerce").fillna(0)

    min_value = series.min()
    max_value = series.max()

    if max_value == min_value:
        return pd.Series(0.0, index=series.index)

    return (series - min_value) / (max_value - min_value)


def add_baseline_priority_score(
    grid: gpd.GeoDataFrame,
) -> gpd.GeoDataFrame:
    """
    Add a simple interpretable baseline priority score.

    This is not a predictive model. It is a weighted heuristic score
    for first-pass event prioritization.
    """
    grid = grid.copy()

    required_columns = [
        "event_count",
        "event_count_1y",
        "event_count_3y",
        "days_since_last_event",
        "days_per_recent_event_1y",
        "days_per_recent_event_3y",
    ]

    missing_columns = [
        column for column in required_columns
        if column not in grid.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing columns required for baseline priority score: {missing_columns}"
        )

    grid["score_event_total"] = min_max_scale(grid["event_count"])
    grid["score_event_1y"] = min_max_scale(grid["event_count_1y"])
    grid["score_event_3y"] = min_max_scale(grid["event_count_3y"])
    grid["score_recency"] = inverse_min_max_scale(
        grid["days_since_last_event"].fillna(
            grid["days_since_last_event"].max()
        )
    )

    grid["score_recent_frequency_1y"] = inverse_min_max_scale(
        grid["days_per_recent_event_1y"]
    )

    grid["score_recent_frequency_3y"] = inverse_min_max_scale(
        grid["days_per_recent_event_3y"]
    )

    weighted_scores = [
        (0.25, grid["score_event_total"]),
        (0.20, grid["score_event_3y"]),
        (0.15, grid["score_event_1y"]),
        (0.20, grid["score_recent_frequency_3y"]),
        (0.10, grid["score_recent_frequency_1y"]),
        (0.05, grid["score_recency"]),
    ]
    if "event_per_asset" in grid.columns:
        grid["score_event_per_asset"] = min_max_scale(grid["event_per_asset"])
        weighted_scores.append((0.05, grid["score_event_per_asset"]))

    total_weight = sum(weight for weight, _ in weighted_scores)
    grid["priority_score_baseline"] = sum(
        weight * score for weight, score in weighted_scores
    ) / total_weight

    grid["priority_score_baseline"] = grid["priority_score_baseline"].astype(float)

    return grid


def add_priority_level(
    grid: gpd.GeoDataFrame,
    score_column: str = "priority_score_baseline",
) -> gpd.GeoDataFrame:
    """
    Add categorical priority levels from a numeric score.
    """
    grid = grid.copy()

    if score_column not in grid.columns:
        raise ValueError(f"Missing score column: {score_column}")

    grid["priority_level"] = pd.cut(
        grid[score_column],
        bins=[-0.01, 0.2, 0.4, 0.6, 0.8, 1.0],
        labels=["very_low", "low", "moderate", "high", "very_high"],
    )

    grid["priority_level"] = grid["priority_level"].astype(str)

    return grid


def build_grid_features(
    grid: gpd.GeoDataFrame,
    events: gpd.GeoDataFrame,
    event_date_column: str = "event_date",
    reference_date: pd.Timestamp | None = None,
) -> gpd.GeoDataFrame:
    """
    Build historical features and heuristic priorities for the event grid.
    """
    grid = grid.copy()

    grid = add_grid_area_features(grid)

    grid = add_density_features(grid)

    grid = add_recent_event_features(
        grid=grid,
        events=events,
        event_date_column=event_date_column,
        reference_date=reference_date,
    )

    grid = add_recent_event_frequency_features(
        grid=grid,
        recent_count_column="event_count_1y",
        output_column="days_per_recent_event_1y",
        window_days=365,
    )

    grid = add_recent_event_frequency_features(
        grid=grid,
        recent_count_column="event_count_3y",
        output_column="days_per_recent_event_3y",
        window_days=365 * 3,
    )

    grid = add_days_since_last_event(
        grid=grid,
        events=events,
        event_date_column=event_date_column,
        reference_date=reference_date,
    )

    grid = add_baseline_priority_score(grid)

    grid = add_priority_level(grid)

    return grid

def inverse_min_max_scale(series: pd.Series) -> pd.Series:
    """
    Scale a numeric series to 0-1 where lower original values get higher scores.
    """
    scaled = min_max_scale(series)
    return 1.0 - scaled

def add_recent_event_frequency_features(
    grid: gpd.GeoDataFrame,
    recent_count_column: str = "event_count_1y",
    output_column: str = "days_per_recent_event_1y",
    window_days: int = 365,
) -> gpd.GeoDataFrame:
    """
    Add a frequency-based recency feature.

    This estimates the average number of days between recent events
    within a fixed recent window.

    Examples:
        1 event in 365 days  -> 365 days per event
        12 events in 365 days -> about 30 days per event
        0 events -> 365 days, treated as low recent frequency
    """
    grid = grid.copy()

    if recent_count_column not in grid.columns:
        raise ValueError(f"Missing recent count column: {recent_count_column}")

    grid[output_column] = np.where(
        grid[recent_count_column] > 0,
        window_days / grid[recent_count_column],
        window_days,
    ).astype(float)

    return grid
