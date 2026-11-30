# UrbanRiskKit

UrbanRiskKit is a local Python application for geospatial incident analysis. It
turns city records into priority grids and count forecasts through a Flask
dashboard or CLI. City YAML defines datasets, column mappings, coordinate
systems, and optional point assets.

## Getting started

From the repository root, with Python 3.11 or later in an active environment:

```bash
python -m pip install -e .
python main.py
```

Open [the local dashboard](http://127.0.0.1:5000) and choose **Create city**. A
fresh checkout contains the city template and starts with an empty city list.
To follow the commands below, copy the complete example to
`config/cities/san_francisco/datasets.yaml`. The example covers DataSF adapters,
weather, auxiliary events, point assets, interactions, and temporal coverage.
[San Francisco configuration and setup](docs/examples/san-francisco.md)

## Documentation

See the [documentation index](docs/README.md) for the
[user guide](docs/user-guide.md), [architecture and five Mermaid diagrams](docs/architecture.md),
[methodology and validation](docs/methodology.md), [configuration reference](docs/configuration.md),
[adding a city](docs/adding-a-city.md), and [troubleshooting](docs/troubleshooting.md).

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
python main.py --city san_francisco --steps baseline --cutoff-start 2022-12-31 --cutoff-end auto --cutoff-frequency monthly --horizons 1 3
```

## Future forecasts and automatic refresh

Generate a prospective count forecast and cell priority ranking:

```bash
python main.py --city san_francisco --steps forecast
```

The dashboard also exposes **Generate future forecast**. Each cell receives an
`estimated_event_count`, `priority_rank` (1 is highest), and `priority_fraction`
(rank divided by number of cells; select `<= 0.10` for the top 10%). Forecast
windows use `[forecast_start, forecast_end_exclusive)`. They start the day after
the latest observed event, including when that day is mid-month. A dataset
ending in 2024 produces a forecast after its 2024 cutoff, not for today's date.
The latest event is not evidence of source completeness.

Optional city YAML settings under `pipeline`:

```yaml
forecast_horizon_months: 1
forecast_history_months: 12  # warm-up before the first monthly training cutoff
forecast_max_train_cutoffs: 24  # most recent mature monthly training windows
```

The count model uses existing historical event features, calendar seasonality,
and optional assets, treated as a static inventory. It retrains on each changed
input, using only labels whose entire horizon ends by the observed cutoff.
Inference does not require future labels, weather or auxiliary data. These
forecasts are estimated counts, not calibrated probabilities or measured future
accuracy. Historical holdout evaluation remains a separate workflow.

Default outputs are `data_processed/<city>/forecast.gpkg` (layer `forecast`),
`outputs/reports/<city>/forecast.csv` and `forecast.json`. The JSON records
coverage, training cutoffs, target dates and features. Every generation also
preserves its CSV, GeoPackage and JSON under `forecast_history/<run_id>/` beside
the report. Override paths using `forecast_gpkg`, `forecast_csv`, `forecast_report`.
Cities with explicit `enabled_workflows` must include `forecast`.

Check for arrivals once, or keep checking automatically while the process runs:

```bash
python main.py --city san_francisco --refresh-forecast
python main.py --city san_francisco --watch-forecast --poll-seconds 300
```

Refresh downloads configured remote snapshots and checks local source files.
Identical remote contents preserve file identity; current outputs are reused.
Changed inputs invalidate preparation and the forecast, which are rebuilt and
versioned. The watcher retries failed cycles, records the last outcome in
`outputs/reports/<city>/forecast_refresh.json`, and stops with Ctrl+C. An OS lock
prevents overlapping refresh cycles for the same city. The process must stay
running to detect arrivals; this command does not install a background service.
For local-only datasets, arrivals must first be written to the configured files;
remote sources must expose updated snapshots at their configured `source_url`.

## Forecast validation and dashboard

Open a city and select **Forecast map and validation**. This dedicated page
shows the saved forecast as an offline map, its information cutoff, rank
correlation with the heuristic, and diagnostics for cells with less than 1%
city coverage. It also provides source refresh and automatic refresh controls.
Automatic refresh runs only while the dashboard server remains open. Stopping
the monitor prevents subsequent checks; an active refresh can be cancelled
through the ordinary city jobs interface.

Run **Validate a saved forecast** from that page or the workflow registry:

```bash
python main.py --city san_francisco --steps forecast_validation
```

Prospective scoring reads the saved GeoPackage without rebuilding its cells.
Select an archived version to validate an earlier forecast after new events
arrive. Provide the inclusive date through which the event source is confirmed
complete; this is a source coverage assertion, not the date of its latest event.
Without confirmed complete coverage of the entire `[start, end)` target window,
the prospective result remains **pending**, with no fabricated zero-event score.

Validation also replays the production forecaster at the latest three mature
historical monthly cutoffs, retaining only events known at each cutoff and
training only on mature labels. Source completeness inferred from observed
history is explicitly identified as unverified. Under `pipeline`, configure
`forecast_backtest_count` (default 3), `forecast_backtest_cutoffs` (optional list),
`forecast_validation_run_id` (optional saved version), and
`forecast_observed_through` (optional reviewed complete date).

Reports: `outputs/reports/<city>/forecast_validation.json` and
`forecast_validation.csv`. They contain per-cutoff MAE, Poisson deviance
(predictions floored at 1e-12 for this metric), Top-K capture, and benchmark
rankings for the heuristic, historical frequency and recent frequency. Count
errors are reported only for the forecast; the heuristic has no count units.
Summary captures give equal weight to cutoffs with observed events. Capture
and lift are undefined for windows without events, rather than zero.

Tiny boundary intersections remain in the published grid. A second evaluation
scope reranks cells with at least 1% city coverage to quantify sensitivity;
it is not a replacement grid or a demonstration that excluding cells improves
the model. Events outside the frozen grid are counted separately. Existing
calendar-boundary tests cover full cutoff days and leap-year target windows.
Explicit `enabled_workflows` lists should include `forecast_validation` and
`forecast_refresh` to expose these controls.

## Optional Experiments

The monthly workflow supports independent point-event and point-asset sources,
availability timestamps, interactions, and source-level ablations. For rolling
point-event counts, set a minimum coverage fraction and choose `warn`, `mask`, or
`error` per source. The monthly report records each window assessment and the
feature registry records the predictors affected by masking.
[Configurable source experiments](docs/source-experiments.md)

Weather/trash/monthly ML are not required for the core product flow. They live
in `urbanriskkit.experimental.pipeline_runs` and can be run after the
intermediate datasets exist.

From the command line:

```bash
python main.py --city san_francisco --steps monthly monthly_evaluation ablation
```

```python
from urbanriskkit.experimental.pipeline_runs import (
    run_build_monthly_supervised_table,
)
from urbanriskkit.experimental.ablation import run_monthly_ablation_evaluation

config_path = "config/cities/san_francisco/datasets.yaml"

run_build_monthly_supervised_table(config_path)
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
- Optional `pipeline.feature_sources` for monthly predictors such as trash
  reports, calls, complaints, or maintenance events.
- Optional `weather.daily_summaries` if the experimental weather pipeline is
  needed.

The goal is that new cities require data-adapter configuration, not new
pipeline code. Use the dashboard to generate a reviewed adapter or copy
[`config/cities/_template/datasets.yaml`](config/cities/_template/datasets.yaml).
Git ignores the resulting local city configurations. CSV point
datasets can declare `geometry.type: coordinate_columns`, and source category
values can be normalized with `value_map`.

You can run a city by slug:

```bash
python main.py --city <city_slug> --run-core
```

or by passing a config path directly:

```bash
python main.py --config config/cities/<city_slug>/datasets.yaml --run-core
```


## Reproducibility and audit reports

Use the workflow registry through the CLI or dashboard to record provenance and reuse current results. Existing outputs without a valid manifest appear as **Stale**; inspecting status never rebuilds them. `--overwrite` forces the selected steps and permits redownloading sources.

Preparation and temporal coverage reports are written under `outputs/reports/<city>/`. Monthly output paths have city-specific defaults. Missing monthly dates can be proposed from normalized coverage and reviewed in the dashboard. Training labels must finish by `monthly_train_end`, including their complete calendar-month horizon.

The heuristic score is a priority index. Classification probabilities are not assumed calibrated; regression outputs estimate future counts. Baseline CSVs now contain a `method` column for historical frequency, recent frequency and the heuristic comparison.

Monthly model summaries use explicit Top-K aggregation names:

| Column family | Meaning |
| --- | --- |
| `monthly_mean_top_*` | Primary: equal weight for each monthly cutoff |
| `monthly_weighted_top_*` | Per-cutoff selection, weighted by future event volume |
| `global_top_*` | Alternative: a single ranking over pooled cell-cutoff rows |

Classification, regression and ablation summaries export no ambiguous `top_*` columns or duplicate `primary_top_*` aliases. They place the primary monthly means first, and include a `_by_cutoff.csv` detail report. Existing summary files must be regenerated to adopt this development contract.
