# UrbanRiskKit

UrbanRiskKit is a configurable geospatial pipeline for city risk modeling.
San Francisco drainage/sewer 311 is one example, but the engine models generic
spatial events with optional point assets and is configured through dataset
paths, column maps, CRS settings, and pipeline roles in YAML.

## Current Structure

- `urbanriskkit.pipelines.core` contains the core pipeline:
  download, normalize, build the risk grid, and run baseline temporal
  evaluation.
- `urbanriskkit.experimental` contains optional research layers:
  weather features, auxiliary event features such as trash 311, monthly
  temporal holdouts, and ablation experiments.
- `urbanriskkit.pipeline_config` resolves city config, output paths, layers,
  and canonical dataset roles.
- `config/schemas` defines normalized columns, types, nullability, and allowed
  geometry types independently from any city's source fields.

## Core Pipeline

From the command line:

```bash
python main.py --city san_francisco
```

## Local Dashboard

Start the local pipeline dashboard:

```bash
python main.py
```

`--web` is also available when an explicit dashboard flag is preferred. The
core pipeline no longer runs implicitly when `main.py` starts. To run it from
the terminal instead of the dashboard, use:

```bash
python main.py --city san_francisco --run-core
```

Open `http://127.0.0.1:5000` to inspect configured cities, validate and upload
city YAML files, review generated artifacts, and run one or more workflow
stages. The dashboard reports filesystem and GeoPackage-layer status without
loading datasets into a map.

Use **Create city** to start without writing YAML. Provide a city name and
identifier, a polygon boundary (GeoJSON or GeoPackage), and required event data.
Point assets are optional: omitting them selects events-only analysis. The
analysis CRS is inferred as local UTM unless you enter a projected CRS. Review
the sources, then create the city and validate its event mapping followed by its
asset mapping, if included. The generated `config/cities/<city>/datasets.yaml`
stays pending and workflows remain blocked until all mappings are saved. Resume
unfinished mappings from the city page; **Download city YAML** exports the full
configuration. Adding point assets later can also assign them as the analysis
assets using **Use this dataset as the analysis assets**.

From a city page, **Add dataset** opens the data-adapter flow: upload a CSV,
GeoJSON, JSON, or GeoPackage; explicitly assign source columns to canonical
fields; configure geometry and optional magnitude normalization; then validate
a normalized sample before saving. The interface suggests likely mappings but
does not commit them automatically. Saving writes the reviewed adapter back to
the city's `datasets.yaml`, which remains the source of truth.

Workflow availability is evaluated separately from artifact status. Disabled
stages show why they are unavailable and list the inputs or configuration
fields required to continue; the jobs API enforces the same requirements.

The same status and workflow services are available from the CLI:

```bash
python main.py --city san_francisco --status
python main.py --city san_francisco --steps grid baseline
```

Missing dependencies are added only when their outputs are not ready.

Or directly from Python:

```python
from urbanriskkit.pipelines.core import run_core_pipeline

run_core_pipeline("config/cities/san_francisco/datasets.yaml")
```

The core expects these canonical dataset roles:

```yaml
pipeline:
  dataset_roles:
    events: sewer_311_events
    assets: stormwater_assets  # optional point inventory
    auxiliary_events: trash_311_events
```

Multiple normalized files can provide one role, which is useful for yearly
partitions or changing source systems:

```yaml
pipeline:
  dataset_roles:
    events:
      datasets: [events_2023, events_2024]
      operation: concat
    assets: null
```

For a different city, keep the role names and point them to that city's dataset
keys. The actual columns are normalized through each dataset's `column_map`.
When `assets` is absent or null, the same supervised pipeline runs in
`event_only` mode and omits asset-derived features; when present, it uses the
`events_and_assets` profile.

## Temporal baseline backtests

Cutoffs and forecast horizons can be generated dynamically from city config:

