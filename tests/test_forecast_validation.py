import unittest
from unittest.mock import Mock
import threading
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point, box

from urbaneventkit.forecast_validation import score_forecast, selected_forecast_path
from urbaneventkit_runner.dashboard.forecast import ForecastMonitors


class FrozenForecastTests(unittest.TestCase):
    def fixture(self):
        grid = gpd.GeoDataFrame({"grid_id":["A","B"], "estimated_event_count":[2.,0.],
            "priority_score_baseline":[.8,.2], "event_count":[5,0], "event_count_1y":[4,0],
            "city_coverage_fraction":[1.,.0001], "forecast_start":["2024-02-01"]*2,
            "forecast_end_exclusive":["2024-03-01"]*2}, geometry=[box(0,0,10,10),box(10,0,20,10)], crs=3857)
        events = gpd.GeoDataFrame({"event_date":pd.to_datetime(["2024-01-31 23:59:59", "2024-02-01 00:00:00",
            "2024-02-29 23:59:59", "2024-03-01 00:00:00", "2024-02-15 00:00:00"])},
            geometry=[Point(5,5),Point(5,5),Point(15,5),Point(5,5),Point(30,30)],crs=3857)
        return grid,events

    def test_exact_frozen_cells_leap_window_and_small_cell_sensitivity(self):
        grid,events=self.fixture()
        report,scored=score_forecast(grid,events,"2024-02-29")
        self.assertEqual(scored.grid_id.tolist(),["A","B"])
        self.assertTrue(scored.geometry.equals(grid.geometry))
        self.assertEqual(scored.future_event_count.tolist(),[1,1])
        self.assertEqual(report["events_outside_grid"],1)
        all_rows=[r for r in report["metrics"] if r["scope"]=="all_cells"]
        forecast=next(r for r in all_rows if r["method"]=="forecast")
        self.assertEqual(forecast["mae"],1.)
        self.assertGreater(forecast["poisson_deviance"],0)
        self.assertEqual(forecast["capture_rate"],.5)
        self.assertTrue(all(r["mae"] is None for r in all_rows if r["method"]!="forecast"))
        self.assertTrue(all(r["cells"]==1 for r in report["metrics"] if r["scope"]!="all_cells"))
        self.assertNotIn("future_event_count",grid)

    def test_unknown_or_incomplete_coverage_stays_pending(self):
        grid,events=self.fixture()
        for coverage in (None,"2024-02-28"):
            report,_=score_forecast(grid,events,coverage)
            self.assertEqual(report["status"],"pending")
            self.assertNotIn("metrics",report)

    def test_empty_observations_are_scored_only_with_confirmed_coverage(self):
        grid,events=self.fixture()
        report,_=score_forecast(grid,events.iloc[:0],"2024-02-29")
        self.assertEqual(report["events_in_grid"],0)
        self.assertTrue(all(r["capture_rate"] is None for r in report["metrics"]))

    def test_rejects_mixed_windows_duplicate_cells_and_unsafe_archive_paths(self):
        grid,events=self.fixture()
        grid.loc[1,"grid_id"]="A"
        with self.assertRaises(ValueError): score_forecast(grid,events,"2024-02-29")
        grid.loc[1,"grid_id"]="B"
        grid.loc[1,"forecast_start"]="2024-02-02"
        with self.assertRaises(ValueError): score_forecast(grid,events,"2024-02-29")
        with self.assertRaises(ValueError): selected_forecast_path({}, {"forecast_validation_run_id":"../secret"})

    def test_dashboard_monitor_queues_shared_jobs_and_stops(self):
        jobs=Mock()
        queued=threading.Event()
        def create(**kwargs):
            self.assertEqual(kwargs["selected_steps"],["forecast_refresh"])
            queued.set()
            return {"id":"refresh_job"}
        jobs.create_job.side_effect=create
        monitors=ForecastMonitors(jobs)
        monitors.start("toy","config.yaml",300)
        self.assertTrue(queued.wait(2))
        self.assertTrue(monitors.state("toy")["running"])
        with self.assertRaises(ValueError): monitors.start("toy","config.yaml",300)
        monitors.stop("toy")
        self.assertFalse(monitors.state("toy")["running"])
        with self.assertRaises(ValueError): monitors.start("toy","config.yaml",0)

    def test_refresh_reserves_shared_intermediate_outputs(self):
        import tempfile
        from pathlib import Path
        import yaml
        from unittest.mock import patch
        from urbaneventkit_runner.dashboard.jobs import JobManager
        with tempfile.TemporaryDirectory() as directory:
            paths=[]
            for city in ("first","second"):
                path=Path(directory)/f"{city}.yaml"
                path.write_text(yaml.safe_dump({"city":city,"datasets":{},"pipeline":{"intermediate_gpkg":"shared.gpkg"}}))
                paths.append(path)
            manager=JobManager()
            try:
                with patch.object(manager._executor,"submit"):
                    manager.create_job(city="first",config_path=paths[0],selected_steps=["forecast_refresh"])
                    with self.assertRaisesRegex(ValueError,"same artifact"):
                        manager.create_job(city="second",config_path=paths[1],selected_steps=["grid"])
            finally:
                manager._executor.shutdown(wait=True)
