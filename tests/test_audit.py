from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point
from urbaneventkit.cleaning import apply_row_filters
from urbaneventkit.experimental.model_experiments import split_monthly_holdout
from urbaneventkit.pipeline_config import effective_artifact_paths, get_pipeline_path, load_city_config
from urbaneventkit.manifests import atomic_json, identity, manifest_path, manifest_valid, output_paths, provenance
from urbaneventkit.status import _missing_workflow_requirements


class AuditStageOneTests(unittest.TestCase):
    def test_calendar_window_purge(self):
        table = pd.DataFrame({"cutoff_date": ["2023-08-31", "2023-09-30", "2023-10-31", "2023-12-31", "2024-01-31"],
                              "future_window_months": [3]*5})
        train, test, summary = split_monthly_holdout(table, "2023-12-31", 2024)
        self.assertEqual(train.cutoff_date.dt.month.tolist(), [8, 9])
        self.assertEqual(summary, {"last_train_cutoff": "2023-09-30", "last_train_target_end": "2023-12-31", "first_test_cutoff": "2024-01-31"})
        self.assertEqual(str(test.future_window_end.iloc[0].date()), "2024-04-30")
        with self.assertRaisesRegex(ValueError, "Missing future_window"):
            split_monthly_holdout(table.drop(columns="future_window_months"), "2023-12-31", 2024)
        with self.assertRaisesRegex(ValueError, "precede"):
            split_monthly_holdout(table, "2024-01-31", 2024)

    def test_both_evaluators_use_purged_training(self):
        from urbaneventkit.experimental import model_experiments as module
        table = gpd.GeoDataFrame({"cutoff_date": ["2023-09-30", "2023-10-31", "2024-01-31"],
            "future_window_months": [3]*3, "event_count": [1, 999, 2],
            "future_event_count": [1, 999, 2], "future_high_event_flag": [1, 0, 1],
            "priority_score_baseline": [0.1, 0.2, 0.3]}, geometry=[Point(0,0)]*3, crs=4326)
        class Model:
            def fit(self, x, y):
                assert x.event_count.tolist() == [1]
            def predict_proba(self, x):
                return __import__("numpy").array([[0.2,0.8]]*len(x))
            def predict(self, x):
                return [1.0]*len(x)
        names = [name for name in dir(module) if name.startswith("train_")]
        import contextlib
        with contextlib.ExitStack() as stack:
            for name in names:
                stack.enter_context(patch.object(module, name, return_value=Model()))
            for runner in (module.run_monthly_temporal_holdout_classification, module.run_monthly_temporal_holdout_count_regression):
                _, metrics = runner(table, "2023-12-31", 2024, feature_columns=["event_count"])
                self.assertTrue(metrics.last_train_target_end.eq("2023-12-31").all())
                self.assertIn("monthly_mean_top_10_capture_rate",metrics)
                self.assertIn("global_top_10_capture_rate",metrics)
                self.assertFalse(any(column.startswith("top_") for column in metrics))
                self.assertNotIn("legacy_top_k_scope",metrics)

    def test_filter_original_columns_and_error_guidance(self):
        frame = pd.DataFrame({"Type": ["Fire", "Other"]})
        self.assertEqual(len(apply_row_filters(frame, [{"column": "Type", "in": ["Fire"]}])), 1)
        with self.assertRaisesRegex(ValueError, "BEFORE column_map"):
            apply_row_filters(frame, [{"column": "event_type", "equals": "Fire"}])

    def test_engine_dashboard_defaults_agree_and_explicit_wins(self):
        from city_fixtures import city_config
        config = city_config("with_assets")
        config["pipeline"] = {k:v for k,v in config["pipeline"].items() if not k.endswith(("_gpkg", "_csv", "_dir"))}
        paths = effective_artifact_paths(config)
        for key, value in paths.items():
            self.assertEqual(str(get_pipeline_path(config, key, "ignored")), value)
        self.assertFalse(_missing_workflow_requirements(config)["monthly_evaluation"])
        config["pipeline"]["monthly_supervised_csv"] = "custom/table.csv"
        self.assertTrue(effective_artifact_paths(config)["monthly_supervised_csv"].endswith(str(Path("custom/table.csv"))))

    def test_manifest_changes_filters_but_not_display_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "events.csv"
            source.write_text("id\n1\n")
            config = {"city":"test", "_project_root":directory,
                      "datasets":{"events":{"local_path":"events.csv", "row_filters":[]}}, "pipeline":{}}
            paths = output_paths(config, "intermediate")
            for path in paths:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("artifact")
            atomic_json(manifest_path(config, "intermediate"), {"status":"complete",
                        "provenance":provenance(config,"intermediate"), "artifacts":[identity(p) for p in paths]})
            self.assertTrue(manifest_valid(config,"intermediate"))
            config["display_name"] = "New title"
            self.assertTrue(manifest_valid(config,"intermediate"))
            config["datasets"]["events"]["row_filters"] = [{"column":"Type", "equals":"Fire"}]
            self.assertFalse(manifest_valid(config,"intermediate"))

    def test_preparation_accounting_and_failure_report(self):
        from urbaneventkit.preparation import prepare_dataset
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/"events.csv"
            pd.DataFrame({"event_id":["1","2","3","4","5"], "event_type":["Fire"]*5,
                          "event_date":["2023-01-01","bad","2023-02-01","2023-03-01","2023-04-01"],
                          "x":[0,0,None,100,0], "y":[0]*5}).to_csv(source,index=False)
            dataset = {"local_path":str(source), "format":"csv", "schema":"events", "source_city":"test",
                       "source_dataset":"events", "date_columns":["event_date"],
                       "geometry":{"type":"coordinate_columns", "longitude_column":"x", "latitude_column":"y", "crs":"EPSG:4326"}}
            config = {"city":"test", "_project_root":directory, "analysis_crs":"EPSG:3857", "default_crs":"EPSG:4326",
                      "bounds":{"minx":-1,"maxx":1,"miny":-1,"maxy":1}}
            frame = prepare_dataset(config,"events",dataset)
            report_path = Path(directory)/"outputs/reports/test/preparation/events.json"
            report = json.loads(report_path.read_text())
            self.assertEqual((report["original_rows"],report["rejected_invalid_dates"],report["rejected_invalid_geometry"],report["outside_geographic_bounds"],report["final_rows"]),(5,1,1,1,2))
            dataset["row_filters"] = [{"column":"missing", "equals":1}]
            with self.assertRaises(ValueError):
                prepare_dataset(config,"events",dataset)
            self.assertEqual(json.loads(report_path.read_text())["status"], "error")


