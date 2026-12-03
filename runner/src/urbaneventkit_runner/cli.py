from __future__ import annotations

import argparse
from pathlib import Path

from urbaneventkit.api import (
    get_city_config_path,
    inspect_city_config,
    plan_workflow,
    refresh_forecast,
    run_core_pipeline,
    run_workflow_step,
    watch_forecast,
    workflow_catalog,
)
from urbaneventkit_runner.workspace import resolve_project_root


DEFAULT_CITY = "san_francisco"
WORKFLOW_LABELS = {step["key"]: step["label"] for step in workflow_catalog()}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run UrbanEventKit pipelines for a configured city.",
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
        "--project-root",
        type=Path,
        help="Workspace for the dashboard and --city lookup (defaults to the current directory).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Force rebuilding selected workflows and redownload raw datasets.",
    )
    parser.add_argument(
        "--experiments",
        action="store_true",
        help="Run optional monthly weather/auxiliary ablation experiments.",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Start the local UrbanEventKit dashboard (default with no action).",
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
        choices=tuple(WORKFLOW_LABELS),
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
    refresh = parser.add_mutually_exclusive_group()
    refresh.add_argument("--refresh-forecast", action="store_true",
                         help="Check sources and update the forecast once.")
    refresh.add_argument("--watch-forecast", action="store_true",
                         help="Continuously update forecasts when source data changes; Ctrl+C to stop.")
    parser.add_argument("--poll-seconds", type=float, default=300,
                        help="Source polling interval for --watch-forecast (default 300).")

    return parser.parse_args(argv)


def main(
    argv: list[str] | None = None,
    *,
    default_project_root: Path | None = None,
) -> int:
    args = parse_args(argv)
    project_root = resolve_project_root(args.project_root, fallback=default_project_root)

    start_dashboard = (
        args.web
        or not any(
            (
                args.run_core,
                args.status,
                args.steps,
                args.experiments,
                args.refresh_forecast,
                args.watch_forecast,
            )
        )
    )

    if start_dashboard:
        from urbaneventkit_runner.dashboard import create_app

        app = create_app(project_root=project_root)
        print(f"UrbanEventKit dashboard: http://{args.host}:{args.port}")
        app.run(
            host=args.host,
            port=args.port,
            debug=False,
            use_reloader=False,
        )
        return 0

    config_path = args.config or get_city_config_path(args.city, project_root / "config" / "cities")

    if args.refresh_forecast or args.watch_forecast:
        try:
            if args.watch_forecast:
                watch_forecast(config_path, args.poll_seconds)
            else:
                refresh_forecast(config_path)
        except KeyboardInterrupt:
            print("Forecast watcher stopped.")
        return 0

    if args.status:
        status = inspect_city_config(config_path)
        print(f"{status['display_name']} / {status['pipeline_name']}")
        print(f"Config: {'valid' if status['valid'] else 'invalid'}")
        if status["validation_error"]:
            print(f"  {status['validation_error']}")
        for stage in status["stages"]:
            print(f"{stage['label']:<24} {stage['state']:<8} {stage['detail']}")
        return 0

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
            print(f"\nRunning: {WORKFLOW_LABELS[step_key]}")
            run_workflow_step(
                step_key,
                config_path,
                overwrite=args.overwrite,
                options=baseline_options if step_key == "baseline" else None,
            )
        return 0

    run_core_pipeline(config_path, overwrite=args.overwrite)

    if args.experiments:
        for step_key in plan_workflow(config_path, ["ablation"]):
            run_workflow_step(step_key, config_path, overwrite=args.overwrite)
    return 0
