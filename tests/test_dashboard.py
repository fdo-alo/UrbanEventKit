from __future__ import annotations

import io
import unittest

from urbanriskkit.dashboard import create_app
from urbanriskkit.dashboard.app import _baseline_form_options, _parse_baseline_options


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = create_app()
        cls.app.config.update(TESTING=True)
        cls.client = cls.app.test_client()

    def test_city_index_and_detail_render(self) -> None:
        index = self.client.get("/")
        detail = self.client.get("/cities/san_francisco")
        self.assertEqual(index.status_code, 200)
        self.assertIn(b"San Francisco", index.data)
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"Workflow", detail.data)
        self.assertIn(b"Copy path", detail.data)
        self.assertIn(b"data-stage-detail", detail.data)
        self.assertNotIn(b"Open Folder", detail.data)

    def test_status_api_returns_stages_and_outputs(self) -> None:
        response = self.client.get("/api/cities/san_francisco/status")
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
        detail = self.client.get("/cities/mexico_city")

        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'value="intermediate"', detail.data)
        self.assertNotIn(b'value="intermediate" disabled', detail.data)
        self.assertNotIn(b'value="grid" disabled', detail.data)
        self.assertNotIn(b'value="supervised" disabled', detail.data)
        self.assertIn(b'id="baseline-cutoff-start"', detail.data)
        self.assertIn(b'value="1, 3"', detail.data)
        self.assertIn(b"Unavailable because this workflow is not enabled", detail.data)
        self.assertIn(b"To continue:", detail.data)
        self.assertIn(b"Configure at least one optional weather", detail.data)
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
            json={"city": "mexico_city", "steps": ["ablation"]},
        )

        self.assertEqual(response.status_code, 422)
        error = response.get_json()["error"]
        self.assertIn("unavailable", error)
        self.assertIn("optional weather or auxiliary-event source", error)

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