class AuditStageTwoTests(unittest.TestCase):
    def test_proposed_windows_are_complete_and_training_is_purged(self):
        from urbaneventkit.temporal import resolve_monthly_parameters
        from urbaneventkit.modeling import temporal_target_end
        dates = pd.date_range("2018-01-01", "2025-05-15", freq="D")
        parameters, cutoffs, coverage = resolve_monthly_parameters(dates, {})
        self.assertEqual(parameters["monthly_test_year"], 2024)
        self.assertTrue(all(temporal_target_end(c,3) <= dates.max() for c in cutoffs))
        train = [c for c in cutoffs if temporal_target_end(c,3) <= pd.Timestamp(parameters["monthly_train_end"])]
        self.assertGreaterEqual(len(train),12)
        self.assertEqual(train[-1], pd.Timestamp("2023-09-30"))
        with self.assertRaisesRegex(ValueError, "Insufficient|No monthly"):
            resolve_monthly_parameters(pd.date_range("2024-01-01", "2024-06-01"), {})

    def test_explicit_yaml_parameters_are_respected(self):
        from urbaneventkit.temporal import resolve_monthly_parameters
        pipeline = {"monthly_supervised_start":"2022-01-31", "monthly_supervised_end":"2024-12-31",
                    "monthly_future_window_months":3, "monthly_train_end":"2023-12-31", "monthly_test_year":2024}
        params, cutoffs, _ = resolve_monthly_parameters(["2020-01-01", "2025-03-31"], pipeline)
        self.assertEqual(params, pipeline)
        self.assertEqual(len(cutoffs),36)

    def test_empty_and_low_months_warn_without_removal(self):
        from urbaneventkit.temporal import temporal_coverage
        dates = []
        for month in range(1,13):
            dates.extend([f"2023-{month:02d}-01"]*(0 if month==5 else 19 if month==8 else 200))
        report = temporal_coverage(dates)
        flagged = {p["month"] for p in report["suspect_periods"]}
        self.assertTrue({"2023-05", "2023-08"}.issubset(flagged))
        self.assertEqual(sum(report["monthly_counts"].values()), len(dates))
        self.assertIn("unknown", report["suspect_periods"][0]["reasons"][0])

    def test_dashboard_accepts_only_valid_monthly_parameters(self):
        from urbaneventkit_runner.dashboard.app import _parse_monthly_options
        self.assertEqual(_parse_monthly_options({"monthly_test_year":2024}), {"monthly_test_year":2024})
        for invalid in ({"monthly_future_window_months":1.5},{"unrelated":"x"}):
            with self.assertRaises(ValueError):
                _parse_monthly_options(invalid)


