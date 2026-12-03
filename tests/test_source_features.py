"""Generic point-source features, temporal availability and source ablations."""
import contextlib
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml
from shapely.geometry import Point, box
from threadpoolctl import threadpool_limits

from urbaneventkit.experimental.source_features import (
    source_specs, add_source_features, add_interactions, ablation_sets, read_registry,
)
from urbaneventkit.experimental.model_experiments import _monthly_predictors
from urbaneventkit.pipeline_config import get_pipeline_path, load_city_config
from urbaneventkit.manifests import manifest_valid, provenance
from urbaneventkit.workflows import run_workflow_step


class SourceFeatureTests(unittest.TestCase):
    def grid(self):
        return gpd.GeoDataFrame({"grid_id": [0, 1], "area_sq_km": [1., 1.]},
                                geometry=[box(0, 0, 10, 10), box(10, 0, 20, 10)], crs=3857)

    def test_availability_windows_and_independent_sources(self):
        frame = gpd.GeoDataFrame({"event_date": ["2023-01-30", "2023-01-30", "2023-02-01", "2022-01-01"],
                                  "published": ["2023-01-31 23:59", "2023-02-01", "2023-01-31", None]},
                                 geometry=[Point(5, 5)] * 4, crs=3857)
        spec = {"type": "point_events", "windows_days": [30], "available_at_column": "published"}
        # Mixed timestamp formats must already be canonical datetimes after normalization.
        frame["published"] = pd.to_datetime(frame.published, format="mixed")
        table, registry = add_source_features(self.grid(), frame, "a", spec, "2023-01-31")
        self.assertEqual(table.source_a_count.tolist(), [1, 0])
        self.assertEqual(table.source_a_count_30d.tolist(), [1, 0])
        self.assertEqual(registry["source_a_count"]["sources"], ["a"])
        with self.assertRaisesRegex(ValueError, "Missing availability"):
            add_source_features(self.grid(), frame.drop(columns="published"), "a", spec, "2023-01-31")

    def test_empty_events_assets_and_reprojection(self):
        empty = gpd.GeoDataFrame({"event_date": pd.Series(dtype="datetime64[ns]")}, geometry=[], crs=4326)
        table, _ = add_source_features(self.grid(), empty, "a", {"type": "point_events", "windows_days": []}, "2023-01-31")
        self.assertEqual(table.source_a_count.sum(), 0)
        self.assertTrue(table.source_a_days_since_last.isna().all())
        assets = gpd.GeoDataFrame({"known": pd.to_datetime(["2023-01-01", "2024-01-01"])},
                                  geometry=[Point(5, 5), Point(15, 5)], crs=3857).to_crs(4326)
        table, _ = add_source_features(self.grid(), assets, "b", {"type": "point_assets", "available_at_column": "known"}, "2023-01-31")
        self.assertEqual(table.source_b_count.tolist(), [1, 0])

    def test_coverage_actions_preserve_zero_and_unknown(self):
        frame = gpd.GeoDataFrame({"event_date": pd.to_datetime(["2023-03-22"] * 30)},
                                 geometry=[Point(5, 5)] * 30, crs=3857)
        intervals = [{"start": "2023-03-22", "end": "2023-03-31"}]
        for action in ("warn", "mask"):
            records = []
            spec = {"type": "point_events", "windows_days": [7, 90],
                    "temporal_coverage": {"action": action, "intervals": intervals}}
            table, registry = add_source_features(self.grid(), frame, "a", spec, "2023-03-31",
                                                  coverage_records=records)
            self.assertEqual(table.source_a_count_7d.tolist(), [0, 0])
            self.assertEqual(table.source_a_count.tolist(), [30, 0])
            complete, partial = records
            self.assertEqual((complete["status"], complete["applied_action"]), ("complete", None))
            self.assertEqual((partial["status"], partial["covered_days"], partial["applied_action"]),
                             ("partial", 10, action))
            self.assertAlmostEqual(partial["coverage_fraction"], 10 / 90)
            if action == "mask":
                self.assertTrue(table.source_a_count_90d.isna().all())
                self.assertTrue(registry["source_a_count_90d"]["coverage_masked"])
            else:
                self.assertEqual(table.source_a_count_90d.tolist(), [30, 0])

        records = []
        spec["temporal_coverage"] = {"action": "mask"}
        table, _ = add_source_features(self.grid(), frame, "a", spec, "2023-03-31", coverage_records=records)
        self.assertTrue(table.source_a_count_7d.isna().all())
        self.assertEqual(records[0]["status"], "unknown")
        self.assertIsNone(records[0]["coverage_fraction"])
        spec["temporal_coverage"] = {"action": "error"}
        with self.assertRaisesRegex(ValueError, "Source a.*unknown.*7-day.*2023-03-31"):
            add_source_features(self.grid(), frame, "a", spec, "2023-03-31")

    def test_coverage_interval_union_and_threshold(self):
        config = {"datasets": {"a": {"schema": "auxiliary_events"}}, "pipeline": {"feature_sources": {
            "a": {"dataset": "a", "type": "point_events", "windows_days": [10], "temporal_coverage": {
                "action": "error", "min_coverage": 0.8, "intervals": [
                    {"start": "2023-03-28", "end": "2023-04-02"},
                    {"start": date(2023, 3, 21), "end": "2023-03-24"},
                    {"start": "2023-03-23", "end": "2023-03-25"},
                ]}}}}}
        spec = source_specs(config)["a"]
        frame = gpd.GeoDataFrame({"event_date": pd.to_datetime(["2023-03-21 23:59:59", "2023-03-22 00:00:00",
                                                                 "2023-03-31 23:59:59", "2023-04-01 00:00:00"])},
                                 geometry=[Point(5, 5)] * 4, crs=3857)
        records = []
        table, _ = add_source_features(self.grid(), frame, "a", spec, "2023-03-31", coverage_records=records)
        self.assertEqual(table.source_a_count_10d.tolist(), [2, 0])
        self.assertEqual(records[0]["covered_days"], 8)
        self.assertEqual(records[0]["status"], "partial")
        self.assertTrue(records[0]["meets_minimum"])
        self.assertIsNone(records[0]["applied_action"])

        spec["temporal_coverage"]["intervals"] = []
        with self.assertRaisesRegex(ValueError, "partial.*coverage fraction 0.0"):
            add_source_features(self.grid(), frame, "a", spec, "2023-03-31")

    def test_monthly_predictors_keep_coverage_masks(self):
        frame = pd.DataFrame({"count": [float("nan"), 0], "interaction": [float("nan"), 0],
                              "legacy": [float("nan"), 2]})
        predictors = _monthly_predictors(frame, list(frame), frozenset({"count", "interaction"}))
        self.assertTrue(predictors.loc[0, ["count", "interaction"]].isna().all())
        self.assertEqual(predictors.loc[1, "count"], 0)
        self.assertEqual(predictors.legacy.tolist(), [0, 2])

    def test_interaction_dependency_closure_and_deduplication(self):
        registry = {"event_count": {"sources": []}, "a": {"sources": ["a"]}, "b": {"sources": ["b"]}}
        table, registry = add_interactions(pd.DataFrame({"event_count": [1], "a": [2], "b": [0]}), registry,
                                           [{"name": "ab", "inputs": ["a", "b"]},
                                            {"name": "ratio", "inputs": ["ab", "b"], "operation": "ratio"}])
        self.assertEqual(registry["ratio"]["sources"], ["a", "b"])
        self.assertTrue(table.ratio.isna().all())
        experiments = ablation_sets(registry)
        self.assertEqual(experiments["target_only"], ["event_count"])
        self.assertNotIn("ab", experiments["add_a"])
        self.assertIn("ab", experiments["all_sources"])
        self.assertEqual(len(experiments), 4)
        self.assertEqual(len(ablation_sets({"event_count": {"sources": []}})), 1)
        with self.assertRaisesRegex(ValueError, "unregistered"):
            add_interactions(table, registry, [{"name": "leak", "inputs": ["a", "future_event_count"]}])

    def test_invalid_configuration(self):
        config = {"datasets": {"a": {"schema": "auxiliary_events"}}, "pipeline": {"feature_sources": {
            "a": {"dataset": "a", "type": "point_events", "windows_days": [30]}}}}
        self.assertEqual(source_specs(config)["a"]["datasets"], ["a"])
        for update in ({"type": "lines"}, {"dataset": "missing"}, {"windows_days": [0]}, {"windows_days": [True]},
                       {"temporal_coverage": {"action": "median"}}, {"temporal_coverage": {"min_coverage": True}},
                       {"temporal_coverage": {"min_coverage": 0}}, {"temporal_coverage": {"min_coverage": 1.01}},
                       {"temporal_coverage": {"intervals": None}},
                       {"temporal_coverage": {"intervals": [{"start": "2024-02-30", "end": "2024-03-01"}]}},
                       {"temporal_coverage": {"intervals": [{"start": "2024-03-02", "end": "2024-03-01"}]}}):
            bad = json.loads(json.dumps(config))
            bad["pipeline"]["feature_sources"]["a"].update(update)
            with self.assertRaises(ValueError):
                source_specs(bad)

    def test_rejected_invalid_availability_and_unsupported_geometry(self):
        frame = gpd.GeoDataFrame({"event_date": pd.to_datetime(["2023-01-01"]), "known": ["invalid"]},
                                 geometry=[Point(5, 5)], crs=3857)
        with self.assertRaises(ValueError):
            add_source_features(self.grid(), frame, "a", {"type": "point_events", "available_at_column": "known"}, "2023-01-31")
        with self.assertRaisesRegex(ValueError, "point geometry"):
            add_source_features(self.grid(), self.grid(), "a", {"type": "point_assets"}, "2023-01-31")

    def test_target_registry_excludes_unregistered_columns_and_labels(self):
        from urbaneventkit.experimental.source_features import base_registry
        table = pd.DataFrame({"event_count": [1], "cutoff_month": [2], "asset_count": [3],
                              "trash_event_count": [5], "future_event_count": [7]})
        registry = base_registry(table)
        self.assertEqual(list(registry), ["event_count", "cutoff_month"])
        self.assertTrue(all(not entry["sources"] for entry in registry.values()))
        self.assertEqual(ablation_sets(registry), {"target_only": ["event_count", "cutoff_month"]})

    def test_native_workflow_two_auxiliary_sources_and_two_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_dir = root / "config/cities/toy"
            config_dir.mkdir(parents=True)
            gpd.GeoDataFrame(geometry=[box(0, 0, 20, 20)], crs=3857).to_file(root / "boundary.gpkg", layer="boundary")
            records = []
            for month in pd.date_range("2020-01-01", "2025-05-01", freq="MS"):
                for x, y, count in ((5, 5, 4), (15, 5, 2), (5, 15, 1)):
                    for number in range(count):
                        records.append({"event_id": str(len(records)), "event_type": "example",
                                        "event_date": month + pd.Timedelta(days=14, hours=number), "x": x, "y": y})
            events = pd.DataFrame(records)
            geometry = {"type": "coordinate_columns", "longitude_column": "x", "latitude_column": "y", "crs": "EPSG:3857"}
            datasets = {}
            for name, schema in (("events", "events"), ("observations_a", "auxiliary_events"), ("observations_b", "auxiliary_events")):
                frame = events.copy()
                if name == "observations_b":
                    frame.x = 15
                frame["published"] = frame.event_date + pd.Timedelta(days=20)
                frame.to_csv(root / f"{name}.csv", index=False)
                datasets[name] = {"local_path": f"{name}.csv", "format": "csv", "schema": schema,
                                  "source_city": "toy", "source_dataset": name, "geometry": geometry,
                                  "date_columns": ["event_date", "published"]}
            for name in ("inventory_a", "inventory_b"):
                pd.DataFrame({"asset_id": ["1"], "asset_type": ["example"], "x": [5], "y": [5]}).to_csv(root / f"{name}.csv", index=False)
                datasets[name] = {"local_path": f"{name}.csv", "format": "csv", "schema": "asset_points",
                                  "source_city": "toy", "source_dataset": name, "geometry": geometry}
            raw = {"city": "toy", "default_crs": "EPSG:3857", "analysis_crs": "EPSG:3857", "datasets": datasets,
                   "boundary": {"local_path": "boundary.gpkg", "format": "gpkg", "schema": "boundary", "layer": "boundary",
                                "geometry": {"type": "existing_geometry", "crs": "EPSG:3857"}},
                   "pipeline": {"feature_profile": "event_only", "dataset_roles": {"events": "events", "assets": None}, "cell_size": 10,
                                "monthly_supervised_start": "2022-01-31", "monthly_supervised_end": "2024-02-29",
                                "monthly_future_window_months": 1, "monthly_train_end": "2023-12-31", "monthly_test_year": 2024,
                                "feature_sources": {
                                    "a": {"type": "point_events", "dataset": "observations_a", "windows_days": [30],
                                          "available_at_column": "published", "temporal_coverage": {"action": "mask",
                                              "intervals": [{"start": "2022-06-01", "end": "2024-01-31"}]}},
                                    "b": {"type": "point_events", "dataset": "observations_b", "windows_days": [90]},
                                    "inventory_a": {"type": "point_assets", "dataset": "inventory_a"},
                                    "inventory_b": {"type": "point_assets", "dataset": "inventory_b"}},
                                "feature_interactions": [{"name": "a_b", "inputs": ["source_a_count_30d", "source_b_count_90d"]}]}}
            path = config_dir / "datasets.yaml"
            path.write_text(yaml.safe_dump(raw), encoding="utf-8")
            with threadpool_limits(limits=1), contextlib.redirect_stdout(io.StringIO()):
                for step in ("download", "intermediate", "monthly", "monthly_evaluation", "ablation"):
                    run_workflow_step(step, path)
            config = load_city_config(path)
            table_path = get_pipeline_path(config, "monthly_supervised_gpkg")
            table = gpd.read_file(table_path)
            registry = read_registry(config, table)
            self.assertEqual(registry["a_b"]["sources"], ["a", "b"])
            self.assertTrue(registry["a_b"]["coverage_masked"])
            self.assertIn("source_inventory_b_count", registry)
            self.assertTrue((table.source_a_count_30d < table.source_b_count_90d).any())
            february = table.loc[pd.to_datetime(table.cutoff_date) == pd.Timestamp("2024-02-29")]
            self.assertFalse(february.empty)
            self.assertTrue(february[["source_a_count_30d", "a_b"]].isna().all().all())
            self.assertTrue(february.source_b_count_90d.notna().all())
            from urbaneventkit.temporal import temporal_report_path
            reports = json.loads(temporal_report_path(config).read_text())["source_window_coverage"]
            self.assertEqual(len(reports), 2 * table.cutoff_date.nunique())
            self.assertIn(("a", "partial", "mask"), {(r["source"], r["status"], r["applied_action"]) for r in reports})
            self.assertIn(("b", "unknown", "warn"), {(r["source"], r["status"], r["applied_action"]) for r in reports})
            plan_path = get_pipeline_path(config, "ablation_output_dir") / "source_ablation_plan.json"
            plan = json.loads(plan_path.read_text())
            self.assertNotIn("a_b", plan["experiments"]["without_a"])
            summary = pd.read_csv(plan_path.with_name("monthly_ablation_regression_metrics.csv"))
            self.assertEqual(set(summary.experiment), set(plan["experiments"]))
            self.assertEqual(summary.groupby("experiment").total_cells.first().nunique(), 1)
            self.assertEqual(summary.groupby("experiment").total_future_events.first().nunique(), 1)
            self.assertTrue(all(manifest_valid(config, step) for step in ("monthly", "monthly_evaluation", "ablation")))
            from urbaneventkit.status import inspect_city_config
            status = inspect_city_config(path)
            stages = {s["key"]: s for s in status["stages"]}
            self.assertTrue(all(stages[s]["state"] == "ready" for s in ("monthly", "monthly_evaluation", "ablation")))
            before = provenance(config, "monthly")["fingerprint"]
            config["pipeline"]["feature_sources"]["a"]["temporal_coverage"]["action"] = "error"
            self.assertNotEqual(before, provenance(config, "monthly")["fingerprint"])
            with self.assertRaisesRegex(ValueError, "configuration changed"):
                read_registry(config, table)
            previous_table = table_path.stat().st_mtime_ns
            previous_report = temporal_report_path(config).read_bytes()
            raw["pipeline"]["feature_sources"]["a"]["temporal_coverage"]["action"] = "error"
            path.write_text(yaml.safe_dump(raw), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "Source a.*30-day"):
                run_workflow_step("monthly", path)
            self.assertEqual(table_path.stat().st_mtime_ns, previous_table)
            self.assertEqual(temporal_report_path(config).read_bytes(), previous_report)
            self.assertFalse(manifest_valid(config, "monthly"))
