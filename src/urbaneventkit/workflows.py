from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from urbaneventkit.status import inspect_city_config


Runner = Callable[[str | Path, bool, dict[str, Any] | None], None]


@dataclass(frozen=True)
class WorkflowStep:
    key: str
    label: str
    description: str
    dependencies: tuple[str, ...]
    runner: Runner
    experimental: bool = False


def _download(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbaneventkit.pipelines.core import run_download

    run_download(config_path, overwrite=overwrite)


def _intermediate(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbaneventkit.pipelines.core import run_process_intermediate

    run_process_intermediate(config_path)


def _grid(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbaneventkit.pipelines.core import run_build_grid

    run_build_grid(config_path)


def _baseline(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbaneventkit.pipelines.core import run_temporal_baseline_evaluation

    run_temporal_baseline_evaluation(config_path, backtest_options=options)


def _supervised(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbaneventkit.pipelines.core import run_build_supervised_table

    run_build_supervised_table(config_path)


def _monthly(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbaneventkit.experimental.pipeline_runs import (
        run_build_monthly_supervised_table,
    )

    run_build_monthly_supervised_table(config_path, options=options)


def _monthly_evaluation(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbaneventkit.experimental.pipeline_runs import (
        run_monthly_temporal_holdout_evaluation,
    )

    run_monthly_temporal_holdout_evaluation(config_path, options=options)


def _ablation(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbaneventkit.experimental.ablation import run_monthly_ablation_evaluation

    run_monthly_ablation_evaluation(config_path, options=options)


def _forecast(config_path, overwrite, options=None):
    from urbaneventkit.forecasting import run_forecast
    run_forecast(config_path, options=options)


def _forecast_validation(config_path, overwrite, options=None):
    from urbaneventkit.forecast_validation import run_forecast_validation
    run_forecast_validation(config_path, options=options)


def _forecast_refresh(config_path, overwrite, options=None):
    from urbaneventkit.refresh import refresh_forecast
    refresh_forecast(config_path)


WORKFLOW_STEPS: dict[str, WorkflowStep] = {
    "download": WorkflowStep(
        "download",
        "Download datasets",
        "Fetch boundary, city datasets, and configured weather inputs.",
        (),
        _download,
    ),
    "intermediate": WorkflowStep(
        "intermediate",
        "Build intermediate data",
        "Normalize, validate, reproject, and save source layers.",
        ("download",),
        _intermediate,
    ),
    "grid": WorkflowStep(
        "grid",
        "Build event grid",
        "Create the current city event grid and baseline features.",
        ("intermediate",),
        _grid,
    ),
    "baseline": WorkflowStep(
        "baseline",
        "Run temporal baseline",
        "Evaluate baseline rankings across configured temporal cutoffs.",
        ("intermediate",),
        _baseline,
    ),
    "supervised": WorkflowStep(
        "supervised",
        "Build supervised table",
        "Create the grid-level table used by modeling workflows.",
        ("intermediate",),
        _supervised,
    ),
    "monthly": WorkflowStep(
        "monthly",
        "Build monthly feature table",
        "Build monthly event features with optional asset, weather, and auxiliary inputs.",
        ("intermediate",),
        _monthly,
        experimental=True,
    ),
    "monthly_evaluation": WorkflowStep(
        "monthly_evaluation",
        "Run monthly evaluation",
        "Evaluate classification and count models on the temporal holdout.",
        ("monthly",),
        _monthly_evaluation,
        experimental=True,
    ),
    "ablation": WorkflowStep(
        "ablation",
        "Run ablation",
        "Compare the base model with available optional feature groups.",
        ("monthly",),
        _ablation,
        experimental=True,
    ),
    "forecast": WorkflowStep(
        "forecast", "Generate future forecast",
        "Train on completed historical windows and forecast future counts and cell priorities.",
        ("intermediate",), _forecast,
    ),
    "forecast_validation": WorkflowStep(
        "forecast_validation", "Validate forecast", "Score a saved forecast and replay historical forecasts against observed events.",
        ("intermediate",), _forecast_validation,
    ),
    "forecast_refresh": WorkflowStep(
        "forecast_refresh", "Refresh forecast sources", "Check source snapshots and update the forecast when inputs change.",
        (), _forecast_refresh,
    ),
}

WORKFLOW_PRESETS = {
    "core": ("download", "intermediate", "grid", "baseline"),
    "modeling": ("supervised",),
    "forecasting": ("forecast",),
    "experiments": ("monthly", "monthly_evaluation", "ablation"),
    "all": tuple(WORKFLOW_STEPS),
}


def workflow_catalog() -> list[dict]:
    return [
        {
            "key": step.key,
            "label": step.label,
            "description": step.description,
            "dependencies": step.dependencies,
            "experimental": step.experimental,
        }
        for step in WORKFLOW_STEPS.values()
    ]


def resolve_workflow_steps(selected: list[str] | tuple[str, ...]) -> list[str]:
    unknown = sorted(set(selected) - WORKFLOW_STEPS.keys())
    if unknown:
        raise ValueError(f"Unknown workflow steps: {unknown}")

    resolved: list[str] = []

    def visit(step_key: str) -> None:
        for dependency in WORKFLOW_STEPS[step_key].dependencies:
            visit(dependency)
        if step_key not in resolved:
            resolved.append(step_key)

    for key in selected:
        visit(key)
    return resolved


def plan_workflow(
    config_path: str | Path,
    selected: list[str] | tuple[str, ...],
) -> list[str]:
    """Add only dependencies whose artifacts are not already ready."""
    selected = list(dict.fromkeys(selected))
    ordered = resolve_workflow_steps(selected)
    status = inspect_city_config(config_path)
    stage_states = {
        stage["key"]: stage["state"] for stage in status["stages"]
    }
    selected_set = set(selected)
    return [
        key
        for key in ordered
        if key in selected_set or stage_states.get(key) != "ready"
    ]


def run_workflow_step(
    step_key: str,
    config_path: str | Path,
    *,
    overwrite: bool = False,
    options: dict[str, Any] | None = None,
) -> None:
    try:
        step = WORKFLOW_STEPS[step_key]
    except KeyError as exc:
        raise ValueError(f"Unknown workflow step: {step_key}") from exc
    if step_key == "forecast_refresh":
        # An operational source check must run even when the forecast is current.
        step.runner(config_path, overwrite, options)
        return
    from urbaneventkit.pipeline_config import load_city_config
    from urbaneventkit.manifests import (atomic_json, identity, manifest_path, manifest_valid,
                                       output_paths, provenance)
    config = load_city_config(config_path)
    if not overwrite and manifest_valid(config, step_key, options):
        print(f"Skipping current workflow: {step_key}")
        return
    import sys
    from importlib.metadata import version, PackageNotFoundError
    versions = {"python": sys.version}
    for package in ("pandas", "geopandas", "scikit-learn", "shapely"):
        try:
            versions[package] = version(package)
        except PackageNotFoundError:
            versions[package] = "unavailable"
    from urbaneventkit.pipeline_config import effective_artifact_paths
    record = {"status": "running", "provenance": provenance(config, step_key, options),
              "resolved_artifact_paths": effective_artifact_paths(config), "runtime_versions": versions}
    atomic_json(manifest_path(config, step_key), record)
    try:
        from urbaneventkit.export import capture_exports
        with capture_exports() as published:
            step.runner(config_path, overwrite, options)
        paths = list(dict.fromkeys([*output_paths(config, step_key), *published]))
        if not all(path.is_file() for path in paths):
            raise RuntimeError(f"Workflow {step_key} did not produce all expected artifacts.")
        current_provenance = provenance(load_city_config(config_path), step_key, options)
        if step_key != "download" and current_provenance["fingerprint"] != record["provenance"]["fingerprint"]:
            raise RuntimeError("Inputs or configuration changed during execution; rerun this stage.")
        record.update(status="complete", provenance=current_provenance,
                      artifacts=[identity(path) for path in paths])
    except BaseException as exc:
        record.update(status="failed", error=str(exc))
        raise
    finally:
        from datetime import datetime, timezone
        record["updated_at"] = datetime.now(timezone.utc).isoformat()
        atomic_json(manifest_path(config, step_key), record)