class AuditStageThreeTests(unittest.TestCase):
    def test_benchmarks_share_cells_targets_and_cutoffs(self):
        from urbaneventkit.modeling import evaluate_prioritization_benchmarks
        table = pd.DataFrame({"cutoff_date":["2023-09-30"]*4+["2023-10-31"]*4,
                              "event_count":[9,8,1,0]*2, "event_count_1y":[0,1,8,9]*2,
                              "priority_score_baseline":[4,3,2,1]*2, "future_event_count":[0,0,1,4]*2})
        result = evaluate_prioritization_benchmarks(table, [0.25])
        self.assertEqual(len(result),6)
        self.assertTrue(result.top_n_cells.eq(1).all())
        self.assertTrue(result.total_future_events.eq(5).all())
        self.assertEqual(set(result.method), {"historical_frequency","recent_frequency_1y","heuristic_baseline"})
        self.assertTrue(result.loc[result.method.eq("recent_frequency_1y"),"capture_delta_vs_historical"].gt(0).all())

    def test_asset_ablation_excludes_all_asset_predictors(self):
        from urbaneventkit.experimental.source_features import ablation_sets
        registry = {"event_count": {"sources": []}, "event_count_1y": {"sources": []},
                    "source_inventory_count": {"sources": ["inventory"]},
                    "source_inventory_density": {"sources": ["inventory"]}}
        groups = ablation_sets(registry)
        self.assertEqual(groups["target_only"], ["event_count", "event_count_1y"])
        self.assertEqual(set(groups["add_inventory"]) - set(groups["target_only"]),
                         {"source_inventory_count", "source_inventory_density"})

    def test_atomic_exports_preserve_existing_files_on_failure(self):
        from urbaneventkit.export import save_csv, save_gpkg
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"table.csv"
            path.write_text("old")
            with patch.object(pd.DataFrame,"to_csv", side_effect=RuntimeError("interrupted")):
                with self.assertRaises(RuntimeError):
                    save_csv(pd.DataFrame({"a":[1]}),path)
            self.assertEqual(path.read_text(),"old")
            gpkg = path.with_suffix(".gpkg")
            gpkg.write_bytes(b"old")
            with patch.object(gpd.GeoDataFrame,"to_file", side_effect=RuntimeError("interrupted")):
                with self.assertRaises(RuntimeError):
                    save_gpkg(gpd.GeoDataFrame(),gpkg,"events")
            self.assertEqual(gpkg.read_bytes(),b"old")

    def test_chunked_read_counts_original_rows_before_early_filters(self):
        from urbaneventkit.io import load_dataset
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"events.csv"
            pd.DataFrame({"Type":["Fire","Other","Fire","Other"]}).to_csv(path,index=False)
            config = {"local_path":str(path),"format":"csv","csv_chunksize":2,
                      "row_filters":[{"column":"Type","equals":"Fire"}]}
            result = load_dataset(config)
            self.assertEqual(len(result),2)
            self.assertEqual(result.attrs["read_original_rows"],4)
            config["row_filters"][0]["column"] = "missing"
            with self.assertRaisesRegex(ValueError,"BEFORE column_map"):
                load_dataset(config)

    def test_date_format_configuration(self):
        from urbaneventkit.cleaning import normalize_dates
        result = normalize_dates(pd.DataFrame({"event_date":["31/01/2023", "bad"]}), ["event_date"], {"event_date":"%d/%m/%Y"})
        self.assertEqual(result.event_date.iloc[0],pd.Timestamp("2023-01-31"))
        self.assertTrue(pd.isna(result.event_date.iloc[1]))

    def test_city_contracts_and_both_feature_profiles(self):
        from city_fixtures import city_config
        from urbaneventkit.modeling import build_supervised_grid_table_for_cutoff
        from urbaneventkit.validation import validate_city_config
        from shapely.geometry import box
        for city in ("with_assets", "events_only"):
            config = city_config(city)
            validate_city_config(config)
            profile = config["pipeline"]["feature_profile"]
            events = gpd.GeoDataFrame({"event_date": pd.to_datetime(["2023-01-01", "2024-01-01"])},
                                      geometry=[Point(1, 1)] * 2, crs=3857)
            boundary = gpd.GeoDataFrame(geometry=[box(0, 0, 10, 10)], crs=3857)
            assets = events.iloc[:1] if profile == "events_and_assets" else None
            grid = build_supervised_grid_table_for_cutoff(events, assets, boundary, "EPSG:3857", "2023-12-31",
                                                         cell_size=10, future_window_months=3)
            self.assertEqual(grid.feature_profile.iloc[0], profile)
            self.assertEqual(grid.future_window_end.iloc[0], pd.Timestamp("2024-03-31"))

    def test_jobs_recover_interrupted_status_and_cancel_queued(self):
        from urbaneventkit_runner.dashboard.jobs import JobManager, PipelineJob
        from dataclasses import asdict
        with tempfile.TemporaryDirectory() as directory:
            job = PipelineJob("job1","test","config.yaml",["grid"],["grid"],False,status="running")
            atomic_json(Path(directory)/"job1.json",asdict(job))
            manager = JobManager(state_dir=directory)
            try:
                self.assertEqual(manager.get_job("job1")["status"],"interrupted")
                manager._jobs["job2"] = PipelineJob("job2","test","config.yaml",["grid"],["grid"],False)
                self.assertIsNotNone(manager.cancel_job("job2"))
                manager._run_job("job2")
                self.assertEqual(manager.get_job("job2")["status"],"cancelled")
            finally:
                manager._executor.shutdown(wait=True)


    def test_real_worker_isolates_logs_and_preserves_global_stdout(self):
        from urbaneventkit_runner.dashboard.jobs import JobManager
        import time
        import sys
        import yaml
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            source.write_text("a\n1\n")
            config_path = root / "datasets.yaml"
            config_path.write_text(yaml.safe_dump({"city":"test", "datasets":{"events":{"local_path":str(source),"format":"csv"}},"pipeline":{}}))
            manager = JobManager(state_dir=root/"jobs")
            original = sys.stdout
            try:
                job = manager.create_job(city="test",config_path=config_path,selected_steps=["download"])
                deadline = time.monotonic()+20
                while time.monotonic()<deadline:
                    state = manager.get_job(job["id"])
                    if state["status"] not in {"queued","running"}:
                        break
                    time.sleep(0.02)
                self.assertEqual(state["status"],"completed",state)
                self.assertIs(sys.stdout,original)
                self.assertTrue(any("Using local dataset" in line for line in state["logs"]))
                self.assertTrue((root/"outputs/reports/test/manifests/download.json").exists())
            finally:
                manager._executor.shutdown(wait=True)

    def test_managed_execution_skips_current_and_marks_descendants_stale(self):
        from urbaneventkit.workflows import WORKFLOW_STEPS, WorkflowStep, run_workflow_step
        from urbaneventkit.manifests import apply_manifest_status
        from urbaneventkit.status import ArtifactStatus
        import yaml
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/"events.csv"
            source.write_text("x\n1\n")
            config_path = root/"datasets.yaml"
            raw = {"city":"test", "datasets":{"events":{"local_path":"events.csv","row_filters":[]}},"pipeline":{}}
            config_path.write_text(yaml.safe_dump(raw))
            calls = []
            def runner(path, overwrite, options):
                config = load_city_config(path)
                for target in output_paths(config,"intermediate"):
                    target.parent.mkdir(parents=True,exist_ok=True)
                    target.write_text("generated")
                calls.append(True)
            with patch.dict(WORKFLOW_STEPS,{"intermediate":WorkflowStep("intermediate","test","test",(),runner)}):
                run_workflow_step("intermediate",config_path)
                run_workflow_step("intermediate",config_path)
                self.assertEqual(len(calls),1)
                run_workflow_step("intermediate",config_path,overwrite=True)
                self.assertEqual(len(calls),2)
            config = load_city_config(config_path)
            stages = [ArtifactStatus(k,k,"ready","",()) for k in ("intermediate","grid","monthly","monthly_evaluation")]
            self.assertEqual(apply_manifest_status(config,stages)[0].state,"ready")
            raw["datasets"]["events"]["row_filters"]=[{"column":"Type","equals":"Fire"}]
            config_path.write_text(yaml.safe_dump(raw))
            self.assertTrue(all(stage.state=="stale" for stage in apply_manifest_status(load_city_config(config_path), stages)))


    def test_small_end_to_end_core_monthly_manifests_and_status(self):
        from urbaneventkit.workflows import run_workflow_step
        from urbaneventkit.status import inspect_city_config
        from shapely.geometry import box
        import yaml
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            city_dir = root/"config/cities/test"
            city_dir.mkdir(parents=True)
            boundary = gpd.GeoDataFrame(geometry=[box(0,0,20,10)],crs=3857)
            boundary.to_file(root/"boundary.gpkg",layer="boundary",driver="GPKG")
            dates = pd.date_range("2020-01-01", "2025-05-01", freq="MS")
            pd.DataFrame({"id":range(len(dates)),"date":dates,"type":["Fire"]*len(dates),"x":[1]*len(dates),"y":[1]*len(dates)}).to_csv(root/"events.csv",index=False)
            raw = {"city":"test","default_crs":"EPSG:3857","analysis_crs":"EPSG:3857",
                "boundary":{"local_path":"boundary.gpkg","format":"gpkg","layer":"boundary","schema":"boundary","geometry":{"type":"existing_geometry","crs":"EPSG:3857"}},
                "datasets":{"events":{"local_path":"events.csv","format":"csv","schema":"events","source_city":"test","source_dataset":"events",
                    "column_map":{"id":"event_id","date":"event_date","type":"event_type"},"date_columns":["event_date"],
                    "geometry":{"type":"coordinate_columns","longitude_column":"x","latitude_column":"y","crs":"EPSG:3857"}}},
                "pipeline":{"feature_profile":"event_only","dataset_roles":{"events":"events"},"cell_size":10,
                    "temporal_baseline_backtest":{"cutoff_start":"2023-09-30","cutoff_end":"2023-09-30","horizons_months":[3]},
                    "monthly_supervised_start":"2023-09-30","monthly_supervised_end":"2024-01-31","monthly_future_window_months":3,
                    "monthly_train_end":"2023-12-31","monthly_test_year":2024}}
            config_path=city_dir/"datasets.yaml"
            config_path.write_text(yaml.safe_dump(raw))
            import contextlib, io
            with contextlib.redirect_stdout(io.StringIO()):
                for step in ("download","intermediate","grid","baseline","monthly"):
                    run_workflow_step(step,config_path)
            status = inspect_city_config(config_path)
            self.assertTrue(status["valid"],status["validation_error"])
            states = {s["key"]:s["state"] for s in status["stages"]}
            self.assertTrue(all(states[k]=="ready" for k in ("intermediate","grid","baseline","monthly")),states)
            table = gpd.read_file(get_pipeline_path(load_city_config(config_path),"monthly_supervised_gpkg"))
            self.assertIn("future_window_end",table)
            metrics = pd.read_csv(get_pipeline_path(load_city_config(config_path),"temporal_baseline_csv"))
            self.assertEqual(set(metrics.method),{"heuristic_baseline","historical_frequency","recent_frequency_1y"})
            raw["datasets"]["events"]["row_filters"]=[{"column":"type","equals":"Other"}]
            config_path.write_text(yaml.safe_dump(raw))
            status = inspect_city_config(config_path)
            states = {s["key"]:s["state"] for s in status["stages"]}
            self.assertTrue(all(states[k]=="stale" for k in ("intermediate","grid","baseline","monthly")),states)
            stale_paths={a["path"] for a in status["outputs"] if a["state"]=="stale"}
            self.assertIn(str(get_pipeline_path(load_city_config(config_path),"monthly_supervised_gpkg")),stale_paths)


    def test_concurrent_writers_to_same_city_are_rejected(self):
        from urbaneventkit_runner.dashboard.jobs import JobManager
        import yaml
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory)/"datasets.yaml"
            config_path.write_text(yaml.safe_dump({"city":"test","datasets":{},"pipeline":{}}))
            manager = JobManager()
            try:
                with patch.object(manager._executor,"submit"):
                    manager.create_job(city="test",config_path=config_path,selected_steps=["download"])
                    with self.assertRaisesRegex(ValueError,"active job"):
                        manager.create_job(city="test",config_path=config_path,selected_steps=["download"])
            finally:
                manager._executor.shutdown(wait=True)


    def test_weather_resolves_paths_against_config_owner(self):
        from urbaneventkit.weather import load_daily_weather
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"weather.csv"
            pd.DataFrame({"DATE":["31/01/2023"],"PRCP":[10]}).to_csv(path,index=False)
            table=load_daily_weather({"_project_root":directory,"local_path":"weather.csv","date_format":"%d/%m/%Y"})
            self.assertEqual(table.date.iloc[0],pd.Timestamp("2023-01-31"))
