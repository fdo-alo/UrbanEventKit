from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from city_fixtures import write_city_fixtures
from urbaneventkit import api
from urbaneventkit.pipeline_config import get_city_config_path
from urbaneventkit.status import inspect_city_config, list_city_configs
from urbaneventkit.validation import validate_city_config
from urbaneventkit.workflows import resolve_workflow_steps


class WorkflowAndStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.config_root = write_city_fixtures(Path(directory.name))

    def test_workflow_dependencies_are_ordered_once(self) -> None:
        self.assertEqual(
            resolve_workflow_steps(["grid", "baseline"]),
            ["download", "intermediate", "grid", "baseline"],
        )

    def test_unknown_workflow_step_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unknown workflow"):
            resolve_workflow_steps(["not_a_step"])

    def test_public_api_plans_and_runs_in_the_city_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            config = write_city_fixtures(workspace) / "events_only" / "datasets.yaml"

            plan = api.plan_workflow(config, ["grid"])
            self.assertEqual(plan, ["intermediate", "grid"])
            for step in plan:
                api.run_workflow_step(step, config)

            status = api.inspect_city_config(config)
            stages = {stage["key"]: stage for stage in status["stages"]}
            self.assertTrue(status["valid"])
            self.assertEqual(stages["grid"]["state"], "ready")
            self.assertEqual(api.plan_workflow(config, ["grid"]), ["grid"])
            manifest = workspace / "outputs/reports/events_only/manifests/grid.json"
            modified = manifest.stat().st_mtime_ns
            api.run_workflow_step("grid", config)
            self.assertEqual(manifest.stat().st_mtime_ns, modified)

    def test_template_directory_is_not_listed_as_a_city(self) -> None:
        paths = list_city_configs(self.config_root)
        self.assertNotIn("_template", {path.parent.name for path in paths})
        self.assertIn("with_assets", {path.parent.name for path in paths})

    def test_city_status_is_json_ready(self) -> None:
        status = inspect_city_config(get_city_config_path("with_assets", self.config_root))
        self.assertTrue(status["valid"])
        self.assertEqual(status["city"], "with_assets")
        self.assertIn("download", {stage["key"] for stage in status["stages"]})
        self.assertIsInstance(status["outputs"], list)

    def test_event_only_city_is_valid_and_has_expected_stages(self) -> None:
        status = inspect_city_config(get_city_config_path("events_only", self.config_root))

        self.assertTrue(status["valid"])
        self.assertIsNone(status["validation_error"])
        self.assertEqual(status["feature_profile"], "event_only")
        self.assertEqual(
            status["runnable_steps"],
            [
                "download",
                "intermediate",
                "grid",
                "baseline",
                "supervised",
                "monthly",
                "monthly_evaluation",
                "forecast",
                "forecast_validation",
                "forecast_refresh",
            ],
        )
        stages = {stage["key"]: stage for stage in status["stages"]}
        self.assertTrue(
            {"download", "intermediate", "grid", "baseline", "supervised"}
            .issubset(stages)
        )
        for stage in stages.values():
            self.assertIn(stage["state"], {"missing", "partial", "ready", "stale"})
            self.assertIsInstance(stage["paths"], tuple)
        supervised = status["workflow_availability"]["supervised"]
        self.assertTrue(supervised["available"])
        self.assertEqual(supervised["requirements"], [])
        self.assertEqual(
            supervised["execution_note"],
            "Runs in event-only mode because no point asset dataset is configured.",
        )
        monthly = status["workflow_availability"]["monthly"]
        self.assertTrue(monthly["available"])
        self.assertIn("weather omitted", monthly["execution_note"])

    def test_missing_requirements_disable_an_enabled_workflow(self) -> None:
        status = inspect_city_config(get_city_config_path("with_assets", self.config_root))

        monthly_evaluation = status["workflow_availability"]["monthly_evaluation"]
        self.assertTrue(monthly_evaluation["available"])
        self.assertTrue(monthly_evaluation["enabled_by_config"])
        self.assertEqual(monthly_evaluation["requirements"], [])

    def test_event_only_config_validates_without_assets(self) -> None:
        from urbaneventkit.pipeline_config import load_city_config

        config = load_city_config(get_city_config_path("events_only", self.config_root))
        validate_city_config(config)


if __name__ == "__main__":
    unittest.main()
