from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

import yaml

from city_fixtures import write_city_fixtures
from urbaneventkit_runner.dashboard import create_app
from urbaneventkit_runner.dashboard.app import _baseline_form_options, _parse_baseline_options
from urbaneventkit.pipeline_config import load_city_config
from urbaneventkit.validation import validate_city_config


class DashboardTests(unittest.TestCase):
    @staticmethod
    def _city_sources(include_assets=False):
        boundary = b'{"type":"FeatureCollection","features":[{"type":"Feature","properties":{},"geometry":{"type":"Polygon","coordinates":[[[-99.2,19.3],[-99.0,19.3],[-99.0,19.5],[-99.2,19.5],[-99.2,19.3]]]}}]}'
        data = {
            "city": "test_city", "display_name": "Test City",
            "boundary": (io.BytesIO(boundary), "boundary.geojson"),
            "events": (io.BytesIO(b"id,date,kind,lon,lat\nE1,2024-01-01,fire,-99.1,19.4\n"), "events.csv"),
        }
        if include_assets:
            data["assets"] = (io.BytesIO(b"id,kind,lon,lat\nA1,station,-99.1,19.4\n"), "assets.csv")
        return data

    def test_create_city_maps_required_events_and_optional_assets(self):
        for include_assets in (False, True):
            with self.subTest(assets=include_assets), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                client = create_app(project_root=root).test_client()
                page = client.get("/cities/new")
                self.assertEqual(page.status_code, 200)
                self.assertIn(b"Events", page.data)
                response = client.post("/api/cities/create", data=self._city_sources(include_assets))
                self.assertEqual(response.status_code, 200, response.get_json())
                config_path = root / "config/cities/test_city/datasets.yaml"
                config = load_city_config(config_path)
                self.assertEqual(config["pipeline"]["feature_profile"], "events_and_assets" if include_assets else "event_only")
                self.assertEqual(config["pipeline"]["dataset_roles"]["assets"], "assets" if include_assets else None)
                self.assertEqual(config["analysis_crs"], "EPSG:32614")
                with self.assertRaisesRegex(ValueError, "requires column mapping"):
                    validate_city_config(config)
                mapper = client.get(response.get_json()["redirect"])
                self.assertEqual(mapper.status_code, 200)
                geometry = {"type": "coordinate_columns", "longitude_column": "lon", "latitude_column": "lat", "crs": "EPSG:4326"}
                save = client.post("/api/cities/test_city/datasets/events/save-mapping", json={
                    "column_map": {"id": "event_id", "date": "event_date", "kind": "event_type"},
                    "geometry": geometry, "magnitude_normalization": {"method": "none"},
                })
                self.assertEqual(save.status_code, 200, save.get_json())
                if include_assets:
                    self.assertEqual(save.get_json()["redirect"], "/cities/test_city/datasets/assets/map")
                    with self.assertRaisesRegex(ValueError, "requires column mapping"):
                        validate_city_config(load_city_config(config_path))
                    save = client.post("/api/cities/test_city/datasets/assets/save-mapping", json={
                        "column_map": {"id": "asset_id", "kind": "asset_type"}, "geometry": geometry,
                    })
                    self.assertEqual(save.status_code, 200, save.get_json())
                self.assertEqual(save.get_json()["redirect"], "/cities/test_city")
                validate_city_config(load_city_config(config_path))
                download = client.get("/api/cities/test_city/configuration")
                self.assertEqual(download.status_code, 200)
                self.assertIn("attachment", download.headers["Content-Disposition"])
                self.assertEqual(yaml.safe_load(download.data)["city"], "test_city")
                download.close()
                if not include_assets:
                    added = client.post("/api/cities/test_city/datasets/upload", data={
                        "dataset_name": "stations", "schema": "asset_points", "use_as_assets": "true",
                        "dataset": (io.BytesIO(b"id,kind,lon,lat\nA1,station,-99.1,19.4\n"), "assets.csv"),
                    })
                    self.assertEqual(added.status_code, 200, added.get_json())
                    config = load_city_config(config_path)
                    self.assertEqual(config["pipeline"]["feature_profile"], "events_and_assets")
                    self.assertEqual(config["pipeline"]["dataset_roles"]["assets"], "stations")
                    saved_asset = client.post("/api/cities/test_city/datasets/stations/save-mapping", json={
                        "column_map": {"id": "asset_id", "kind": "asset_type"}, "geometry": geometry,
                    })
                    self.assertEqual(saved_asset.status_code, 200, saved_asset.get_json())
                    validate_city_config(load_city_config(config_path))
                duplicate = client.post("/api/cities/create", data=self._city_sources())
                self.assertEqual(duplicate.status_code, 409)

    def test_create_city_rejects_invalid_sources_without_writing_config(self):
        for invalid in ("missing_events", "bad_boundary", "empty_events", "bad_crs", "invalid_city", "bad_assets"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                client = create_app(project_root=root).test_client()
                data = self._city_sources()
                if invalid == "missing_events":
                    del data["events"]
                elif invalid == "bad_boundary":
                    data["boundary"] = (io.BytesIO(b'{"type":"FeatureCollection","features":[]}'), "boundary.geojson")
                elif invalid == "empty_events":
                    data["events"] = (io.BytesIO(b"id,date,kind,lon,lat\n"), "events.csv")
                elif invalid == "bad_crs":
                    data["analysis_crs"] = "EPSG:4326"
                elif invalid == "invalid_city":
                    data["city"] = "../outside"
                elif invalid == "bad_assets":
                    data["assets"] = (io.BytesIO(b"not a GeoPackage"), "assets.gpkg")
                response = client.post("/api/cities/create", data=data)
                self.assertEqual(response.status_code, 422, response.get_json())
                self.assertFalse((root / "data_raw/test_city").exists())
                self.assertFalse((root / "config/cities/test_city").exists())

    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.project_root = Path(directory.name)
        cls.config_root = write_city_fixtures(cls.project_root)
        cls.app = create_app(project_root=cls.project_root)
        cls.app.config.update(TESTING=True)
        cls.client = cls.app.test_client()

    def test_city_index_and_detail_render(self) -> None:
        index = self.client.get("/")
        detail = self.client.get("/cities/with_assets")
        self.assertEqual(index.status_code, 200)
        self.assertIn(b"City With Assets", index.data)
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"Workflow", detail.data)
        self.assertIn(b"Copy path", detail.data)
        self.assertIn(b"data-stage-detail", detail.data)
        self.assertIn(b"Dataset adapters", detail.data)
        self.assertIn(b"Map columns", detail.data)
        self.assertNotIn(b"Open Folder", detail.data)

    def test_dataset_mapper_renders_existing_column_mapping(self) -> None:
        response = self.client.get(
            "/cities/events_only/datasets/reports_current/map"
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Assign canonical meaning", response.data)
        self.assertIn(b"reported_at", response.data)
        self.assertIn(b'value="event_date" selected', response.data)
        self.assertIn(b"Validate preview", response.data)

    def test_mapping_preview_validates_existing_dataset_adapter(self) -> None:
        config = load_city_config(self.config_root / "events_only" / "datasets.yaml")
        dataset = config["datasets"]["reports_current"]
        response = self.client.post(
            "/api/cities/events_only/datasets/reports_current/preview-mapping",
            json={
                "column_map": dataset["column_map"],
                "geometry": dataset["geometry"],
                "magnitude_normalization": {"method": "none"},
            },
        )
        payload = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["ok"])
        self.assertGreater(payload["normalized_rows"], 0)
        self.assertIn("event_date", payload["normalized_columns"])
        self.assertIn("column_map:", payload["yaml"])

    def test_upload_dataset_creates_pending_adapter_and_opens_mapper(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            project_root = Path(temporary_directory)
            city_root = project_root / "config" / "cities" / "test_city"
            city_root.mkdir(parents=True)
            config_path = city_root / "datasets.yaml"
            config_path.write_text(
                yaml.safe_dump(
                    {
                        "city": "test_city",
                        "display_name": "Test City",
                        "default_crs": "EPSG:4326",
                        "analysis_crs": "EPSG:32614",
                        "boundary": {
                            "local_path": "data_raw/test_city/boundary.geojson",
                            "format": "geojson",
                            "schema": "boundary",
                            "geometry": {
                                "type": "existing_geometry",
                                "crs": "EPSG:4326",
                            },
                        },
                        "datasets": {
                            "existing_events": {
                                "local_path": "data_raw/test_city/existing.csv",
                                "format": "csv",
                                "schema": "events",
                                "source_city": "test_city",
                                "source_dataset": "existing_events",
                                "geometry": {
                                    "type": "coordinate_columns",
                                    "longitude_column": "lon",
                                    "latitude_column": "lat",
                                    "crs": "EPSG:4326",
                                },
                                "column_map": {},
                            }
                        },
                        "pipeline": {
                            "feature_profile": "event_only",
                            "dataset_roles": {
                                "events": "existing_events",
                                "assets": None,
                            },
                        },
                    },
                    sort_keys=False,
                ),
                encoding="utf-8",
            )
            app = create_app(
                project_root=project_root,
                config_root=project_root / "config" / "cities",
            )
            app.config.update(TESTING=True)
            client = app.test_client()

            response = client.post(
                "/api/cities/test_city/datasets/upload",
                data={
                    "dataset_name": "fire_incidents",
                    "schema": "events",
                    "dataset": (
                        io.BytesIO(b"incident_id,reported_at,kind,lon,lat\nF-1,2024-01-01,fire,-99.1,19.4\n"),
                        "incidents.csv",
                    ),
                },
                content_type="multipart/form-data",
            )
            payload = response.get_json()

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                payload["redirect"],
                "/cities/test_city/datasets/fire_incidents/map",
            )
            saved = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            adapter = saved["datasets"]["fire_incidents"]
            self.assertEqual(adapter["mapping_status"], "pending")
            self.assertEqual(adapter["schema"], "events")
            self.assertTrue(
                (project_root / adapter["local_path"]).is_file()
            )

            mapper = client.get(payload["redirect"])
            self.assertEqual(mapper.status_code, 200)
            self.assertIn(b"reported_at", mapper.data)
            self.assertIn(b'value="coordinate_columns" selected', mapper.data)

            save = client.post(
                "/api/cities/test_city/datasets/fire_incidents/save-mapping",
                json={
                    "column_map": {
                        "incident_id": "event_id",
                        "reported_at": "event_date",
                        "kind": "event_type",
                    },
                    "geometry": {
                        "type": "coordinate_columns",
                        "longitude_column": "lon",
                        "latitude_column": "lat",
                        "crs": "EPSG:4326",
                    },
                    "magnitude_normalization": {"method": "none"},
                },
            )
            self.assertEqual(save.status_code, 200, save.get_json())
            saved = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            adapter = saved["datasets"]["fire_incidents"]
            self.assertNotIn("mapping_status", adapter)
            self.assertEqual(adapter["column_map"]["reported_at"], "event_date")

    def test_status_api_returns_stages_and_outputs(self) -> None:
        response = self.client.get("/api/cities/with_assets/status")
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["valid"])
        self.assertTrue(payload["stages"])
        self.assertIsInstance(payload["outputs"], list)

    def test_upload_rejects_incomplete_yaml(self) -> None:
        response = self.client.post(
            "/api/cities/upload",
            data={
                "config": (io.BytesIO(b"city: incomplete\n"), "datasets.yaml"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 422)
        self.assertFalse(response.get_json()["ok"])

    def test_event_only_city_enables_configured_workflows(self) -> None:
        detail = self.client.get("/cities/events_only")

        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'value="intermediate"', detail.data)
        self.assertNotIn(b'value="intermediate" disabled', detail.data)
        self.assertNotIn(b'value="grid" disabled', detail.data)
        self.assertNotIn(b'value="supervised" disabled', detail.data)
        self.assertIn(b'id="baseline-cutoff-start"', detail.data)
        self.assertIn(b'value="1, 3"', detail.data)
        self.assertIn(b"Unavailable because this workflow is not enabled", detail.data)
        self.assertIn(b"To continue:", detail.data)
        self.assertIn(b"Configure feature_sources or weather.daily_summaries", detail.data)
        self.assertIn(
            b"Runs in event-only mode because no point asset dataset is configured.",
            detail.data,
        )
        self.assertNotIn(b'<span class="ready-label">Ready</span>', detail.data)
        self.assertIn(b'<span class="available-label" data-artifact-badge>Available</span>', detail.data)
        self.assertIn(
            b"Current artifact status: All 4 configured source files are present locally.",
            detail.data,
        )

    def test_unavailable_workflow_request_explains_requirements(self) -> None:
        response = self.client.post(
            "/api/jobs",
            json={"city": "events_only", "steps": ["ablation"]},
        )

        self.assertEqual(response.status_code, 422)
        error = response.get_json()["error"]
        self.assertIn("unavailable", error)
        self.assertIn("feature_sources or weather.daily_summaries", error)

    def test_baseline_options_are_validated(self) -> None:
        options = _parse_baseline_options(
            {
                "cutoff_start": "2022-12-31",
                "cutoff_end": "",
                "cutoff_frequency": "monthly",
                "horizons_months": [3, 1, 3],
            }
        )
        self.assertEqual(options["cutoff_end"], "auto")
        self.assertEqual(options["horizons_months"], [1, 3])
        self.assertEqual(options["primary_horizon_months"], 1)

        with self.assertRaisesRegex(ValueError, "between 1 and 60"):
            _parse_baseline_options(
                {
                    "cutoff_start": "2022-12-31",
                    "cutoff_frequency": "monthly",
                    "horizons_months": [0],
                }
            )

    def test_legacy_baseline_config_gets_runnable_form_defaults(self) -> None:
        options = _baseline_form_options(
            {
                "pipeline": {
                    "temporal_baseline_cutoffs": ["2020-12-31", "2022-12-31"],
                    "future_window_months": 12,
                }
            }
        )
        self.assertEqual(options["cutoff_start"], "2020-12-31")
        self.assertEqual(options["cutoff_end"], "2022-12-31")
        self.assertEqual(options["cutoff_frequency"], "annual")


if __name__ == "__main__":
    unittest.main()
