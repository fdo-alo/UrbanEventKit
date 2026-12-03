from __future__ import annotations

import unittest

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, box

from urbaneventkit.features import add_grid_area_features, build_grid_features
from urbaneventkit.geo_cleaning import filter_by_bounds
from urbaneventkit.grid import build_event_grid
from urbaneventkit.modeling import build_supervised_grid_table_for_cutoff


class EventOnlyGridTests(unittest.TestCase):
    def setUp(self) -> None:
        self.boundary = gpd.GeoDataFrame(
            {"name": ["test"]},
            geometry=[box(500000, 2100000, 501000, 2101000)],
            crs="EPSG:32614",
        )
        self.events = gpd.GeoDataFrame(
            {
                "event_date": pd.to_datetime(["2023-01-01", "2024-01-01"]),
            },
            geometry=[Point(500250, 2100250), Point(500750, 2100750)],
            crs="EPSG:32614",
        )

    def test_metric_crs_area_is_converted_to_square_kilometers(self) -> None:
        grid = gpd.GeoDataFrame(
            geometry=[box(0, 0, 500, 500)],
            crs="EPSG:32614",
        )

        result = add_grid_area_features(grid)

        self.assertAlmostEqual(result.loc[0, "area_sq_km"], 0.25)

    def test_event_only_grid_omits_asset_features(self) -> None:
        grid = build_event_grid(
            events=self.events,
            assets=None,
            boundary=self.boundary,
            analysis_crs="EPSG:32614",
            cell_size=500,
        )
        result = build_grid_features(grid, self.events)

        self.assertEqual(result.event_count.sum(), 2)
        self.assertNotIn("asset_count", result.columns)
        self.assertNotIn("asset_density", result.columns)
        self.assertNotIn("event_per_asset", result.columns)
        self.assertTrue(result.priority_score_baseline.between(0, 1).all())

    def test_boundary_cells_use_only_city_covered_area_for_density(self) -> None:
        boundary = gpd.GeoDataFrame(
            geometry=[box(0, 0, 750, 500)],
            crs="EPSG:32614",
        )
        grid = build_event_grid(
            events=gpd.GeoDataFrame(
                geometry=[Point(625, 250)],
                crs="EPSG:32614",
            ),
            assets=None,
            boundary=boundary,
            analysis_crs="EPSG:32614",
            cell_size=500,
        )
        result = add_grid_area_features(grid)

        edge = result.sort_values("city_coverage_fraction").iloc[0]
        self.assertAlmostEqual(edge["city_coverage_fraction"], 0.5)
        self.assertAlmostEqual(edge["area_sq_km"], 0.125)

    def test_bounds_are_reprojected_before_filtering(self) -> None:
        points = gpd.GeoDataFrame(
            geometry=[Point(-99.13, 19.43), Point(-100.0, 20.0)],
            crs="EPSG:4326",
        ).to_crs("EPSG:32614")

        result = filter_by_bounds(
            points,
            {"minx": -99.2, "miny": 19.3, "maxx": -99.0, "maxy": 19.5},
            bounds_crs="EPSG:4326",
        )

        self.assertEqual(len(result), 1)

    def test_supervised_table_supports_event_only_profile(self) -> None:
        result = build_supervised_grid_table_for_cutoff(
            events=self.events,
            assets=None,
            boundary=self.boundary,
            analysis_crs="EPSG:32614",
            cutoff_date="2023-12-31",
            future_window_months=1,
            cell_size=500,
        )

        self.assertEqual(set(result["feature_profile"]), {"event_only"})
        self.assertEqual(result["future_event_count"].sum(), 1)
        self.assertGreater(result["future_high_event_flag"].mean(), 0)
        self.assertLess(result["future_high_event_flag"].mean(), 1)
        self.assertGreaterEqual(result["future_hotspot_threshold"].iloc[0], 1)
        self.assertNotIn("asset_count", result.columns)


if __name__ == "__main__":
    unittest.main()