```yaml
pipeline:
  temporal_baseline_backtest:
    cutoff_start: "2022-12-31"
    cutoff_end: auto
    cutoff_frequency: monthly  # monthly, quarterly, or annual
    horizons_months: [1, 3]
    primary_cutoff: latest
    primary_horizon_months: 1
```

`auto` uses the latest observed event date. A cutoff/horizon combination is
evaluated only when the complete future target window is present in the event
data. Runtime values can be changed in the dashboard or overridden from the
CLI:

```bash
python main.py --city mexico_city --steps baseline --cutoff-start 2022-12-31 --cutoff-end auto --cutoff-frequency monthly --horizons 1 3
```

## Optional Experiments

Weather/trash/monthly ML are not required for the core product flow. They live
in `urbanriskkit.experimental.pipeline_runs` and can be run after the
intermediate datasets exist.

From the command line:

```bash
python main.py --city san_francisco --experiments
```

```python
from urbanriskkit.experimental.pipeline_runs import (
    run_build_monthly_weather_supervised_table,
)
from urbanriskkit.experimental.ablation import run_monthly_ablation_evaluation

config_path = "config/cities/san_francisco/datasets.yaml"

run_build_monthly_weather_supervised_table(config_path)
run_monthly_ablation_evaluation(config_path)
```

## Adding Another City

Create a new file such as:

```text
config/cities/<city_slug>/datasets.yaml
```

Then configure:

- `default_crs`, `analysis_crs`, `bounds`, and `boundary`.
- `datasets` with `local_path`, `source_url`, `schema`, geometry settings, and
  `column_map`.
- `pipeline.dataset_roles.events` for the main incident/risk event dataset.
- Optional `pipeline.dataset_roles.assets` for point infrastructure assets.
- Optional `pipeline.dataset_roles.auxiliary_events` for predictors such as
  trash, calls, complaints, or maintenance events.
- Optional `weather.daily_summaries` if the experimental weather pipeline is
  needed.

The goal is that new cities require data-adapter configuration, not new
pipeline code. Use the dashboard to generate a reviewed adapter or edit
`config/cities/_template/datasets.yaml` directly. CSV point
datasets can declare `geometry.type: coordinate_columns`, and source category
values can be normalized with `value_map`.

You can run a city by slug:

```bash
python main.py --city <city_slug>
```

or by passing a config path directly:

```bash
python main.py --config config/cities/<city_slug>/datasets.yaml
```


## Reproducibility and audit reports

Use the workflow registry through the CLI or dashboard to record provenance and reuse current results. Existing outputs without a valid manifest appear as **Stale**; inspecting status never rebuilds them. `--overwrite` forces the selected steps and permits redownloading sources.

Preparation and temporal coverage reports are written under `outputs/reports/<city>/`. Monthly output paths have city-specific defaults. Missing monthly dates can be proposed from normalized coverage and reviewed in the dashboard. Training labels must finish by `monthly_train_end`, including their complete calendar-month horizon.

The heuristic score is a priority index. Classification probabilities are not assumed calibrated; regression outputs estimate future counts. Baseline CSVs now contain a `method` column for historical frequency, recent frequency and the heuristic comparison.

See [the technical audit implementation report](docs/AUDIT_IMPLEMENTATION.md) for changes by priority, tests, configuration options, and historical results that should be regenerated.


Monthly model summaries use explicit Top-K aggregation names:

| Column family | Meaning |
| --- | --- |
| `monthly_mean_top_*` | Primary: equal weight for each monthly cutoff |
| `monthly_weighted_top_*` | Per-cutoff selection, weighted by future event volume |
| `global_top_*` | Alternative: a single ranking over pooled cell-cutoff rows |

Classification, regression and ablation summaries export no ambiguous `top_*` columns or duplicate `primary_top_*` aliases. They place the primary monthly means first, and include a `_by_cutoff.csv` detail report. Existing summary files must be regenerated to adopt this development contract.
