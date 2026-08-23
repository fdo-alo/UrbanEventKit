from __future__ import annotations

import unittest

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, box

from urbanriskkit.features import add_grid_area_features, build_grid_features
from urbanriskkit.grid import build_risk_grid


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
        grid = build_risk_grid(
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
        self.assertTrue(result.risk_score_baseline.between(0, 1).all())


if __name__ == "__main__":
    unittest.main()
