from __future__ import annotations

import argparse
from pathlib import Path

from urbanriskkit.pipeline_config import get_city_config_path
from urbanriskkit.pipelines.core import (
    run_core_pipeline,
)
from urbanriskkit.status import inspect_city_config
from urbanriskkit.workflows import (
    WORKFLOW_STEPS,
    plan_workflow,
    run_workflow_step,
)


DEFAULT_CITY = "san_francisco"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run UrbanRiskKit pipelines for a configured city.",
    )
    parser.add_argument(
        "--city",
        default=DEFAULT_CITY,
        help="City slug under config/cities. Ignored when --config is provided.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="Path to a city datasets.yaml file.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Redownload raw datasets even when local files exist.",
    )
    parser.add_argument(
        "--experiments",
        action="store_true",
        help="Run optional monthly weather/auxiliary ablation experiments.",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Start the local UrbanRiskKit dashboard (default with no action).",
    )
    parser.add_argument(
        "--run-core",
        action="store_true",
        help="Run the complete core pipeline from the command line.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Dashboard host. Used with --web.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=5000,
        help="Dashboard port. Used with --web.",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print the current city pipeline status and exit.",
    )
    parser.add_argument(
        "--steps",
        nargs="+",
        choices=tuple(WORKFLOW_STEPS),
        help="Run selected stages, adding only missing dependencies.",
    )
    parser.add_argument(
        "--cutoff-start",
        help="Override the temporal baseline cutoff start (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--cutoff-end",
        help="Override the temporal baseline cutoff end (YYYY-MM-DD or auto).",
    )
    parser.add_argument(
        "--cutoff-frequency",
        choices=("monthly", "quarterly", "annual"),
        help="Override the temporal baseline cutoff frequency.",
    )
    parser.add_argument(
        "--horizons",
        nargs="+",
        type=int,
        help="Override temporal baseline forecast horizons in months.",
    )

    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()

    start_dashboard = (
        args.web
        or not any(
            (
                args.run_core,
                args.status,
                args.steps,
                args.experiments,
            )
        )
    )

    if start_dashboard:
        from urbanriskkit.dashboard import create_app

        app = create_app()
        print(f"UrbanRiskKit dashboard: http://{args.host}:{args.port}")
        app.run(
            host=args.host,
            port=args.port,
            debug=False,
            use_reloader=False,
        )
        raise SystemExit(0)

    config_path = args.config or get_city_config_path(args.city)

    if args.status:
        status = inspect_city_config(config_path)
        print(f"{status['display_name']} / {status['pipeline_name']}")
        print(f"Config: {'valid' if status['valid'] else 'invalid'}")
        if status["validation_error"]:
            print(f"  {status['validation_error']}")
        for stage in status["stages"]:
            print(f"{stage['label']:<24} {stage['state']:<8} {stage['detail']}")
        raise SystemExit(0)

    if args.steps:
        planned_steps = plan_workflow(config_path, args.steps)
        baseline_options = {
            key: value
            for key, value in {
                "cutoff_start": args.cutoff_start,
                "cutoff_end": args.cutoff_end,
                "cutoff_frequency": args.cutoff_frequency,
                "horizons_months": args.horizons,
            }.items()
            if value is not None
        }
        if args.horizons:
            if any(value <= 0 for value in args.horizons):
                raise SystemExit("--horizons values must be positive integers.")
            baseline_options["primary_horizon_months"] = min(args.horizons)
            baseline_options["primary_cutoff"] = "latest"
        print("Workflow plan: " + ", ".join(planned_steps))
        for step_key in planned_steps:
            print(f"\nRunning: {WORKFLOW_STEPS[step_key].label}")
            run_workflow_step(
                step_key,
                config_path,
                overwrite=args.overwrite,
                options=baseline_options if step_key == "baseline" else None,
            )
        raise SystemExit(0)

    run_core_pipeline(config_path, overwrite=args.overwrite)

    if args.experiments:
        from urbanriskkit.experimental.ablation import (
            run_monthly_ablation_evaluation,
        )
        from urbanriskkit.experimental.pipeline_runs import (
            run_build_monthly_weather_supervised_table,
        )

        run_build_monthly_weather_supervised_table(config_path)
        run_monthly_ablation_evaluation(config_path)
