"""Prospective windows and automatic data-arrival integration contracts."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
import yaml
from shapely.geometry import Point, box
from threadpoolctl import threadpool_limits

from urbaneventkit.forecasting import build_forecast
from urbaneventkit.io import download_dataset
from urbaneventkit.manifests import manifest_valid
from urbaneventkit.pipeline_config import load_city_config, get_pipeline_path
from urbaneventkit.refresh import refresh_forecast, watch_forecast
from urbaneventkit.status import inspect_city_config


def toy_events():
    dates = pd.date_range("2020-01-15", "2023-08-15", freq="MS") + pd.Timedelta(days=14)
    return gpd.GeoDataFrame({"event_date": dates},
                           geometry=[Point(5, 5)] * len(dates), crs=3857)


class ForecastTests(unittest.TestCase):
    def test_refresh_reuses_existing_remote_snapshots_when_configured(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cached = root / "events.csv"
            cached.write_bytes(b"existing snapshot")
            path = root / "datasets.yaml"
            path.write_text(yaml.safe_dump({"city": "test", "datasets": {
                "events": {"local_path": "events.csv", "source_url": "https://example.test/events"}},
                "pipeline": {"forecast_refresh_remote": False}}))
            initial = cached.stat().st_mtime_ns
            with patch("urbaneventkit.io.requests.get") as get, \
                 patch("urbaneventkit.refresh.manifest_valid", return_value=True), \
                 patch("urbaneventkit.refresh.run_workflow_step") as workflow:
                record = refresh_forecast(path)
                get.assert_not_called()
                self.assertEqual([call.args[0] for call in workflow.call_args_list], ["intermediate", "forecast"])
            self.assertEqual(record["status"], "complete")
            self.assertEqual(record["source_policy"], "reuse_existing_files")
            self.assertFalse(record["remote_updates_checked"])
            self.assertEqual(cached.stat().st_mtime_ns, initial)
            self.assertEqual(cached.read_bytes(), b"existing snapshot")

    def test_refresh_local_preference_still_downloads_missing_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "datasets.yaml"
            path.write_text(yaml.safe_dump({"city": "test", "datasets": {
                "events": {"local_path": "events.csv", "source_url": "https://example.test/events"}},
                "pipeline": {"forecast_refresh_remote": False}}))
            with patch("urbaneventkit.io.requests.get") as get, \
                 patch("urbaneventkit.refresh.manifest_valid", return_value=True), \
                 patch("urbaneventkit.refresh.run_workflow_step"):
                get.return_value.__enter__.return_value.iter_content.return_value = [b"downloaded"]
                refresh_forecast(path)
                self.assertEqual(get.call_count, 1)
            self.assertEqual((root / "events.csv").read_bytes(), b"downloaded")

    def test_future_inference_has_no_labels_and_training_is_mature(self):
        events = toy_events()
        boundary = gpd.GeoDataFrame(geometry=[box(0, 0, 20, 20)], crs=3857)
        with threadpool_limits(limits=1), contextlib.redirect_stdout(io.StringIO()):
            for assets in (None, gpd.GeoDataFrame(geometry=[Point(5, 5)], crs=3857)):
                forecast, report = build_forecast(events, assets, boundary, "EPSG:3857",
                                                  horizon_months=3, cell_size=10, max_train_cutoffs=3)
                self.assertTrue((forecast.forecast_start > events.event_date.max()).all())
                self.assertTrue((forecast.forecast_end_exclusive > forecast.forecast_start).all())
                self.assertLessEqual(pd.Timestamp(report["last_train_target_end"]), pd.Timestamp(report["cutoff_date"]))
                self.assertFalse(any(c.startswith("future_") for c in forecast))
                self.assertFalse(any(c.startswith("future_") for c in report["features"]))
                self.assertTrue(forecast.estimated_event_count.ge(0).all())
                self.assertEqual(sorted(forecast.priority_rank), [1, 2, 3, 4])
                self.assertEqual("asset_count" in report["features"], assets is not None)
        with self.assertRaisesRegex(ValueError, "Insufficient history"):
            build_forecast(events.tail(1), None, boundary, "EPSG:3857")
        with self.assertRaisesRegex(ValueError, "positive integer"):
            build_forecast(events, None, boundary, "EPSG:3857", horizon_months=0)

    def test_arrivals_refresh_version_and_unchanged_poll_reuses_outputs(self):
        with tempfile.TemporaryDirectory() as directory, threadpool_limits(limits=1), contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            config_dir = root / "config/cities/test"
            config_dir.mkdir(parents=True)
            gpd.GeoDataFrame(geometry=[box(0, 0, 20, 20)], crs=3857).to_file(root / "boundary.gpkg", layer="boundary")
            rows = pd.DataFrame({"event_id": [str(i) for i in range(len(toy_events()))],
                                 "event_date": toy_events().event_date, "event_type": "incident", "x": 5, "y": 5})
            rows.to_csv(root / "events.csv", index=False)
            config = {"city": "test", "default_crs": "EPSG:3857", "analysis_crs": "EPSG:3857",
                      "boundary": {"local_path": "boundary.gpkg", "format": "gpkg", "layer": "boundary",
                                   "schema": "boundary", "geometry": {"type": "existing_geometry", "crs": "EPSG:3857"}},
                      "datasets": {"events": {"local_path": "events.csv", "format": "csv", "schema": "events",
                                  "source_city": "test", "source_dataset": "test", "date_columns": ["event_date"],
                                  "geometry": {"type": "coordinate_columns", "longitude_column": "x", "latitude_column": "y", "crs": "EPSG:3857"}}},
                      "pipeline": {"feature_profile": "event_only", "dataset_roles": {"events": "events", "assets": None},
                                   "cell_size": 10, "forecast_max_train_cutoffs": 3}}
            path = config_dir / "datasets.yaml"
            path.write_text(yaml.safe_dump(config), encoding="utf-8")
            refresh_forecast(path)
            loaded = load_city_config(path)
            from urbaneventkit.workflows import run_workflow_step
            run_workflow_step("forecast_validation", path, options={"forecast_backtest_count": 2})
            validation = json.loads(get_pipeline_path(loaded, "forecast_validation_report").read_text())
            self.assertEqual(validation["prospective"]["status"], "pending")
            self.assertEqual(len(validation["backtests"]), 2)
            self.assertEqual(len(validation["backtest_summary"]),32)
            for replay in validation["backtests"]:
                self.assertEqual(replay["status"], "evaluated")
                self.assertLessEqual(pd.Timestamp(replay["last_train_target_end"]), pd.Timestamp(replay["cutoff_date"]))
            self.assertTrue(manifest_valid(loaded, "forecast_validation"))
            from urbaneventkit_runner.dashboard import create_app
            client = create_app(project_root=root).test_client()
            page = client.get("/cities/test/forecast")
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"Observed accuracy", page.data)
            self.assertIn(b"retained", page.data)
            image = client.get("/api/cities/test/forecast/map.svg")
            self.assertEqual(image.status_code, 200)
            self.assertIn(b"<svg", image.data)
            self.assertEqual(client.post("/api/jobs", json={"city":"test", "steps":["forecast_validation"],
                "forecast_validation_options":{"forecast_validation_run_id":"../outside"}}).status_code,422)
            self.assertFalse(client.get("/api/cities/test/forecast/monitor").json["running"])
            with patch.object(client.application.extensions["forecast_monitors"].jobs, "create_job",
                              return_value={"id":"queued", "status":"queued"}) as submit:
                response=client.post("/api/jobs",json={"city":"test","steps":["forecast_validation"],
                    "forecast_validation_options":{"forecast_validation_run_id":"", "forecast_observed_through":"2023-08-15"}})
                self.assertEqual(response.status_code,202)
                self.assertEqual(submit.call_args.kwargs["step_options"]["forecast_validation"]["forecast_observed_through"],"2023-08-15")
            report_path = get_pipeline_path(loaded, "forecast_report")
            original = json.loads(report_path.read_text())
            self.assertTrue(manifest_valid(loaded, "forecast"))
            original_mtime = report_path.stat().st_mtime_ns
            refresh_forecast(path)
            self.assertEqual(original_mtime, report_path.stat().st_mtime_ns)
            rows.loc[len(rows)] = ["new", pd.Timestamp("2023-09-15"), "incident", 15, 15]
            rows.to_csv(root / "events.csv", index=False)
            self.assertFalse(manifest_valid(loaded, "forecast"))
            refresh_forecast(path)
            updated = json.loads(report_path.read_text())
            self.assertNotEqual(original["run_id"], updated["run_id"])
            self.assertGreater(pd.Timestamp(updated["forecast_start"]), pd.Timestamp(original["forecast_start"]))
            self.assertEqual(len(list((report_path.parent / "forecast_history").iterdir())), 2)
            self.assertTrue(manifest_valid(loaded, "forecast"))
            self.assertEqual(next(s["state"] for s in inspect_city_config(path)["stages"] if s["key"] == "forecast"), "ready")
            run_workflow_step("forecast_validation", path, options={"forecast_validation_run_id":original["run_id"],
                "forecast_observed_through":"2023-09-15", "forecast_backtest_cutoffs":[]})
            archived_validation=json.loads(get_pipeline_path(loaded,"forecast_validation_report").read_text())
            self.assertEqual(archived_validation["prospective"]["run_id"],original["run_id"])
            self.assertEqual(archived_validation["prospective"]["status"],"evaluated")
            self.assertEqual(archived_validation["prospective"]["events_in_grid"],1)
            # A failed cycle records its cause and preserves the previous forecast.
            with patch("urbaneventkit.pipelines.core.run_download", side_effect=RuntimeError("offline")):
                with self.assertRaisesRegex(RuntimeError, "offline"):
                    refresh_forecast(path)
            self.assertEqual(updated["run_id"], json.loads(report_path.read_text())["run_id"])
            self.assertEqual(json.loads((report_path.parent / "forecast_refresh.json").read_text())["status"], "failed")

    def test_identical_remote_snapshot_preserves_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "events.csv"
            target.write_bytes(b"same")
            initial = target.stat().st_mtime_ns
            with patch("urbaneventkit.io.requests.get") as request:
                response = request.return_value.__enter__.return_value
                response.iter_content.return_value = [b"same"]
                download_dataset({"local_path": str(target), "source_url": "https://example.test/events"}, overwrite=True)
                self.assertEqual(initial, target.stat().st_mtime_ns)
                response.iter_content.return_value = [b"changed"]
                download_dataset({"local_path": str(target), "source_url": "https://example.test/events"}, overwrite=True)
                self.assertEqual(target.read_bytes(), b"changed")

    def test_watcher_retries_after_failure_and_stops(self):
        from threading import Event
        stop = Event()
        calls = []
        def cycle(path):
            calls.append(path)
            if len(calls) == 1:
                raise RuntimeError("temporary outage")
            stop.set()
        with patch("urbaneventkit.refresh.refresh_forecast", side_effect=cycle):
            watch_forecast("config.yaml", .001, stop_event=stop)
        self.assertEqual(len(calls), 2)
        with self.assertRaises(ValueError):
            watch_forecast("config.yaml", float("nan"))
