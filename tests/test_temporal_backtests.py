from __future__ import annotations

import unittest

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from urbaneventkit.modeling import (
    build_temporal_cutoffs,
    build_valid_backtest_scenarios,
    temporal_target_end,
)


class TemporalBacktestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.events = gpd.GeoDataFrame(
            {
                "event_date": pd.to_datetime(
                    ["2022-01-01", "2023-01-31", "2024-01-31"]
                )
            },
            geometry=[Point(0, 0), Point(0, 0), Point(0, 0)],
            crs="EPSG:4326",
        )

    def test_monthly_cutoffs_use_period_end_dates(self) -> None:
        cutoffs = build_temporal_cutoffs(
            "2023-10-01",
            "2024-01-31",
            frequency="monthly",
        )

        self.assertEqual(
            cutoffs,
            list(
                pd.to_datetime(
                    ["2023-10-31", "2023-11-30", "2023-12-31", "2024-01-31"]
                )
            ),
        )

    def test_only_complete_one_and_three_month_windows_are_returned(self) -> None:
        cutoffs = build_temporal_cutoffs("2023-09-30", "2024-01-31", "monthly")

        scenarios = build_valid_backtest_scenarios(
            events=self.events,
            event_date_column="event_date",
            cutoff_dates=cutoffs,
            horizons_months=[1, 3],
        )

        one_month = scenarios.loc[scenarios["horizon_months"] == 1]
        three_month = scenarios.loc[scenarios["horizon_months"] == 3]
        self.assertEqual(one_month["cutoff_date"].max(), pd.Timestamp("2023-12-31"))
        self.assertEqual(three_month["cutoff_date"].max(), pd.Timestamp("2023-10-31"))
        self.assertNotIn(pd.Timestamp("2024-01-31"), set(scenarios["cutoff_date"]))

    def test_invalid_frequency_and_horizon_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "frequency"):
            build_temporal_cutoffs("2023-01-01", "2023-12-31", "weekly")

        with self.assertRaisesRegex(ValueError, "positive integers"):
            build_valid_backtest_scenarios(
                events=self.events,
                event_date_column="event_date",
                cutoff_dates=["2023-12-31"],
                horizons_months=[0],
            )

    def test_month_end_horizons_include_the_complete_target_month(self) -> None:
        self.assertEqual(
            temporal_target_end("2023-09-30", 3),
            pd.Timestamp("2023-12-31"),
        )
        self.assertEqual(
            temporal_target_end("2023-02-28", 1),
            pd.Timestamp("2023-03-31"),
        )


if __name__ == "__main__":
    unittest.main()
