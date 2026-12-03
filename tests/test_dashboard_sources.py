"""Dashboard source editing persists the canonical monthly experiment contract."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from urbaneventkit_runner.dashboard import create_app
from urbaneventkit.pipeline_config import load_city_config
from urbaneventkit.experimental.source_features import feature_catalog, ablation_sets
from urbaneventkit_runner.dashboard.jobs import JobManager, PipelineJob


class DashboardSourceTests(unittest.TestCase):
    def setup_city(self, root):
        directory = root / "config/cities/toy"
        directory.mkdir(parents=True)
        geometry = {"type": "coordinate_columns", "longitude_column": "x", "latitude_column": "y", "crs": "EPSG:3857"}
        datasets = {}
        for name, schema in (("target", "events"), ("a", "auxiliary_events"), ("b", "auxiliary_events")):
            (root / f"{name}.csv").write_text("event_id,event_date,event_type,published_at,x,y\n1,2023-01-01,example,2023-01-02,5,5\n")
            datasets[name] = {"local_path": f"{name}.csv", "format": "csv", "schema": schema,
                              "source_city": "toy", "source_dataset": name, "geometry": geometry,
                              "date_columns": ["event_date", "published_at"]}
        (root / "inventory.csv").write_text("asset_id,asset_type,x,y\n1,example,5,5\n")
        datasets["inventory"] = {"local_path": "inventory.csv", "format": "csv", "schema": "asset_points",
                                 "source_city": "toy", "source_dataset": "inventory", "geometry": geometry}
        config = {"city": "toy", "default_crs": "EPSG:3857", "analysis_crs": "EPSG:3857", "datasets": datasets,
                  "boundary": {"local_path": "boundary.geojson", "format": "geojson", "schema": "boundary",
                               "geometry": {"type": "existing_geometry", "crs": "EPSG:3857"}},
                  "pipeline": {"feature_profile": "event_only", "dataset_roles": {"events": "target", "assets": None},
                               "cell_size": 10, "monthly_train_end": "2022-12-31", "monthly_test_year": 2023}}
        path = directory / "datasets.yaml"
        path.write_text(yaml.safe_dump(config))
        return path, create_app(project_root=root).test_client()

    def payload(self):
        return {"sources": [
            {"id": "a", "type": "point_events", "datasets": ["a"], "windows_days": [30], "available_at_column": "published_at"},
            {"id": "b", "type": "point_events", "datasets": ["b"], "windows_days": [90]},
            {"id": "inventory", "type": "point_assets", "datasets": ["inventory"]}],
            "interactions": [{"name": "a_b", "inputs": ["source_a_count_30d", "source_b_count_90d"], "operation": "product"}],
            "strategies": ["target_only", "add_one_source", "leave_one_source_out", "all_sources"]}

    def test_page_preview_save_reload_and_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, client = self.setup_city(root)
            page = client.get("/cities/toy/sources")
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"Availability date column", page.data)
            self.assertIn(b"Reviewed coverage periods", page.data)
            self.assertIn(b"Preview experiments", page.data)
            self.assertIn(b"/cities/toy/sources", client.get("/cities/toy").data)
            before = path.read_bytes()
            payload = self.payload()
            policy = {"action": "mask", "min_coverage": 0.9,
                      "intervals": [{"start": "2023-01-01", "end": "2023-03-31"}]}
            payload["sources"][0]["temporal_coverage"] = policy
            preview = client.post("/api/cities/toy/sources/preview", json=payload)
            self.assertEqual(preview.status_code, 200, preview.get_json())
            self.assertEqual(path.read_bytes(), before)
            result = preview.get_json()
            self.assertEqual(result["features"]["a_b"]["sources"], ["a", "b"])
            self.assertTrue(result["features"]["a_b"]["coverage_masked"])
            self.assertNotIn("a_b", result["experiments"]["without_a"])
            save = client.post("/api/cities/toy/sources/save", json=payload)
            self.assertEqual(save.status_code, 200, save.get_json())
            config = load_city_config(path)
            self.assertEqual(config["pipeline"]["feature_sources"]["a"]["temporal_coverage"], policy)
            registry = feature_catalog(config)
            self.assertEqual(result["features"], registry)
            self.assertEqual(result["experiments"], ablation_sets(registry))
            self.assertEqual(config["pipeline"]["dataset_roles"], {"events": "target", "assets": None})
            state_page = client.get("/cities/toy/sources").data
            self.assertIn(b'"id": "inventory"', state_page)
            self.assertIn(b'"a_b"', state_page)
            self.assertIn(b'"end": "2023-03-31"', state_page)
            empty = {"sources": [], "interactions": [], "strategies": ["target_only"]}
            self.assertEqual(client.post("/api/cities/toy/sources/save", json=empty).status_code, 200)
            self.assertEqual(load_city_config(path)["pipeline"]["feature_sources"], {})
            self.assertFalse((root / "outputs/reports").exists())

    def test_invalid_edits_do_not_replace_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, client = self.setup_city(root)
            before = path.read_bytes()
            cases = []
            duplicate = self.payload(); duplicate["sources"].append(duplicate["sources"][0]); cases.append(duplicate)
            missing = self.payload(); missing["sources"][0]["available_at_column"] = "missing"; cases.append(missing)
            incompatible = self.payload(); incompatible["sources"][0]["datasets"] = ["inventory"]; cases.append(incompatible)
            leakage = self.payload(); leakage["interactions"][0]["inputs"][0] = "future_event_count"; cases.append(leakage)
            stale_interaction = self.payload(); stale_interaction["sources"].pop(0); cases.append(stale_interaction)
            strategies = self.payload(); strategies["strategies"] = []; cases.append(strategies)
            invalid_coverage = self.payload()
            invalid_coverage["sources"][0]["temporal_coverage"] = {"min_coverage": 2}
            cases.append(invalid_coverage)
            asset_coverage = self.payload()
            asset_coverage["sources"][2]["temporal_coverage"] = {"action": "warn"}
            cases.append(asset_coverage)
            for payload in cases:
                response = client.post("/api/cities/toy/sources/save", json=payload)
                self.assertEqual(response.status_code, 422, response.get_json())
                self.assertEqual(path.read_bytes(), before)
            self.assertEqual(client.get("/cities/missing/sources").status_code, 404)

    def test_pending_source_rejected_and_auxiliary_contract_upload_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            path, client = self.setup_city(Path(directory))
            response = client.post("/api/cities/toy/datasets/upload", data={
                "dataset_name": "extra", "schema": "auxiliary_events",
                "dataset": (io.BytesIO(b"event_id,event_date,event_type,x,y\n1,2023-01-01,example,5,5\n"), "extra.csv")})
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertIn(b"event_date", client.get(response.get_json()["redirect"]).data)
            payload = {"sources": [{"id": "extra", "type": "point_events", "dataset": "extra"}],
                       "strategies": ["target_only", "all_sources"], "interactions": []}
            response = client.post("/api/cities/toy/sources/save", json=payload)
            self.assertEqual(response.status_code, 422)
            self.assertIn("Map dataset extra", response.get_json()["error"])

    def test_configuration_edits_blocked_during_job(self):
        with tempfile.TemporaryDirectory() as directory:
            path, client = self.setup_city(Path(directory))
            with patch.object(JobManager, "edit_configuration", side_effect=ValueError("active city job")):
                response = client.post("/api/cities/toy/sources/save", json=self.payload())
                self.assertEqual(response.status_code, 422)
                self.assertIn("active city job", response.get_json()["error"])
            manager = JobManager()
            manager._jobs["test"] = PipelineJob("test", "toy", str(path), [], [], False)
            with self.assertRaisesRegex(ValueError, "active city job"):
                with manager.edit_configuration(path):
                    self.fail("Active city edit must be blocked.")
