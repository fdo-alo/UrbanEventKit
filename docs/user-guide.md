# Python user guide

## Installation and first use

Install from the source directory with `python -m pip install .` using Python
3.11 or newer. Run the [synthetic example](../README.md#first-analysis) to check
the installation and see the output layout. Create your own configuration
with the [study area guide](adding-a-city.md).

## Plan and run a workflow

```python
from pathlib import Path

from urbaneventkit.api import (
    WORKFLOW_PRESETS, inspect_city_config, plan_workflow, run_workflow_step,
)

config = Path("config/cities/my_area/datasets.yaml")

print(inspect_city_config(config)["stages"])
for step in plan_workflow(config, WORKFLOW_PRESETS["core"]):
    run_workflow_step(step, config)
```

Replace the example path with your YAML. The plan adds missing or stale
dependencies and orders them before selected stages. Execution checks a
workflow manifest before reusing results. Supply `overwrite=True` to a step
only when you want to run it again. On the download step this can fetch fresh
snapshots.

Use `list_city_configs()` for workspace discovery or pass configuration paths
directly. Use `load_city_config()`, `validate_city_config()`, and
`load_schema("events")` to review the configuration and contracts. The
[architecture guide](architecture.md#public-api-and-orchestration) lists the
roles of the public entry points.

## Forecast and validate

```python
for step in plan_workflow(config, ["forecast"]):
    run_workflow_step(step, config)

for step in plan_workflow(config, ["forecast_validation"]):
    run_workflow_step(step, config)
```

The forecast report records the observed cutoff, future horizon, history and
training choices, and links to run artifacts. A forecast score of
`estimated_event_count` is an estimate of recorded count over the full
horizon. The validation workflow replays historical cutoffs. For prospective
validation, configure the forecast version and a source completeness date as
described in [Configuration](configuration.md#forecasts-and-validation).
Validation can remain pending while target observations mature.

In a long-running Python process, `refresh_forecast(config)` checks sources
and recomputes stale inputs or forecasts. `watch_forecast(config, poll_seconds=300)`
repeats the refresh until interrupted or signaled through `stop_event`.

## Read the outputs

`get_pipeline_path(load_city_config(config), "forecast_report")` resolves the
effective JSON report path. Use `output_paths()` to look up artifacts for a
specific step and `inspect_city_config()` to check readiness. Open GeoPackages
with a GIS or GeoPandas and read CSV tables with pandas. Review preparation,
coverage, and provenance reports before attributing changes to the model.

## Run monthly experiments

Plan `WORKFLOW_PRESETS["experiments"]` to execute the monthly feature table,
monthly evaluation, and ablation in dependency order. A valid historical split
and suitable source coverage are required. Use the
[source experiments guide](source-experiments.md) to configure feature groups,
interactions, coverage actions, and the comparison strategies.
