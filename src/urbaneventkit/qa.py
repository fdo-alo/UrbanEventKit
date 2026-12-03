from __future__ import annotations

import geopandas as gpd
import pandas as pd


def report_grid_count_coverage(
    grid: gpd.GeoDataFrame,
    points: gpd.GeoDataFrame,
    count_column: str,
    label: str,
) -> None:
    """
    Report whether point counts in the grid match the number of input points.
    """
    total_points = len(points)
    counted_points = int(grid[count_column].sum())
    missing_points = total_points - counted_points

    if total_points == 0:
        missing_pct = 0.0
    else:
        missing_pct = missing_points / total_points * 100

    print(f"\nGrid coverage QA: {label}")
    print(f"Input points: {total_points:,}")
    print(f"Counted in grid: {counted_points:,}")
    print(f"Missing from grid: {missing_points:,}")
    print(f"Missing percentage: {missing_pct:.2f}%")

def report_feature_summary(
    grid: gpd.GeoDataFrame,
    score_column: str = "priority_score_baseline",
    level_column: str = "priority_level",
) -> None:
    print("\nFeature QA")
    print(grid[score_column].describe())
    print(grid[level_column].value_counts(dropna=False))

def report_top_priority_cells(
    grid: gpd.GeoDataFrame,
    top_n: int = 10,
) -> None:
    columns = [
        "grid_id",
        "event_count",
        "event_count_1y",
        "event_count_3y",
        "event_count_5y",
        "asset_count",
        "event_per_asset",
        "priority_score_baseline",
        "priority_level",
    ]

    available_columns = [
        column for column in columns
        if column in grid.columns
    ]

    print("\nTop priority cells")
    print(
        grid[available_columns]
        .sort_values("priority_score_baseline", ascending=False)
        .head(top_n)
    )


def report_event_dataset_quality(
    events: gpd.GeoDataFrame,
    event_id_column: str = "event_id",
    event_date_column: str = "event_date",
) -> None:
    """
    Report basic quality checks for an event dataset.
    """
    print("\nEvent dataset QA")

    print(f"Rows: {len(events):,}")

    if event_id_column in events.columns:
        duplicated_ids = events[event_id_column].duplicated().sum()
        null_ids = events[event_id_column].isna().sum()

        print(f"Null event IDs: {null_ids:,}")
        print(f"Duplicated event IDs: {duplicated_ids:,}")

    if event_date_column in events.columns:
        event_dates = pd.to_datetime(
            events[event_date_column],
            errors="coerce",
        )

        null_dates = event_dates.isna().sum()
        min_date = event_dates.min()
        max_date = event_dates.max()

        print(f"Null event dates: {null_dates:,}")
        print(f"Min event date: {min_date}")
        print(f"Max event date: {max_date}")

        events_by_year = (
            event_dates.dropna()
            .dt.year
            .value_counts()
            .sort_index()
        )

        print("\nEvents by year")
        print(events_by_year)

def report_asset_dataset_quality(
    assets: gpd.GeoDataFrame,
    asset_id_column: str = "asset_id",
    asset_type_column: str = "asset_type",
) -> None:
    """
    Report basic quality checks for an asset dataset.
    """
    print("\nAsset dataset QA")

    print(f"Rows: {len(assets):,}")

    if asset_id_column in assets.columns:
        duplicated_ids = assets[asset_id_column].duplicated().sum()
        null_ids = assets[asset_id_column].isna().sum()

        print(f"Null asset IDs: {null_ids:,}")
        print(f"Duplicated asset IDs: {duplicated_ids:,}")

    if asset_type_column in assets.columns:
        null_types = assets[asset_type_column].isna().sum()

        print(f"Null asset types: {null_types:,}")

        print("\nAsset types")
        print(assets[asset_type_column].value_counts(dropna=False))