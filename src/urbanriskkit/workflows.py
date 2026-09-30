from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from urbanriskkit.status import inspect_city_config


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
    from urbanriskkit.pipelines.core import run_download

    run_download(config_path, overwrite=overwrite)


def _intermediate(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbanriskkit.pipelines.core import run_process_intermediate

    run_process_intermediate(config_path)


def _grid(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbanriskkit.pipelines.core import run_build_grid

    run_build_grid(config_path)


def _baseline(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbanriskkit.pipelines.core import run_temporal_baseline_evaluation

    run_temporal_baseline_evaluation(config_path, backtest_options=options)


def _supervised(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbanriskkit.pipelines.core import run_build_supervised_table

    run_build_supervised_table(config_path)


def _monthly(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbanriskkit.experimental.pipeline_runs import (
        run_build_monthly_weather_supervised_table,
    )

    run_build_monthly_weather_supervised_table(config_path)


def _monthly_evaluation(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbanriskkit.experimental.pipeline_runs import (
        run_monthly_temporal_holdout_evaluation,
    )

    run_monthly_temporal_holdout_evaluation(config_path)


def _ablation(
    config_path: str | Path, overwrite: bool, options: dict | None = None
) -> None:
    from urbanriskkit.experimental.ablation import run_monthly_ablation_evaluation

    run_monthly_ablation_evaluation(config_path)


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
        "Build risk grid",
        "Create the current city risk grid and baseline features.",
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
}

WORKFLOW_PRESETS = {
    "core": ("download", "intermediate", "grid", "baseline"),
    "modeling": ("supervised",),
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
    step.runner(config_path, overwrite, options)
